"""Run one partition using runner-local products and the chosen simulator."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from collect import collect, log_hints
from inventory import Invalid, NATIVE, SESSIONS, TARGETED, check_inventory, ids, require


def arguments(stage, operation, tmp, device, products=None):
    require(stage in (*NATIVE, TARGETED, *SESSIONS) and operation in ("build", "test"),
            "unknown native partition or operation")
    require(stage not in SESSIONS or operation == "test", "experiment reuses one local build")
    args = ["xcodebuild", "build-for-testing" if operation == "build" else "test-without-building",
            "-project", "MediaKit.xcodeproj", "-scheme", "MediaKit", "-configuration", "Debug",
            "-destination", "platform=iOS Simulator,id=" + device, "-destination-timeout", "180",
            "-parallel-testing-enabled", "NO", "-derivedDataPath", str((products or tmp) / "Derived"),
            "CODE_SIGNING_ALLOWED=NO", "CODE_SIGNING_REQUIRED=NO"]
    if operation == "build" and stage == TARGETED:
        args.append("-only-testing:MediaKitUITests")
    if operation == "test":
        if stage in SESSIONS:
            args += ["-test-timeouts-enabled", "YES", "-default-test-execution-time-allowance", "240",
                     "-maximum-test-execution-time-allowance", "300"]
        args += ["-resultBundlePath", str(tmp / "suite.xcresult")]
        args += ["-only-testing:" + name for name in ids(stage)]
    return args


def run(stage, operation, products=None, payloads=None, *, ceiling=None):
    tmp = Path(os.environ["RUNNER_TEMP"])
    check_inventory()
    command = arguments(stage, operation, tmp, os.environ["SIMULATOR_ID"], products)
    log = tmp / (operation + ".log")
    limit = 900 if operation == "build" else 1200
    if ceiling is not None:
        require(type(ceiling) is int and 0 < ceiling <= limit, "invalid command ceiling")
        limit = ceiling
    print("Starting", stage, command[1], "limit", limit, "seconds", flush=True)
    start = time.monotonic()
    try:
        with log.open("xb") as stream:
            result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, timeout=limit)
    except subprocess.TimeoutExpired:
        log_hints(log.read_text(errors="replace"))
        raise
    print(command[1], "exit", result.returncode, "seconds", round(time.monotonic() - start))
    log_hints(log.read_text(errors="replace"))
    if operation == "build":
        require(result.returncode == 0, "build-for-testing failed")
        products = tmp / "Derived/Build/Products"
        require(any(products.glob("*.xctestrun")), "missing runner-local test products")
    else:
        record = collect(stage, tmp, result.returncode, payloads)
        (tmp / "cases.json").write_text(json.dumps(record))


if __name__ == "__main__":
    try:
        run(os.environ["GITHUB_JOB"], sys.argv[1])
    except Invalid as error:
        raise SystemExit(str(error)) from None
    except subprocess.TimeoutExpired as error:
        raise SystemExit(f"{sys.argv[1]} command timed out after {error.timeout}s") from None
    except Exception as error:
        raise SystemExit(f"{sys.argv[1]} unavailable " + type(error).__name__) from None
