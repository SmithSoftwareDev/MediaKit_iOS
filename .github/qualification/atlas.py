"""CI8 observation channel. Never supplies an interaction or a passing test."""
from collections import Counter
import json
import re

import collect
import comparison
from inventory import CANCEL, IMPORT, SAVE, Invalid, require

FLOWS = {CANCEL: ("cancel", "late1", "late2"), IMPORT: ("import",), SAVE: ("first", "second")}
MS = r"(?:0|[1-9][0-9]{0,6})"
NUM = r"(?:0|[1-9][0-9]{0,2})"
ROLE = "[NTSWAOBFLXU]"
SHAPE = ROLE + "[BMU][0-9]{6}[NTSWAOBFLXU-][01-][01][01-]{2}"
DELTA = "[01]{5}"
REJECT = ("baseline|inactive|alert|presenter|unavailable|noOwner|multipleOwner|foreignBar|"
          "noTarget|duplicate|conflict|noWitness|geometry|changed|unhittable|"
          "deadlineBefore|deadlineAfter|finalMismatch")
PROGRESS = ("first", "shift", "repeat", "tapped")
PHASE = ("find|containers|project|outer|select|pair|leftover|witness|context|counts|root|"
         "target|compare|decision|action")
PATH = r"(?:-|absent|many|root|\+?" + ROLE + r"{1,8}\.(?:--|[NST][01]))"
CODES = {
    "open": MS,
    "scan": (rf"{MS} {MS} {NUM} (?:trial|fresh) (?:{REJECT}|first|shift|repeat|tapped) "
             rf"(?:{PHASE}) [0-9-]{{5}} [0-4-] (?:-|{SHAPE}(?:\.{SHAPE}){{0,4}}) "
             rf"(?:-|count|{DELTA}(?:\.{DELTA}){{0,4}}) (?:-|{DELTA})"),
    "tree": rf"{MS} {MS} (?:R|[NTSW][0-3]) (?:-|{SHAPE}) (?:-|{DELTA})",
    "live": rf"{MS} {MS} (?:any|field) [0-9]",
    "node": rf"{MS} {MS} (?:any|field) [0-5] {ROLE}[XDSFU][01]{{3}}[0-9] {PATH} {DELTA}",
    "list": rf"{MS} {MS} [NTSW] [0-9]",
    "scope": rf"{MS} {MS} [NTSW][0-3] [0-9]{{3}}",
    "fault": rf"{MS} [0-3] (?:limit|unavailable)",
    "end": rf"{MS} (?:ok|partial|(?:unresolved|interacted) {NUM} (?:{REJECT}|tapped))",
}


def check(ok):
    require(ok, "incomplete or inconsistent topology journal")


def method(raw, expected):
    return (type(raw) is str and raw.removesuffix("()").replace(".", "/")
            in (expected, expected.split("/", 1)[1]))


def activities(raw, expected):
    """Accept only a single ordered activity tree from the requested method."""
    rows = []

    def walk(node, depth=0):
        check(depth <= 96)
        if isinstance(node, list):
            for child in node:
                walk(child, depth+1)
            return
        check(type(node) is dict)
        if "testIdentifier" in node:
            check(method(node["testIdentifier"], expected))
        for field in ("title", "name"):
            value = node.get(field)
            if type(value) is str and "MK8A[" in value:
                check(value.startswith("MK8A[") and value.endswith("]") and len(value) <= 256)
                rows.append(value[5:-1])
        nested = [node[k] for k in ("activities", "childActivities", "children") if node.get(k)]
        check(len(nested) <= 1)
        if nested:
            check(type(nested[0]) is list)
            walk(nested[0], depth+1)

    walk(raw)
    check(0 < len(rows) <= 512 and len(rows) == json.dumps(raw).count("MK8A["))
    return rows


def split(rows, expected):
    groups = {}
    for line in rows:
        check(type(line) is str and len(line) <= 250 and line.isascii())
        parts = line.split(" ")
        check(len(parts) >= 4)
        flow, number, kind = parts[:3]
        check(flow in FLOWS[expected] and kind in CODES)
        check(re.fullmatch(CODES[kind], " ".join(parts[3:])))
        group = groups.setdefault(flow, [])
        check(flow == next(reversed(groups)) and number == str(len(group)+1))
        group.append(parts[2:])
    check(list(groups) == list(FLOWS[expected][:len(groups)]) and groups)
    return groups


