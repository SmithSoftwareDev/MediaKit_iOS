"""Bridge a read-only, synthetic sheet sample into the separate UI runner's tmp.

No shared entitlement, accessibility override, view mutation or picker command.
Only the app can issue a settled sample. XCTest independently checks its age,
geometry and document identity. The host later binds it to the app trace.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import tempfile
from threading import Event, Thread
import time

import exports
from inventory import Invalid, require

PULSE = re.compile(rb"([0-9]{1,7}) ([0-9A-Fa-f-]{36})(?: [0-9]{1,5}(?:\.[0-9]{1,18})?){6}")


def bounded(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= 256,
            "invalid sheet sample")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        # A legitimate atomic replacement is a missed sample, never a permit.
        if not os.path.samestat(info, os.fstat(f.fileno())):
            return b"blocked"
        raw = f.read(257)
        require(len(raw) == info.st_size, "unstable sheet sample")
        return raw


def container(device, root, bundle):
    answer = exports.simctl("sheet-container", 15, "get_app_container", device, bundle, "data")
    require(exports.succeeded(answer), "sheet container unavailable")
    base = Path(answer.stdout.decode().strip())
    tmp = base / "tmp"
    require(base.is_absolute() and not base.is_symlink() and base.resolve().parent == root
            and tmp.is_dir() and not tmp.is_symlink(), "invalid sheet container")
    return tmp.resolve(strict=True)


def relay(device, data, stop, seen):
    root = (data / "Containers/Data/Application").resolve(strict=True)
    require(root.is_relative_to(data), "invalid simulator root")
    deadline = time.monotonic() + 300
    # Wait for the test's own rendezvous. Do not poll simctl during installation.
    while not stop.wait(.25):
        require(time.monotonic() < deadline, "missing UI runner")
        if any(root.glob("*/tmp/MK16Waiting")):
            break
    else:
        return
    runner = container(device, root, "org.example.MediaKitUITests.xctrunner")
    app = container(device, root, "org.example.MediaKit")
    target = runner / "MK16Live"
    require(app != runner and bounded(runner / "MK16Waiting") == b"cancel"
            and not target.exists() and not target.is_symlink(), "invalid rendezvous")
    source = app / "MKProbe-cancel.sheet"
    print("CI16 simulator containers verified", flush=True)
    last = None
    while not stop.wait(.1):
        require(time.monotonic() < deadline, "sheet relay deadline")
        try:
            raw = bounded(source)
        except FileNotFoundError:
            if last is None:
                continue
            raw = b"blocked"
        if last == raw:
            continue
        if raw != b"blocked":
            match = PULSE.fullmatch(raw)
            require(match and len(seen) < 260, "invalid sheet pulse")
            stamp = int(match[1])
            require(not seen or stamp > max(seen), "stale sheet pulse")
            seen[stamp] = match[2].decode().lower()
        require(runner.resolve() == runner and not target.is_symlink(), "redirected relay")
        with tempfile.NamedTemporaryFile(dir=runner, delete=False) as out:
            out.write(raw)
        os.replace(out.name, target)
        last = raw


@contextmanager
def watch(device, data, seen):
    stop = Event()
    errors = []

    def worker():
        try:
            relay(device, data, stop, seen)
        except (Exception, SystemExit) as exc:
            errors.append(type(exc).__name__)
            print("CI16 relay unavailable", errors[0], flush=True)

    thread = Thread(target=worker, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(32)
    require(not thread.is_alive() and not errors, "unverified live sheet channel")
    print("CI16 settled unlocked samples", len(seen), flush=True)
