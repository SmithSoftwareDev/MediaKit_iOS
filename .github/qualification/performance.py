"""Read only bounded, method-local CI14 metrics. These never authorize an observation."""
import re

from inventory import require

# Order matches CaptureCost.Part. Durations are monotonic wall time, not CPU samples.
PARTS = "anchors scope screenshot mapping setup vision reduce gray symbol cancel save field blockers".split()
QUERIES = {
    "anchors": "lookup exists first last icon verify proceed continue baseline ready open wait",
    "cancel": "buttonQuery wrapperQuery buttons wrappers first exists label id enabled hit frame",
    "save": "buttonQuery wrapperQuery buttons wrappers first exists label id enabled hit frame",
    "field": "query count first exists value frame",
    "blockers": "query keyboard frame open discard",
}
PEAKS = {part+"."+name for part, names in QUERIES.items() for name in names.split()}
STAGES = ["ref", "baseline", "survey"] + ["sample"+str(i) for i in range(1, 9)]
LIMIT = len(STAGES) + 1
REASONS = ("incomplete metrics", "conflicting metrics", "reversed metric clock", "reference expired",
           "capture expired", "duplicate capture clock", "reversed capture clock", "presentation expired",
           "incomplete observation", "frame expired", "verification expired", "pair interval expired",
           "incomplete continuity", "continuity gap", "continuity delayed", "continuity reversed",
           "conflicting continuity", "continuity coverage", "unexpected lifecycle", "unstable observation")


def receipt(mode, core, rows, *, emit=False):
    """One ordered suffix after the original activities. Partial sections can describe a stop only."""
    require(type(rows) is list and 1 <= len(rows) <= LIMIT and
            all(type(r) is str and r.isascii() and len(r) <= 240 for r in rows), "incomplete metrics")
    footer = re.fullmatch(r"journal (\d{1,2}) (\d{1,7}) (\d{1,7})", rows[-1], re.ASCII)
    require(footer, "incomplete metrics")
    n, total, peak = map(int, footer.groups())
    require(n == len(core)-1 and 0 <= peak <= total <= n*peak, "conflicting metrics")
    if emit:
        print("MK14", mode, "journal writes ms peak", n, total, peak)

    stopped = core[-1].startswith("stop ")
    frames = [r.split() for r in core if r.startswith("frame ")]
    calibrated = [r for r in core if r in ("calibrated 0", "calibrated 1")]
    presents = [r for r in core if r.startswith("present ")]
    surveys = [r.split() for r in core if r.startswith("survey ")]
    completed = len(calibrated) + core.count("baseline") + len(surveys) + len(frames)
    partial = len(rows)-1 == completed+1
    require(len(rows)-1 == completed or (partial and stopped), "incomplete metrics")
    require(stopped or (len(calibrated) == len(presents) == len(surveys) == 1 and
            core.count("baseline") == 1 and core[-1] == "end "+str(len(frames))), "incomplete metrics")
    last = recorded = 0
    for i, row in enumerate(rows[:-1]):
        items = row.split(" ")
        require(len(items) == 27 and items[:2] == ["cost", STAGES[i]] and
                all(re.fullmatch(r"0|[1-9]\d{0,14}", items[k], re.ASCII)
                    for k in [*range(2, 20), *range(21, 25), 26]), "incomplete metrics")
        stage = items[1]
        ok, start, shot, end = map(int, items[2:6])
        spans = dict(zip(PARTS, map(int, items[6:19])))
        calls, name, longest = int(items[19]), items[20], int(items[21])
        exact, related, aligned = map(int, items[22:25])
        hint, journal = items[25], int(items[26])
        recorded += journal
        require(ok == int(i < completed) and (ok or i == len(rows)-2), "conflicting metrics")
        require(last <= start <= end and (start <= shot <= end or (not ok and not shot)),
                "reversed metric clock")
        last = end
        require(sum(spans.values()) + journal <= end-start and recorded <= total and aligned <= exact and exact+related <= 256 and
                hint in ("skipped", "noRegion", "invalidRegion", "diagonal", "lowContrast", "other"), "conflicting metrics")
        if calls:
            require(calls <= 40 and name in PEAKS and longest <= spans[name.split(".")[0]],
                    "conflicting metrics")
        else:
            require(not ok and name == "none" and longest == 0, "conflicting metrics")
        require(not ok or (hint != "skipped" and shot > 0 and
                spans["screenshot"] <= shot-start and sum(spans[p] for p in
                ("setup", "vision", "reduce", "gray", "symbol")) <= end-shot), "conflicting metrics")
        if hint in ("noRegion", "invalidRegion"):
            require(spans["gray"] == spans["symbol"] == 0, "conflicting metrics")
        if emit:
            print("MK14", mode, "cost", stage, "complete", ok, "ms", start, shot, end,
                  *(f"{part}={value}" for part, value in spans.items()), f"journal={journal}")
            print("MK14", mode, stage, "queries peak ms", calls, name, longest,
                  "save exact related aligned", exact, related, aligned, "mark", hint)
        require(spans["screenshot"] <= 3000, "capture expired")
        if not ok:
            continue
        if i < 3:
            require(calls == (6, 4, 2)[i] and name.startswith("anchors.")
                    and not any(spans[p] for p in PARTS[9:]),
                    "conflicting metrics")
        else:
            require(13 <= calls <= 33 and not name.startswith("anchors.") and not spans["anchors"],
                    "conflicting metrics")
        quality = ("multiple" if exact+related > 1 else "literal" if exact else
                   "uncertain" if related else "none")
        if i == 0:
            require("handoff "+str(start) in core and len(calibrated) == 1 and
                    calibrated[0] == "calibrated "+str(int(hint == "diagonal"))
                    and quality == "literal" and not aligned, "conflicting metrics")
            before, after, verify = [next((r.split() for r in core if r.startswith("scope "+key+" ")), [])
                                     for key in ("refBefore", "refAfter", "refVerify")]
            require(all(len(x) == 10 for x in (before, after, verify)) and
                    int(before[4]) <= shot <= int(after[3]) <= int(verify[4]) <= end, "conflicting metrics")
            require(end-shot < 15000, "reference expired")
        elif i == 1:
            require(hint == "noRegion" and not aligned, "conflicting metrics")
        elif i == 2:
            require(presents == ["present "+str(start)] and len(surveys) == 1 and len(surveys[0]) == 4
                    and surveys[0][1] == str(shot) and surveys[0][3] == quality
                    and hint == "noRegion" and not aligned, "conflicting metrics")
        else:
            require(i-3 < len(frames), "incomplete metrics")
            frame = frames[i-3]
            require(len(frame) == 15 and frame[1:5] == list(map(str, [i-2, start, shot, end]))
                    and frame[7] == quality, "conflicting metrics")
            require(quality != "literal" or (frame[12] == "aligned") == (aligned == 1),
                    "conflicting metrics")
            if calibrated == ["calibrated 0"]:
                require(hint == "noRegion" and frame[13] == "uncalibrated", "conflicting metrics")
            else:
                mark = "unlocated" if hint in ("noRegion", "invalidRegion") else hint
                require(frame[13] == mark, "conflicting metrics")
    return not stopped


