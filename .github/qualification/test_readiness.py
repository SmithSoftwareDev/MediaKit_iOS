"""Synthetic CI14 contracts only. No native execution or interaction credit."""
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
FULL = t.launch_and_reference(t.rows())


def probe(i, facts, result):
    start = (i - 1) * 250
    return f"scope launch {i} {start} {start + 10} {facts} {result}"


class PortraitFixture(unittest.TestCase):
    def test_initial_readback_comes_from_launch(self):
        for i, mode in enumerate(t.MODES):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                rows = ev.journal(mode, t.payload(i))
                self.assertEqual(ev.calibration(mode, rows, emit=True), t.rows(i))
            text = output.getvalue()
            keys = ["portrait request", "portrait returned", "initial readback portrait",
                    "scope launch 1", "scope launch 2", "portrait confirmed", "handoff elapsed"]
            self.assertEqual([text.index(k) for k in keys], sorted(text.index(k) for k in keys))

    def test_setup_is_required_once_in_order_before_launch(self):
        for i, mode in enumerate(t.MODES):
            proof = t.record(i)
            rows = proof["rows"]
            request, returned = rows[2:4]
            for setup in ([], [request], [returned], [returned, request], [request, request, returned],
                          [request, returned, returned], [request, returned]*2,
                          ["portrait request 4", "portrait returned 3"], [request, "portrait returned 11"],
                          ["landscape request 0", returned], [request, "portrait failed 0"]):
                with self.assertRaises(Invalid):
                    visual.validate({**proof, "rows": rows[:2]+setup+rows[4:]}, mode, t.SCOPE, "a"*64)
            for at in range(4, len(rows)+1):
                with self.assertRaises(Invalid):
                    ev.outcome(mode, rows[:at]+[request]+rows[at:], t.trace(i), t.CLOCK)

    def test_request_only_and_missing_readback_never_imply_confirmation(self):
        rows = t.initialized(FULL)
        for length, reason in [(2, "missing portrait request"), (3, "unconfirmed setter return"),
                               (4, "missing launch observation")]:
            output = io.StringIO()
            with contextlib.redirect_stdout(output), self.assertRaisesRegex(Invalid, reason):
                ev.calibration(MODE, rows[:length], emit=True)
            self.assertEqual("portrait request" in output.getvalue(), length >= 3)
            self.assertEqual("portrait returned" in output.getvalue(), length >= 4)
            self.assertNotIn("initial readback", output.getvalue())
            self.assertNotIn("portrait confirmed", output.getvalue())

    def test_reject_mixed_version_or_unbound_orientation_request(self):
        for tag in ("MK8A", "MK12A", "MK13D", "MK13A", "MK14D", "MK15A"):
            data = t.payload()
            data["testRuns"][0]["activities"].append({"title": tag+"[swiftVisual portrait request 1]"})
            with self.assertRaises(Invalid):
                ev.journal(MODE, data)

    def test_unknown_remains_unconfirmed_after_setter_return(self):
        waiting = [probe(i, UNKNOWN, "wait") for i in range(1, 10)]
        for facts, persistent in ((UNKNOWN, True), (CLEAR, False)):
            data = t.initialized(FULL[:2]+waiting+[probe(10, facts, "limit"), "stop scope"])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(ev.calibration(MODE, data, emit=True), [])
            self.assertIn("initial readback unknown", out.getvalue())
            self.assertEqual("persistent unknown" in out.getvalue(), persistent)
            self.assertNotIn("portrait confirmed", out.getvalue())
            with self.assertRaises(Invalid):
                ev.outcome(MODE, data, t.trace(), t.CLOCK)

    def test_geometry_is_anchored_even_during_unknown_readings(self):
        change = probe(2, "foreground clear portrait changed", "reject")
        for first, possible in ((UNKNOWN, True), ("pending clear unknown unavailable", False)):
            data = t.initialized(FULL[:2]+[probe(1, first, "wait"), change, "stop scope"])
            if possible:
                self.assertEqual(ev.calibration(MODE, data), [])
            else:
                with self.assertRaises(Invalid):
                    ev.calibration(MODE, data)
            with self.assertRaises(Invalid):
                ev.outcome(MODE, data, t.trace(), t.CLOCK)

    def test_expiry_cannot_precede_fixture_or_create_initial_readback(self):
        rows = FULL[:2]+["portrait request 1", "portrait returned 10"]
        failure = ["expired orientation 10 8010", "stop scope"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ev.calibration(MODE, rows+failure, emit=True), [])
        self.assertNotIn("initial readback", out.getvalue())
        with self.assertRaises(Invalid):
            ev.calibration(MODE, rows+["expired orientation 9 8009", "stop scope"])

    def test_untrusted_setup_text_is_never_echoed(self):
        for i in [2, 3]:
            data = t.initialized(FULL)
            data[i] += " PRIVATE_SENTINEL"
            output = io.StringIO()
            with contextlib.redirect_stdout(output), self.assertRaises(Invalid):
                ev.calibration(MODE, data, emit=True)
            self.assertNotIn("PRIVATE_SENTINEL", output.getvalue())


