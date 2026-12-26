"""Reviewed IDs use the same target/class/method syntax as xcodebuild."""
import csv
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
with (HERE / "inventory.csv").open() as stream:
    ROWS = list(csv.DictReader(stream))
NATIVE = ("unit", "ui", "files")
MODES = ("debug", "release")
COUNT = {"unit": 45, "ui": 3, "files": 2, "core": 22}
CANCEL = "MediaKitUITests/MediaKitUITests/testConvertVerifyOpenExporterCancelAndDiscard"
SAVE = "MediaKitUITests/MediaKitUITests/testSaveTwoLocalCopiesThroughFiles"
AUDIT = "try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription])"


class Invalid(Exception):
    """Only fixed, non-sensitive explanations may be displayed."""


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def ids(stage):
    return sorted(row["identity"] for row in ROWS if row["stage"] == stage)


def audits(stage):
    return sorted(row["identity"] for row in ROWS if row["stage"] == stage and row["audits"] == "1")


def portable(group):
    return sorted(row["identity"] for row in ROWS if row["portable"] == group)


def check_inventory():
    roots = {
        "MediaKitTests": Path("MediaKitTests"),
        "MediaKitUITests": Path("MediaKitUITests"),
        "MediaKitCoreTests": Path("Packages/MediaKitCore/Tests/MediaKitCoreTests"),
    }
    found = {}
    for target, root in roots.items():
        for file in root.glob("*Tests.swift"):
            text = file.read_text()
            methods = list(re.finditer(r"\bfunc (test\w+)\(", text))
            for index, match in enumerate(methods):
                end = methods[index + 1].start() if index + 1 < len(methods) else len(text)
                body = text[match.start():end]
                identity = f"{target}/{file.stem}/{match[1]}"
                require(identity not in found, "duplicate source identity")
                found[identity] = str(body.count(AUDIT))
    expected = {r["identity"]: r["audits"] for r in ROWS}
    require(len(expected) == len(ROWS) == 72 and expected == found, "inventory or audit drift")
    require(all(len(ids(k)) == n for k, n in COUNT.items()), "wrong partition sizes")
    require(ids("files") == audits("files") == [CANCEL, SAVE], "incorrect Files partition")
    require(len(audits("ui")) == 2 and not audits("unit") and not audits("core"), "audit count")
    for stage, target in (("unit", "MediaKitTests"), ("ui", "MediaKitUITests"), ("core", "MediaKitCoreTests")):
        require(all(i.startswith(target + "/") for i in ids(stage)), "wrong target")
    require(portable("core") == ids("core") and len(portable("subset")) == 22
            and set(portable("subset")) <= set(ids("unit")), "portable inventory drift")
