"""Only synthetic data. These checks cannot qualify a picker or a real JPEG."""
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import collect
import comparison
import journal
import sessions
from inventory import CANCEL, IMPORT, SAVE, Invalid, ids
from test_qualification import sample_scope, sample_tree
from test_sessions import comparison as proof, record


def packet(method, rows, marks=None):
    events = ["MK9A[" + row + "]" for row in rows]
    if marks:
        keys = ["MK7A[" + key + "]" for key in marks]
        events = keys[:1] + events[:-2] + keys[1:-1] + events[-2:] + keys[-1:]
    return {"testIdentifier": method, "activities": [
        {"name": "group", "childActivities": [{"title": s} for s in events]}]}


def source(lane):
    data = record(lane)
    receipt = data["cases"]["comparison"]
    return {m: packet(m, rows, receipt if m == CANCEL else None)
            for m, rows in data["journal"].items()}


class Journal(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(self.out))
        self.folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.seq = record("sequence")
        self.rows = self.seq["journal"]
        self.receipt = self.seq["cases"]["comparison"]

    def test_exact_two_session_contract(self):
        for lane in ("sequence", "cancel"):
            result = record(lane)
            output = journal.examine(lane, source(lane), result["cases"]["comparison"], "")
            self.assertEqual(result["journal"], output)
            sessions.validate(lane, result, sample_scope())

    def test_absent_or_extra_method_refused_at_both_gates(self):
        for method in self.rows:
            current = source("sequence")
            del current[method]
            with self.assertRaises(Invalid):
                journal.examine("sequence", current, self.receipt, "")
            data = record("sequence")
            del data["journal"][method]
            with self.assertRaises(Invalid):
                sessions.validate("sequence", data, sample_scope())
        with self.assertRaises(Invalid):
            journal.examine("cancel", source("sequence"), proof(last=3), "")
        self.assertIn("activities missing activities", self.out.getvalue())

    def test_spliced_or_unattributed_xctest_activity_refused(self):
        method = CANCEL
        marker = {"name": "MK9A[cancel open 5]"}
        entries = [marker]
        for raw in [
            {"testIdentifier": IMPORT, "activities": entries},
            {"activities": entries, "children": entries},
            {"unrelated": marker}, {"activities": [1]}, {"activities": "private"},
            {"activities": [{"title": marker["name"], **marker}]},
            {"title": "prefix " + marker["name"]}, {"title": "MK9A[cancel open 5"},
            {"activities": [{"title": "MK9A[cancel open 5]", "name": "MK7A[other]"}]},
        ]:
            with self.assertRaises(Invalid):
                comparison.ordered(raw, method, "both")
        self.assertEqual(comparison.ordered(entries, method, "MK9A"), ["cancel open 5"])

    def test_ordinal_and_timing_and_state_conflicts(self):
        original = self.rows[CANCEL]
        for row, old, new in [(1, "trial 1", "trial 2"), (2, "255 255", "100 100"),
                              (3, "noTarget", "deadlineAfter"), (4, "first", "repeat"),
                              (5, "cancel 111", "cancel ---"), (5, "navigation", "sheet"),
                              (6, "verified", "repeat"), (7, "10", "01"),
                              (7, "1476", "1550"), (7, "tapped", "blockedWrapper"),
                              (8, "1601", "160"), (8, "end 5", "end 4")]:
            changed = original.copy()
            changed[row] = changed[row].replace(old, new)
            self.assertNotEqual(changed, original)
            with self.assertRaises(Invalid):
                journal.check_rows(CANCEL, changed, self.receipt)

    def test_every_missing_duplicate_or_inverted_row_refused(self):
        for method, rows in self.rows.items():
            receipt = self.receipt if method == CANCEL else None
            for i in range(len(rows)):
                for change in (rows[:i]+rows[i+1:], rows[:i]+rows[i:i+1]+rows[i:], rows[::-1]):
                    with self.assertRaises(Invalid):
                        journal.check_rows(method, change, receipt)

    def test_joint_marker_order_and_binding_cannot_be_repaired(self):
        for i in (0, 7, -3, -2):
            current = source("sequence")
            events = current[CANCEL]["activities"][0]["childActivities"]
            events[i], events[i+1] = events[i+1], events[i]
            with self.assertRaises(Invalid):
                journal.examine("sequence", current, self.receipt, "")
        current = source("sequence")
        current[SAVE]["activities"].append({"title": "MK7A[MKAct v=7 ms=1500]"})
        with self.assertRaises(Invalid):
            journal.examine("sequence", current, self.receipt, "")
        for receipt in (proof("wrapper"), proof("child"), None, proof(last=3)):
            with self.assertRaises(Invalid):
                journal.examine("sequence", source("sequence"), receipt, "")

    def test_mirror_only_ordered_subset_never_replacement(self):
        log = "\n".join("MK9D[" + row + "]" for row in self.rows[SAVE])
        self.assertEqual(journal.examine("sequence", source("sequence"), self.receipt, log), self.rows)
        for bad in (log + "\n" + log, "\n".join(reversed(log.splitlines())),
                    log.replace(" 15 ", " 16 "), log + "private", log.replace("\n", "")):
            with self.assertRaises(Invalid):
                journal.examine("sequence", source("sequence"), self.receipt, bad)
        for rows in ([], self.rows[SAVE][:1]):
            with self.assertRaises(Invalid):
                journal.examine("sequence", {**source("sequence"), SAVE: packet(SAVE, rows)}, self.receipt, log)
        self.assertIn("mirror conflict", self.out.getvalue())
        self.assertNotIn("private", self.out.getvalue())

    def test_second_export_missing_is_not_first_export_failure(self):
        with self.assertRaises(Invalid):
            journal.examine("sequence", {**source("sequence"), SAVE: packet(SAVE, self.rows[SAVE][:1])},
                            self.receipt, "")
        self.assertIn("sequence save contract control count", self.out.getvalue())

    def test_probe_denies_partial_and_does_not_turn_children_into_actions(self):
        for flags, child in (("0110000010", "button11"), ("0100000010", "unknown"),
                             ("0110000010", "button01")):
            rows = ["cancel open 2", "cancel trial 1 5 7 blockedWrapper 01 cancel 011 unknown",
                    "cancel end 1 90002 deadlineBefore", f"cancel probe 90002 90003 complete {flags} {child}"]
            self.assertFalse(journal.check_rows(CANCEL, rows))
            with self.assertRaises(Invalid):
                journal.check_rows(CANCEL, rows, self.receipt)
        partial = ["import probe 1 10002 limit 01000000-- unknown", "import returned 10052"]
        self.assertFalse(journal.check_rows(IMPORT, partial))
        with self.assertRaises(Invalid):
            journal.validate("sequence", {**self.rows, IMPORT: partial}, self.receipt)
        for flags in ("--10000000", "00000000--", "0110000010"):
            with self.assertRaises(Invalid):
                journal.check_rows(IMPORT, [f"import probe 1 1 complete {flags} unknown", "import returned 10"])

    def test_no_sensitive_values_or_untrusted_categories_in_diagnostics(self):
        for method in self.rows:
            bad = packet(method, ["cancel private-name", "save synthetic-private.jpg"])
            bad["metadata"] = "private-text"
            with self.assertRaises(Invalid):
                journal.examine("sequence", {**source("sequence"), method: bad}, None, "")
        self.assertNotIn("private", self.out.getvalue())

    def test_read_once_for_passed_and_failed_methods(self):
        for failure in (False, True):
            tree = sample_tree("sequence")
            captured = {}
            payloads = source("sequence")
            seen = []
            if failure:
                tree["testNodes"][0]["children"][0]["result"] = "Failed"

            def fake(_, kind, *extra, **kwargs):
                if kind == "tests":
                    return tree
                if kind == "activities":
                    key, = [i for i in ids("sequence") if i.endswith("/"+extra[-1].removesuffix("()"))]
                    seen.append(key)
                    return payloads.get(key, {})
                if kind == "summary":
                    return dict(result="Passed", passedTests=5, totalTestCount=5, failedTests=0,
                                skippedTests=0, expectedFailures=0)
                return {}

            with patch.object(collect, "read_result", side_effect=fake):
                if failure:
                    with self.assertRaises(Invalid):
                        collect.collect("sequence", self.folder, 65, captured)
                    with self.assertRaises(Invalid):
                        journal.examine("sequence", captured, None, "")
                else:
                    result = collect.collect("sequence", self.folder, 0, captured)
                    self.assertEqual(journal.examine("sequence", captured, result["comparison"], ""), self.rows)
            self.assertEqual(sorted(seen), ids("sequence"))
            self.assertEqual(captured, payloads)

    def test_capture_timeout_is_sanitized_and_fatal(self):
        captured = {}
        with patch.object(collect, "read_result", side_effect=[
                sample_tree("cancel"), subprocess.TimeoutExpired(["private-input"], 20)]):
            with self.assertRaises(Invalid):
                collect.collect("cancel", self.folder, 0, captured)
        self.assertFalse(captured)
        self.assertIn("TimeoutExpired", self.out.getvalue())
        self.assertNotIn("private-input", self.out.getvalue())

    def test_broken_first_capture_does_not_hide_later_diagnostics(self):
        captured = {}
        results = source("sequence")

        def one_timeout(_, kind, *args, **kwargs):
            if kind == "tests":
                return sample_tree("sequence")
            self.assertEqual(kind, "activities")
            key, = [i for i in ids("sequence") if i.endswith("/" + args[-1].removesuffix("()"))]
            if key == CANCEL:
                raise subprocess.TimeoutExpired(["private"], 20)
            return results.get(key, {})

        with patch.object(collect, "read_result", side_effect=one_timeout), self.assertRaises(Invalid):
            collect.collect("sequence", self.folder, 0, captured)
        self.assertEqual(set(captured), {IMPORT, SAVE})
        with self.assertRaises(Invalid):
            journal.examine("sequence", captured, None, "")
        self.assertIn("sequence import complete", self.out.getvalue())
        self.assertIn("sequence save complete", self.out.getvalue())
        self.assertNotIn("private", self.out.getvalue())

    def test_unrelated_mirror_in_isolated_session_is_a_conflict(self):
        with self.assertRaises(Invalid):
            journal.examine("cancel", source("cancel"), proof(last=3), "MK9D[save confirmed 1 15 20]")
        self.assertIn("malformed mirror", self.out.getvalue())
