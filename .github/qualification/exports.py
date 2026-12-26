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
FILES = "com.apple.DocumentsApp"


def note(stage, status):
    # Only fixed labels, elapsed times, numeric exit codes and known states.
    print(f"Files stage={stage} {status}", flush=True)


def command(stage, args, timeout, payload=None):
    note(stage, f"start limit={timeout}s")
    start = time.monotonic()
    try:
        result = subprocess.run(args, input=payload, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        note(stage, f"timeout elapsed={time.monotonic()-start:.1f}s")
        return None
    except OSError:
        raise SystemExit(f"Files stage={stage} command unavailable") from None
    note(stage, f"exit={result.returncode} elapsed={time.monotonic()-start:.1f}s")
    return result


def simctl(stage, timeout, *args):
    return command(stage, ["xcrun", "simctl", *args], timeout)


def succeeded(result):
    return result is not None and result.returncode == 0


def simulator(stage):
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or os.environ.get("RUNNER_OS") != "macOS":
        raise SystemExit("Disposable hosted Mac required")
    udid = os.environ["SIMULATOR_ID"]
    result = simctl(stage, 20, "list", "devices", "-j")
    if not succeeded(result):
        raise SystemExit(f"Files stage={stage} inventory unavailable")
    try:
        devices = json.loads(result.stdout)["devices"]
        device, = [d for entries in devices.values() for d in entries if d["udid"] == udid]
        path = Path(device["dataPath"])
        state = device["state"]
        if device["isAvailable"] is not True or not path.is_absolute():
            raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError):
        raise SystemExit(f"Files stage={stage} invalid or unavailable simulator") from None
    note(stage, "state=" + (state if state in ("Booted", "Booting", "Shutdown", "Shutting Down") else "other"))
    return udid, path.resolve(), state


def boot(udid, data):
    # One cold boot only. A client timeout does not establish device state.
    result = simctl("bootstatus", 240, "bootstatus", udid, "-b")
    current, directory, state = simulator("readiness")
    if (current, directory, state) != (udid, data, "Booted") or not data.is_dir():
        raise SystemExit("Files stage=readiness selected simulator not ready")
    if not succeeded(result):
        # Booted alone does not imply that iOS has finished starting services.
        # Observe the same boot without issuing another boot request.
        if not succeeded(simctl("boot-confirm", 30, "bootstatus", udid)):
            raise SystemExit("Files stage=boot-confirm readiness unconfirmed")
        note("boot-confirm", "recovered")
    note("readiness", "confirmed")


def provider_id(group):
    meta = group / ".com.apple.mobile_container_manager.metadata.plist"
    if meta.is_symlink():
        raise SystemExit("Files stage=discovery redirected provider metadata")
    if not meta.is_file():
        return None
    with meta.open("rb") as stream:
        return plistlib.load(stream).get("MCMMetadataIdentifier", "").casefold()


def local_root(data, udid, lookup=True):
    # Resolve only the simulator's local provider group. Directory names alone
    # cannot distinguish local storage from a third-party provider.
    groups = data / "Containers/Shared/AppGroup"
    if not groups.is_dir():
        return None
    if groups.resolve(strict=True) != groups:
        raise SystemExit("Files stage=discovery redirected groups directory")
    choices = set()
    for group in groups.iterdir():
        if group.is_symlink() or not group.is_dir():
            continue
        if provider_id(group) == GROUP.casefold():
            choices.add(group)
    if not choices and lookup:
        answer = simctl("container-lookup", 12, "get_app_container", udid, FILES, GROUP)
        if succeeded(answer):
            group = Path(answer.stdout.decode().strip())
            if (not group.is_absolute() or group.parent.resolve() != groups.resolve()
                    or group.is_symlink() or not group.is_dir()):
                raise SystemExit("Files stage=container-lookup invalid group location")
            # The provider may have finished initializing during the lookup.
            if provider_id(group) not in (None, GROUP.casefold()):
                raise SystemExit("Files stage=container-lookup conflicting group metadata")
            choices.add(group)
    if not choices:
        return None
    if len(choices) != 1:
        raise SystemExit("Files stage=discovery ambiguous local provider")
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


def discover(data, udid):
    # Prefer the local group metadata. Limit fallback calls even when simctl
    # hangs. A late provider can still be identified by the next disk scan.
    note("discovery", "waiting")
    for attempt in range(11):
        root = local_root(data, udid, lookup=attempt in (2, 8))
        if root:
            note("discovery", f"local-root-confirmed scan={attempt+1}")
            return root
        if attempt < 10:
            time.sleep(2)
    raise SystemExit("Files stage=discovery local storage unconfirmed")


def prepare(udid, data):
    boot(udid, data)
    note("discovery", "checking-existing-provider")
    root = local_root(data, udid, lookup=False)
    if root is None:
        # Launch is only an initialization aid. Its exit code cannot prove
        # the local storage exists, and it can time out after creating it.
        launch = simctl("files-launch", 45, "launch", udid, FILES)
        root = discover(data, udid)
        if not succeeded(launch):
            note("files-launch", "recovered-by-verified-provider")
    else:
        note("discovery", "local-root-already-present")
    note("destination", "checking")
    if copies(root):
        raise SystemExit("Files stage=destination expected clean local storage")
    folder = root / FOLDER
    try:
        folder.mkdir(exist_ok=False)
    except OSError:
        raise SystemExit("Files stage=destination exclusive folder creation failed") from None
    if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()):
        raise SystemExit("Files stage=destination empty local folder unconfirmed")
    note("destination", "empty-local-folder-confirmed")


def fixture():
    text = Path("MediaKitTests/SyntheticImage.swift").read_text()
    heic = text.split("static let heic = [", 1)[1].split("].joined()", 1)[0]
    data = base64.b64decode("".join(re.findall(r'"([^"]*)"', heic)), validate=True)
    if hashlib.sha256(data).hexdigest() != HEIC:
        raise SystemExit("Synthetic input changed")
    return data


def verify(udid, data, original):
    root = discover(data, udid)
    note("exports", "checking")
    for _ in range(10):
        files = copies(root)
        if len(files) >= 2:
            break
        time.sleep(1)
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
    result = command("host-reopen", ["xcrun", "swift", str(check), *map(str, files)], 90, original)
    if result is None:
        raise SystemExit("Files stage=host-reopen validation timed out")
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


def main(mode):
    try:
        note("fixture", "checking")
        source = fixture()
        device, directory, _ = simulator("inventory")
        if mode == "prepare":
            prepare(device, directory)
        elif mode == "verify":
            verify(device, directory, source)
        else:
            raise SystemExit("Unknown export check")
    except Exception as error:
        # The last flushed stage locates the failure without any paths or IDs.
        raise SystemExit("Files check failed " + type(error).__name__) from None


def run(mode):
    try:
        main(mode)
    except SystemExit as failure:
        # Only the controlled messages above go to the job summary. Keep
        # command output and exception details off both output streams.
        print(failure, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) == 2 else None))
