"""CI11 is observation only. No branch of this reader can produce an interaction receipt."""
import json
import re

import comparison
import sessions
from inventory import require

METHODS = {"swiftVisual": "testSwiftVisibility", "kitVisual": "testUIKitVisibility"}
CLOCK = r"(?:0|[1-9]\d{0,14})"
WORD = r"(?:none|literal|multiple|uncertain)"
ROLE = r"(?:none|many|changed|conflict|alternate|(?:wrapper|button)(?:Hit|Blocked|Disabled))"
FIELD = r"(?:none|many|changed|unbound|bound)"
JOIN = r"(?:aligned|unpaired|disjoint)"
MARK = r"(?:uncalibrated|unlocated|lowContrast|other|diagonal)"
RISK = r"(?:busy|clipped|overlap|obstruction|clear)"
PATTERN = re.compile(" ".join("("+p+")" for p in
    [WORD, WORD, ROLE, ROLE, FIELD, JOIN, JOIN, MARK, RISK]), re.ASCII)
FRAME = re.compile(r"frame ([1-8]) ("+CLOCK+") ("+CLOCK+") ("+CLOCK+r") ([01]) (.{1,132})", re.ASCII)


def method(mode):
    return "PickerLabUITests/VisualTests/" + METHODS[mode]


def journal(mode, data):
    nodes = comparison.native_activities(data, method(mode))
    raw = json.dumps(data)
    require("MK11D[" not in raw and not re.search(r"MK(?:7|9|10)[AD]\[", raw), "foreign journal")
    rows = []
    prefix = "MK11A[" + mode + " "

    def visit(items, parent=None):
        for item in items:
            title = item.get("title")
            event = None
            if type(title) is str and "MK11A[" in title:
                require(len(rows) < 15 and title.startswith(prefix) and title.endswith("]")
                        and len(title) <= 260 and title.isascii(), "invalid activity")
                event = title[len(prefix):-1]
                require((parent is None and event != "schema")
                        or (parent is not None and parent.startswith("open ") and event == "schema"),
                        "misplaced calibration")
                rows.append(event)
            visit(item.get("childActivities", []), event)

    visit(nodes)
    require(len(rows) == raw.count("MK11A[") and len(rows) >= 2
            and rows[0].startswith("open ") and sessions.UUID.fullmatch(rows[0][5:])
            and rows[1] == "schema", "unattributed or missing activity")
    print("MK11", mode, "native nested calibration", len(rows))
    if rows[-1] in ("stop scope", "stop reference", "stop capture", "stop mapping", "stop vision", "stop timing"):
        print("MK11", mode, rows[-1])
    return rows


def frames(mode, rows, *, emit=False):
    # Partial rows can be reported but never substitute for a complete method.
    require(mode in METHODS and type(rows) is list and 6 <= len(rows) <= 15
            and all(type(r) is str and r.isascii() for r in rows)
            and rows[0].startswith("open ") and sessions.UUID.fullmatch(rows[0][5:])
            and rows[1] == "schema" and rows[2] in ("calibrated 0", "calibrated 1")
            and rows[3] == "baseline", "reference or baseline")
    opened = re.fullmatch("present ("+CLOCK+")", rows[4])
    require(opened, "missing presenter")
    start = int(opened[1])
    survey = re.fullmatch("survey ("+CLOCK+") ("+WORD+") ("+WORD+")", rows[5], re.ASCII)
    require(survey and start <= int(survey[1]) < start + 60000, "missing independent survey")
    last = int(survey[1])
    if emit:
        print("MK11", mode, "unpaired text survey", *survey.groups())
    samples = []
    for row in rows[6:]:
        if row.startswith("end "):
            break
        m = FRAME.fullmatch(row)
        require(m and int(m[1]) == len(samples) + 1, "unexpected or reordered observation")
        code = PATTERN.fullmatch(m[6])
        require(code, "unrecognized category")
        begin, shot, end = map(int, m.group(2, 3, 4))
        same = m[5] == "1"
        require(not same or (samples and samples[-1][3] == code.groups()), "false stability")
        for word, role, relation in ((code[1], code[3], code[6]), (code[2], code[4], code[7])):
            located = role.startswith(("button", "wrapper")) or role == "alternate"
            require((relation != "unpaired") == (word == "literal" and located),
                    "contradictory visual and accessibility evidence")
        require((code[8] == "uncalibrated") == (rows[2] == "calibrated 0"), "unverified symbol")
        if emit:
            print("MK11", mode, "frame", m[1], "ms", begin, shot, end, "same", m[5], *code.groups())
        require(start <= last <= begin <= shot <= end < start + 60000
                and (not samples or samples[-1][1] < shot), "stale or reversed clock")
        samples.append((begin, shot, end, code.groups(), same))
        last = end
    require(len(samples) >= 2 and len(rows) == len(samples) + 7 and rows[-1] == f"end {len(samples)}",
            "missing or extra frame")
    return start, samples


def outcome(mode, rows, app, tick):
    start, samples = frames(mode, rows)
    timeline = ["request"] + (["bound"] if mode == "swiftVisual" else []) + ["settled"]
    require(type(app) is list and all(type(i) is list and len(i) == 3 and type(i[0]) is int
            and i[0] == 1 and type(i[1]) is int and type(i[2]) is str for i in app)
            and [i[2] for i in app] == timeline and start <= app[0][1]
            and all(a[1] <= b[1] for a, b in zip(app, app[1:])), "unexpected lifecycle")
    require(type(tick) is list and len(tick) == 4 and all(type(x) is int for x in tick),
            "missing picker witness")
    first, last, gap, count = tick
    require(app[-1][1] <= first <= app[-1][1] + 2000 and 2 <= count <= 730
            and 0 < gap <= 2000 and 100*(count-1) <= last-first <= min(105000, (count-1)*gap)
            and last-first >= gap, "unreliable picker witness")
    a, b = samples[-2:]
    require(first <= a[0] and b[1] <= last and b[4]
            and 250 <= b[1]-a[1] <= 10000 and a[2] <= b[0]
            and all(z[2]-z[0] <= 8000 and z[2]-z[1] <= 5000 for z in (a,b)),
            "stale or unsettled observation")
    cancel, save, exit_role, writer, field, match, anchor, mark, risk = b[3]
    require(risk == "clear" and cancel not in ("multiple", "uncertain")
            and exit_role not in ("many", "conflict", "changed")
            and field not in ("many", "changed", "unbound"), "ambiguous or obstructed")
    require(save == "literal" and writer == "buttonHit" and anchor == "aligned",
            "missing registered Save reference")
    require((exit_role != "alternate" or cancel != "literal")
            and match == ("aligned" if cancel == "literal" and exit_role != "none" else "unpaired")
            and (exit_role != "none" or mark in ("uncalibrated", "unlocated")),
            "contradictory visual and accessibility evidence")
    # Absence of OCR is never evidence of absence. No status denotes an action.
    classification = ("cancelText" if cancel == "literal" else
                      "symbolHint" if mark == "diagonal" else "noLiteral")
    return [classification, exit_role, field, mark]
