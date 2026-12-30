"""Isolated simulator sessions. Only read-only probes may recover."""
from contextlib import nullcontext
import filecmp
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import time

import journal
import comparison
import exports
import gate
import native
import sheet
import simulators
from inventory import CANCEL, Invalid, SESSIONS, audits, ids, require

UUID = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
FLOWS = {"sequence": ("import", "cancel", "save"), "saves": ("save",),
         "cancel": ("cancel",), "importer": ("import",), "screens": ()}
TRACE = re.compile(
    r"ms=([0-9]{1,7}) event=(launch|request|bound|cleared|sample|importResult|success|cancelled|"
    r"failure|memory|active|inactive|background|inspected) active=[01] controller=(picker|alert|other|none|noRoot) "
    r"attached=[01] moving=[01] sheet=[01] locked=[01]")
CURRENT = ("sequence", "cancel")
STEPS = ("pinned", "tools", "build", *CURRENT)
APP_ID = "org.example.MediaKit"


def read(path):
    return gate.decode(path.read_text())


def write(path, value):
    with path.open("x") as stream:
        json.dump(value, stream)


def tools(root):
    source = read(root / "tools.json")
    result = {k: source[k] for k in ("Xcode", "build", "Swift", "iOS_sdk", "simulator_sdk", "simulator", "runtime")}
    gate.validate_tools(result)
    return result


def observe(stage, *args):
    # CI4 timed out at 60.3s, then the next read of the same device took
    # 3.1s. Only an absent response justifies one new observation. A nonzero
    # exit or a conflicting, partial or malformed response is final.
    deadline = time.monotonic() + 125
    for probe in (1, 2):
        remaining = int(deadline - time.monotonic())
        require(remaining > 0, "observation budget exhausted")
        print("Observation", stage, "probe", probe, flush=True)
        result = exports.simctl(stage, min(60, remaining), *args)
        require(time.monotonic() < deadline, "observation exceeded deadline")
        if result is not None:
            require(exports.succeeded(result) and result.stdout.strip(), "unsuccessful observation")
            return result.stdout
    raise Invalid("observation timed out twice")


def inventory():
    return simulators.inventory()


def entries(inv):
    return [(key, d) for key, devices in inv["devices"].items() for d in devices]


def selected(inv, device):
    matches = [(k, d) for k, d in entries(inv) if d["udid"].upper() == device.upper()]
    require(len(matches) == 1 and matches[0][1]["isAvailable"] is True, "device unavailable or ambiguous")
    return matches[0]


def template(inv, device, tools_record):
    runtime, original = selected(inv, device)
    model = original["deviceTypeIdentifier"]
    require(re.fullmatch(r"com\.apple\.CoreSimulator\.SimDeviceType\.iPhone[-a-zA-Z0-9.]+", model)
            and re.fullmatch(r"com\.apple\.CoreSimulator\.SimRuntime\.iOS-\d+(?:-\d+){1,2}", runtime),
            "unexpected simulator type or runtime")
    require(original["name"] == tools_record["simulator"]
            and any(r["identifier"] == runtime and r["version"] == tools_record["runtime"]
                    and r["isAvailable"] is True for r in inv["runtimes"]), "toolchain selection changed")
    return model, runtime


