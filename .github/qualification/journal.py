"""CI9. Only complete, ordered, method-specific XCTest activities can qualify."""
from collections import Counter
import json
import re

import comparison
from inventory import CANCEL, IMPORT, SAVE, Invalid, ids, require

FLOW = {CANCEL: "cancel", IMPORT: "import", SAVE: "save"}
CLOCK = r"(0|[1-9][0-9]{0,6})"
INDEX = r"([1-9][0-9]{0,2})"
OPEN = re.compile("cancel open " + CLOCK)
END = re.compile("cancel end " + INDEX + " " + CLOCK + r" ([a-zA-Z]+)")
FAIL = set(("baseline inactive alert presenter unavailable noTarget duplicate conflict noDocument "
            "badField nonButton blockedWrapper blockedButton blockedDocument noSheet noOwner competing "
            "background geometry changed unsafePath deadlineBefore deadlineAfter finalMismatch").split())
FINISHED = {"tapped", "pulled"}
PROGRESS = {"first", "shift", "repeat", "verified"} | FINISHED
ROW = re.compile(
    rf"cancel (trial|fresh|action) {INDEX} {CLOCK} {CLOCK} ([a-zA-Z]+) ([0-9-]{{2}}) "
    r"(unknown|cancel|close|dismiss|save|conflict) ([01-]{3}) (unknown|sheet|navigation|toolbar)")
PROBE = re.compile(rf"(cancel|import) probe {CLOCK} {CLOCK} (complete|limit|unavailable) "
                   r"([0-9-]{10}) (unknown|button[01]{2})")
BACK = re.compile("import returned " + CLOCK)
COPIED = re.compile(rf"save confirmed ([12]) {CLOCK} {CLOCK}")


def inspect_probe(flow, line):
    probe = PROBE.fullmatch(line)
    require(probe and probe[1] == flow and int(probe[2]) <= int(probe[3]), "probe format")
    flags, child = probe[5], probe[6]
    require(re.fullmatch("[0-9]*-*", flags), "probe gaps")
    if probe[4] == "complete":
        require("-" not in flags and (flags[2] == "1") == (child != "unknown"), "probe coverage")
    else:
        require("-" in flags, "inconsistent partial probe")
    print("MK9 observation", flow, probe[4], flags, child, "from", probe[2], "to", probe[3])
    return probe


