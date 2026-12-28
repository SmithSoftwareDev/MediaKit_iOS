"""CI10 diagnostic matrix only. No output from here can satisfy the application gate."""
import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

import collect
import comparison
import exports
import gate
import journal
import lab_evidence as evidence
import native
import sessions
from inventory import Invalid, TARGETED, require

CONTROL = {"importer": ("importer",), "coldSave": ("saves",), "afterCancel": ("cancel", "saves")}
LANES = ("importer", "swiftCancel", "kitCancel", "coldSave", "swiftSaves", "kitSaves", "afterCancel")
TOOLS = dict(Xcode="26.5", build="17F42", Swift="6.3.2", iOS_sdk="26.5", simulator_sdk="26.5",
             simulator="iPhone Air", runtime="26.5")


def project(root):
    return root / "ci/PickerLab"


def fixture(root):
    path = project(root)
    source = exports.fixture()
    # Reuse the checked-in JPEG sanitizer solely for runner-side synthetic input preparation.
    exe = root / "prepare-sample"
    prep = exports.command("sample-compile", [
        "xcrun", "swiftc", str(path / "main.swift"), "MediaKit/JPEGContainer.swift", "-o", str(exe)], 90)
    require(exports.succeeded(prep), "synthetic input tool failed")
    image = exports.command("sample", [str(exe)], 30, source)
    require(exports.succeeded(image) and image.stdout.startswith(b"\xff\xd8")
            and image.stdout.endswith(b"\xff\xd9") and 0 < len(image.stdout) <= 1048576
            and exports.fixture() == source, "invalid input preparation")
    with (path / "Fixture.swift").open("x") as f:
        f.write('let sampleBase64 = "' + base64.b64encode(image.stdout).decode("ascii") + '"\n')
    with (root / "input.jpg").open("xb") as f:
        f.write(image.stdout)
    print("Pinned synthetic input prepared", len(image.stdout), "bytes")


def command(root, folder, mode=None):
    operation = "test" if mode else "build"
    args = native.arguments("cancel" if mode else TARGETED, operation, folder,
                            os.environ["SIMULATOR_ID"], root)
    for option, value in [("-project", str(project(root) / "PickerLab.xcodeproj")),
                          ("-scheme", "PickerLab"), ("-derivedDataPath", str(root / "LabDerived"))]:
        args[args.index(option)+1] = value
    args = [a for a in args if not a.startswith("-only-testing:")]
    if mode:
        args.append("-only-testing:" + evidence.method(mode))
    return args


def run_lab(root, folder, mode=None):
    prefix = "test" if mode else "build-lab"
    args = command(root, folder, mode)
    log = folder / (prefix + ".log")
    with log.open("xb") as stream:
        result = subprocess.run(args, stdout=stream, stderr=subprocess.STDOUT, timeout=420)
    print("MK10", mode or "lab", args[1], "exit", result.returncode)
    collect.log_hints(log.read_text(errors="replace"))
    if not mode:
        require(result.returncode == 0 and any((root / "LabDerived/Build/Products").glob("*.xctestrun")),
                "comparison build failed")
    return result.returncode


def read_lab(folder, mode, capture):
    bundle = folder / "suite.xcresult"

    def capture_one(identifier):
        require("payload" not in capture, "duplicate lab method")
        capture["payload"] = collect.read_result(bundle, "activities", "--test-id", identifier)
    cases = collect.exact_cases([evidence.method(mode)], collect.read_result(bundle, "tests"),
                                capture_one, capture_one)
    collect.check_totals(collect.read_result(bundle, "summary"), capture.get("status"), cases)
    return cases


def app_signal(device, data, mode, sample):
    raw = sessions.observe("lab-container", "get_app_container", device, "org.example.PickerLab", "data")
    base = Path(raw.decode().strip())
    directory = base / "tmp"
    file = directory / "LabTrace"
    require(base.is_absolute() and not base.is_symlink()
            and base.resolve().parent == (data / "Containers/Data/Application").resolve()
            and not directory.is_symlink() and not file.is_symlink() and file.is_file()
            and file.stat().st_size <= 4096, "unverified comparison container")
    trace, names = evidence.signals(mode, file.read_bytes())
    # UIKit stages inputs here only. They cannot count as exports.
    staged = exports.copies(directory)
    expected = names if mode == "kitSaves" else set()
    require({exports.NAME.fullmatch(p.name)[1].lower() for p in staged} == expected
            and all(p.stat().st_size == len(sample) and p.read_bytes() == sample for p in staged),
            "staged input integrity or discard incomplete")
    return trace, names, staged