def create(root, lane, tool_record, prior_lanes=SESSIONS):
    # Do not clone any prior app container or navigation state. Trust neither
    # a user-visible device name nor an unverified response from simctl.
    before = inventory()
    model, runtime = template(before, os.environ["SIMULATOR_ID"], tool_record)
    if tool_record == simulators.TOOLS:
        require(simulators.select(before) == os.environ["SIMULATOR_ID"], "template selection drift")
    old = {d["udid"].upper() for _, d in entries(before)}
    paths = {Path(d["dataPath"]).resolve() for _, d in entries(before) if "dataPath" in d}
    for other in prior_lanes:
        owned = root / other / "owned.json"
        if owned.exists():
            prior = read(owned)
            require(selected(before, prior["id"])[1]["state"] == "Shutdown",
                    "previous simulator still active")
            paths.add(Path(prior["path"]))
    name = ("MediaKit-CI7-" if prior_lanes == SESSIONS else "PickerLab-CI10-") + lane
    if lane in ("swiftVisual", "kitVisual"):
        name = "PickerLab-CI14-" + lane
    created = exports.simctl("device-create", 120, "create", name, model, runtime)
    require(exports.succeeded(created), "fresh simulator creation failed")
    device = created.stdout.decode().strip().upper()
    require(UUID.fullmatch(device) and device not in old, "reused or invalid simulator")
    actual, entry = selected(inventory(), device)
    data = Path(entry["dataPath"])
    require(actual == runtime and entry["deviceTypeIdentifier"] == model and entry["name"] == name
            and entry["state"] == "Shutdown" and data.is_absolute() and data.resolve() not in paths,
            "fresh simulator identity mismatch")
    identity = {"id": device, "path": str(data.resolve()), "reported": str(data),
                "model": model, "runtime": runtime, "name": name}
    write(root / lane / "owned.json", identity)
    print("Fresh simulator confirmed on selected model and runtime", flush=True)
    return device, data.resolve()


def require_same(device, data, *, provider=False, cleanup=False):
    folder = Path(os.environ["RUNNER_TEMP"])
    owner = read(folder / "owned.json")
    require(os.environ["SIMULATOR_ID"] == owner["id"] == device and str(data) == owner["path"],
            "session owner changed")
    def directory():
        require(data.is_dir() and data.resolve(strict=True) == data, "simulator data unavailable")
        stat = data.stat()
        return [stat.st_dev, stat.st_ino]
    original = directory()
    pin = folder / "directory.json"
    if pin.exists():
        require(read(pin) == original, "simulator directory replaced")
    stage = "cleanup-identity" if cleanup else "continuity"
    snapshot = gate.decode(observe(stage, "list", "devices", "-j"))
    runtime, entry = selected(snapshot, device)
    path = Path(entry["dataPath"])
    require(path.is_absolute() and str(path) == owner["reported"] and path.resolve(strict=True) == data
            and directory() == original
            and entry["deviceTypeIdentifier"] == owner["model"] and entry["name"] == owner["name"]
            and runtime == owner["runtime"], "simulator changed within session")
    require(entry["state"] in (("Booted", "Booting", "Shutting Down", "Shutdown")
                               if cleanup else ("Booted",)), "unexpected simulator state")
    if not pin.exists():
        write(pin, original)
    if provider:
        local = exports.discover(data, device)
        require(exports.destination(local) == read(folder / "destination.json"),
                "prepared provider or folder changed")
    print("Identity confirmed", stage, entry["state"], "provider" if provider else "device", flush=True)
    return entry["state"]


def application(path):
    require(path.is_dir() and not path.is_symlink(), "app product missing or redirected")
    with (path / "Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    require(info["CFBundleIdentifier"] == APP_ID and info["CFBundleExecutable"] == "MediaKit"
            and info["CFBundleSupportedPlatforms"] == ["iPhoneSimulator"], "wrong simulator product")
    names = ["MediaKit"]
    if (path / "MediaKit.debug.dylib").exists():
        names.append("MediaKit.debug.dylib")
    require(all((path / name).is_file() and not (path / name).is_symlink() for name in names),
            "invalid application executable")
    return names


