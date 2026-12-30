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
