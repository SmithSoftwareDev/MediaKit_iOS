"""Reviewed IDs use the same target/class/method syntax as xcodebuild."""
import csv
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
with (HERE / "inventory.csv").open() as stream:
    ROWS = list(csv.DictReader(stream))
NATIVE = ("unit", "ui", "files")
TARGETED = "targeted"
MODES = ("debug", "release")
COUNT = {"unit": 45, "ui": 2, "files": 3, "core": 22}
IMPORT = "MediaKitUITests/MediaKitUITests/testOpenFilesAndCancel"
CANCEL = "MediaKitUITests/MediaKitUITests/testConvertVerifyOpenExporterCancelAndDiscard"
SAVE = "MediaKitUITests/MediaKitUITests/testSaveTwoLocalCopiesThroughFiles"
ISOLATED = {"saves": [SAVE], "cancel": [CANCEL], "importer": [IMPORT]}
SESSIONS = ("sequence", *ISOLATED, "screens")
AUDIT = "try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription])"


class Invalid(Exception):
    """Only fixed, non-sensitive explanations may be displayed."""


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def ids(stage):
    if stage in ISOLATED:
        return list(ISOLATED[stage])
    if stage == "screens":
        return ids("ui")
    if stage in (TARGETED, "sequence"):
        return sorted(ids("ui") + ids("files"))
    return sorted(row["identity"] for row in ROWS if row["stage"] == stage)


def audits(stage):
    if stage in SESSIONS:
        return [name for name in ids(stage) if name in audits(TARGETED)]
    if stage == TARGETED:
        return sorted(audits("ui") + audits("files"))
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
                if AUDIT in body:
                    handler = re.escape(AUDIT) + (
                        r' \{\s+recordAuditIssue\(\$0, screen: "(preview|rejected|ready|saved)"\)'
                        r'\s+return false\s+\}')
                    require(re.search(handler, body) is not None, "audit must not suppress issues")
    expected = {r["identity"]: r["audits"] for r in ROWS}
    require(len(expected) == len(ROWS) == 72 and expected == found, "inventory or audit drift")
    require(all(len(ids(k)) == n for k, n in COUNT.items()), "wrong partition sizes")
    require(ids("files") == [CANCEL, IMPORT, SAVE] and audits("files") == [CANCEL, SAVE],
            "incorrect Files partition")
    require(len(ids(TARGETED)) == 5 and len(audits(TARGETED)) == 4, "targeted inventory drift")
    require(sorted(i for s in SESSIONS[1:] for i in ids(s)) == ids("sequence")
            and sorted(i for s in SESSIONS[1:] for i in audits(s)) == audits("sequence"),
            "isolated sessions must exactly cover the comparison group")
    require(len(audits("ui")) == 2 and not audits("unit") and not audits("core"), "audit count")
    for stage, target in (("unit", "MediaKitTests"), ("ui", "MediaKitUITests"), ("core", "MediaKitCoreTests")):
        require(all(i.startswith(target + "/") for i in ids(stage)), "wrong target")
    require(portable("core") == ids("core") and len(portable("subset")) == 22
            and set(portable("subset")) <= set(ids("unit")), "portable inventory drift")