def launch_readiness(lane, products, device, data):
    if lane not in ("sequence", "screens"):
        return "standard"
    # Read only. The sequential condition retains XCTest's cold installation.
    census = observe("app-registry", "listapps", device)
    require(b"com.apple." in census and b"CFBundleIdentifier" in census
            and APP_ID.encode() not in census, "fresh installation registry not confirmed")
    print("Installation service responded on a fresh device", "pressure", pressure(), flush=True)
    if lane == "sequence":
        return "registry"
    # Isolate an actual simulator install from the first XCTest launch. Never
    # prelaunch, install a substitute, warm the app or retry a failed install.
    app = products / "Derived/Build/Products/Debug-iphonesimulator/MediaKit.app"
    names = application(app)
    require(app.resolve().is_relative_to(products.resolve()), "build products redirected")
    status = exports.simctl("install-screens", 120, "install", device, str(app))
    require(exports.succeeded(status), "simulator install failed or timed out")
    raw = observe("installed-product", "get_app_container", device, APP_ID, "app")
    installed = Path(raw.decode().strip())
    root = data / "Containers/Bundle/Application"
    require(installed.is_absolute() and installed.name == app.name and installed.resolve().parent.parent == root
            and application(installed) == names, "wrong installed simulator product")
    require(all(filecmp.cmp(app / n, installed / n, shallow=False) for n in names),
            "installed simulator executable mismatch")
    print("Simulator install verified against local build. First launch remains with XCTest.", flush=True)
    return "installed"


def trace_rows(raw):
    require(len(raw) <= 16384, "excessive probe data")
    rows = raw.decode("ascii").splitlines()
    require(0 < len(rows) <= 64 and all(TRACE.fullmatch(row) for row in rows), "invalid probe record")
    ticks = [int(TRACE.fullmatch(row)[1]) for row in rows]
    require(ticks == sorted(ticks), "nonmonotonic probe record")
    return rows


def transitions(flow, rows):
    events = [TRACE.fullmatch(row)[2] for row in rows]
    count = 2 if flow == "save" else 1
    require(events.count("launch") == 1 and events[0] == "launch", "launch evidence missing")
    if flow in ("preview", "rejected"):
        require(events.count("inspected") == 1 and not set(events).intersection(
            ("request", "bound", "cleared", "failure", "success", "importResult", "cancelled")),
            "incomplete screen startup")
        return {"requests": 0, "successes": 0}
    require([e for e in events if e in ("request", "bound", "cleared")]
            == ["request", "bound", "cleared"] * count, "incomplete or overlapping picker lifecycle")
    require(events.count("success") == (2 if flow == "save" else 0)
            and "failure" not in events and (flow != "save" or "cancelled" not in events),
            "unexpected completion or cancellation")
    if flow == "save":
        require([e for e in events if e in ("request", "success")] == ["request", "success"] * 2,
                "missing per-request save completion")
    if flow == "cancel":
        shown = rows[events.index("bound"):events.index("cleared")]
        require(any("active=1 controller=picker attached=1 moving=0" in row for row in shown),
                "no settled active picker before cancellation")
    # SwiftUI can dismiss without a cancellation callback. The real dismissal
    # assertions, binding transition and empty provider are still mandatory.
    return {"requests": count, "successes": events.count("success")}


def probes(lane):
    return FLOWS[lane] + (("preview", "rejected") if lane in ("sequence", "screens") else ())


def tokens(folder, flow):
    path = folder / "tmp" / ("MKProbe-" + flow + ".tokens")
    require(path.is_file() and not path.is_symlink() and path.resolve().parent == folder.resolve() / "tmp",
            "missing or redirected synthetic identifiers")
    with path.open("rb") as stream:
        raw = stream.read(75)
    names = raw.decode("ascii").lower().split("\n")
    require(len(names) == len(set(names)) == (2 if flow == "save" else 1)
            and all(UUID.fullmatch(n) for n in names), "invalid synthetic identifiers")
    return set(names)