def host(mode, folder, device, data, original, names, sample=None, staged=()):
    saving = mode == "saves" or mode.endswith("Saves")
    # Reopen before token binding so a missing probe cannot suppress real host findings.
    proof = sessions.verify_destination("saves" if saving else "cancel", device, data, folder, original)
    local = exports.discover(data, device)
    prepared = sessions.read(folder / "destination.json")
    require(exports.destination(local) == prepared, "destination changed")
    amount = 2 if saving else int(mode != "importer")
    require(type(names) is set and len(names) == amount and all(sessions.UUID.fullmatch(x) for x in names),
            "missing-or-invalid-request-evidence")
    sessions.match_local(local, names if saving else set())
    if sample is not None:
        require(all(f.read_bytes() == sample and all(not f.samefile(s) for s in staged)
                    for f in exports.copies(local)), "export differs from sample or aliases staged input")
    sessions.match_local(local, names if saving else set())
    require(exports.destination(local) == prepared, "destination changed during verification")
    print("MK10 provider", mode, "bound copies", 2 if saving else 0)
    return proof


def attempt(failures, stage, fn):
    try:
        return fn()
    except (Exception, SystemExit) as error:
        if isinstance(error, SystemExit) and error.code in (130, 143):
            raise
        failures.append(stage)
        sessions.failure("CI10", stage, error)
        return None


def lab_trial(mode, root, folder, device, data, source, failures):
    sample = (root / "input.jpg").read_bytes()
    capture = {}
    capture["status"] = attempt(failures, "runner", lambda: run_lab(root, folder, mode))
    cases = attempt(failures, "xctest", lambda: read_lab(folder, mode, capture))
    rows = attempt(failures, "journal", lambda: evidence.events(mode, capture.get("payload")))
    sessions.require_same(device, data, provider=True)
    app = attempt(failures, "lifecycle", lambda: app_signal(device, data, mode, sample))
    signals, names, staged = app or (None, None, ())
    proof = attempt(failures, "host", lambda: host(mode, folder, device, data, source, names, sample, staged))
    if rows and signals:
        site = attempt(failures, "interaction", lambda: evidence.correlate(mode, rows, signals))
        if site in ("root", "folder") and (not proof or site != proof["location"]):
            failures.append("destination")
    else:
        failures.append("correlation")
    require((root / "input.jpg").read_bytes() == sample, "changed sample")
    return dict(methods=cases, app=signals, ui=rows, exports=proof,
                sample=hashlib.sha256(sample).hexdigest())


def control_trial(mode, root, folder, device, data, source, failures, private):
    work = folder / mode
    work.mkdir()
    captured = {}
    before = len(failures)

    def execute():
        os.environ["RUNNER_TEMP"] = str(work)
        try:
            native.run(mode, "test", root, captured, ceiling=420)
        finally:
            os.environ["RUNNER_TEMP"] = str(folder)
        return sessions.read(work / "cases.json")

    cases = attempt(failures, "xctest", execute)
    sessions.require_same(device, data, provider=True)
    flows = attempt(failures, "lifecycle", lambda: sessions.observations(mode, device, data, private))
    flow, = sessions.probes(mode)
    names = set() if mode == "importer" else private.get(flow)
    proof = attempt(failures, "host", lambda: host(mode, folder, device, data, source, names))
    if mode == "cancel":
        cancellation = attempt(failures, "cancellation", lambda: sessions.cancellation(
            mode, device, data, folder, private))
    else:
        cancellation = None

    def inspect():
        for key, value in captured.items():
            evidence.schema_shape(value)
            comparison.native_activities(value, key)
        log = work / "test.log"
        return journal.examine(mode, captured, (cases or {}).get("comparison"),
                               log.read_text(errors="replace") if log.is_file() else "")

    rows = attempt(failures, "journal", inspect)
    print("MK10 control", mode, "failed stages", failures[before:] or "none")
    return dict(cases=cases, flows=flows, exports=proof, journal=rows, cancellation=cancellation)


def validate(mode, entry, scope, sample_hash=None):
    if mode in evidence.METHODS:
        require(type(sample_hash) is str and len(sample_hash) == 64, "unbound lab fixture")
        gate.fields(entry, ("methods", "app", "ui", "exports", "sample"))
        require(entry["methods"] == [evidence.method(mode)] and entry["sample"] == sample_hash,
                "wrong lab method or fixture")
        site = evidence.correlate(mode, entry["ui"], entry["app"])
        if site == "cancel":
            require(entry["exports"] is None, "unexpected cancellation export")
        else:
            gate.validate_exports(entry["exports"])
            require(entry["exports"]["location"] == site, "local destination mismatch")
        return
    gate.fields(entry, ("cases", "flows", "exports", "journal", "cancellation"))
    require(mode in ("importer", "saves", "cancel"), "unknown control method")
    extra = entry if mode == "cancel" else {k: entry[k] for k in ("cases", "flows", "exports")}
    if mode != "cancel":
        require(entry["cancellation"] is None, "foreign cancellation proof")
        journal.validate(mode, entry["journal"], None)
    sessions.validate(mode, dict(scope=scope, lane=mode, prepared="provider", launch="standard",
                                 original=True, **extra), scope)


