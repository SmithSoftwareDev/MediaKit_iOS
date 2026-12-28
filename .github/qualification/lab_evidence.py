"""Independent CI10 XCTest, UI interaction and application evidence contracts."""
from collections import Counter
import json
import re

import comparison
import sessions
from inventory import require

METHODS = {
    "swiftCancel": "testSwiftCancel", "kitCancel": "testUIKitCancel",
    "swiftSaves": "testSwiftSaves", "kitSaves": "testUIKitSaves",
}
PREFIX = "PickerLabUITests/PickerLabUITests/"
EVENT = re.compile(r"MK10A\[([a-zA-Z]+) ([012]) ([0-9]{1,15}) "
                   r"(open|schema|present|profile [012]{5}[01]{5}|tap (?:cancel|root|folder) [012]{5}[01]{5}"
                   r"|sent|retained|discarded|end)\]")
SIGNAL = re.compile(r"([a-zA-Z]+) ([12]) ([0-9]{1,15}) "
                    r"(request|bound|settled|delegateSave|delegateCancel|completionSave|completionCancel|"
                    r"clear|gone|discard|invalid)(?: MediaKit-([A-F0-9-]{36}))?")


def method(mode):
    return PREFIX + METHODS[mode]


def schema_shape(payload):
    text = json.dumps(payload)
    print("MK10 shape", *(k + "=" + str(text.count('"' + k + '":')) for k in
                          ("testRuns", "testIdentifier", "activities", "childActivities", "title", "name")),
          "markers", text.count("MK10A["), "v9", text.count("MK9A["))
    # Only key classes, never arbitrary keys, titles, attachments or test data.
    paths = Counter()

    def observe(value, path):
        if len(path) > 32:
            return
        if type(value) is dict:
            for k, v in value.items():
                key = k if k in ("testRuns", "activities", "childActivities", "title", "name") else "?"
                observe(v, path + (key,))
        elif type(value) is list:
            for v in value:
                observe(v, path + ("[]",))
        elif type(value) is str and value.startswith(("MK7A[", "MK9A[", "MK10A[")):
            paths[".".join(path)] += 1
    observe(payload, ())
    print("MK10 observed marker paths", paths.most_common(6))


def events(mode, payload):
    """A nested activity with known parent is the on-runner calibration, even in failed tests."""
    schema_shape(payload)
    roots = comparison.native_activities(payload, method(mode))
    rows = []
    raw = json.dumps(payload)
    require("MK9A[" not in raw and "MK7A[" not in raw, "foreign protocol")

    def visit(nodes, parent="", depth=0):
        require(depth < 64 and type(nodes) is list, "invalid activity nesting")
        for node in nodes:
            require(type(node) is dict, "missing activity object")
            title = node.get("title", "")
            event = ""
            if type(title) is str and "MK10A[" in title:
                match = EVENT.fullmatch(title)
                require(match and match[1] == mode and len(rows) < 530, "invalid or excessive lab markers")
                event = match[4]
                require((parent == "open") == (event == "schema") and parent in ("", "open"),
                        "missing or misplaced calibration")
                rows.append((int(match[2]), int(match[3]), event))
            if "childActivities" in node:
                visit(node["childActivities"], event, depth + 1)
    visit(roots)
    require(len(rows) == raw.count("MK10A["), "unattributed lab marker")
    require(len(rows) >= 2 and [(i, e) for i, _, e in rows[:2]] == [(0, "open"), (0, "schema")],
            "unverified activity layout")
    require(all(a[1] <= b[1] for a, b in zip(rows, rows[1:])), "nonmonotonic UI events")
    print("MK10 nested schema confirmed", mode, "method activities", len(rows))
    for i in (1, 2):
        samples = [(ms, e[8:]) for j, ms, e in rows if i == j and e.startswith("profile ")]
        if samples:
            print("MK10 profiles", mode, i, "range", samples[0][0], samples[-1][0],
                  "counts", dict(Counter(v for _, v in samples)))
            opened = [ms for j, ms, e in rows if i == j and e == "present"]
            if len(opened) == 1:
                print("MK10 earliest completed sample with Save, ms from presenter marker",
                      next((ms-opened[0] for ms, v in samples if v[3] == "1"), "unobserved"))
    for i, ms, e in rows:
        if not e.startswith("profile "):
            print("MK10 UI", mode, i, ms, e)
    return rows


