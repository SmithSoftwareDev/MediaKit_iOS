"""Synthetic CI14 protocol tests. No images, XCTest execution or workflow events."""
import contextlib
import io
import unittest

from inventory import Invalid
import performance as perf
import test_visual as t
import visual
import visual_evidence as ev


def replace(row, index, item):
    parts = row.split(" ")
    parts[index] = str(item)
    return " ".join(parts)


class Performance(unittest.TestCase):
    def test_expired_complete_frame_and_interrupted_tail(self):
        # Both admissible extremes for a presenter between reference verification and app request.
        stamps = [(638107, 641872, 644240), (644594, 646478, 649039),
                  (649399, 656535, 660178), (660535, 689427, 692788)]
        code = "none multiple wrapperBlocked buttonHit bound unpaired unpaired uncalibrated clear"
        samples = [f"frame {i} {a} {b} {c} {int(i>1)} {code}"
                   for i, (a, b, c) in enumerate(stamps, 1)]
        for start in (620766, 626618):
            rows = t.rows(1)[:2]+["calibrated 0", "baseline", "present "+str(start),
                                 "survey 635577 none multiple"]+samples
            with self.assertRaisesRegex(Invalid, "presentation expired"):
                ev.frames(t.MODES[1], rows+["stop timing"])
            with self.assertRaisesRegex(Invalid, "incomplete observation"):
                ev.frames(t.MODES[1], rows[:-1]+["stop timing"])
        with self.assertRaisesRegex(Invalid, "continuity gap"):
            perf.lifecycle(t.MODES[1], [[1, 626618, "request"], [1, 630504, "settled"]],
                           [630505, 704611, 6760, 317])

    def test_disjoint_failure_categories(self):
        for stamps, why in [("3400 3300 3401", "reversed capture clock"),
                            ("3500 3600 3599", "reversed capture clock"),
                            ("3500 3800 61000", "presentation expired"),
                            ("3500 3800 8801", "verification expired"),
                            ("3500 7300 11501", "frame expired")]:
            rows = t.rows()
            rows[-2] = rows[-2].replace("3500 3800 3900", stamps)
            with self.assertRaisesRegex(Invalid, why):
                t.verdict(rows, beacon=[2300, 14000, 200, 70])
        for gap, why in [(10000, None), (10001, "pair interval expired")]:
            rows = t.rows()
            rows[-2] = rows[-2].replace("3500 3800 3900", f"12700 {2800+gap} 13000")
            if why:
                with self.assertRaisesRegex(Invalid, why):
                    t.verdict(rows, beacon=[2300, 14000, 200, 70])
            else:
                self.assertEqual(t.verdict(rows, beacon=[2300, 14000, 200, 70])[0], "symbolHint")

    def test_partial_and_expired_reference_never_proves_calibration(self):
        ok = " foreground clear portrait valid ready"
        data = t.with_scope(t.rows())[:2] + [
            "portrait request 274169", "portrait returned 274535",
            "scope launch 1 282786 282852 foreground clear portrait valid wait",
            "scope launch 2 283104 283185"+ok, "handoff 283185",
            "scope refBefore 1 284431 284460"+ok, "scope refAfter 1 284636 284654"+ok,
            "scope refVerify 1 362089 362664"+ok, "stop timing"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ev.calibration(t.MODES[0], data, emit=True), [])
        self.assertIn("reference expired", out.getvalue())
        with self.assertRaisesRegex(Invalid, "reference expired"):
            ev.calibration(t.MODES[0], data[:-1]+["calibrated 1", "baseline", "present 363000"])

    def test_slow_operations_are_distinct_even_on_stop(self):
        core = t.with_scope(t.rows())[:10]+["stop timing"]
        for field, who, key in [(11, "anchors.lookup", "vision"), (6, "anchors.verify", "anchors")]:
            values = t.metrics()[0].split()
            values[2], values[5], values[20] = "0", "79000", who
            values[field] = "77000"
            if field == 6:
                values[21] = "77000"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertFalse(perf.receipt(t.MODES[0], core, [" ".join(values), "journal 10 10 1"], emit=True))
            self.assertIn(key+"=77000", buf.getvalue())
            self.assertNotIn("observation only", buf.getvalue())

    def test_both_modes_bind_only_complete_ordered_receipts(self):
        for i, mode in enumerate(t.MODES):
            p = t.record(i)
            visual.validate(p, mode, t.SCOPE, "a"*64)
            suffix = t.metrics()
            for j, item in enumerate(suffix):
                for bad in [suffix[:j]+suffix[j+1:], suffix[:j]+[item]+suffix[j:],
                            suffix[:j]+[item+" junk"]+suffix[j+1:], suffix[::-1]]:
                    with self.assertRaises(Invalid):
                        visual.validate({**p, "costs": bad}, mode, t.SCOPE, "a"*64)
            with self.assertRaises(Invalid):
                visual.validate({**p, "costs": []}, mode, t.SCOPE, "a"*64)

    def test_conflicting_profile_or_unsafe_text_is_rejected(self):
        for idx, col, value in [(0, 2, 0), (0, 3, 291), (0, 4, 200), (0, 5, 699), (0, 25, "other"),
                                (1, 25, "diagonal"), (2, 4, 2499), (2, 22, 0), (3, 1, "sample2"),
                                (3, 6, 1), (3, 19, 0), (3, 20, "PRIVATE"), (4, 21, 22),
                                (4, 22, 2), (4, 23, 1), (4, 24, 0), (4, 25, "PRIVATE"), (4, 26, 41), (4, 19, 3),
                                (5, 1, 0), (5, 2, 200), (5, 3, 342)]:
            metrics = t.metrics()
            metrics[idx] = replace(metrics[idx], col, value)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), self.assertRaises(Invalid, msg=(idx, col)):
                perf.receipt(t.MODES[0], t.with_scope(t.rows()), metrics, emit=True)
            self.assertNotIn("PRIVATE", buf.getvalue())

    def test_maximum_gap_delayed_or_incomplete(self):
        mode, app = t.MODES[0], t.trace()
        for ticks, detail, why in [
                ([2300, 5000, 180, 18], [], "incomplete continuity"),
                ([2300, 5000, 180, 18], [2300, 2380, 2350], "continuity reversed"),
                ([2300, 5000, 180, 18], [2300, True, 2350], "incomplete continuity"),
                ([4201, 6901, 180, 18], [4201, 4201, 4370], "continuity delayed"),
                ([2300, 5000, 2001, 5], [2300, 2301, 4299], "continuity gap"),
                ([2300, 9000, 100, 8], [2300, 2301, 2398], "conflicting continuity")]:
            with self.assertRaisesRegex(Invalid, why):
                perf.continuity(mode, app, ticks, detail)
        for cut in [[2300, 2300, 4290], [2300, 4150, 4299], [2300, 2301, 2455]]:
            perf.continuity(mode, app, [2300, 5000, 2000, 5], cut)

    def test_multiple_save_matches_cannot_be_disambiguated_by_a_single_hit(self):
        for suffix in ["2 0 1", "1 1 1", "0 2 0"]:
            code = t.CODE.replace("none literal", "none multiple").replace("aligned", "unpaired")
            rows = t.with_scope(t.rows(code=code))
            metrics = t.metrics()
            for k in (3, 4):
                metrics[k] = metrics[k].replace("1 0 1 diagonal", suffix+" diagonal")
            self.assertTrue(perf.receipt(t.MODES[0], rows, metrics))
            with self.assertRaisesRegex(Invalid, "missing registered Save reference"):
                visual.validate({**t.record(0), "costs": metrics, "rows": rows}, t.MODES[0], t.SCOPE, "a"*64)

    def test_unqualified_symbol_can_only_report_no_literal(self):
        data = t.rows(code=t.CODE.replace("diagonal", "uncalibrated"))
        data[2] = "calibrated 0"
        self.assertEqual(t.verdict(data), ["noLiteral", "wrapperBlocked", "none", "uncalibrated"])
        metrics = t.metrics()
        metrics[0] = metrics[0].replace("diagonal", "lowContrast")
        with self.assertRaisesRegex(Invalid, "conflicting metrics"):
            perf.receipt(t.MODES[0], t.with_scope(data), metrics)

    def test_metric_suffix_bound_to_method_and_uninterrupted(self):
        mode = t.MODES[0]
        for fault in ("none", "order", "foreign", "mode", "repeated"):
            payload = t.payload()
            events = payload["testRuns"][0]["activities"]
            events.extend({"title": f"MK14A[{mode} {row}]"} for row in t.metrics())
            if fault == "order":
                events[-7], events[-6] = events[-6], events[-7]
            if fault == "foreign":
                events.append({"title": "MK13A[swiftVisual portrait request 1]"})
            if fault == "mode":
                events[-2]["title"] = events[-2]["title"].replace(mode, t.MODES[1])
            if fault == "repeated":
                events.append(events[-1])
            def check():
                tail = []
                with contextlib.redirect_stdout(io.StringIO()):
                    raw = ev.journal(mode, payload, costs=tail)
                return perf.receipt(mode, raw, tail)
            if fault == "none":
                self.assertTrue(check())
            else:
                with self.assertRaises(Invalid):
                    check()