def scan(rows, proof):
    """Every attempted read has an ordinal. A close, timeout or zero files cannot stand in for a tap."""
    require(3 <= len(rows) <= 367, "scan length")
    opened = OPEN.fullmatch(rows[0])
    late = PROBE.fullmatch(rows[-1])
    end = END.fullmatch(rows[-2] if late else rows[-1])
    require(opened and end and end[3] in FAIL | FINISHED, "scan boundaries")
    entries = rows[1:-2] if late else rows[1:-1]
    start = int(opened[1])
    last = start
    ordinal = 0
    previous = None
    expected = "trial"
    counts = Counter()
    states = Counter()
    reads = []
    for entry in entries:
        m = ROW.fullmatch(entry)
        require(m and m[1] == expected and m[5] in PROGRESS | FAIL, "scan schema or phase")
        kind, verdict = m[1], m[5]
        if kind == "trial":
            ordinal += 1
        require(int(m[2]) == ordinal <= 360, "scan ordinal")
        begin, stop = int(m[3]), int(m[4])
        require(last <= begin <= stop and begin < start + 90000, "scan chronology")
        if kind == "trial" and ordinal > 1:
            require(begin-last >= 250, "poll spacing")
        if verdict in ("deadlineBefore", "deadlineAfter"):
            require(stop >= start + 90000, "premature expiry")
        if verdict in PROGRESS:
            pull = m.groups()[5:] == ("01", "cancel", "011", "navigation")
            require(pull or (m[6] == "10" and m[7] in ("cancel", "close", "dismiss")
                    and m[8] == "111" and m[9] != "unknown"), "incomplete positive observation")
            if kind == "trial":
                require(verdict in (("shift", "repeat") if previous in ("first", "shift")
                                    else ("first",)), "missing prior candidate")
            else:
                finish = "pulled" if pull else "tapped"
                require(verdict == ("verified" if kind == "fresh" else finish), "false progress")
            if verdict in {"repeat", "verified"} | FINISHED:
                require(reads and m.groups()[5:] == reads[-1].groups()[5:], "changed decision")
        if verdict in ("blockedWrapper", "nonButton", "blockedButton"):
            pair, hits = {"blockedWrapper": ("01", "011"), "nonButton": ("01", "111"),
                          "blockedButton": ("10", "011")}[verdict]
            require(m[6] == pair and m[7] in ("cancel", "close", "dismiss")
                    and m[8] == hits and m[9] == "unknown", "unverified refusal")
        if verdict == "noTarget":
            require(m.groups()[5:] == ("00", "unknown", "---", "unknown"), "false absence")
        expected = {"repeat": "fresh", "verified": "action"}.get(verdict,
                    "trial" if kind == "trial" else "closed")
        if verdict == "unsafePath":
            expected = "closed"
        last, previous = stop, verdict
        reads.append(m)
        counts[verdict] += 1
        states[m.groups()[5:]] += 1
    require(ordinal == int(end[1]) and last <= int(end[2]) and expected in ("closed", "trial"),
            "missing read or terminal count")
    require(end[3] == previous or (expected == "trial" and end[3] == "deadlineBefore"
                                   and int(end[2]) >= start + 90000), "conflicting end")
    require((end[3] in FINISHED) == (late is None), "probe and interaction conflict")
    print("MK9 cancellation", "from", start, "to", end[2], "trials", ordinal, "outcomes",
          json.dumps(counts, sort_keys=True))
    for state, amount in states.most_common(12):
        print("MK9 profile", *state, "count", amount)
    if reads:
        print("MK9 final read", reads[-1][1], reads[-1][2], reads[-1][3], reads[-1][4],
              reads[-1][5], "terminal", end[3])
    if late:
        require(not proof and int(late[2]) >= int(end[2]), "unresolved interaction")
        inspect_probe("cancel", rows[-1])
        return False
    require(proof and len(reads) >= 4, "missing interaction proof")
    route = "pull" if end[3] == "pulled" else "button"
    require(comparison.extract(proof, "") == route and proof[0] == "MKDiscover v=7 ms=" + opened[1],
            "wrong decision source")
    for reading, marker in zip(reads[-4:-1], proof[1:4]):
        decision = comparison.READ.fullmatch(marker)
        require(reading.groups()[1:4] == decision.groups()[1:4] and reading[9] == decision[5]
                and decision[7] == "save" and reading[7] == decision[8], "decision mismatch")
    require(int(reads[-1][3]) <= int(comparison.ACTION.fullmatch(proof[6])[1])
            <= int(comparison.DONE.fullmatch(proof[7])[1]) <= last <= int(end[2])
            <= int(comparison.RETURNED.fullmatch(proof[8])[2]), "action chronology")
    return True


def check_rows(method, rows, proof=None):
    require(method in FLOW and type(rows) is list and 0 < len(rows) <= 367
            and all(type(r) is str and r.isascii() and len(r) <= 112 for r in rows), "row limits")
    if method == CANCEL:
        return scan(rows, proof)
    require(len(rows) == 2 and not proof, "control count")
    if method == IMPORT:
        p = inspect_probe("import", rows[0])
        back = BACK.fullmatch(rows[1])
        require(back and int(p[3]) <= int(back[1]), "import chronology")
        return p[4] == "complete"
    a, b = map(COPIED.fullmatch, rows)
    require(a and b and (a[1], b[1]) == ("1", "2")
            and int(a[2]) <= int(a[3]) <= int(b[2]) <= int(b[3]), "save ordering")
    return True