def observations(lane, device, data, private=None):
    raw = observe("app-container", "get_app_container", device, APP_ID, "data")
    folder = Path(raw.decode().strip())
    require(folder.is_absolute() and folder.resolve().parent == (data / "Containers/Data/Application").resolve(),
            "app container outside selected device")
    summaries = {}
    for flow in probes(lane):
        try:
            path = folder / "tmp" / ("MKProbe-" + flow)
            require(path.is_file() and not path.is_symlink() and path.resolve().parent == folder.resolve() / "tmp",
                    "missing or redirected app probe")
            with path.open("rb") as stream:
                rows = trace_rows(stream.read(16385))
            for row in rows:
                print("MKApp", flow, row, flush=True)
            if private is not None and flow in ("cancel", "save"):
                private[flow] = tokens(folder, flow)
                if flow == "cancel":
                    private["trace"] = rows
            summaries[flow] = transitions(flow, rows)
        except (Invalid, OSError, ValueError) as error:
            print("Probe incomplete", flow, str(error) if isinstance(error, Invalid) else type(error).__name__)
    require(set(summaries) == set(probes(lane)), "incomplete app observations")
    return summaries


def verify_names(lane, local, private):
    # A count alone cannot distinguish an unintended export from an omitted
    # intentional one. Keep all names in memory on the disposable host.
    require(lane in CURRENT and type(private) is dict, "invalid request scope")
    for flow, amount in (("cancel", 1), ("save", 2)):
        if flow == "save" and lane == "cancel":
            continue
        values = private.get(flow)
        require(type(values) is set and len(values) == amount
                and all(type(v) is str and UUID.fullmatch(v) for v in values)
                and len({v.lower() for v in values}) == amount,
                "missing-or-invalid-" + flow + "-requests")
    saves = {v.lower() for v in private["save"]} if lane == "sequence" else set()
    require(saves.isdisjoint(v.lower() for v in private["cancel"]), "ambiguous synthetic requests")
    match_local(local, saves)
    print("Host matched intentional saves", len(saves), "cancellation exports 0", flush=True)
    return {"matchedSaves": len(saves), "cancelExports": 0}


def match_local(local, saves):
    copies = exports.copies(local)
    require({exports.NAME.fullmatch(p.name)[1].lower() for p in copies} == saves,
            "local output not bound to an intentional save")
    # Check for extra or renamed JPEGs elsewhere in this fresh local provider.
    pending, count = [local], 0
    while pending:
        for path in pending.pop().iterdir():
            count += 1
            require(count <= 4096 and not path.is_symlink(), "unverified provider entry")
            if path.is_dir():
                pending.append(path)
            elif path.suffix.lower() in (".jpg", ".jpeg") or path.name.lower().startswith("mediakit-"):
                require(path in copies, "unexpected local image")


def cancellation(lane, device, data, folder, private):
    local = exports.discover(data, device)
    prepared = read(folder / "destination.json")
    require(exports.destination(local) == prepared, "local destination changed")
    result = verify_names(lane, local, private)
    require(exports.destination(local) == prepared, "provider changed while verifying names")
    require(type(private.get("trace")) is list and private["trace"], "missing-cancellation-trace")
    result["trace"] = private["trace"]
    return result