def timeline(rows, scan):
    check(rows[0][0] == "open" and rows[-1][0] == "end" and len(rows) >= 3)
    check((len(rows[-1]) == 5) == scan)
    last = int(rows[0][1])
    for row in rows[1:-1]:
        check(row[0] not in ("open", "end") and (row[0] == "scan") == scan)
        start = int(row[1])
        end = start if row[0] == "fault" else int(row[2])
        check(last <= start <= end)
        last = end
    check(last <= int(rows[-1][1]))


def ledger(rows):
    timeline(rows, True)
    counts = Counter()
    previous = ""
    trials = 0
    fresh = False
    prior_size = 0
    for row in rows[1:-1]:
        _, begin, _, i, kind, verdict, phase, live, outer, shapes, drift, change = row
        check(not fresh)
        fresh = kind == "fresh"
        check(fresh == (previous == "repeat"))
        trials += int(not fresh)
        check(int(i) == trials <= 361)
        roots = [] if shapes == "-" else shapes.split(".")
        if outer != "-":
            check(int(outer) < len(roots) and roots[int(outer)][1] != "B")
        if not prior_size or not roots:
            check(drift == "-")
        elif prior_size != len(roots):
            check(drift == "count")
        else:
            check(drift not in ("count", "-") and len(drift.split(".")) == len(roots))
        prior_size = len(roots)
        if phase in ("select", "pair", "leftover", "witness", "context", "counts",
                     "root", "target", "compare", "decision", "action"):
            check(outer != "-" and "-" not in live[2:] and sum(map(int, live[2:])) == len(roots))
        if verdict == "noTarget" and phase == "find":
            check(live == "00---")
        if verdict in PROGRESS:
            check(change == "00000" and (live[:2] == "1-" or live[:2] == "01"))
            check(phase == ("action" if fresh else "compare"))
            check((verdict == "tapped") == fresh)
            if not fresh:
                check((verdict == "first") == (previous not in ("first", "shift")))
        counts[phase + "/" + verdict] += 1
        previous = verdict
    _, end, outcome, total, boundary = rows[-1]
    check(previous != "repeat" and int(total) == trials)
    check((outcome == "interacted") == (boundary == "tapped") == (previous == "tapped"))
    check(boundary == previous or (boundary == "deadlineBefore" and int(end)-int(rows[0][1]) >= 90000))
    return counts


def survey(rows, reverse):
    """Verify all expected reads in a complete survey. Never fill a partial one."""
    timeline(rows, False)
    body = rows[1:-1]
    if rows[-1][2] == "partial":
        check(any(row[0] == "fault" for row in body))
        return "partial"
    cursor = 0
    truncated = False

    def take(kind, key):
        nonlocal cursor
        check(cursor < len(body))
        row = body[cursor]
        cursor += 1
        check(row[0] == kind and row[3] == key)
        if kind == "tree":
            check(row[4] != "-" and (row[5] != "-") == (key == "R" and cursor > 1))
        return row

    def live():
        nonlocal truncated
        for family in ("any", "field"):
            count = int(take("live", family)[4])
            truncated |= count > 6
            for i in range(min(6, count)):
                check(take("node", family)[4] == str(i))

    def branches():
        nonlocal truncated
        for role in "NTSW":
            count = int(take("list", role)[4])
            truncated |= count > 4
            for i in range(min(count, 4)):
                key = role + str(i)
                take("tree", key)
                take("scope", key)

    take("tree", "R")
    for operation in ((branches, live) if reverse else (live, branches)):
        operation()
    take("tree", "R")
    check(cursor == len(body))
    return "bounded" if truncated else "complete"


def settled(trace, start, end):
    # A sampled state corroborates timing only. Never infer AX control ownership.
    if not trace:
        return "unknown"
    times = [(int(row.split()[0][3:]), row) for row in trace]
    prior = [row for tick, row in times if tick <= start]
    if not prior:
        return "unobserved"
    state = prior[-1:] + [row for tick, row in times if start < tick <= end]
    return ("consistent" if all("active=1 controller=picker attached=1 moving=0" in row
                                for row in state) else "unconfirmed")


