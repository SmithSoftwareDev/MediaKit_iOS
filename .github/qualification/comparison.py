"""Versioned, method-bound document picker observations. No unrestricted logs."""
import json
import re

from inventory import CANCEL, require

ROLES = ("button", "child", "wrapper")
MS = r"([0-9]{1,7})"
INDEX = r"([1-9][0-9]{0,2})"
ROUTE = r"(button|child|wrapper|pull)"
BEGIN = re.compile(r"MKDiscover v=7 ms=" + MS)
READ = re.compile(
    r"MKScope v=7 stage=(first|second|fresh) i=" + INDEX + r" from=" + MS + r" to=" + MS
    + r" owner=(navigation|toolbar|sheet) route=" + ROUTE
    + r" witness=(save|field) semantic=(cancel|close|dismiss)"
    + r" unique=1 same=1 active=1 alerts=0 presenter=0 hit=(11|01) conflict=0")
CHOSEN = re.compile(r"MKChosen v=7 i=" + INDEX + r" route=" + ROUTE)
SELECTED = re.compile(r"MKExit v=7 route=" + ROUTE + r" phase=selected")
ACTION = re.compile(r"MKAct v=7 ms=" + MS + r"(?: pulse=" + MS + r")?")
DONE = re.compile(r"MKDone v=7 ms=" + MS + r"(?: scan=" + MS + r" sent=" + MS
                  + r" live=" + INDEX + r" bar=" + INDEX + r")?")
RETURNED = re.compile(r"MKExit v=7 route=" + ROUTE + r" phase=returned ms=" + MS)
PATTERNS = (BEGIN, READ, READ, READ, CHOSEN, SELECTED, ACTION, DONE, RETURNED)
SCAN = re.compile(
    r"MKScan v=7 event=(?:observe|stop) i=[0-9]{1,3} from=[0-9]{1,7} to=[0-9]{1,7} "
    r"reason=(?:baseline|inactive|alert|presenter|unavailable|noOwner|multipleOwner|foreignBar|"
    r"noTarget|duplicate|conflict|noWitness|geometry|changed|unhittable|deadlineBefore|deadlineAfter|"
    r"finalMismatch|first) bars=(?:-1|[012]) active=[01]\b")
ENVELOPE = re.compile(r"MK7[AD]\[([^\[\]\r\n]{1,200})\]")


def diagnostics(text):
    scans = list(dict.fromkeys(SCAN.findall(text)))
    for scan in dict.fromkeys(scans[:5] + scans[-5:]):
        print(scan)
    for marker in list(dict.fromkeys(ENVELOPE.findall(text)))[:12]:
        if any(pattern.fullmatch(marker) for pattern in PATTERNS):
            print(marker)


def validate(markers, route):
    require(route in (*ROLES, "pull") and type(markers) is list and len(markers) == len(PATTERNS)
            and all(type(m) is str and len(m) <= 200 for m in markers),
            "incomplete semantic dismissal receipt")
    parsed = [pattern.fullmatch(m) for pattern, m in zip(PATTERNS, markers)]
    require(all(parsed), "unrecognized or reordered dismissal evidence")
    begin, a, b, fresh, chosen, selected, act, done, returned = parsed
    require([a[1], b[1], fresh[1]] == ["first", "second", "fresh"]
            and int(a[2])+1 == int(b[2]) <= 360 and b[2] == fresh[2] == chosen[1],
            "nonconsecutive or missing observations")
    require(a.groups()[4:] == b.groups()[4:] == fresh.groups()[4:]
            and fresh[6] == chosen[2] == selected[1] == returned[1] == route,
            "inconsistent owner, route or document")
    opened, start, end, second, finish, check, ready, touch, completed, back = (
        int(v) for v in (begin[1], a[3], a[4], b[3], b[4], fresh[3], fresh[4], act[1], done[1], returned[2]))
    require(opened + (int(a[2])-1)*250 <= start <= end and end+250 <= second <= finish
            <= check <= ready <= touch <= completed <= back and touch-opened < 90000,
            "stale, overlapping or late dismissal evidence")
    if route == "pull":
        # MKAct is intent. Only the post-drag receipt binds the last live
        # exclusion pass to the call. Use dispatch for lifecycle correlation.
        require((a[5], a[7], a[8], a[9]) == ("navigation", "save", "cancel", "01")
                and act[2] and done[2], "missing sheet pulse or live exclusion receipt")
        scan, sent, live, bar = map(int, done.groups()[1:])
        require(4 <= live <= 256 and 1 <= bar <= 64 and bar < live
                and int(act[2]) <= touch <= scan <= sent <= completed
                and sent - int(act[2]) < 1000 and sent - touch < 250 and sent - opened < 90000,
                "incomplete or stale final path check")
        return start, sent, back
    require(a[9] == "11" and act[2] is None and done[2] is None, "invalid semantic control")
    return start, touch, back


