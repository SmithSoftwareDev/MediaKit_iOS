"""Require the qualified Xcode and iPhone Air runtime. Record actual tools."""
import glob
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import simulators

progress = {}


def stage(name, **values):
    progress.update(stage=name, **values)
    Path(os.environ["RUNNER_TEMP"], "preflight.json").write_text(json.dumps(progress))


def failure(kind, error, traceback):
    stage(progress.get("stage", "init"), error=kind.__name__)
    print("Toolchain stage failed", progress["stage"], kind.__name__, flush=True)


sys.excepthook = failure
stage("installed")


def run(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE, timeout=60).strip()


def version(text):
    return tuple(map(int, text.split(".")))


installed = {}
for path in glob.glob("/Applications/Xcode_*.app"):
    match = re.fullmatch(r"/Applications/Xcode_(\d+\.\d+(?:\.\d+)?)\.app", path)
    if match and version(match[1]) >= (26, 5):
        installed[version(match[1])] = path + "/Contents/Developer"
os.environ["DEVELOPER_DIR"] = installed[min(installed)] if installed else run("xcode-select", "-p")
stage("xcode")
xcode = run("xcodebuild", "-version")
stage("swift", xcode=xcode.split()[1])
swift = run("xcrun", "swift", "--version")
stage("device-sdk")
device = run("xcrun", "--sdk", "iphoneos", "--show-sdk-version")
stage("simulator-sdk")
sdk = run("xcrun", "--sdk", "iphonesimulator", "--show-sdk-version")
swift_match = re.search(r"Apple Swift version (\d+(?:\.\d+)+)", swift)
stage("versions", swift=swift_match[1] if swift_match else "unrecognized", sdk=sdk, device=device)
versions = dict(Xcode=xcode.split()[1], build=xcode.split()[-1],
                Swift=swift_match[1] if swift_match else "unrecognized",
                iOS_sdk=device, simulator_sdk=sdk)
if any(value != simulators.TOOLS[key] for key, value in versions.items()):
    raise SystemExit("Required Xcode, Swift or SDK version unavailable")

stage("inventory")
inventory = simulators.inventory()
stage("devices")
udid = simulators.select(inventory)
stage("host")
tools = {
    "host": os.environ["ImageOS"], "image": os.environ["ImageVersion"],
    "macOS": run("sw_vers", "-productVersion"), **versions,
    "installed": [r["version"] for r in inventory["runtimes"]
                  if r["isAvailable"] is True and r["name"].startswith("iOS ")
                  and re.fullmatch(r"\d+(?:\.\d+){1,2}", r["version"])],
    "simulator": simulators.TOOLS["simulator"], "runtime": simulators.TOOLS["runtime"],
}
stage("ready")
print(json.dumps(tools, indent=2))
Path(os.environ["RUNNER_TEMP"], "tools.json").write_text(json.dumps(tools))
with open(os.environ["GITHUB_ENV"], "a") as f:
    print("DEVELOPER_DIR=" + os.environ["DEVELOPER_DIR"], file=f)
    print("SIMULATOR_ID=" + udid, file=f)


# Supplementary local SDK evidence only. A declaration cannot establish behavior.
def exporter_contract():
    root = Path(run("xcrun", "--sdk", "iphonesimulator", "--show-sdk-path"))
    interfaces = root / "System/Library/Frameworks/SwiftUI.framework/Modules/SwiftUI.swiftmodule"
    for path in sorted(interfaces.glob("*-apple-ios-simulator.swiftinterface"))[:3]:
        if path.stat().st_size > 48_000_000:
            continue
        lines = path.read_text().splitlines()
        for n, line in enumerate(lines):
            if ("func fileExporter<" not in line or "document:" not in line
                    or not re.search(r"\bFileDocument\b", line)
                    or "onCancellation:" in line):
                continue
            names = re.findall(r"\b(isPresented|document|contentType|defaultFilename|onCompletion):", line)
            if names != ["isPresented", "document", "contentType", "defaultFilename", "onCompletion"]:
                continue
            comments = []
            for item in reversed(lines[max(n-55, 0):n]):
                if item.lstrip().startswith("///"):
                    comments.insert(0, item.lstrip()[3:].strip())
                elif comments or not item.lstrip().startswith("@"):
                    break
            words = " ".join(comments).replace("`", "").lower()
            documented = re.search(r"cancel.{0,180}ispresented.{0,70}false.{0,90}without.{0,50}oncompletion", words)
            print("SDK single FileDocument declaration observed. Cancellation wording",
                  "matched" if documented else "not established")
            return
    print("SDK declaration check inconclusive")


try:
    exporter_contract()
except (OSError, ValueError, subprocess.SubprocessError):
    print("SDK declaration check unavailable")
