"""Synthetic only. No launches, picker interactions or network connections."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import comparison
import journal
import sessions
import sheet
import simulators as sim
from inventory import Invalid, CANCEL as METHOD
from test_journal import packet
from test_sessions import DEVICE, OTHER, record, sample_scope


def available():
    return {"runtimes": [dict(identifier=sim.RUNTIME, isAvailable=True, version="26.5", name="iOS 26.5")],
            "devices": {sim.RUNTIME: [dict(udid=DEVICE, deviceTypeIdentifier=sim.MODEL,
                                           name="iPhone Air", isAvailable=True)]}}


class Discovery(unittest.TestCase):
    def query(self, replies, calls, seconds=None):
        with patch.object(subprocess, "check_output", side_effect=replies) as invoke, \
                patch("simulators.time.monotonic", side_effect=seconds, return_value=0), \
                contextlib.redirect_stdout(io.StringIO()) as log:
            try:
                return sim.inventory()
            finally:
                self.assertEqual([c.args[0] for c in invoke.call_args_list],
                                 [["xcrun", "simctl", "list", k, "-j"] for k in calls])
                self.assertTrue(all(0 < c.kwargs["timeout"] <= 60 for c in invoke.call_args_list))
                self.assertNotIn("sentinel", log.getvalue())

    def test_timeout_recovery_only_for_the_missing_partition(self):
        r, d = (json.dumps({k: v}) for k, v in available().items())
        timeout = subprocess.TimeoutExpired("sentinel", 60, output=b'{"stale":true}')
        for replies, calls in (([r, d], ["runtimes", "devices"]),
                               ([timeout, r, d], ["runtimes", "runtimes", "devices"]),
                               ([r, timeout, d], ["runtimes", "devices", "devices"])):
            self.assertEqual(sim.select(self.query(replies, calls)), DEVICE)
        for replies, calls in (([timeout]*2, ["runtimes"]*2),
                               ([timeout, r, timeout], ["runtimes", "runtimes", "devices"])):
            with self.assertRaises(Invalid):
                self.query(replies, calls)

    def test_late_inventory_cannot_advance_or_recover(self):
        r, d = (json.dumps({k: v}) for k, v in available().items())
        with self.assertRaises(Invalid):
            self.query([r, d], ["runtimes", "devices"], [0, 0, 50, 50, 124, 125])
        with self.assertRaises(Invalid):
            self.query([subprocess.TimeoutExpired("sentinel", 60)], ["runtimes"], [0, 1, 125, 125])

    def test_command_failure_or_partial_response_is_final(self):
        for fault in (subprocess.CalledProcessError(1, "sentinel"), "", '{"runtimes":[]}',
                      '{"runtimes":[1],"runtimes":[2]}', '{"devices":{}}', '{"runtimes":{}}'):
            with self.assertRaises(Invalid):
                self.query([fault], ["runtimes"])

    def test_template_is_exact_available_and_unique(self):
        for key, value in (("udid", "invalid"), ("isAvailable", 1), ("name", "iPhone 16"),
                           ("deviceTypeIdentifier", "other")):
            inv = available()
            inv["devices"][sim.RUNTIME][0][key] = value
            with self.assertRaises(Invalid):
                sim.select(inv)
        for key, value in (("identifier", "other"), ("version", "26.4"), ("isAvailable", False)):
            inv = available()
            inv["runtimes"][0][key] = value
            with self.assertRaises(Invalid):
                sim.select(inv)
        for group in ("runtime", "duplicate", "foreign"):
            inv = available()
            if group == "runtime":
                inv["runtimes"] *= 2
            elif group == "duplicate":
                inv["devices"][sim.RUNTIME] *= 2
            else:
                inv["devices"]["other"] = inv["devices"][sim.RUNTIME]
            with self.assertRaises(Invalid):
                sim.select(inv)


def pull():
    item = record("cancel")
    cases = item["cases"]
    cases["exit"] = "pull"
    cases["comparison"] = [m.replace("route=button", "route=pull").replace("hit=11", "hit=01")
                           for m in cases["comparison"]]
    cases["comparison"][6] += " pulse=1420"
    cases["comparison"][7] += " scan=1505 sent=1510 live=4 bar=1"
    item["journal"][METHOD] = [r.replace("10 cancel 111", "01 cancel 011").replace("tapped", "pulled")
                               for r in item["journal"][METHOD]]
    item["cancellation"]["pulse"] = 1420
    return item


class Dismissal(unittest.TestCase):
    def check(self, item):
        marks = item["cases"]["comparison"]
        with contextlib.redirect_stdout(io.StringIO()):
            packet1 = packet(METHOD, item["journal"][METHOD], marks)
            packet1["testRuns"] = [{"activities": packet1.pop("activities")}]
            comparison.native_activities(packet1, METHOD)
            journal.examine("cancel", {METHOD: packet1}, marks, "")
            sessions.validate("cancel", item, sample_scope())

    def test_tap_and_pull_are_distinct_single_routes(self):
        self.check(record("cancel"))
        self.check(pull())
        for bad in ("pulse=0", "pulse=1501", "", "pulse=1420 pulse=1420"):
            item = pull()
            item["cases"]["comparison"][6] = ("MKAct v=7 ms=1500 " + bad).strip()
            with self.assertRaises(Invalid):
                self.check(item)
        for marker in (6, 7, 8):
            for count in (0, 2):
                item = pull()
                marks = item["cases"]["comparison"]
                marks[marker:marker+1] = [marks[marker]] * count
                with self.assertRaises(Invalid):
                    self.check(item)

    def test_live_exclusion_receipt_required_only_for_pulls(self):
        for suffix in ("", " scan=1505 sent=1510 live=4", " scan=1505 sent=1510 live=4 bar=1 bar=1",
                       " scan=1505 sent=1510 live=3 bar=1", " scan=1505 sent=1510 live=257 bar=1",
                       " scan=1505 sent=1510 live=4 bar=4", " scan=1505 sent=1510 live=90 bar=65",
                       " scan=1499 sent=1510 live=4 bar=1", " scan=1520 sent=1510 live=4 bar=1",
                       " scan=1505 sent=1601 live=4 bar=1"):
            item = pull()
            item["cases"]["comparison"][7] = "MKDone v=7 ms=1600" + suffix
            with self.assertRaises(Invalid):
                self.check(item)
        button = record("cancel")
        button["cases"]["comparison"][7] = pull()["cases"]["comparison"][7]
        with self.assertRaises(Invalid):
            self.check(button)

    def test_failed_exclusion_cannot_be_followed_by_an_action(self):
        item = pull()
        rows = item["journal"][METHOD]
        rows[1] = rows[1].replace("noTarget 00 unknown ---", "unsafePath 01 cancel 011")
        with self.assertRaises(Invalid):
            self.check(item)

    def test_dispatch_time_binds_host_lifecycle_and_deadlines(self):
        item = pull()
        rows = item["cancellation"]["trace"]
        rows[-1] = rows[-1].replace("1550", "1509")
        with self.assertRaises(Invalid):
            self.check(item)
        for pulse, sent, valid in ((600, 1599, True), (600, 1600, False),
                                   (1420, 1749, True), (1420, 1750, False)):
            marks = pull()["cases"]["comparison"]
            marks[6] = f"MKAct v=7 ms=1500 pulse={pulse}"
            marks[7] = f"MKDone v=7 ms=1800 scan=1505 sent={sent} live=256 bar=64"
            if valid:
                self.assertEqual(comparison.validate(marks, "pull")[1], sent)
            else:
                with self.assertRaises(Invalid):
                    comparison.validate(marks, "pull")

    def test_inconsistent_ownership_and_false_semantic_credit(self):
        for old, new in (("hit=01", "hit=11"), ("semantic=cancel", "semantic=close"),
                         ("navigation", "toolbar"), ("pull", "button"), ("save", "field")):
            item = pull()
            marks = item["cases"]["comparison"]
            marks[:] = [m.replace(old, new) for m in marks]
            with self.assertRaises(Invalid):
                self.check(item)
        for old, new in (("pulled", "tapped"), ("011", "111"), ("navigation", "toolbar")):
            item = pull()
            rows = item["journal"][METHOD]
            rows[:] = [m.replace(old, new) for m in rows]
            with self.assertRaises(Invalid):
                self.check(item)

    def test_ineligible_or_missing_sheet_and_conflicting_lifecycle(self):
        for old, new in (("sheet=1", "sheet=0"), ("locked=0", "locked=1"),
                         ("attached=1", "attached=0"), ("active=1", "active=0"),
                         ("moving=0", "moving=1"), ("picker", "other")):
            item = pull()
            rows = item["cancellation"]["trace"]
            rows[3] = rows[3].replace(old, new)
            with self.assertRaises(Invalid):
                self.check(item)
        for v in (None, 1421, True):
            item = pull()
            item["cancellation"]["pulse"] = v
            with self.assertRaises(Invalid):
                self.check(item)

    def test_zero_exports_never_stands_in_for_real_interaction(self):
        for key in ("cleared", "app", "output", "audit", "original", "action", "return"):
            item = pull()
            trace = item["cancellation"]["trace"]
            if key == "cleared":
                trace[-1] = trace[-1].replace("cleared", "success")
            if key == "app":
                trace[-1] = trace[-1].replace("none", "picker")
            if key == "output":
                item["cancellation"]["cancelExports"] = 1
            if key == "audit":
                item["cases"]["audits"] = []
            if key == "original":
                item["original"] = False
            if key == "action":
                item["journal"][METHOD].pop(-2)
            if key == "return":
                item["cases"]["comparison"].pop()
            with self.assertRaises(Invalid):
                self.check(item)


class Relay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.base = self.root / "Containers/Data/Application"
        self.app, self.runner = (self.base / name / "tmp" for name in (DEVICE, OTHER))
        self.app.mkdir(parents=True)
        self.runner.mkdir(parents=True)
        (self.runner / "MK16Waiting").write_bytes(b"cancel")
        self.source = self.app / "MKProbe-cancel.sheet"
        self.target = self.runner / "MK16Live"
        self.valid = f"1420 {DEVICE} 390.0 844.0 0.0 45.0 390.0 799.0".encode()

    def run_relay(self, values):
        class Stop:
            def __init__(self, values):
                self.steps = iter([None]+values)
            def wait(inner, seconds):
                try:
                    change = next(inner.steps)
                except StopIteration:
                    return True
                if change:
                    self.source.write_bytes(change)
                return False
        replies = [subprocess.CompletedProcess([], 0, str(p.parent).encode()) for p in (self.runner, self.app)]
        seen = {}
        with patch("exports.simctl", side_effect=replies), contextlib.redirect_stdout(io.StringIO()) as log:
            sheet.relay(OTHER, self.root, Stop(values), seen)
        self.assertNotIn(DEVICE, log.getvalue())
        return seen

    def test_only_bound_sample_delivered_and_revoked(self):
        self.assertEqual(self.run_relay([self.valid, self.valid, b"blocked"]), {1420: DEVICE})
        self.assertEqual(self.target.read_bytes(), b"blocked")

    def test_malformed_reversed_or_redirected_sample_refused(self):
        for values in ([b"invalid"], [b"x"*257], [self.valid, self.valid.replace(b"1420", b"1400")]):
            with self.assertRaises(Invalid):
                self.run_relay(values)
        self.source.unlink()
        self.source.symlink_to(self.target)
        with self.assertRaises(Invalid):
            self.run_relay([None])

    def test_unverified_destination_rejected(self):
        self.target.symlink_to(self.app / "unexpected")
        with self.assertRaises(Invalid):
            self.run_relay([self.valid])
        self.assertFalse((self.app / "unexpected").exists())
