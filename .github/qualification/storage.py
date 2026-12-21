"""Count local simulator storage candidates. Do not open media or change provider state."""
import subprocess
import json
import os
from pathlib import Path
import plistlib
import re
import sys

try:
    device, = [d for devices in json.loads(subprocess.check_output(
        ["xcrun", "simctl", "list", "devices", "-j"], stderr=subprocess.DEVNULL,
        timeout=20))["devices"].values() for d in devices if d["udid"] == os.environ["SIMULATOR_ID"]]
    groups = Path(device["dataPath"]) / "Containers/Shared/AppGroup"
    found = 0
    for group in groups.iterdir():
        if group.is_symlink() or not group.is_dir():
            continue
        meta = group / ".com.apple.mobile_container_manager.metadata.plist"
        root = group / "File Provider Storage"
        local = False
        if meta.is_file() and not meta.is_symlink():
            with meta.open("rb") as f:
                identifier = plistlib.load(f).get("MCMMetadataIdentifier", "")
            local = identifier.lower() == "group.com.apple.fileprovider.localstorage"
        present = root.is_dir() and not root.is_symlink()
        if not (local or present):
            continue
        found += 1
        copies = sum(bool(re.fullmatch(r"MediaKit-[a-f0-9-]{36}\.jpe?g", p.name, re.I))
                     for p in root.iterdir()) if present else 0
        print("Storage group local", local, "local root present", present, "matching names", copies)
    print("Local storage candidates", found)
except Exception as error:
    sys.exit("Storage probe unavailable " + type(error).__name__)
