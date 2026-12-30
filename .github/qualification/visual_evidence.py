"""CI14 is observation only. No branch of this reader can produce an interaction receipt."""
import json
import re

import comparison
import performance
import sessions
from inventory import require

METHODS = {"swiftVisual": "testSwiftVisibility", "kitVisual": "testUIKitVisibility"}
MAX_ROWS = 30 + 2  # Original envelope plus the request and return. Still at most ten launch polls.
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


def journal(mode, data, *, costs=None):
    nodes = comparison.native_activities(data, method(mode))
    raw = json.dumps(data)
    require(all(tag == "MK14A[" for tag in re.findall(r"MK[0-9]+[AD]\[", raw)), "foreign journal")
    rows = []
    prefix = "MK14A[" + mode + " "

    def visit(items, parent=None):
        for item in items:
            title = item.get("title")
            event = None
            if type(title) is str and "MK14A[" in title:
                require(len(rows) < MAX_ROWS + performance.LIMIT and title.startswith(prefix) and title.endswith("]")
                        and len(title) <= 260 and title.isascii(), "invalid activity")
                event = title[len(prefix):-1]
                require((parent is None and event != "schema")
                        or (parent is not None and parent.startswith("open ") and event == "schema"),
                        "misplaced calibration")
                rows.append(event)
            visit(item.get("childActivities", []), event)

    visit(nodes)
    require(len(rows) == raw.count("MK14A[") and len(rows) >= 2
            and rows[0].startswith("open ") and sessions.UUID.fullmatch(rows[0][5:])
            and rows[1] == "schema", "unattributed or missing activity")
    print("MK14", mode, "native nested journal", len(rows))
    tail = next((i for i, row in enumerate(rows) if row.startswith(("cost ", "journal "))), len(rows))
    require(tail <= MAX_ROWS and len(rows)-tail <= performance.LIMIT, "invalid activity count")
    if tail != len(rows):
        require(costs == [] and all(row.startswith(("cost ", "journal ")) for row in rows[tail:]),
                "misplaced metrics")
        costs.extend(rows[tail:])
        rows = rows[:tail]
    if rows[-1] in ("stop scope", "stop reference", "stop anchors", "stop capture",
                    "stop imageOrientation", "stop mapping", "stop vision", "stop timing"):
        print("MK14", mode, rows[-1])
    return rows


# A successful CI11 frame trace is insufficient. The native prelude must precede it.
REFERENCE = ("refBefore", "refAfter", "refVerify")
SCOPE = re.compile(
    r"scope (launch|refBefore|refAfter|refVerify|baselineReady|baselineBefore|baselineAfter|"
    r"surveyBefore|surveyAfter|sampleBefore|sampleAfter|sampleVerify|finish) ([1-9]|10) ("
    + CLOCK + ") (" + CLOCK + r") (foreground|pending|stopped|changed) (clear|alert|unchecked) "
    r"(portrait|unknown|inverted|landscape|flat|other) (valid|changed|invalid|unavailable) "
    r"(ready|wait|reject|deadline|limit)", re.ASCII)


EXPIRY = re.compile(r"expired (poll|first|alerts|count|device|orientation|frame|last|activity|handoff) ("
                    + CLOCK + ") (" + CLOCK + ")", re.ASCII)


def probe(row, site, index, origin, last, previous, *, anchored=False):
    match = SCOPE.fullmatch(row)
    require(match and match[1] == site and int(match[2]) == index, "unexpected readiness stage")
    begin, end = int(match[3]), int(match[4])
    app, alert, direction, geometry, decision = match.group(5, 6, 7, 8, 9)
    launch = site == "launch"
    require(last <= begin <= end and (not launch or begin - origin < 8000)
            and (index == 1 or begin - last >= 200), "stale readiness")
    require((app == "foreground") == (geometry != "unavailable")
            and (alert != "unchecked" or app == "stopped")
            and (geometry != "changed" or not launch or previous or anchored), "conflicting readiness")
    clear = (app, alert, direction, geometry) == ("foreground", "clear", "portrait", "valid")
    if (alert != "clear" or app == "stopped" or direction not in ("portrait", "unknown")
            or geometry in ("changed", "invalid") or (not launch and not clear)):
        expected = "reject"
    elif launch and end - origin >= 8000:
        expected = "deadline"
    elif clear and (not launch or previous):
        expected = "ready"
    else:
        expected = "limit" if index == 10 else "wait"
    require(decision == expected, "incorrect readiness decision")
    return end, clear, decision