class TimingBoundaries(unittest.TestCase):
    def test_reference_peak_and_total_share_both_intervals(self):
        # Five early calls and one verify call, with 10 ms available on each side.
        for peak, valid in [(10, True), (9, False), (4, False)]:
            with self.subTest(peak=peak):
                costs = t.metrics()
                row = costs[0].split()
                row[6], row[20], row[21] = "20", "anchors.verify", str(peak)
                costs[0] = " ".join(row)
                args = t.MODES[0], t.with_scope(t.rows()), costs
                if valid:
                    self.assertTrue(perf.receipt(*args))
                else:
                    with self.assertRaisesRegex(Invalid, "conflicting metrics"):
                        perf.receipt(*args)

    def test_reference_verification_limits_and_first_maximum(self):
        for peak in (8509, 8507, 8511):
            self.assertEqual(perf.reference_bounds(8534, "anchors.verify", peak, 27, 8511),
                             (peak, peak))
        for peak in (8506, 1500, 8512):
            with self.assertRaisesRegex(Invalid, "conflicting metrics"):
                perf.reference_bounds(8534, "anchors.verify", peak, 27, 8511)
        # A peak reached early allows ties later, including a zero-ms tie.
        self.assertEqual(perf.reference_bounds(0, "anchors.lookup", 0, 0, 0), (0, 0))
        self.assertEqual(perf.reference_bounds(12, "anchors.lookup", 8, 10, 10), (2, 4))
        self.assertEqual(perf.reference_bounds(6, "anchors.lookup", 1, 5, 1), (1, 1))
        with self.assertRaisesRegex(Invalid, "conflicting metrics"):
            perf.reference_bounds(6, "anchors.exists", 1, 5, 1)

    def test_reference_windows_cannot_lend_time_to_other_work(self):
        # 17 ms with a 7 ms early peak forces 10 early and 7 late. Mapping
        # fits in 20 + 270 ms. Scope has 30 stamped ms plus 90 + 270 + 3 ms.
        # With both ends full, only two middle writes of at most 6 ms fit.
        for query, total, peak, column, limit in [
                ("lookup", 17, 7, 9, 290), ("lookup", 17, 7, 7, 393),
                ("verify", 20, 10, 26, 12)]:
            with self.subTest(column=column):
                costs = t.metrics()
                row = costs[0].split()
                row[6], row[20], row[21] = str(total), "anchors."+query, str(peak)
                row[column] = str(limit)
                costs[0] = " ".join(row)
                args = t.MODES[0], t.with_scope(t.rows()), costs
                self.assertTrue(perf.receipt(*args))
                costs[0] = replace(costs[0], column, limit+1)
                with self.assertRaisesRegex(Invalid, "conflicting metrics"):
                    perf.receipt(*args)

    def test_equal_duration_reassignment_cannot_change_the_bottleneck(self):
        # Same frame duration, same total work and valid names. Field access is
        # before acquisition, so it cannot absorb 650 ms from after the shot.
        for index, mode in enumerate(t.MODES):
            proof = t.record(index)
            proof["rows"][-2] = proof["rows"][-2].replace("3500 3800 3900", "3500 3635 4329")
            proof["costs"][4] = ("cost sample2 1 3500 3635 4329 0 36 80 0 3 650 10 0 0 "
                                  "19 19 5 7 28 cancel.buttons 5 1 0 1 diagonal 0")
            visual.validate(proof, mode, t.SCOPE, "a"*64)
            row = proof["costs"][4].split()
            row[11], row[17], row[20], row[21] = "0", "655", "field.count", "655"
            proof["costs"][4] = " ".join(row)
            with self.assertRaisesRegex(Invalid, "conflicting metrics"):
                visual.validate(proof, mode, t.SCOPE, "a"*64)

    def test_nonzero_query_totals_require_a_possible_peak(self):
        metrics = t.metrics()
        metrics[4] = replace(metrics[4], 15, 1)
        with self.assertRaisesRegex(Invalid, "conflicting metrics"):
            perf.receipt(t.MODES[0], t.with_scope(t.rows()), metrics)

    def test_anchor_must_belong_to_its_own_phase(self):
        for i, wrong in [(0, "anchors.open"), (1, "anchors.verify"), (2, "anchors.ready")]:
            metrics = t.metrics()
            metrics[i] = replace(metrics[i], 20, wrong)
            with self.assertRaisesRegex(Invalid, "conflicting metrics"):
                perf.receipt(t.MODES[0], t.with_scope(t.rows()), metrics)

    def test_reference_cannot_omit_recorded_scope_time_or_misplace_anchor_work(self):
        for col, value in [(7, 29), (6, 11)]:
            metrics = t.metrics()
            metrics[0] = replace(metrics[0], col, value)
            if col == 6:
                metrics[0] = replace(replace(metrics[0], 20, "anchors.verify"), 21, value)
            with self.assertRaisesRegex(Invalid, "conflicting metrics"):
                perf.receipt(t.MODES[0], t.with_scope(t.rows()), metrics)

    def test_shot_partitions_and_phase_boundaries(self):
        # Test equality and a one-millisecond excess. Overall elapsed time
        # alone allows every excess below.
        for i, part, budget, query in [
                (0, "screenshot", 90, None), (0, "vision", 270, None),
                (1, "anchors", 50, "anchors.ready"), (2, "anchors", 1500, "anchors.wait"),
                (3, "cancel", 200, "cancel.hit"), (3, "save", 200, "save.hit"),
                (3, "field", 200, "field.count"), (3, "blockers", 100, "blockers.keyboard"),
                (3, "mapping", 100, None), (3, "vision", 100, None)]:
            for delta in (0, 1):
                with self.subTest(part=part, phase=i, delta=delta):
                    metrics = t.metrics()
                    row = metrics[i].split()
                    row[6 + perf.PARTS.index(part)] = str(budget+delta)
                    if query:
                        row[20:22] = [query, str(budget+delta)]
                    metrics[i] = " ".join(row)
                    args = t.MODES[0], t.with_scope(t.rows()), metrics
                    if delta:
                        with self.assertRaisesRegex(Invalid, "conflicting metrics"):
                            perf.receipt(*args)
                    else:
                        self.assertTrue(perf.receipt(*args))

    def test_missing_shot_is_not_a_reversed_clock(self):
        for shot, reason in [(0, "incomplete metrics"), (3499, "reversed metric clock")]:
            metrics = t.metrics()
            metrics[4] = replace(metrics[4], 4, shot)
            with self.assertRaisesRegex(Invalid, reason):
                perf.receipt(t.MODES[0], t.with_scope(t.rows()), metrics)

    def test_one_tick_cannot_establish_a_gap_or_clock_reversal(self):
        for i, mode in enumerate(t.MODES):
            tick = [2300, 2300, 0, 1]
            with self.assertRaisesRegex(Invalid, "incomplete continuity"):
                perf.continuity(mode, t.trace(i), tick, [0, 0, 0])
            with self.assertRaisesRegex(Invalid, "incomplete continuity"):
                perf.lifecycle(mode, t.trace(i), tick)

    def test_inconsistent_derived_gap_is_distinct_from_reversed_stamps(self):
        for part, reason in [([2300, 2302, 2481], "conflicting continuity"),
                             ([4900, 4902, 4930], "conflicting continuity"),
                             ([2300, 2320, 2319], "continuity reversed")]:
            with self.assertRaisesRegex(Invalid, reason):
                perf.continuity(t.MODES[0], t.trace(), t.CLOCK, part)
