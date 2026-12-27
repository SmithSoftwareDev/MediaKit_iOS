"""CI4 only. One build, five controlled sessions, never a retry or a release gate."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import exports
import gate
import native
from inventory import Invalid, SESSIONS, audits, ids, require

UUID = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
FLOWS = {"sequence": ("import", "cancel", "save"), "saves": ("save",),
         "cancel": ("cancel",), "importer": ("import",), "screens": ()}
TRACE = re.compile(
    r"ms=([0-9]{1,7}) event=(launch|request|bound|cleared|sample|importResult|success|cancelled|"
    r"failure|memory|active|inactive|background) active=[01] controller=(picker|alert|other|none|noRoot) "
    r"attached=[01] moving=[01]")
STEPS = ("pinned", "tools", "build", *SESSIONS)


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


def inventory():
    result = exports.simctl("device-list", 60, "list", "-j")
    require(exports.succeeded(result), "simulator inventory unavailable")
    return gate.decode(result.stdout)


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


def create(root, lane, tool_record):
    # Do not clone any prior app container or navigation state. Trust neither
    # a user-visible device name nor an unverified response from simctl.
    before = inventory()
    model, runtime = template(before, os.environ["SIMULATOR_ID"], tool_record)
    old = {d["udid"].upper() for _, d in entries(before)}
    paths = {Path(d["dataPath"]).resolve() for _, d in entries(before) if "dataPath" in d}
    for other in SESSIONS:
        owned = root / other / "owned.json"
        if owned.exists():
            prior = read(owned)
            require(selected(before, prior["id"])[1]["state"] == "Shutdown",
                    "previous simulator still active")
            paths.add(Path(prior["path"]))
    name = "MediaKit-CI4-" + lane
    created = exports.simctl("device-create", 120, "create", name, model, runtime)
    require(exports.succeeded(created), "fresh simulator creation failed")
    device = created.stdout.decode().strip().upper()
    require(UUID.fullmatch(device) and device not in old, "reused or invalid simulator")
    actual, entry = selected(inventory(), device)
    data = Path(entry["dataPath"])
    require(actual == runtime and entry["deviceTypeIdentifier"] == model and entry["name"] == name
            and entry["state"] == "Shutdown" and data.is_absolute() and data.resolve() not in paths,
            "fresh simulator identity mismatch")
    identity = {"id": device, "path": str(data.resolve())}
    write(root / lane / "owned.json", identity)
    print("Fresh simulator confirmed on selected model and runtime", flush=True)
    return device, data.resolve()


def require_same(device, data):
    selected_id, path, _ = exports.simulator("continuity")
    require((selected_id, path) == (device, data), "simulator changed within session")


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
    require([e for e in events if e in ("request", "bound", "cleared")]
            == ["request", "bound", "cleared"] * count, "incomplete or overlapping picker lifecycle")
    require(events.count("success") == (2 if flow == "save" else 0)
            and "failure" not in events and (flow != "save" or "cancelled" not in events),
            "unexpected completion or cancellation")
    if flow == "save":
        require([e for e in events if e in ("request", "success")] == ["request", "success"] * 2,
                "missing per-request save completion")
    # SwiftUI can dismiss without a cancellation callback. The real dismissal
    # assertions, binding transition and empty provider are still mandatory.
    return {"requests": count, "successes": events.count("success")}


def observations(lane, device, data):
    if not FLOWS[lane]:
        return {}
    result = exports.simctl("app-container", 60, "get_app_container", device, "org.example.MediaKit", "data")
    require(exports.succeeded(result), "app container unavailable")
    folder = Path(result.stdout.decode().strip())
    require(folder.is_absolute() and folder.resolve().parent == (data / "Containers/Data/Application").resolve(),
            "app container outside selected device")
    summaries = {}
    for flow in FLOWS[lane]:
        try:
            path = folder / "tmp" / ("MKProbe-" + flow)
            require(path.is_file() and not path.is_symlink() and path.resolve().parent == folder.resolve() / "tmp",
                    "missing or redirected app probe")
            with path.open("rb") as stream:
                rows = trace_rows(stream.read(16385))
            for row in rows:
                print("MKApp", flow, row, flush=True)
            summaries[flow] = transitions(flow, rows)
        except (Invalid, OSError, ValueError) as error:
            print("Probe incomplete", flow, str(error) if isinstance(error, Invalid) else type(error).__name__)
    require(set(summaries) == set(FLOWS[lane]), "incomplete app observations")
    return summaries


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
    gate.fields(record, ("scope", "lane", "prepared", "cases", "flows", "exports", "original"))
    require(record["lane"] == lane and record["scope"] == scope and record["original"] is True,
            "wrong scope, session or original")
    require(record["prepared"] == ("provider" if FLOWS[lane] else "boot"), "missing preparation")
    require(record["cases"] == {"passed": ids(lane), "audits": audits(lane)}, "session test inventory mismatch")
    expected = {k: {"requests": 2 if k == "save" else 1, "successes": 2 if k == "save" else 0}
                for k in FLOWS[lane]}
    require(record["flows"] == expected and all(type(v) is int for flow in record["flows"].values()
                                               for v in flow.values()), "missing or inconsistent lifecycle evidence")
    if lane in ("sequence", "saves"):
        gate.validate_exports(record["exports"])
    else:
        require(record["exports"] is None, "unexpected export evidence")


def run_checks(lane, folder, products, scope, device, data):
    source = exports.fixture()
    if FLOWS[lane]:
        exports.prepare(device, data)
    else:
        exports.boot(device, data)
    require_same(device, data)
    print("Preparation confirmed", lane, "host pressure", pressure(), flush=True)
    failed = []
    result = {"scope": scope, "lane": lane, "prepared": "provider" if FLOWS[lane] else "boot"}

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

    def execute():
        native.run(lane, "test", products)
        return read(folder / "cases.json")

    attempt("cases", execute)
    print("First-seen launch markers in XCTest log", order(folder / "test.log") or "unavailable")
    print("After XCTest host pressure", pressure(), flush=True)
    require_same(device, data)
    # Never lose host findings solely because a UI assertion or audit failed.
    attempt("flows", lambda: observations(lane, device, data))
    attempt("exports", lambda: verify_destination(lane, device, data, folder, source))
    result["original"] = exports.fixture() == source
    require(not failed, "session prerequisites or observations failed")
    validate(lane, result, scope)
    return result


def session(lane, root, scope, tool_record):
    require(lane in SESSIONS, "unknown session")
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
    finally:
        # Single hosted runner. Only shut down the freshly verified disposable
        # instance. Never erase a device, another provider or an original file.
        require_same(device, data)
        status = exports.simctl("session-shutdown", 90, "shutdown", device)
        require(exports.succeeded(status) or selected(inventory(), device)[1]["state"] == "Shutdown",
                "disposable session did not stop")
    write(folder / "result.json", record)
    print("Session evidence verified", lane, flush=True)


def report(root, scope, tool_record, steps):
    for name in STEPS:
        step = steps.get(name, {})
        state = step.get("outcome")
        print(name, state if state in ("success", "failure", "skipped", "cancelled") else "unknown")
    require(all(steps.get(name, {}).get("outcome") == steps.get(name, {}).get("conclusion") == "success"
                for name in STEPS), "missing, failed or cancelled experiment step")
    devices, paths, records = set(), set(), {}
    for lane in SESSIONS:
        identity = read(root / lane / "owned.json")
        require(UUID.fullmatch(identity["id"]) and Path(identity["path"]).is_absolute(), "invalid session binding")
        devices.add(identity["id"].upper())
        paths.add(Path(identity["path"]).resolve())
        record = read(root / lane / "result.json")
        validate(lane, record, scope)
        records[lane] = record
    require(len(devices) == len(paths) == len(SESSIONS), "duplicate simulator or data directory")
    print("Comparison only. All five distinct methods and four audits required in both conditions.")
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
    if action == "report":
        report(root, scope, tool_record, gate.decode(os.environ["STEPS_JSON"]))
    else:
        session(action, root, scope, tool_record)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Invalid as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit("Session unavailable " + type(error).__name__) from None