def calibration(mode, rows, *, emit=False):
    """Return the original frame contract only after all new checks. Empty means verified early stop."""
    require(mode in METHODS and type(rows) is list and 2 <= len(rows) <= MAX_ROWS
            and all(type(r) is str and r.isascii() for r in rows)
            and rows[0].startswith("open ") and sessions.UUID.fullmatch(rows[0][5:])
            and rows[1] == "schema", "missing readiness evidence")
    # Completion only proves the setter returned. The first device read is launch poll one.
    returned = 0
    for i, stage in enumerate(("request", "returned"), 2):
        text = rows[i] if i < len(rows) else ""
        marker = re.fullmatch("portrait " + stage + " (" + CLOCK + ")", text, re.ASCII)
        require(marker, "missing portrait request" if i == 2 else "unconfirmed setter return")
        require(int(marker[1]) >= returned, "reversed portrait setup")
        returned = int(marker[1])
        if emit:
            print("MK14", mode, "portrait", stage, returned)
    require(not any(row.startswith("portrait ") for row in rows[4:]), "duplicate portrait setup")
    rows = rows[:2] + rows[4:]
    site = "launch"
    after = None

    def stopped(reason):
        if emit:
            print("MK14", mode, "precalibration", site, reason, "timeline unavailable")
        return []

    # Only a timed-out launch can use this terminal form. It never grants readiness.
    def expired(offset, origin=None, last=0, ready=False):
        if len(rows) != offset + 2 or rows[-1] != "stop scope":
            return False
        item = EXPIRY.fullmatch(rows[offset])
        if not item:
            return False
        phase, start, end = item[1], int(item[2]), int(item[3])
        require(start >= returned and (origin is None or start == origin) and end >= max(last, start + 8000)
                and (phase in ("activity", "handoff") if ready else phase != "handoff")
                and (offset > 2 or phase != "activity"), "invalid startup expiry")
        if emit:
            print("MK14", mode, "deadline", phase, "elapsed", end - start)
        return True

    if expired(2):
        return stopped("deadline")
    first = SCOPE.fullmatch(rows[2]) if len(rows) > 2 else None
    require(first, "missing launch observation")
    origin = int(first[3])
    require(origin >= returned, "reversed portrait setup")
    last, previous, index, offset = origin, False, 1, 2
    anchored = False
    all_unknown = True
    # Only startup may poll. A failed reference check can never be followed by a retry.
    while offset < len(rows):
        if site == "launch" and index > 1:
            if rows[offset:] == ["stop timing"]:
                return stopped("timing")
            if expired(offset, origin, last):
                return stopped("deadline")
        last, previous, decision = probe(rows[offset], site, index, origin, last, previous, anchored=anchored)
        if site == "launch":
            direction, geometry = SCOPE.fullmatch(rows[offset]).group(7, 8)
            anchored |= geometry == "valid"
            all_unknown &= direction == "unknown"
            if emit and index == 1:
                print("MK14", mode, "initial readback", direction)
            if emit and decision == "limit" and all_unknown:
                print("MK14", mode, "persistent unknown")
        if emit:
            print("MK14", mode, rows[offset])
        offset += 1
        if decision == "wait":
            index += 1
            continue
        if decision != "ready":
            require(rows[offset:] == ["stop scope"], "missing or conflicting stop")
            return stopped(decision)
        if site == "launch":
            if expired(offset, origin, last, ready=True):
                return stopped("deadline")
            # A timely second sample alone cannot attest to a timely transition.
            handoff = re.fullmatch("handoff (" + CLOCK + ")", rows[offset], re.ASCII) if offset < len(rows) else None
            require(handoff and last <= int(handoff[1]) < origin + 8000, "missing or late handoff")
            last = int(handoff[1])
            if emit:
                print("MK14", mode, "portrait confirmed by consecutive launch polls")
                print("MK14", mode, "handoff elapsed", last - origin)
            offset += 1
            site, index = REFERENCE[0], 1
            continue
        # A stop can occur between guards. Only attribute it at a reachable point.
        reasons = {"refBefore": ("anchors", "capture", "imageOrientation", "mapping"),
                   "refAfter": ("vision", "mapping", "capture", "reference"),
                   "refVerify": ("anchors", "timing")}
        if len(rows) == offset + 1 and rows[offset] in {"stop " + item for item in reasons[site]}:
            if emit and site == "refVerify" and rows[offset] == "stop timing":
                print("MK14", mode, "reference expired")
            return stopped(rows[offset])
        if site == "refAfter":
            after = int(SCOPE.fullmatch(rows[offset - 1])[3])
        if site == "refVerify":
            require(after is not None and last - after < 15000, "reference expired")
            break
        site = REFERENCE[REFERENCE.index(site) + 1]

    body = rows[offset:]
    require(body and body[0] in ("calibrated 0", "calibrated 1"), "missing calibration")
    if emit:
        print("MK14", mode, "reference verified", body[0])
    if len(body) >= 2 and body[-1] == "stop scope":
        failed = SCOPE.fullmatch(body[-2])
        if failed and failed[1] not in ("launch", *REFERENCE):
            require(probe(body[-2], failed[1], 1, origin, last, False)[2] == "reject",
                    "conflicting readiness")
            if emit:
                print("MK14", mode, "after calibration", body[-2])
    require(len(body) >= 3 and body[1] == "baseline", "missing baseline")
    present = re.fullmatch("present (" + CLOCK + ")", body[2], re.ASCII)
    require(present and int(present[1]) >= last, "stale presenter")
    return rows[:2] + body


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
    require(survey, "incomplete observation")
    require(start <= int(survey[1]), "reversed capture clock")
    require(int(survey[1]) < start + 60000, "presentation expired")
    last = int(survey[1])
    if emit:
        print("MK14", mode, "present ms", start, "unpaired text survey", *survey.groups())
    samples = []
    for row in rows[6:]:
        if row.startswith("end "):
            break
        m = FRAME.fullmatch(row)
        require(m and int(m[1]) == len(samples) + 1, "incomplete observation")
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
            print("MK14", mode, "frame", m[1], "ms", begin, shot, end, "same", m[5], *code.groups())
        require(start <= last <= begin <= shot <= end, "reversed capture clock")
        if emit:
            print("MK14", mode, "frame spans before after total age ms",
                  shot-begin, end-shot, end-begin, end-start)
        require(not samples or samples[-1][1] < shot, "duplicate capture clock")
        require(end < start + 60000, "presentation expired")
        samples.append((begin, shot, end, code.groups(), same))
        last = end
    require(len(samples) >= 2 and len(rows) == len(samples) + 7 and rows[-1] == f"end {len(samples)}",
            "incomplete observation")
    return start, samples


def outcome(mode, rows, app, tick):
    rows = calibration(mode, rows)
    require(rows, "precalibration failure")
    start, samples = frames(mode, rows)
    performance.lifecycle(mode, app, tick)
    require(start <= app[0][1], "unexpected lifecycle")
    a, b = samples[-2:]
    require(tick[0] <= a[0] and b[1] <= tick[1], "continuity coverage")
    require(b[4] and a[2] <= b[0] and b[1]-a[1] >= 250, "unstable observation")
    require(b[1]-a[1] <= 10000, "pair interval expired")
    require(all(z[2]-z[0] <= 8000 for z in (a,b)), "frame expired")
    require(all(z[2]-z[1] <= 5000 for z in (a,b)), "verification expired")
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