def identity(raw):
    return raw.removesuffix("()").replace(".", "/") in (CANCEL, CANCEL.split("/", 1)[1])


def native_activities(payload, method):
    """One captured method, one run. Never concatenate retries or search arbitrary JSON."""
    require(type(payload) is dict and type(payload.get("testIdentifier")) is str
            and payload["testIdentifier"].removesuffix("()").replace(".", "/")
            in (method, method.split("/", 1)[1]), "missing or foreign test identifier")
    runs = payload.get("testRuns")
    require(type(runs) is list and len(runs) == 1 and type(runs[0]) is dict
            and type(runs[0].get("activities")) is list, "missing or competing test runs")
    raw = json.dumps(payload)
    for key in ("testRuns", "testIdentifier", "activities"):
        require(raw.count('"' + key + '":') == 1, "ambiguous native envelope")
    require(not any('"' + k + '":' in raw for k in ("children", "testCases", "repetitions"))
            and all("childActivities" not in obj for obj in (payload, runs[0])),
            "competing activity roots")
    def verify(nodes, depth=0):
        require(type(nodes) is list and depth < 64, "invalid native child activities")
        for item in nodes:
            require(type(item) is dict, "missing activity object")
            if "name" in item and type(item["name"]) is str:
                require(not re.search(r"MK(?:7|9|10)A\[", item["name"]), "marker outside activity title")
            if "childActivities" in item:
                verify(item["childActivities"], depth+1)

    verify(runs[0]["activities"])
    return runs[0]["activities"]


def ordered(payload, method, tag):
    """Read one ordered method. Count all markers, including any outside recognized titles."""
    require(tag in ("MK7A", "MK9A", "both"), "unknown activity version")
    starts = ("MK7A[", "MK9A[") if tag == "both" else (tag + "[",)
    result = []

    def visit(node, depth=0):
        require(depth <= 96, "activity depth")
        if type(node) is list:
            for entry in node:
                visit(entry, depth+1)
            return
        require(type(node) is dict, "invalid XCTest activity")
        if "testIdentifier" in node:
            raw = node["testIdentifier"]
            require(type(raw) is str and raw.removesuffix("()").replace(".", "/")
                    in (method, method.split("/", 1)[1]), "mismatched XCTest activity identifier")
        titles = [node[k] for k in ("title", "name")
                  if type(node.get(k)) is str and any(key in node[k] for key in starts)]
        require(len(titles) <= 1, "duplicate activity title")
        if titles:
            title = titles[0]
            require(title.startswith(starts) and re.fullmatch(r"MK[79]A\[[^\[\]\r\n]{1,200}\]", title),
                    "malformed activity envelope")
            result.append(title if tag == "both" else title[5:-1])
        children = [node[k] for k in ("activities", "childActivities", "children") if node.get(k)]
        require(len(children) <= 1 and all(type(c) is list for c in children),
                "ambiguous activity ordering")
        if children:
            visit(children[0], depth+1)

    raw = json.dumps(payload)
    if '"testRuns":' in raw:
        visit(native_activities(payload, method))
    else:
        # Historical direct activity fixtures. CI10 requires the native envelope separately.
        visit(payload)
    require(sum(raw.count(key) for key in starts) == len(result), "unattributed activity marker")
    return result


def activities(identifier, payload):
    """Only ordered XCTest activity titles for the exact cancellation test can prove an action."""
    require(identity(identifier), "wrong dismissal test")
    return ordered(payload, CANCEL, "MK7A")


def extract(markers, log):
    # No splicing, sorting by index, or deduplication. The console can only
    # corroborate an ordered subsequence, never supply missing activities.
    require(type(markers) is list and len(markers) == 9 and type(markers[4]) is str,
            "incomplete method-bound activity stream")
    choice = CHOSEN.fullmatch(markers[4])
    require(choice, "selection evidence missing")
    route = choice[2]
    validate(markers, route)
    remaining = iter(markers)
    for line in log.splitlines():
        if "MK7D[" in line:
            require(line.count("MK7D[") == 1, "ambiguous console mirror")
            mirror = ENVELOPE.fullmatch(line[line.index("MK7D["):].rstrip())
            require(mirror and mirror[1] in remaining, "conflicting dismissal mirror")
    return route