def validate(lane, journals, proof):
    required = set(ids(lane)) & set(FLOW)
    require(type(journals) is dict and set(journals) == required, "missing method journal")
    for method in sorted(required):
        require(check_rows(method, journals[method], proof if method == CANCEL else None),
                "incomplete or unresolved observation")


def mirror(log, method, lane):
    """Corroboration only. Do not reorder, deduplicate or replace missing activities."""
    result = []
    for line in log.splitlines():
        if "MK9D[" not in line:
            continue
        require(line.count("MK9D[") == 1, "ambiguous journal mirror")
        marker = line[line.index("MK9D["):].rstrip()
        match = re.fullmatch(r"MK9D\[([^\[\]\r\n]{1,112})\]", marker)
        require(match and match[1].split(" ")[0] in {FLOW[m] for m in ids(lane) if m in FLOW}, "malformed mirror")
        if match[1].startswith(FLOW[method] + " "):
            result.append(match[1])
    return result


def examine(lane, payloads, proof, log):
    """Do not lose a method's diagnostics when another case failed or timed out."""
    passed = {}
    required = set(ids(lane)) & set(FLOW)
    require(set(payloads) <= required, "unexpected capture")
    for method in sorted(required):
        stage = "activities"
        flow = FLOW[method]
        print("MK9 source", lane, flow, "method activities")
        try:
            require(method in payloads, "missing activities")
            source = payloads[method]
            stage = "envelope"
            if isinstance(source, dict) and "testRuns" in source:
                print("MK9 native run activities", len(comparison.native_activities(source, method)))
            ordered = comparison.ordered(source, method, "both")
            rows = [v[5:-1] for v in ordered if v.startswith("MK9A[")]
            marks = [v[5:-1] for v in ordered if v.startswith("MK7A[")]
            stage = "binding"
            require(rows, "missing method observations")
            if method == CANCEL:
                require(marks and ordered[0] == "MK7A[" + marks[0] + "]"
                        and comparison.BEGIN.fullmatch(marks[0])
                        and rows[0] == "cancel open " + comparison.BEGIN.fullmatch(marks[0])[1],
                        "missing or conflicting method opening")
                if proof:
                    require(proof == marks, "method receipt mismatch")
                    # Discover, trial ledger through fresh, decision through Done,
                    # action row, end row, then return to the application.
                    pattern = "7" + "9" * (len(rows)-2) + "7" * 7 + "997"
                    require("".join(v[2] for v in ordered) == pattern, "interleaved method conflict")
                else:
                    require(not any(comparison.DONE.fullmatch(v) for v in marks),
                            "unverified completed interaction")
            else:
                require(not marks, "unexpected interaction in control")
            stage = "mirror"
            remaining = iter(rows)
            require(all(r in remaining for r in mirror(log, method, lane)), "mirror conflict")
            stage = "contract"
            complete = check_rows(method, rows, proof if method == CANCEL else None)
            print("MK9 journal", lane, flow, "complete" if complete else "unresolved or partial")
            if complete:
                passed[method] = rows
        except Invalid as error:
            # Only fixed reasons from the allowlisted reader are emitted.
            print("MK9 invalid", lane, flow, stage, str(error))
            if stage != "activities":
                text = json.dumps(payloads[method])
                print("MK9 envelope counts", "activity", text.count("MK9A["),
                      "titles", text.count('"title":'), "names", text.count('"name":'),
                      "children", text.count('"childActivities":'),
                      "runs", text.count('"testRuns":'), "identifiers", text.count('"testIdentifier":'),
                      "title-at-start", text.count('"title": "MK9A['),
                      "name-at-start", text.count('"name": "MK9A['))
            try:
                print("MK9 diagnostic mirror only", lane, flow)
                check_rows(method, mirror(log, method, lane))
            except Invalid:
                print("MK9 mirror incomplete", lane, flow)
    require(set(passed) == required, "missing validated journal")
    return passed