def signals(mode, data):
    require(0 < len(data) <= 4096, "trace length")
    rows, names = [], set()
    for line in data.decode("ascii").splitlines():
        match = SIGNAL.fullmatch(line)
        require(match and match[1] == mode, "foreign or malformed app event")
        event, name = match[4], match[5]
        require((name is not None) == (event == "request"), "request token placement")
        if name is not None:
            require(sessions.UUID.fullmatch(name) and name.lower() not in names, "invalid or repeated request")
            names.add(name.lower())
        rows.append((int(match[2]), int(match[3]), event))
        print("MK10 app", mode, *rows[-1])
    require(all(a[1] <= b[1] for a, b in zip(rows, rows[1:])), "nonmonotonic app events")
    return rows, names


def actionable(profile, saving):
    # Independent of the Swift implementation. No wrapper is a cancellation button.
    c, w, children, save, fields, c_hit, w_hit, save_hit, bound, clear = map(int, profile)
    return (c + w <= 1 and not children and save == fields == save_hit == bound == clear == 1
            and w_hit <= w and c_hit <= c and (saving or c == c_hit == 1))


def correlate(mode, rows, app):
    """Cross-process timestamps use systemUptime on one simulator. Silence is not a callback."""
    saving = mode.endswith("Saves")
    swift = mode.startswith("swift")
    total = 2 if saving else 1
    require(len(rows) >= 3 and rows[-1][0] == 0 and rows[-1][2] == "end"
            and [(i, e) for i, _, e in rows[:2]] == [(0, "open"), (0, "schema")],
            "missing UI calibration or end")
    for items in (rows, app):
        require(all(type(i) is int and type(ms) is int and ms >= 0 and type(e) is str
                    for i, ms, e in items)
                and all(a[1] <= b[1] for a, b in zip(items, items[1:])), "unexpected timeline")
    inner = rows[2:-1]
    for source in (inner, app):
        indices = [i for i, _, _ in source]
        require(sorted(set(indices)) == list(range(1, total+1)) and indices == sorted(indices),
                "missing or crossed operations")
    locations = set()
    for i in range(1, total+1):
        ui = [(key, ms) for n, ms, key in inner if n == i]
        trace = [(key, ms) for n, ms, key in app if n == i]
        labels = [k for k, _ in ui]
        profiles = [k[8:] for k in labels if k.startswith("profile ")]
        taps = [k for k in labels if k.startswith("tap ")]
        require(len(taps) == 1 and len(profiles) >= 2, "no verified interaction")
        tap, = taps
        _, location, profile = tap.split()
        locations.add(location)
        require(re.fullmatch("[012]{5}[01]{5}", profile)
                and (location in ("root", "folder") if saving else location == "cancel")
                and profiles[-2:] == [profile, profile] and actionable(profile, saving),
                "unmatched or ineligible action")
        expected = ["present"] + ["profile " + v for v in profiles] + [tap, "sent", "retained"]
        require(labels == expected + ([] if saving else ["discarded"]), "incomplete UI sequence")
        times = dict(ui)
        keys = [k for k, _ in trace]
        callback = ("completion" if swift else "delegate") + ("Save" if saving else "Cancel")
        optional = swift and not saving and callback not in keys
        main = ["request"] + (["bound"] if swift else []) + ["settled", "gone"]
        expected = main + (["clear"] if swift else []) + ([] if optional else [callback])
        require(Counter(keys) == Counter(expected + ([] if saving else ["discard"])),
                "missing, duplicate or unexpected lifecycle result")
        timeline = dict(trace)
        require([k for k in keys if k in main] == main
                and times["present"] <= timeline["request"] <= timeline["settled"] <= ui[len(profiles)-1][1]
                and times[tap] - times["present"] <= 90_000
                and times[tap] <= timeline["gone"] <= times["retained"]
                and all(times[tap] <= ms <= times["retained"] for k, ms in trace if k in ("clear", callback)),
                "inconsistent picker ownership or chronology")
        if not saving:
            require(times["retained"] <= timeline["discard"] <= times["discarded"], "discard chronology")
    require(len(locations) == 1, "save destination changed")
    return locations.pop()