def correlate(lane, proof, markers, route):
    require(lane in CURRENT, "unrecognized cancellation session")
    extra = ("pulse",) if route == "pull" else ()
    gate.fields(proof, ("trace", "matchedSaves", "cancelExports") + extra)
    require(type(proof["matchedSaves"]) is int and proof["matchedSaves"] == (2 if lane == "sequence" else 0)
            and type(proof["cancelExports"]) is int and proof["cancelExports"] == 0,
            "missing zero-export evidence")
    rows = proof["trace"]
    require(type(rows) is list and 0 < len(rows) <= 64 and
            all(type(row) is str and TRACE.fullmatch(row) for row in rows), "incomplete lifecycle trace")
    require(rows == trace_rows("\n".join(rows).encode("ascii")), "changed lifecycle trace")
    transitions("cancel", rows)
    ticks = [int(TRACE.fullmatch(row)[1]) for row in rows]
    events = [TRACE.fullmatch(row)[2] for row in rows]
    bound, cleared = events.index("bound"), events.index("cleared")
    start, action, back = comparison.validate(markers, route)
    require(ticks[bound] <= start <= action < ticks[cleared] <= ticks[-1] <= back,
            "interaction outside presentation or early dismissal")
    prior = [i for i in range(bound, cleared) if ticks[i] <= start]
    request = events.index("request")
    require("active=1 controller=none attached=0 moving=0" in rows[request]
            and any(events[i] == "sample" and "active=1 controller=picker attached=1 moving=0" in rows[i]
                    for i in prior), "no independent presentation before first decision")
    if route == "pull":
        mark = comparison.ACTION.fullmatch(markers[6])
        require(lane == "cancel" and type(proof["pulse"]) is int
                and proof["pulse"] == int(mark[2]) and ticks[prior[-1]] <= proof["pulse"] <= action,
                "unbound sheet pulse")
    for i in range(prior[-1], cleared):
        if ticks[i] <= action:
            require("active=1 controller=picker attached=1 moving=0" in rows[i],
                    "picker not settled throughout decision")
            if route == "pull":
                require(" sheet=1 locked=0" in rows[i], "sheet missing or locked")
    require(not set(events).intersection(("background", "inactive", "memory", "importResult"))
            and events.count("cancelled") <= 1, "unexpected cancellation lifecycle")
    if "cancelled" in events:
        require(action < ticks[events.index("cancelled")] <= back, "early cancellation callback")
    gone = False
    for i in range(bound, len(rows)):
        require("active=1 controller=picker" in rows[i] or "active=1 controller=none" in rows[i],
                "unexpected controller during cancellation")
        if ticks[i] > action:
            require(not gone or "controller=none" in rows[i], "picker reappeared")
            gone |= "controller=none" in rows[i]
    require("active=1 controller=none attached=0 moving=0" in rows[-1],
            "native dismissal unconfirmed")


def order(log):
    # Parallel execution is disabled. Use the first log appearance per method,
    # not the order of the filters, a result-tree traversal or a guessed sort.
    if not log.is_file():
        return []
    markers = re.findall(r"MKBegin flow=(import|preview|rejected|cancel|save)\b",
                         log.read_text(errors="replace"))
    return list(dict.fromkeys(markers))


def verify_destination(lane, device, data, folder, source):
    if lane in ("sequence", "saves"):
        exports.verify(device, data, source)
        proof = read(folder / "exports.json")
        gate.validate_exports(proof)
        return proof
    if lane in ("importer", "cancel"):
        local = exports.discover(data, device)
        require(exports.destination(local) == read(folder / "destination.json")
                and not exports.copies(local), "cancellation changed destination or published output")
        print("Cancellation returned to the same local provider with zero exports.")
    return None


def pressure():
    # A coarse host hint only. Kernel availability varies by runner image.
    try:
        value = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                               timeout=5, capture_output=True, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return {b"1": "normal", b"2": "warning", b"4": "critical"}.get(value, "unknown")


def validate(lane, record, scope):
    fields = ("scope", "lane", "prepared", "launch", "cases", "flows", "exports", "original")
    gate.fields(record, fields + (("cancellation", "journal") if lane in CURRENT else ()))
    require(record["lane"] == lane and record["scope"] == scope and record["original"] is True,
            "wrong scope, session or original")
    require(record["prepared"] == ("provider" if FLOWS[lane] else "boot"), "missing preparation")
    require(record["launch"] == {"sequence": "registry", "screens": "installed"}.get(lane, "standard"),
            "missing launch readiness")
    cases = {"passed": ids(lane), "audits": audits(lane)}
    if lane in ("sequence", "cancel"):
        route = record["cases"].get("exit") if isinstance(record["cases"], dict) else None
        require(route in (*comparison.ROLES, "pull"),
                "missing cancellation path")
        cases["source"] = {"method": CANCEL, "session": lane, "stream": "activities-v7"}
        cases["exit"] = route
        cases["comparison"] = record["cases"].get("comparison")
        correlate(lane, record["cancellation"], cases["comparison"], route)
        journal.validate(lane, record["journal"], cases["comparison"])
    require(record["cases"] == cases, "session test inventory mismatch")
    expected = {k: {"requests": 2 if k == "save" else int(k in FLOWS[lane]),
                    "successes": 2 if k == "save" else 0} for k in probes(lane)}
    require(record["flows"] == expected and all(type(v) is int for flow in record["flows"].values()
                                               for v in flow.values()), "missing or inconsistent lifecycle evidence")
    if lane in ("sequence", "saves"):
        gate.validate_exports(record["exports"])
    else:
        require(record["exports"] is None, "unexpected export evidence")


