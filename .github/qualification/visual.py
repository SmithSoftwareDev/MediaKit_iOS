"""Synthetic picker observations. No permission to act on visual evidence."""
import contextlib
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

import collect
import exports
import gate
import lab
import lab_evidence
import performance
import sessions
import visual_evidence as evidence
from inventory import Invalid, require

LANES = tuple(evidence.METHODS)


def arguments(root, folder, mode):
    args = lab.command(root, folder)
    require(args[1] == "build-for-testing" and not any(x.startswith("-only-testing") for x in args),
            "unexpected base arguments")
    args[1] = "test-without-building"
    return args + ["-test-timeouts-enabled", "YES", "-default-test-execution-time-allowance", "210",
                   "-maximum-test-execution-time-allowance", "240",
                   "-resultBundlePath", str(folder / "suite.xcresult"),
                   "-only-testing:" + evidence.method(mode)]


def activities(bundle, mode, status, captured):
    def observe(identifier):
        require("data" not in captured, "duplicate method capture")
        captured["data"] = collect.read_result(bundle, "activities", "--test-id", identifier)

    # The XCTest console, result messages, screenshots and arbitrary OCR strings are never printed.
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        cases = collect.exact_cases([evidence.method(mode)], collect.read_result(bundle, "tests"),
                                    observe, observe)
        collect.check_totals(collect.read_result(bundle, "summary"), status, cases)
    return cases


def local_trace(mode, device, data, opened, *, early=False):
    raw = sessions.observe("lab-container", "get_app_container", device, "org.example.PickerLab", "data")
    base = Path(raw.decode().strip())
    tmp = base / "tmp"
    require(base.is_absolute() and not base.is_symlink() and base.is_dir()
            and base.resolve().parent == (data / "Containers/Data/Application").resolve()
            and tmp.is_dir() and not tmp.is_symlink(), "unverified container")

    if early:
        # This is still a failed method. Unexpected lifecycle evidence is a separate contradiction.
        require(not any((tmp / n).exists() or (tmp / n).is_symlink() for n in ("LabTrace", "VisualWitness"))
                and not exports.copies(tmp), "unexpected pre-presentation evidence")
        print("MK14", mode, "lifecycle unavailable before presentation")
        return None

    def bounded(name, kind):
        path = tmp / name
        try:
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                reason = "link"
            elif not stat.S_ISREG(info.st_mode):
                reason = "nonregular"
            elif not 0 < info.st_size <= 4096:
                reason = "empty" if not info.st_size else "oversize"
            else:
                with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                    if os.path.samestat(info, os.fstat(f.fileno())):
                        value = f.read(4097)
                        if len(value) == info.st_size:
                            return value
                reason = "changed"
        except FileNotFoundError:
            reason = "absent"
        except OSError:
            reason = "unreadable"
        print("MK15", mode, "trace", kind, reason)
        raise Invalid("missing local trace" if reason == "absent" else "invalid local trace")

    trace = bounded("LabTrace", "lifecycle")
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        signals, names = lab_evidence.signals(mode, trace)
    require(len(signals) <= 12 and names == {opened}, "unbound request")
    print("MK14", mode, "lifecycle", *(f"{key}@{ms}" for _, ms, key in signals))
    tick = bounded("VisualWitness", "coverage").decode("ascii")
    require(re.fullmatch(mode + r"( [0-9]{1,15}){7}", tick), "unbound witness")
    stamps = list(map(int, tick.split()[1:]))
    print("MK14", mode, "picker coverage ms and ticks", *stamps[:4])
    return [list(x) for x in signals], names.pop(), stamps[:4], stamps[4:], tmp