def describe(groups, expected, lane, trace, source):
    check(lane in ("sequence", "cancel") and source in ("activities", "mirror"))
    prefix = f"MK8 {lane} {source}"
    end = -1
    sufficient = True
    for flow, rows in groups.items():
        start = int(rows[0][1])
        check(start >= end)
        end = int(rows[-1][1])
        if flow == "cancel":
            counts = ledger(rows)
            print(prefix, flow, "from", start, "to", end, "trials", rows[-1][3],
                  "terminal", rows[-1][4], "observations", sum(counts.values()),
                  "frequencies", json.dumps(counts, sort_keys=True))
            # Every scan, including successive identical rejections. The compact
            # finite signature is bounded at five projected containers per scan.
            for row in rows[1:-1]:
                print(prefix, flow, *row, "picker", settled(trace, int(row[1]), int(row[2])))
        else:
            result = survey(rows, flow == "late2")
            sufficient &= result == "complete"
            print(prefix, flow, result, "from", start, "to", end, "picker", settled(trace, start, end))
            for row in rows[1:-1]:
                print(prefix, flow, *row)
    wanted = list(FLOWS[expected])
    if expected == CANCEL and groups["cancel"][-1][2] == "interacted":
        wanted = ["cancel"]
    check(list(groups) == wanted)
    return sufficient


def receipts(expected, payload, groups):
    if expected != CANCEL:
        check("MK7A[" not in json.dumps(payload))
        return
    rows = groups["cancel"]
    evidence = comparison.activities(CANCEL, payload)
    check(evidence and evidence[0] == "MKDiscover v=7 ms=" + rows[0][1])
    if rows[-1][2] == "interacted":
        comparison.extract(evidence, "")
        for observation, marker in zip(rows[-4:-1], evidence[1:4]):
            match = comparison.READ.fullmatch(marker)
            check(observation[3] == match[2] and observation[1] == match[3]
                  and int(observation[2]) >= int(match[4]))
        check(int(rows[-2][2]) >= int(comparison.DONE.fullmatch(evidence[7])[1]))
    else:
        # An attempted but unproven action cannot certify a cancellation.
        check(not any(comparison.DONE.fullmatch(row) for row in evidence))


def identifiers(tree, expected):
    result = []

    def visit(node):
        if node.get("nodeType") == "Test Case":
            raw = node.get("nodeIdentifier")
            if method(raw, expected):
                check(node["name"].removesuffix("()") == expected.split("/")[-1])
                result.append(raw)
        for child in node.get("children", []):
            visit(child)

    for item in tree["testNodes"]:
        visit(item)
    check(len(result) == 1)
    return result[0]


def examine(lane, folder, traces):
    """Run even after a failing test. A console mirror can never replace XCTest."""
    bundle = folder / "suite.xcresult"
    failed = False
    try:
        inventory = collect.read_result(bundle, "tests")
    except Exception:
        inventory = None
    for expected in ((CANCEL, IMPORT, SAVE) if lane == "sequence" else (CANCEL,)):
        flow = FLOWS[expected][0]
        trace = traces.get({CANCEL: "cancel", IMPORT: "import", SAVE: "save"}[expected])
        try:
            identifier = identifiers(inventory, expected)
            data = collect.read_result(bundle, "activities", "--test-id", identifier, limit=25)
            groups = split(activities(data, expected), expected)
            sufficient = describe(groups, expected, lane, trace, "activities")
            receipts(expected, data, groups)
            print("MK8 method-bound journal", lane, flow,
                  "verified" if sufficient else "partial coverage")
            failed |= not sufficient
        except Exception:
            failed = True
            print("MK8 method-bound journal", lane, flow, "incomplete or conflicting")
            try:
                text = (folder / "test.log").read_text(errors="replace")
                rows = [s for s in re.findall(r"MK8D\[([^\[\]\r\n]{1,250})\]", text)
                        if s.split(" ")[0] in FLOWS[expected]]
                describe(split(rows, expected), expected, lane, trace, "mirror")
            except Exception:
                print("MK8 mirror unavailable or incomplete", flow, "counts unknown")
    require(not failed, "missing, bounded or conflicting diagnostic channel")
