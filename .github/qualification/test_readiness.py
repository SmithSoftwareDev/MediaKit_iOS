"""Synthetic CI12 contracts only. No native execution or interaction credit."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inventory import Invalid
import test_visual as t
import visual
import visual_evidence as ev

MODE = t.MODES[0]
CLEAR = "foreground clear portrait valid"
UNKNOWN = "foreground clear unknown valid"
FULL = t.with_scope(t.rows())


def probe(i, facts, result):
    start = (i - 1) * 250
    return f"scope launch {i} {start} {start + 10} {facts} {result}"


class Readiness(unittest.TestCase):
    def reject(self, data):
        with self.assertRaises(Invalid):
            ev.outcome(MODE, data, t.trace(), t.CLOCK)

    def stopped(self, data, site):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            self.assertEqual(ev.calibration(MODE, data, emit=True), [])
        self.assertIn("precalibration " + site + " ", stream.getvalue())
        self.assertIn("timeline unavailable", stream.getvalue())
        self.reject(data)
        self.reject(data + FULL[7:])
        return stream.getvalue()

    def test_all_reference_sites_each_predicate_and_combined_failures(self):
        for i, site in enumerate(ev.REFERENCE, 4):
            for failure in ("pending clear portrait unavailable", "foreground alert portrait valid",
                            UNKNOWN, "foreground clear landscape valid", "foreground clear portrait changed",
                            "foreground clear portrait invalid", "changed alert unknown unavailable",
                            "stopped unchecked unknown unavailable"):
                failed = FULL[i].replace(CLEAR+" ready", failure+" reject")
                actual = self.stopped(FULL[:i]+[failed, "stop scope"], site)
                self.assertIn(failure, actual)
                self.reject(FULL[:i]+[failed.replace("reject", "ready")]+FULL[i+1:])

    def test_startup_transitions_require_two_new_clear_observations(self):
        for pending in ("pending clear portrait unavailable", "changed clear portrait unavailable", UNKNOWN):
            pre = [probe(1, pending, "wait"), probe(2, CLEAR, "wait"), probe(3, CLEAR, "ready")]
            rest = [row.replace("300 310", "600 610").replace("420 430", "620 630") for row in FULL[4:]]
            good = FULL[:2]+pre+rest
            self.assertEqual(ev.outcome(MODE, good, t.trace(), t.CLOCK)[0], "symbolHint")
            self.reject(FULL[:2]+[pre[0], probe(2, CLEAR, "ready")]+rest)
            self.reject(FULL[:2]+[probe(1, CLEAR, "wait"), probe(2, pending, "wait"), pre[-1]]+rest)

    def test_only_startup_may_recover(self):
        for i in range(4, 7):
            row = FULL[i].replace(CLEAR+" ready", UNKNOWN+" wait")
            self.reject(FULL[:i]+[row]+FULL[i:])

    def test_alert_or_definite_conflict_cannot_wait(self):
        for bad in ("foreground alert portrait valid", "changed alert unknown unavailable",
                    "foreground clear inverted valid", "foreground clear flat valid",
                    "foreground clear other valid", "foreground clear landscape valid",
                    "foreground clear portrait invalid", "stopped unchecked portrait unavailable"):
            self.stopped(FULL[:2]+[probe(1, bad, "reject"), "stop scope"], "launch")
            self.reject(FULL[:2]+[probe(1, bad, "wait")]+FULL[3:])

    def test_geometry_change_and_orientation_reversal_are_fatal(self):
        for facts in ("foreground clear portrait changed", "foreground clear landscape valid"):
            self.stopped(FULL[:3]+[probe(2, facts, "reject"), "stop scope"], "launch")
            self.reject(FULL[:3]+[probe(2, facts, "ready")]+FULL[4:])

    def test_deadline_in_query_and_between_polls(self):
        data = FULL[:3]+["scope launch 2 400 8010 "+CLEAR+" deadline", "stop scope"]
        self.stopped(data, "launch")
        self.stopped(FULL[:3]+["expired 8010", "stop scope"], "launch")
        self.reject(FULL[:3]+["expired 8009", "stop scope"])
        self.reject(FULL[:3]+["scope launch 2 400 8010 "+CLEAR+" ready"]+FULL[4:])
        self.reject(FULL[:3]+["scope launch 2 8010 8020 "+CLEAR+" deadline", "stop scope"])

    def test_attempt_limit_cannot_be_exceeded(self):
        waiting = [probe(i, UNKNOWN, "wait") for i in range(1, 10)]
        self.stopped(FULL[:2]+waiting+[probe(10, UNKNOWN, "limit"), "stop scope"], "launch")
        self.reject(FULL[:2]+waiting+[probe(10, UNKNOWN, "wait"), probe(11, CLEAR, "ready")]+FULL[4:])

    def test_forged_scope_or_reference_clock(self):
        for i, old, bad in [(2, "10 20", "20 10"), (3, "270 280", "219 280"),
                            (4, "300 310", "279 310"), (5, "420 430", "420 15419"),
                            (6, "700 710", "700 15420"), (6, "700 710", "700 1001")]:
            self.reject(FULL[:i]+[FULL[i].replace(old, bad)]+FULL[i+1:])
        self.reject(FULL[:2]+[probe(1, "foreground unchecked portrait valid", "wait")]+FULL[3:])
        self.reject(FULL[:2]+[probe(1, "pending clear portrait valid", "wait")]+FULL[3:])

    def test_anchor_capture_and_orientation_stops_are_not_success(self):
        for i, reasons in [(4, ("anchors", "capture", "imageOrientation", "mapping")),
                           (5, ("vision", "reference", "mapping")), (6, ("timing", "anchors"))]:
            for reason in reasons:
                self.stopped(FULL[:i+1]+["stop "+reason], ev.REFERENCE[i-4])
        self.reject(FULL[:5]+["stop vision"])
        self.reject(FULL[:7]+["stop imageOrientation"])

    def test_missing_duplicated_or_reordered_prelude(self):
        for i in range(2, 7):
            self.reject(FULL[:i]+FULL[i+1:])
            self.reject(FULL[:i]+[FULL[i]]+FULL[i:])
            self.reject(FULL[:i]+[FULL[i+1], FULL[i]]+FULL[i+2:])
        self.reject(t.rows())
        self.reject(FULL[:2]+["stop scope"])
        self.reject(FULL[:3]+["stop scope"]+FULL[3:])

    def test_false_observation_receipt_with_legitimate_old_frames(self):
        p = t.record(0)
        for wrong in (t.rows(), FULL[:2]+["stop scope"],
                      FULL[:2]+[probe(1, UNKNOWN, "ready")]+FULL[4:], FULL+["completed"]):
            with self.assertRaises(Invalid):
                visual.validate({**p, "rows": wrong}, MODE, t.SCOPE, "a"*64)

    def test_no_credit_for_legacy_or_console_records(self):
        for key in ("MK11A[", "MK11D[", "MK12A[", "MK12D["):
            with self.assertRaises(Invalid):
                ev.journal(MODE, {**t.payload(), "other": key+"foreign]"})

    def test_only_allowlisted_labels_emitted(self):
        out = io.StringIO()
        for i in range(2, 7):
            with contextlib.redirect_stdout(out), self.assertRaises(Invalid):
                ev.calibration(MODE, FULL[:i]+[FULL[i]+" PRIVATE_SENTINEL"]+FULL[i+1:], emit=True)
        self.assertNotIn("PRIVATE_SENTINEL", out.getvalue())
        self.assertNotIn(t.KEYS[0], out.getvalue())

    def test_no_trace_before_presentation_and_contradictory_trace(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td).resolve()
            container = data/"Containers/Data/Application/synthetic"
            tmp = container/"tmp"
            tmp.mkdir(parents=True)
            with patch.object(visual.sessions, "observe", return_value=str(container).encode()):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertIsNone(visual.local_trace(MODE, t.KEYS[0], data, b"sample", early=True))
                with self.assertRaisesRegex(Invalid, "missing local trace"):
                    visual.local_trace(MODE, t.KEYS[0], data, b"sample")
                for name in ("LabTrace", "VisualWitness", "MediaKit-"+t.KEYS[0]+".jpg"):
                    (tmp/name).write_bytes(b"synthetic")
                    with self.assertRaisesRegex(Invalid, "unexpected pre-presentation"):
                        visual.local_trace(MODE, t.KEYS[0], data, b"sample", early=True)
                    (tmp/name).unlink()