def check_staging(mode, tmp, token, sample):
    # Inspect only the single file bound to both the journal and the request.
    # A match cannot establish authorship or authorize SwiftUI staging.
    files = exports.copies(tmp)
    match = next((p for p in files if exports.NAME.fullmatch(p.name)[1].lower() == token), None)
    identity = "foreign" if files else "none"
    size = content = "unchecked"
    if match is not None:
        identity = "request" if len(files) == 1 else "requestPlusOther"
        require(0 < len(sample) <= 1048576, "invalid sample")
        with os.fdopen(os.open(match, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            require(stat.S_ISREG(info.st_mode), "unexpected local image")
            size = "equal" if info.st_size == len(sample) else "different"
            if size == "equal":
                content = "equal" if f.read(len(sample) + 1) == sample else "different"
    print("MK15", mode, "staging count", len(files) if len(files) < 2 else "2+",
          "identity", identity, "size", size, "content", content)
    require((mode == "swiftVisual" and not files)
            or (mode == "kitVisual" and identity == "request" and content == "equal"),
            "staging policy mismatch")


def empty(device, data, folder):
    local = exports.discover(data, device)
    require(exports.destination(local) == sessions.read(folder / "destination.json"), "destination changed")
    sessions.match_local(local, set())
    return True


def validate(proof, mode, scope, digest):
    gate.fields(proof, ("scope", "mode", "method", "sample", "original", "providerEmpty", "rows",
                        "app", "token", "tick", "partition", "costs", "reading", "device", "directory", "shutdown"))
    require(proof["scope"] == scope and proof["mode"] == mode and proof["method"] == [evidence.method(mode)]
            and proof["sample"] == digest and proof["original"] == exports.HEIC
            and proof["providerEmpty"] is True and proof["shutdown"] is True, "incomplete observation")
    require(type(proof["directory"]) is list and len(proof["directory"]) == 2
            and all(type(n) is int and n >= 0 for n in proof["directory"])
            and sessions.UUID.fullmatch(proof["device"]), "invalid simulator binding")
    outcome = evidence.outcome(mode, proof["rows"], proof["app"], proof["tick"])
    performance.continuity(mode, proof["app"], proof["tick"], proof["partition"])
    require(performance.receipt(mode, proof["rows"], proof["costs"]), "incomplete metrics")
    require(outcome == proof["reading"] and proof["rows"][0][5:].lower() == proof["token"],
            "observation mismatch")


def trial(root, folder, mode, scope, device, data, original, sample):
    failures = []

    def attempt(stage, fn):
        try:
            return fn()
        except (Exception, SystemExit) as exc:
            if isinstance(exc, SystemExit) and exc.code in (130, 143):
                raise
            failures.append(stage)
            # Stages, allowlisted rejection categories and times only.
            reason = str(exc) if isinstance(exc, Invalid) else ""
            if reason not in performance.REASONS + (
                              "reference or baseline", "ambiguous or obstructed", "missing registered Save reference",
                              "contradictory visual and accessibility evidence",
                              "missing local trace", "invalid local trace", "unbound request",
                              "staging policy mismatch", "unexpected local image",
                              "local output not bound to an intentional save", "unexpected pre-presentation evidence",
                              "missing portrait request", "unconfirmed setter return", "reversed portrait setup",
                              "duplicate portrait setup", "missing launch observation",
                              "unexpected readiness stage", "incorrect readiness decision",
                              "invalid startup expiry", "missing or late handoff",
                              "stale readiness", "conflicting readiness", "missing or conflicting stop",
                              "missing calibration", "missing baseline", "stale presenter"):
                reason = "timeout" if isinstance(exc, subprocess.TimeoutExpired) else "incomplete"
            print("MK14", mode, stage, reason)
            return None

    timeline = None
    captured = {}
    bundle = folder / "suite.xcresult"
    require(not bundle.exists() and not bundle.is_symlink(), "foreign result bundle")
    try:
        status = attempt("runner", lambda: subprocess.run(arguments(root, folder, mode), timeout=420,
                         stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT).returncode)
        print("MK14", mode, "XCTest exit", status)
        cases = attempt("xctest", lambda: activities(bundle, mode, status, captured))
        costs = []
        rows = attempt("journal", lambda: evidence.journal(mode, captured.get("data"), costs=costs))
        normalized = attempt("readiness", lambda: evidence.calibration(mode, rows, emit=True)) if rows else None
        metrics = attempt("metrics", lambda: performance.receipt(mode, rows, costs, emit=True)) if rows else None
        early = normalized == []
        if early:
            failures.append("precalibration")
            if cases or status == 0:
                print("MK14", mode, "conflicting XCTest success and early stop")
        elif normalized:
            timeline = attempt("timeline", lambda: evidence.frames(mode, normalized, emit=True))
    finally:
        # Only the newly created result of this particular session is disposable.
        if bundle.is_dir() and not bundle.is_symlink():
            shutil.rmtree(bundle)
    sessions.require_same(device, data, provider=True)
    opened = rows[0][5:].lower() if rows else None
    witness = attempt("witness", lambda: local_trace(mode, device, data, opened, early=early))
    app, token, tick, partition, tmp = witness or (None, None, None, None, None)
    if witness:
        attempt("continuity", lambda: performance.continuity(mode, app, tick, partition, emit=True))
        attempt("staging", lambda: check_staging(mode, tmp, token, sample))
    provider = attempt("provider", lambda: empty(device, data, folder))
    source = exports.fixture() == original and (root / "input.jpg").read_bytes() == sample
    print("MK14", mode, "unchanged inputs", source, "empty local provider", provider is True)
    reading = None
    if normalized and timeline and witness and "continuity" not in failures and "staging" not in failures:
        reading = attempt("correlation", lambda: evidence.outcome(mode, rows, app, tick))
    require(not failures and metrics and status == 0 and cases and rows and reading and provider is True
            and source and rows[0][5:].lower() == token, "incomplete observation")
    print("MK14", evidence.method(mode), "observation method passed")
    return dict(scope=scope, mode=mode, method=cases, sample=hashlib.sha256(sample).hexdigest(),
                original=exports.HEIC, providerEmpty=True, rows=rows, app=app, token=token, tick=tick,
                partition=partition, costs=costs,
                reading=reading, device=device, directory=sessions.read(folder / "directory.json"))


def session(root, mode, scope, tools):
    folder = root / mode
    folder.mkdir(mode=0o700)
    original = exports.fixture()
    sample = (root / "input.jpg").read_bytes()
    require(hashlib.sha256(sample).hexdigest() == sessions.read(root / "visual-input.json"), "input mismatch")
    device, data = sessions.create(root, mode, tools, LANES)
    os.environ.update(SIMULATOR_ID=device, RUNNER_TEMP=str(folder))
    stage = "prepare"
    proof = None
    try:
        exports.prepare(device, data)
        sessions.require_same(device, data, provider=True)
        empty(device, data, folder)
        stage = "observe"
        proof = trial(root, folder, mode, scope, device, data, original, sample)
    except BaseException:
        print("MK14", mode, stage, "failed")
        raise
    finally:
        try:
            sessions.shutdown(device, data)
            require(sessions.require_same(device, data, cleanup=True) == "Shutdown", "shutdown unconfirmed")
            print("MK14", mode, "shutdown confirmed")
        except (Exception, SystemExit):
            print("MK14", mode, "secondary cleanup failure" if proof is None else "cleanup failure")
            if proof is not None:
                raise
    proof["shutdown"] = True
    validate(proof, mode, scope, lab.sample_digest(root))
    sessions.write(folder / "visual.json", proof)
    print("MK14", mode, "observation only", *proof["reading"])


def report(root, scope, steps):
    mandatory = ("pinned", "tools", "build", *LANES)
    require(all(steps.get(k, {}).get("outcome") == steps[k].get("conclusion") == "success"
                for k in mandatory), "missing, failed or cancelled experiment step")
    digest = lab.sample_digest(root)
    require(digest == sessions.read(root / "visual-input.json"), "changed input")
    identities, paths, directories, tokens = set(), set(), set(), set()
    for mode in LANES:
        folder = root / mode
        proof = sessions.read(folder / "visual.json")
        validate(proof, mode, scope, digest)
        owner = sessions.read(folder / "owned.json")
        require(owner["name"] == "PickerLab-CI14-" + mode and owner["id"] == proof["device"]
                and Path(owner["path"]).is_absolute()
                and proof["directory"] == sessions.read(folder / "directory.json"), "foreign device")
        identities.add(owner["id"].lower())
        paths.add(Path(owner["path"]).resolve())
        directories.add(tuple(proof["directory"]))
        tokens.add(proof["token"])
    require(len(identities) == len(paths) == len(directories) == len(tokens) == 2, "session reuse")
    print("MK14 Two independent visual observations. No cancel, save or accessibility acceptance.")


def main(action):
    require(os.environ["GITHUB_JOB"] == "targeted" and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
            and os.environ["RUNNER_OS"] == "macOS", "standard hosted macOS required")
    root = Path(os.environ["RUNNER_TEMP"])
    scope = gate.context()
    tools = sessions.tools(root)
    require(tools == lab.TOOLS, "qualification toolchain unavailable")
    if action == "build":
        lab.fixture(root)
        sessions.write(root / "visual-input.json", lab.sample_digest(root))
        lab.run_lab(root, root)
    elif action == "report":
        report(root, scope, gate.decode(os.environ["STEPS_JSON"]))
    else:
        require(action in LANES, "unknown comparison")
        session(root, action, scope, tools)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (Exception, SystemExit):
        print("MK14 stage incomplete")
        raise SystemExit(1) from None
