"""Read only MediaKit's synthetic exports on the disposable hosted simulator."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def local_copies(data):
    groups = data / "Containers/Shared/AppGroup"
    name = re.compile(r"MediaKit-([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.jpe?g", re.I)
    copies = {}
    # The UI test saves at the root of On My iPhone. Do not scan other providers.
    for root in groups.glob("*/File Provider Storage"):
        if root.is_symlink() or root.parent.is_symlink() or not root.is_dir():
            continue
        for file in root.glob("MediaKit-*"):
            match = name.fullmatch(file.name)
            if not match or file.is_symlink() or not file.is_file():
                continue
            if not file.resolve().is_relative_to(data.resolve()):
                continue
            if not 0 < file.stat().st_size <= 1024 * 1024:
                raise SystemExit("Unexpected local fixture size")
            key = match[1].lower()
            if key in copies:
                raise SystemExit("Duplicate output identity")
            copies[key] = file
    return list(copies.values())


def verify():
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Disposable hosted simulator required")
    inventory = json.loads(subprocess.check_output(
        ["xcrun", "simctl", "list", "devices", "-j"], stderr=subprocess.DEVNULL, timeout=20))
    device, = [d for group in inventory["devices"].values() for d in group
               if d["udid"] == os.environ["SIMULATOR_ID"]]
    data = Path(device["dataPath"])
    for _ in range(10):
        copies = local_copies(data)
        if len(copies) >= 2:
            break
        time.sleep(1)
    print("Local simulator copies with distinct MediaKit names", len(copies))
    if len(copies) != 2:
        raise SystemExit("Could not establish two saved files in local simulator storage")
    if copies[0].samefile(copies[1]) or copies[0].read_bytes() != copies[1].read_bytes():
        raise SystemExit("Expected two independent files containing the same JPEG")
    check = Path(os.environ["RUNNER_TEMP"]) / "reopen.swift"
    result = subprocess.run(["xcrun", "swift", str(check), *map(str, copies)],
                            capture_output=True, timeout=90)
    if result.returncode:
        if b"error:" in result.stderr:
            raise SystemExit("Host verification tool failed to compile")
        raise SystemExit("Host Image I/O could not verify both JPEGs")
    print("Host Image I/O reopened two identical opaque 32 x 64 sRGB JPEGs with distinct names")


if __name__ == "__main__":
    try:
        verify()
    except Exception as error:
        sys.exit("Local export inspection unavailable: " + type(error).__name__)