def session(lane, root, scope, tools):
    folder = root / lane
    folder.mkdir(mode=0o700)
    (folder / "ci").mkdir()
    shutil.copyfile(root / "ci/reopen.swift", folder / "ci/reopen.swift")
    original = exports.fixture()
    device, data = sessions.create(root, lane, tools, LANES)
    os.environ.update(SIMULATOR_ID=device, RUNNER_TEMP=str(folder))
    results, private, failures = {}, {}, []
    try:
        exports.prepare(device, data)
        sessions.require_same(device, data, provider=True)
        if lane in CONTROL:
            for mode in CONTROL[lane]:
                # The paired save is a separate command after a measured cancellation.
                # A failed cancel remains failed, even if the next method passes.
                if lane == "afterCancel" and mode == "saves":
                    require(private.get("trace") and private.get("cancel")
                            and any("controller=picker attached=1 moving=0" in row for row in private["trace"]),
                            "no settled preceding picker for order comparison")
                    sessions.require_same(device, data, provider=True)
                    sessions.match_local(exports.discover(data, device), set())
                results[mode] = control_trial(mode, root, folder, device, data, original, failures, private)
            if lane == "afterCancel":
                attempt(failures, "paired-binding", lambda: sessions.verify_names(
                    "sequence", exports.discover(data, device), private))
        else:
            results[lane] = lab_trial(lane, root, folder, device, data, original, failures)
        sessions.require_same(device, data, provider=True)
        require(exports.fixture() == original, "synthetic HEIC changed")
        print("MK10 original synthetic HEIC unchanged", lane)
        require(not failures, "incomplete session evidence")
        for mode, entry in results.items():
            validate(mode, entry, scope, sample_digest(root) if mode in evidence.METHODS else None)
    except BaseException as primary:
        sessions.failure(lane, "primary", primary)
        try:
            sessions.shutdown(device, data)
        except (Exception, SystemExit) as secondary:
            sessions.failure(lane, "secondary-cleanup", secondary)
        raise
    sessions.shutdown(device, data)
    require(sessions.require_same(device, data, cleanup=True) == "Shutdown", "shutdown unconfirmed")
    sessions.write(folder / "verified.json", dict(scope=scope, lane=lane, original=exports.HEIC,
                                                device=device, directory=sessions.read(folder / "directory.json"),
                                                results=results, shutdown=True))


def sample_digest(root):
    return hashlib.sha256((root / "input.jpg").read_bytes()).hexdigest()


def report(root, scope, steps):
    prerequisites = ("pinned", "tools", "control", "build", *LANES)
    require(all(steps.get(k, {}).get("outcome") == steps[k].get("conclusion") == "success"
                for k in prerequisites), "missing, failed or cancelled experiment step")
    devices, paths, directories = set(), set(), set()
    template = None
    for lane in LANES:
        folder = root / lane
        owned = sessions.read(folder / "owned.json")
        current = (owned["model"], owned["runtime"])
        require(owned["name"] == "PickerLab-CI10-" + lane and sessions.UUID.fullmatch(owned["id"])
                and Path(owned["path"]).is_absolute() and template in (None, current), "unbound device")
        template = current
        devices.add(owned["id"].upper())
        paths.add(Path(owned["path"]).resolve())
        directory = sessions.read(folder / "directory.json")
        require(len(directory) == 2 and all(type(i) is int and i >= 0 for i in directory), "directory evidence")
        directories.add(tuple(directory))
        record = sessions.read(folder / "verified.json")
        gate.fields(record, ("scope", "lane", "original", "results", "shutdown", "device", "directory"))
        require(record["device"] == owned["id"] and record["directory"] == directory,
                "device or directory changed after measurement")
        require(record["scope"] == scope and record["lane"] == lane and record["shutdown"] is True
                and record["original"] == exports.HEIC, "session evidence mismatch")
        gate.fields(record["results"], CONTROL.get(lane, (lane,)))
        for mode, entry in record["results"].items():
            validate(mode, entry, scope, sample_digest(root))
    require(len(devices) == len(paths) == len(directories) == len(LANES), "session reuse")
    print("Seven distinct simulators. Comparison complete. No consolidated MediaKit acceptance.")


def main(action):
    require(os.environ["GITHUB_JOB"] == TARGETED and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
            and os.environ["RUNNER_OS"] == "macOS", "standard hosted macOS required")
    scope = gate.context()
    root = Path(os.environ["RUNNER_TEMP"])
    tools = sessions.tools(root)
    require(tools == TOOLS, "qualification toolchain unavailable")
    if action == "control":
        native.run(TARGETED, "build", ceiling=540)
    elif action == "build":
        fixture(root)
        run_lab(root, root)
    elif action == "report":
        report(root, scope, gate.decode(os.environ["STEPS_JSON"]))
    else:
        require(action in LANES, "unknown comparison")
        session(action, root, scope, tools)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (Exception, SystemExit) as error:
        sessions.failure("CI10", "stopped", error)
        raise SystemExit(1) from None