def run_checks(lane, folder, products, scope, device, data):
    source = exports.fixture()
    print("Before preparation", lane, "host pressure", pressure(), flush=True)
    if FLOWS[lane]:
        exports.prepare(device, data)
    else:
        exports.boot(device, data)
    require_same(device, data, provider=bool(FLOWS[lane]))
    launch = launch_readiness(lane, products, device, data)
    if launch != "standard":
        require_same(device, data, provider=bool(FLOWS[lane]))
    print("Preparation confirmed", lane, "host pressure", pressure(), flush=True)
    failed = []
    result = {"scope": scope, "lane": lane, "launch": launch, "prepared": "provider" if FLOWS[lane] else "boot"}

    def attempt(step, operation):
        try:
            result[step] = operation()
        except (Exception, SystemExit) as error:
            if isinstance(error, SystemExit) and error.code in (130, 143):
                raise
            failed.append(step)
            # exports.py exits only with fixed messages. Never echo command args,
            # filesystem errors, test failure text or arbitrary exception details.
            reason = str(error) if isinstance(error, (Invalid, SystemExit)) else type(error).__name__
            print("Session failure", lane, step, reason, flush=True)

    # One in-memory capture per method, also when XCTest exits unsuccessfully.
    payloads, seen = {}, {}

    def execute():
        with sheet.watch(device, data, seen) if lane == "cancel" else nullcontext():
            native.run(lane, "test", products, payloads, ceiling=540 if lane == "cancel" else None)
        return read(folder / "cases.json")

    attempt("cases", execute)
    print("First-seen launch markers in XCTest log", order(folder / "test.log") or "unavailable")
    print("After XCTest host pressure", pressure(), flush=True)
    require_same(device, data, provider=bool(FLOWS[lane]))
    # Never lose host findings solely because a UI assertion or audit failed.
    private = {} if lane in CURRENT else None
    attempt("flows", lambda: observations(lane, device, data, private))
    attempt("exports", lambda: verify_destination(lane, device, data, folder, source))
    if lane in CURRENT:
        attempt("cancellation", lambda: cancellation(lane, device, data, folder, private))
        log = folder / "test.log"
        attempt("journal", lambda: journal.examine(
            lane, payloads, result.get("cases", {}).get("comparison"),
            log.read_text(errors="replace") if log.is_file() else ""))
    result["original"] = exports.fixture() == source
    print("Original fixture bytes", lane, "unchanged" if result["original"] else "changed")
    require(not failed, "session prerequisites or observations failed")
    if lane == "cancel":
        comparison.native_activities(payloads[CANCEL], CANCEL)
        route = result["cases"]["exit"]
        require(route in ("button", "pull"), "invalid dismissal route")
        if route == "pull":
            pulse = int(comparison.ACTION.fullmatch(result["cases"]["comparison"][6])[2])
            require(pulse in seen and private["cancel"] == {seen[pulse]}, "wrong sheet request")
            result["cancellation"]["pulse"] = pulse
    validate(lane, result, scope)
    return result


def shutdown(device, data):
    state = require_same(device, data, cleanup=True)
    if state != "Shutdown":
        status = exports.simctl("session-shutdown", 90, "shutdown", device)
        if not exports.succeeded(status):
            require(require_same(device, data, cleanup=True) == "Shutdown",
                    "disposable session did not stop")