def continuity(mode, app, tick, partition, *, emit=False):
    """Inspect the maximum gap independently even if the frame timeline failed."""
    require(type(tick) is list and len(tick) == 4 and type(partition) is list and len(partition) == 3
            and all(type(x) is int and 0 <= x < 10**15 for x in tick+partition), "incomplete continuity")
    first, last, gap, count = tick
    begin, written, cycle = partition
    require(first <= begin <= written <= cycle <= begin+gap <= last, "continuity reversed")
    require(2 <= count <= 730 and gap > 0 and 100*(count-1) <= last-first <= min(105000, (count-1)*gap),
            "conflicting continuity")
    if emit:
        print("MK14", mode, "max gap start end write between check ms",
              begin, begin+gap, written-begin, cycle-written, begin+gap-cycle)
    require(gap <= 2000, "continuity gap")
    lifecycle(mode, app, tick)


def lifecycle(mode, app, tick):
    timeline = ["request"] + (["bound"] if mode == "swiftVisual" else []) + ["settled"]
    require(type(app) is list and all(type(i) is list and len(i) == 3 and type(i[0]) is int
            and i[0] == 1 and type(i[1]) is int and i[1] >= 0 and type(i[2]) is str for i in app)
            and [i[2] for i in app] == timeline
            and all(a[1] <= b[1] for a, b in zip(app, app[1:])), "unexpected lifecycle")
    require(type(tick) is list and len(tick) == 4 and all(type(x) is int for x in tick),
            "incomplete continuity")
    first, last, gap, count = tick
    require(app[-1][1] <= first <= last, "continuity reversed")
    require(first-app[-1][1] <= 2000, "continuity delayed")
    require(0 < gap <= 2000, "continuity gap")
    require(2 <= count <= 730 and 100*(count-1) <= last-first <= min(105000, (count-1)*gap)
            and last-first >= gap, "conflicting continuity")
