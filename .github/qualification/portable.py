"""Test an external scratch copy of the exact pinned portable sources."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from inventory import Invalid, MODES, check_inventory, portable, require

PACKAGE = """// swift-tools-version: 6.0
import PackageDescription
let package = Package(
  name: "MediaKitSubset",
  dependencies: [.package(path: "../Packages/MediaKitCore")],
  targets: [
    .target(name: "MediaKit", dependencies: ["MediaKitCore"]),
    .testTarget(name: "MediaKitTests", dependencies: ["MediaKit", "MediaKitCore"])
  ],
  swiftLanguageModes: [.v5])
"""


def subset(work):
    for folder, source, names in (
        ("Sources", "MediaKit", "StillContainer Inspection InspectionModel JPEGOutput JPEGContainer"),
        ("Tests", "MediaKitTests", "SyntheticImage StillContainerTests InspectionModelTests "
         "ConversionFixtures JPEGContainerTests ConversionLifecycleTests")
    ):
        dest = work / "Subset" / folder / source
        dest.mkdir(parents=True)
        for name in names.split():
            shutil.copyfile(Path(source, name + ".swift"), dest / (name + ".swift"))
    (work / "Subset/Package.swift").write_text(PACKAGE)


def parsed(group, log):
    expected = portable(group)
    short = {i.split("/", 1)[1].replace("/", "."): i for i in expected}
    results = re.findall(r"Test Case '([^']+)' (passed|failed|skipped)\b", log)
    require(len(results) == len(expected) and sorted(name for name, _ in results) == sorted(short)
            and all(result == "passed" for _, result in results), "portable identity or outcome mismatch")
    require(f"Executed {len(expected)} tests, with 0 failures" in log, "missing test totals")
    return sorted(short[name] for name, _ in results)


def validate(work):
    check_inventory()
    swift = subprocess.check_output(["swift", "--version"], timeout=20, stderr=subprocess.STDOUT, text=True)
    version = re.search(r"Swift version (\d+(?:\.\d+)+)", swift)
    require(version and int(version[1].split(".")[0]) >= 6, "Swift 6 required")
    print("Swift", version[1], flush=True)
    shutil.copytree("Packages/MediaKitCore", work / "Packages/MediaKitCore",
                    ignore=shutil.ignore_patterns(".build", ".swiftpm"))
    subset(work)
    runs = {}
    for mode in MODES:
        for group, package in (("core", "Packages/MediaKitCore"), ("subset", "Subset")):
            key = mode + "-" + group
            print(key, "starting", flush=True)
            result = subprocess.run(
                ["swift", "test", "--package-path", str(work / package), "--configuration", mode,
                 "--jobs", "3", "-Xswiftc", "-warnings-as-errors"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=360)
            require(result.returncode == 0, "portable compilation or XCTest failed")
            runs[key] = parsed(group, result.stdout)
            print(key, len(runs[key]), "passed, zero failures or skips", flush=True)
    return {"swift": version[1], "runs": runs}


if __name__ == "__main__":
    tmp = Path(os.environ["RUNNER_TEMP"])
    try:
        with tempfile.TemporaryDirectory(dir=tmp) as scratch:
            evidence = validate(Path(scratch))
        (tmp / "portable.json").write_text(json.dumps(evidence))
    except Invalid as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit("Portable stage failed " + type(error).__name__) from None