def failure(lane, category, error):
    reason = str(error) if isinstance(error, (Invalid, SystemExit)) else type(error).__name__
    print("Session", lane, category, reason, flush=True)


def session(lane, root, scope, tool_record):
    require(lane in CURRENT, "unknown session")
    folder = root / lane
    folder.mkdir(mode=0o700, exist_ok=False)
    (folder / "ci").mkdir()
    shutil.copyfile(root / "ci/reopen.swift", folder / "ci/reopen.swift")
    print("Session", lane, "expected methods", len(ids(lane)), "audits", len(audits(lane)),
          "disk free GiB", shutil.disk_usage(root).free // (1024**3), flush=True)
    device, data = create(root, lane, tool_record)
    os.environ.update(SIMULATOR_ID=device, RUNNER_TEMP=str(folder))
    try:
        record = run_checks(lane, folder, root, scope, device, data)
    except BaseException as primary:
        # Never let a cleanup failure mask the first failure or turn cancellation
        # into a pass. An identity mismatch also prohibits a shutdown request.
        failure(lane, "primary", primary)
        try:
            shutdown(device, data)
        except (Exception, SystemExit) as secondary:
            failure(lane, "secondary-cleanup", secondary)
        raise
    try:
        shutdown(device, data)
    except (Exception, SystemExit) as error:
        failure(lane, "cleanup", error)
        raise
    if lane == "cancel":
        require(require_same(device, data, cleanup=True) == "Shutdown", "shutdown unconfirmed")
        print("CI16 shutdown confirmed. Isolated interaction only. No accessibility or release verdict.")
    write(folder / "result.json", record)
    print("Session evidence verified", lane, flush=True)


def report(root, scope, tool_record, steps):
    for name in STEPS:
        step = steps.get(name, {})
        state = step.get("outcome")
        print(name, state if state in ("success", "failure", "skipped", "cancelled") else "unknown")
    require(all(steps.get(name, {}).get("outcome") == steps.get(name, {}).get("conclusion") == "success"
                for name in STEPS), "missing, failed or cancelled experiment step")
    devices, paths, directories, records = set(), set(), set(), {}
    configuration = None
    for lane in CURRENT:
        identity = read(root / lane / "owned.json")
        require(UUID.fullmatch(identity["id"]) and Path(identity["path"]).is_absolute(), "invalid session binding")
        current = (identity["model"], identity["runtime"])
        require(identity["name"] == "MediaKit-CI7-" + lane and configuration in (None, current),
                "session configuration mismatch")
        configuration = current
        directory = read(root / lane / "directory.json")
        require(type(directory) is list and len(directory) == 2
                and all(type(v) is int and v >= 0 for v in directory), "invalid directory identity")
        directories.add(tuple(directory))
        devices.add(identity["id"].upper())
        paths.add(Path(identity["path"]).resolve())
        record = read(root / lane / "result.json")
        validate(lane, record, scope)
        records[lane] = record
    require(len(devices) == len(paths) == len(directories) == len(CURRENT), "duplicate simulator or data directory")
    require(records["sequence"]["cases"]["comparison"] != records["cancel"]["cases"]["comparison"],
            "replayed decision stream across sessions")
    print("Comparison only. Five UI methods and four audits in sequence, then cancellation and its audit in isolation.")
    print("~~~json")
    print(json.dumps({"scope": scope, "tools": tool_record, "distinctDevices": len(devices),
                      "sessions": records}, sort_keys=True))
    print("~~~")


def main(action):
    require(os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.environ.get("RUNNER_OS") == "macOS"
            and os.environ.get("GITHUB_JOB") == "targeted", "disposable hosted runner required")
    root = Path(os.environ["RUNNER_TEMP"])
    scope = gate.context()
    tool_record = tools(root)
    require(tool_record == simulators.TOOLS, "incorrect CI16 tools")
    require(action == "cancel", "only isolated cancellation is scheduled")
    session(action, root, scope, tool_record)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Invalid as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit("Session unavailable " + type(error).__name__) from None
