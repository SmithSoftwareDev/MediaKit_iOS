"""Prepare an empty local destination and independently inspect actual Files saves."""
import base64
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import time

GROUP = "group.com.apple.FileProvider.LocalStorage"
FOLDER = "MediaKit Local Test"
NAME = re.compile(r"MediaKit-([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.jpe?g", re.I)
HEIC = "adafaa0754fe0326e8ce2344d2fd017853b64f616162b1ba60749ba9f853d541"


def simctl(*args, timeout=25):
    return subprocess.run(["xcrun", "simctl", *args], timeout=timeout, capture_output=True)


def simulator():
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or os.environ.get("RUNNER_OS") != "macOS":
        raise SystemExit("Disposable hosted Mac required")
    udid = os.environ["SIMULATOR_ID"]
    devices = json.loads(simctl("list", "devices", "-j").stdout)["devices"]
    device, = [d for entries in devices.values() for d in entries if d["udid"] == udid]
    return udid, Path(device["dataPath"]).resolve()


def local_root(data, udid):
    # Resolve only the simulator's local provider group. Directory names alone
    # cannot distinguish local storage from a third-party provider.
    groups = data / "Containers/Shared/AppGroup"
    if not groups.is_dir():
        return None
    groups.resolve(strict=True).relative_to(data)
    choices = set()
    for group in groups.iterdir():
        if group.is_symlink() or not group.is_dir():
            continue
        meta = group / ".com.apple.mobile_container_manager.metadata.plist"
        if meta.is_file() and not meta.is_symlink():
            with meta.open("rb") as stream:
                key = plistlib.load(stream).get("MCMMetadataIdentifier", "")
            if key.casefold() == GROUP.casefold():
                choices.add(group)
    if not choices:
        answer = simctl("get_app_container", udid, "com.apple.DocumentsApp", GROUP)
        if answer.returncode == 0:
            group = Path(answer.stdout.decode().strip())
            if group.parent.resolve() == groups.resolve() and not group.is_symlink():
                choices.add(group)
    if not choices:
        return None
    group, = choices
    root = group / "File Provider Storage"
    if root.is_symlink():
        raise SystemExit("Unexpected redirected local storage")
    return root if root.is_dir() else None


def copies(root):
    found = {}
    for location in (root, root / FOLDER):
        if location.is_symlink():
            raise SystemExit("Refusing redirected test destination")
        if not location.is_dir():
            continue
        for file in location.glob("MediaKit-*"):
            match = NAME.fullmatch(file.name)
            if not match or file.is_symlink() or not file.is_file():
                raise SystemExit("Unexpected local output entry")
            if file.resolve(strict=True).parent != location.resolve(strict=True):
                raise SystemExit("Output outside local folder")
            key = match[1].lower()
            if key in found:
                raise SystemExit("Duplicate output identity")
            found[key] = file
    return list(found.values())


def prepare(udid, data):
    simctl("bootstatus", udid, "-b", timeout=180).check_returncode()
    # Launch Apple's Files app to let it initialize the real local provider.
    simctl("launch", udid, "com.apple.DocumentsApp")
    for _ in range(10):
        root = local_root(data, udid)
        if root:
            if copies(root):
                raise SystemExit("Expected a clean simulator before testing")
            (root / FOLDER).mkdir(exist_ok=False)
            print("Prepared an empty folder in the verified local Files group")
            return
        time.sleep(1)
    print("Local provider not initialized yet. Only a confirmed root save can qualify.")


def fixture():
    text = Path("MediaKitTests/SyntheticImage.swift").read_text()
    heic = text.split("static let heic = [", 1)[1].split("].joined()", 1)[0]
    data = base64.b64decode("".join(re.findall(r'"([^"]*)"', heic)), validate=True)
    if hashlib.sha256(data).hexdigest() != HEIC:
        raise SystemExit("Synthetic input changed")
    return data


def verify(udid, data, original):
    for _ in range(10):
        root = local_root(data, udid)
        files = copies(root) if root else []
        if len(files) >= 2:
            break
        time.sleep(1)
    if not root:
        raise SystemExit("Unable to identify the local provider storage root")
    print("Distinct local JPEG names", len(files))
    if len(files) != 2:
        raise SystemExit("Expected exactly two local Files exports")
    first, second = files
    if first.parent != second.parent or first.samefile(second):
        raise SystemExit("Expected independent copies at one local destination")
    if any(not 0 < f.stat().st_size <= 1024 * 1024 for f in files):
        raise SystemExit("Unexpected synthetic output size")
    before = first.read_bytes()
    if before != second.read_bytes():
        raise SystemExit("Export bytes differ")
    print("Destination", "On My iPhone root" if first.parent == root else "dedicated local folder")
    check = Path(os.environ["RUNNER_TEMP"]) / "reopen.swift"
    result = subprocess.run(["xcrun", "swift", str(check), *map(str, files)],
                            input=original, capture_output=True, timeout=90)
    if result.returncode:
        if b"error:" in result.stderr:
            raise SystemExit("Host verifier failed to compile")
        if result.returncode == 2:
            raise SystemExit("Host could not decode the pinned synthetic HEIC")
        raise SystemExit("Host JPEG reopening, technical or reference pixel check failed")
    if fixture() != original or any(f.read_bytes() != before for f in files):
        raise SystemExit("Source or outputs changed during verification")
    print("Both 32 x 64 JPEGs reopened and matched the HEIC pixels. Equal bytes", len(before))
    print("Synthetic HEIC unchanged. Two distinct local files verified.")


if __name__ == "__main__":
    try:
        source = fixture()
        device, directory = simulator()
        if sys.argv[1:] == ["prepare"]:
            prepare(device, directory)
        elif sys.argv[1:] == ["verify"]:
            verify(device, directory, source)
        else:
            raise SystemExit("Unknown export check")
    except Exception as error:
        sys.exit("Local export verification unavailable " + type(error).__name__)
