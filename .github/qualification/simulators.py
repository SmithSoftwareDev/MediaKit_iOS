"""Read only the two inventories we use. No boot, creation or XCTest retries."""
import re
import subprocess
import time

import gate
from inventory import Invalid, require

RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-26-5"
MODEL = "com.apple.CoreSimulator.SimDeviceType.iPhone-Air"
TOOLS = dict(Xcode="26.5", build="17F42", Swift="6.3.2", iOS_sdk="26.5",
             simulator_sdk="26.5", runtime="26.5", simulator="iPhone Air")


def inventory():
    deadline = time.monotonic() + 125
    recovered = False
    result = {}
    for kind in ("runtimes", "devices"):
        for attempt in (1, 2):
            start = time.monotonic()
            require(start < deadline, "inventory budget exhausted")
            tag = f"CI16 inventory {kind} observation={attempt}"
            print(tag, "start", flush=True)
            try:
                raw = subprocess.check_output(["xcrun", "simctl", "list", kind, "-j"],
                                              timeout=min(60, deadline-start), stderr=subprocess.PIPE)
            except subprocess.TimeoutExpired:
                print(tag, "timeout ms", round((time.monotonic()-start)*1000), flush=True)
                if recovered:
                    raise Invalid("inventory recovery exhausted") from None
                recovered = True
                continue
            except subprocess.CalledProcessError as exc:
                print(tag, "exit", exc.returncode, flush=True)
                raise Invalid("inventory command failed") from None
            try:
                block = gate.decode(raw)
                require(type(block) is dict and type(block.get(kind)) is
                        (list if kind == "runtimes" else dict) and block[kind], "empty inventory")
            except (Invalid, ValueError):
                print(tag, "invalid response", flush=True)
                raise Invalid("invalid inventory") from None
            result[kind] = block[kind]
            print(tag, "received ms", round((time.monotonic()-start)*1000), flush=True)
            break
    require(time.monotonic() < deadline, "late inventory")
    return result


def select(inv):
    runtimes = [r for r in inv["runtimes"] if r["identifier"] == RUNTIME]
    require(len(runtimes) == 1 and runtimes[0]["isAvailable"] is True
            and runtimes[0]["version"] == TOOLS["runtime"]
            and runtimes[0]["name"] == "iOS 26.5", "missing or ambiguous iOS 26.5")
    choices = [d for d in inv["devices"].get(RUNTIME, []) if d["name"] == TOOLS["simulator"]
               and d["isAvailable"] is True and d["deviceTypeIdentifier"] == MODEL]
    require(len(choices) == 1, "missing or ambiguous iPhone Air template")
    device = choices[0]["udid"]
    require(re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", device)
            and sum(d["udid"].upper() == device.upper() for group in inv["devices"].values()
                    for d in group) == 1, "invalid or reused template identity")
    return device
