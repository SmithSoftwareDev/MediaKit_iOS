"""Prefer the original Xcode and iPhone Air runtime. Record actual tools."""
import glob
import json
import os
from pathlib import Path
import re
import subprocess


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def version(text):
    return tuple(map(int, text.split(".")))


installed = {}
for path in glob.glob("/Applications/Xcode_*.app"):
    match = re.fullmatch(r"/Applications/Xcode_(\d+\.\d+(?:\.\d+)?)\.app", path)
    if match and version(match[1]) >= (26, 5):
        installed[version(match[1])] = path + "/Contents/Developer"
os.environ["DEVELOPER_DIR"] = installed[min(installed)] if installed else run("xcode-select", "-p")
xcode = run("xcodebuild", "-version")
swift = run("xcrun", "swift", "--version")
device = run("xcrun", "--sdk", "iphoneos", "--show-sdk-version")
sdk = run("xcrun", "--sdk", "iphonesimulator", "--show-sdk-version")
swift_match = re.search(r"Apple Swift version (\d+(?:\.\d+)+)", swift)
if version(xcode.split()[1]) < (26, 5) or not swift_match or version(swift_match[1]) < (6, 0):
    raise SystemExit("Expected Xcode 26.5 or newer with Apple Swift 6 or newer")
if device != sdk or version(sdk) < (26, 5):
    raise SystemExit("Expected matching iOS and Simulator SDKs at least 26.5")

inventory = json.loads(run("xcrun", "simctl", "list", "-j"))
choices, runtimes = [], []
for runtime in inventory["runtimes"]:
    if not runtime["isAvailable"] or not runtime["name"].startswith("iOS "):
        continue
    runtimes.append(runtime["version"])
    v = version(runtime["version"])
    if not (18, 0) <= v[:2] <= version(sdk)[:2]:
        continue
    for d in inventory["devices"].get(runtime["identifier"], []):
        if d["isAvailable"] and re.fullmatch(r"iPhone (Air|[0-9]+[a-z]?(?: Pro| Plus| Pro Max)?)", d["name"]):
            choices.append((v[:2] == (26, 5), d["name"] == "iPhone Air", v, d["name"], d["udid"]))
if not choices:
    raise SystemExit("No compatible installed iPhone simulator")
_, _, runtime, model, udid = max(choices)
tools = {
    "host": os.environ["ImageOS"], "image": os.environ["ImageVersion"],
    "macOS": run("sw_vers", "-productVersion"), "Xcode": xcode.split()[1],
    "build": xcode.split()[-1], "Swift": swift_match[1], "iOS_sdk": device,
    "simulator_sdk": sdk, "installed": runtimes,
    "simulator": model, "runtime": ".".join(map(str, runtime)),
}
print(json.dumps(tools, indent=2))
Path(os.environ["RUNNER_TEMP"], "tools.json").write_text(json.dumps(tools))
with open(os.environ["GITHUB_ENV"], "a") as f:
    print("DEVELOPER_DIR=" + os.environ["DEVELOPER_DIR"], file=f)
    print("SIMULATOR_ID=" + udid, file=f)