class Readiness(unittest.TestCase):
    def reject(self, data):
        with self.assertRaises(Invalid):
            ev.outcome(MODE, t.initialized(data), t.trace(), t.CLOCK)

    def stopped(self, data, site):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            self.assertEqual(ev.calibration(MODE, t.initialized(data), emit=True), [])
        self.assertIn("precalibration " + site + " ", stream.getvalue())
        self.assertIn("timeline unavailable", stream.getvalue())
        self.reject(data)
        self.reject(data + FULL[8:])
        return stream.getvalue()

    def test_all_reference_sites_each_predicate_and_combined_failures(self):
        for i, site in enumerate(ev.REFERENCE, 5):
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
            rest = [row.replace("handoff 290", "handoff 550").replace("300 310", "600 610").replace("420 430", "620 630") for row in FULL[4:]]
            good = FULL[:2]+pre+rest
            self.assertEqual(ev.outcome(MODE, t.initialized(good), t.trace(), t.CLOCK)[0], "symbolHint")
            self.reject(FULL[:2]+[pre[0], probe(2, CLEAR, "ready")]+rest)
            self.reject(FULL[:2]+[probe(1, CLEAR, "wait"), probe(2, pending, "wait"), pre[-1]]+rest)

    def test_only_startup_may_recover(self):
        for i in range(5, 8):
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
        self.stopped(FULL[:3]+["expired poll 10 8010", "stop scope"], "launch")
        self.reject(FULL[:3]+["expired poll 10 8009", "stop scope"])
        self.reject(FULL[:3]+["scope launch 2 400 8010 "+CLEAR+" ready"]+FULL[4:])
        self.reject(FULL[:3]+["scope launch 2 8010 8020 "+CLEAR+" deadline", "stop scope"])

    def test_attempt_limit_cannot_be_exceeded(self):
        waiting = [probe(i, UNKNOWN, "wait") for i in range(1, 10)]
        self.stopped(FULL[:2]+waiting+[probe(10, UNKNOWN, "limit"), "stop scope"], "launch")
        self.reject(FULL[:2]+waiting+[probe(10, UNKNOWN, "wait"), probe(11, CLEAR, "ready")]+FULL[4:])

    def test_forged_scope_or_reference_clock(self):
        for i, old, bad in [(2, "10 20", "20 10"), (3, "270 280", "219 280"),
                            (5, "300 310", "279 310"), (6, "420 430", "420 15419"),
                            (7, "700 710", "700 15420"), (7, "700 710", "700 1001")]:
            self.reject(FULL[:i]+[FULL[i].replace(old, bad)]+FULL[i+1:])
        self.reject(FULL[:2]+[probe(1, "foreground unchecked portrait valid", "wait")]+FULL[3:])
        self.reject(FULL[:2]+[probe(1, "pending clear portrait valid", "wait")]+FULL[3:])

    def test_anchor_capture_and_orientation_stops_are_not_success(self):
        for i, reasons in [(5, ("anchors", "capture", "imageOrientation", "mapping")),
                           (6, ("vision", "reference", "mapping")), (7, ("timing", "anchors"))]:
            for reason in reasons:
                self.stopped(FULL[:i+1]+["stop "+reason], ev.REFERENCE[i-5])
        self.reject(FULL[:6]+["stop vision"])
        self.reject(FULL[:8]+["stop imageOrientation"])

    def test_missing_duplicated_or_reordered_prelude(self):
        for i in range(2, 8):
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
                visual.validate({**p, "rows": t.initialized(wrong)}, MODE, t.SCOPE, "a"*64)

    def test_no_credit_for_legacy_or_console_records(self):
        for key in ("MK11A[", "MK11D[", "MK12A[", "MK12D[", "MK13A[", "MK13D["):
            with self.assertRaises(Invalid):
                ev.journal(MODE, {**t.payload(), "other": key+"foreign]"})

    def test_only_allowlisted_labels_emitted(self):
        out = io.StringIO()
        for i in range(2, 8):
            with contextlib.redirect_stdout(out), self.assertRaises(Invalid):
                ev.calibration(MODE, t.initialized(FULL[:i]+[FULL[i]+" PRIVATE_SENTINEL"]+FULL[i+1:]), emit=True)
        self.assertNotIn("PRIVATE_SENTINEL", out.getvalue())
        self.assertNotIn(t.KEYS[0], out.getvalue())

    def test_handoff_is_required_once_and_between_sample_and_reference(self):
        self.reject(FULL[:4]+FULL[5:])
        for marker in ("handoff 279", "handoff 301", "handoff 8010", "handoff -1", "handoff 290 extra"):
            self.reject(FULL[:4]+[marker]+FULL[5:])
        self.reject(FULL[:4]+[FULL[4]]+FULL[4:])
        self.reject(FULL[:4]+[FULL[5], FULL[4]]+FULL[6:])

    def test_activity_and_handoff_delay_cannot_earn_a_pass(self):
        # Last sample was timely. The measurement must include its activity write and return.
        lead = FULL[:3]+["scope launch 2 260 7960 "+CLEAR+" ready"]
        tail = ["scope "+site+" 1 "+str(8300+20*i)+" "+str(8310+20*i)+" "+CLEAR+" ready"
                for i, site in enumerate(ev.REFERENCE)]
        tail += ["calibrated 1", "baseline", "present 9000", "survey 10500 none literal",
                 "frame 1 10600 10800 10900 0 "+t.CODE, "frame 2 11500 11800 11900 1 "+t.CODE, "end 2"]
        app = [[seq, stamp+8000, key] for seq, stamp, key in t.trace()]
        tick = [10300, 13000, 180, 18]
        self.assertEqual(ev.outcome(MODE, t.initialized(lead+["handoff 8009"]+tail), app, tick)[0], "symbolHint")
        for extra in ([], ["handoff 8010"], ["handoff 8210"], ["expired activity 10 8210", "stop scope"]):
            with self.assertRaises(Invalid):
                ev.outcome(MODE, t.initialized(lead+extra+tail), app, tick)

    def test_expiry_is_terminal_even_during_first_query(self):
        for stage in ("poll", "first", "alerts", "count", "device", "orientation", "frame", "last"):
            failure = ["expired "+stage+" 10 8110", "stop scope"]
            self.stopped(FULL[:2]+failure, "launch")
            self.stopped(FULL[:3]+failure, "launch")
            self.reject(FULL[:4]+failure)
        for stage in ("activity", "handoff"):
            self.stopped(FULL[:4]+["expired "+stage+" 10 8210", "stop scope"], "launch")
        self.stopped(FULL[:3]+["expired activity 10 8020", "stop scope"], "launch")

    def test_conflicting_or_unattributed_expiry(self):
        for bad in ("expired count 0 8210", "expired alerts 10 8009", "expired handoff 10 8210",
                    "expired other 10 8210", "expired poll 10 8210 extra"):
            with self.assertRaises(Invalid):
                ev.calibration(MODE, t.initialized(FULL[:3]+[bad, "stop scope"]))
        self.reject(FULL[:3]+["expired count 10 8010"]+FULL[3:])
        self.reject(FULL[:4]+["expired handoff 10 8010"]+FULL[4:])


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
