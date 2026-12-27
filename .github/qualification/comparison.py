"""Allowlisted UI observations. Never return a raw XCTest payload."""
import re

from inventory import require

ROLES = ("button", "wrapper", "child", "navigation", "toolbar", "sheet")
ROUTE = "(?:" + "|".join(ROLES) + ")"
PAIR = re.compile(
    r"MKPair i=[1-3] mode=(?:root|live) ms=[0-9]{1,7} active=[01] "
    r"b=[0-9]{1,3} w=[0-9]{1,3} c=[0-9]{1,3} n=[0-9]{1,3} t=[0-9]{1,3} s=[0-9]{1,3} "
    r"save=[0-9]{1,3} alerts=[0-9]{1,3} label=[01] id=[01] blocked=[01]"
    r"(?: hit=[01]{7} field=[01])?\b")
CHOSEN = re.compile(r"MKChosen i=[23] route=" + ROUTE + r"\b")
TIMING = re.compile(r"MK(?:Act|Done) ms=[0-9]{1,7}\b")
OTHER = re.compile(r"MKPair unavailable=root\b|MKMultiple role=(?:" + ROUTE + r"|field|save)\b")


def diagnostics(text):
    for pattern in (PAIR, CHOSEN, TIMING, OTHER):
        for marker in list(dict.fromkeys(pattern.findall(text)))[:12]:
            print(marker)


def parts(marker):
    return dict(token.split("=") for token in marker.split()[1:])


def validate(markers, route):
    # Keep only the two decisive comparisons. Also validate the serialized
    # receipt, so a missing observation cannot pass at aggregation time.
    require(route in ROLES and type(markers) is list and len(markers) == 7
            and all(type(m) is str for m in markers), "incomplete paired observations")
    require(all(PAIR.fullmatch(m) for m in markers[:4]) and CHOSEN.fullmatch(markers[4])
            and TIMING.fullmatch(markers[5]) and markers[5].startswith("MKAct ")
            and TIMING.fullmatch(markers[6]) and markers[6].startswith("MKDone "),
            "invalid comparison marker")
    first, live, second, current, chosen, act, done = map(parts, markers)
    require(chosen["route"] == route and current["i"] == chosen["i"]
            and int(current["i"]) == int(live["i"]) + 1, "inconsistent route selection")
    times = [int(m["ms"]) for m in (first, live, second, current, act, done)]
    require(times == sorted(times) and times[4] - times[0] <= 91000, "invalid interaction timing")
    for root, query in ((first, live), (second, current)):
        require(root["mode"] == "root" and "hit" not in root and query["mode"] == "live"
                and "hit" in query and root["i"] == query["i"], "missing root or live observation")
        require(all(m["active"] == "1" and m["blocked"] == m["alerts"] == "0"
                    for m in (root, query)), "blocked picker")
        require(all(query[k] in ("0", "1") and root[k] in ("0", query[k])
                    for k in (*"bwcnts", "save")), "conflicting hierarchy roles")
    require(all(live[k] == current[k] for k in live if k not in ("ms", "i")), "unstable direct query")
    hits = current["hit"]
    require((current["save"], current["field"], hits[-1]) in (("1", "0", "1"), ("0", "1", "0")),
            "missing document witness")
    require(all(flag == "0" or current[key] == "1" for key, flag in zip("bwcnts", hits))
            and hits[ROLES.index(route)] == "1", "unavailable cancellation target")
    require(current["b"] + current["c"] != "11" and current["c"] <= current["w"],
            "ambiguous cancellation roles")
    if current["b"] == "1" or current["w"] == "1":
        require(current["label"] == "1" or current["id"] == "1", "missing cancellation semantics")
    if current["b"] == "1":
        require(route == "button", "wrong button route")
    elif current["c"] == "1":
        require(route == "child", "wrong descendant route")
    elif hits[1] == "1":
        require(route == "wrapper", "wrong wrapper route")
    else:
        require(route in ("navigation", "toolbar", "sheet") and
                (route == "sheet" or current["n"] != current["t"]), "ambiguous gesture")
    return times


def extract(sources, route):
    # stdout and activities can repeat identical facts. Never assemble a
    # missing pair from fragments of different sources or hide disagreement.
    combined, complete = {}, []
    for text in sources:
        seen = {}
        for pattern in (PAIR, CHOSEN, TIMING):
            for marker in pattern.findall(text):
                fields = parts(marker)
                key = ((fields["i"], fields["mode"]) if pattern is PAIR else marker.split()[0])
                require(combined.setdefault(key, marker) == marker, "contradictory comparison")
                seen[key] = marker
        if "MKChosen" not in seen:
            continue
        last = int(parts(seen["MKChosen"])["i"])
        keys = [(str(i), mode) for i in (last - 1, last) for mode in ("root", "live")]
        keys += ["MKChosen", "MKAct", "MKDone"]
        if all(k in seen for k in keys):
            complete.append([seen[k] for k in keys])
    require(complete, "no complete cancellation comparison")
    validate(complete[0], route)
    return complete[0]
