"""Synthetic activity envelopes only. These tests provide no native credit."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import atlas
from inventory import CANCEL, IMPORT, SAVE, Invalid

SCAN = [
    "open 1000",
    "scan 1000 1100 1 trial noTarget find 00--- - - - -",
    "scan 1400 1600 2 trial noTarget find 00--- - - - -",
    "scan 1900 2300 3 trial noWitness select 1-200 0 NU100000--011.NU001000--011 - -",
    "end 91000 unresolved 3 deadlineBefore",
]
LIVE = ["live 91000 91000 any 1", "node 91000 91000 any 0 BD1110 absent 00000",
        "live 91000 91000 field 0"]
SCOPE = ["list 91000 91000 N 1", "tree 91000 91000 N0 NU100000--011 -",
         "scope 91000 91000 N0 100", "list 91000 91000 T 0",
         "list 91000 91000 S 0", "list 91000 91000 W 0"]


def readings(reverse=False):
    parts = SCOPE+LIVE if reverse else LIVE+SCOPE
    return (["open 91000", "tree 91000 91000 R AU000000--0-- -"] + parts
            + ["tree 91000 91000 R AU000000--0-- 00000", "end 91000 ok"])


def group(flow, events):
    return [f"{flow} {i} {line}" for i, line in enumerate(events, 1)]


def packet(rows, test=CANCEL):
    return {"testIdentifier": test, "activities": [
        {"title": "MK7A[MKDiscover v=7 ms=1000]"},
        {"childActivities": [{"title": "MK8A[" + text + "]"} for text in rows]}]}


def case(test):
    return {"nodeType": "Test Case", "name": test.split("/")[-1] + "()", "nodeIdentifier": test}


class Topology(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        stream = redirect_stdout(self.out)
        stream.__enter__()
        self.addCleanup(stream.__exit__, None, None, None)
        self.rows = group("cancel", SCAN) + group("late1", readings()) + group("late2", readings(True))

    def parse(self, rows, test=CANCEL):
        payload = packet(rows)
        decoded = atlas.split(atlas.activities(payload, test), test)
        ok = atlas.describe(decoded, test, "cancel", None, "activities")
        atlas.receipts(test, payload, decoded)
        return ok

    def test_all_repeated_rejections_and_sibling_scopes_retained(self):
        self.assertTrue(self.parse(self.rows))
        self.assertIn('"find/noTarget": 2', self.out.getvalue())
        self.assertIn("select/noWitness", self.out.getvalue())
        self.assertIn("absent", self.out.getvalue())
        self.assertIn("picker unknown", self.out.getvalue())
        self.assertNotIn("interacted", self.out.getvalue())

    def test_missing_duplicate_and_reordered_rows(self):
        for i, row in enumerate(self.rows):
            with self.assertRaises(Invalid):
                self.parse(self.rows[:i]+self.rows[i+1:])
            with self.assertRaises(Invalid):
                self.parse(self.rows[:i]+[row]+self.rows[i:])
            if i:
                with self.assertRaises(Invalid):
                    self.parse(self.rows[:i-1]+[row,self.rows[i-1]]+self.rows[i+1:])

    def test_renumbered_omission_in_complete_survey(self):
        words = readings()
        for i in range(len(words)):
            with self.assertRaises(Invalid):
                atlas.survey([line.split() for line in words[:i]+words[i+1:]], False)

    def test_foreign_or_conflicting_method_envelopes(self):
        for wrong in (SAVE, IMPORT, CANCEL+"Other"):
            with self.assertRaises(Invalid):
                atlas.activities(packet(self.rows, wrong), CANCEL)
        for payload in (dict(packet(self.rows), message="MK8A[hidden]"),
                        dict(packet(self.rows), children=[{}]), {"title": "echo MK8A[test]"},
                        {"name": "MK8A[" + "x"*300 + "]"}):
            with self.assertRaises(Invalid):
                atlas.activities(payload, CANCEL)
        for leaves in ([], [case(SAVE)], [case(CANCEL), case(CANCEL)],
                       [dict(case(CANCEL), name=case(SAVE)["name"])]):
            with self.assertRaises(Invalid):
                atlas.identifiers({"testNodes": leaves}, CANCEL)

    def test_malformed_roles_times_counts_and_false_dismissals(self):
        rows = "\n".join(self.rows)
        for old, new in (("1000 1100","1000 999"), ("1400 1600","900 1600"),
                         ("3 trial","2 trial"), ("3 trial","3 fresh"), ("3 deadline","1 deadline"),
                         ("unresolved","interacted"), ("noTarget","tapped"), ("noTarget","repeat"),
                         ("noTarget","shift"), ("00---","-----"), ("1-200","1-100"),
                         ("1-200 0","1-200 4"), ("NU100000","NB100000"), ("NU100000","ZZ100000"),
                         ("absent","unfiltered"), ("BD1110","BD1210"), ("any 1","any 2"),
                         ("any 0","any 1"), ("91000 unresolved","2400 unresolved"),
                         ("late2 1","late1 1"), ("cancel 1","first 1")):
            self.assertIn(old, rows)
            with self.subTest(old=old, new=new), self.assertRaises(Invalid):
                self.parse(rows.replace(old, new, 1).splitlines())

    def test_console_never_certifies_method_evidence_or_prints_unrestricted_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            lines = ["MK8D["+row+"]" for row in self.rows]
            (folder/"test.log").write_text("\n".join(lines)+" /synthetic/secret.jpeg")
            with patch("collect.read_result", side_effect=ValueError("secret")), self.assertRaises(Invalid):
                atlas.examine("cancel", folder, {})
            self.assertIn("mirror", self.out.getvalue())
            self.assertNotIn("secret", self.out.getvalue())
            self.assertNotIn("verified", self.out.getvalue())

    def test_malformed_input_fails_before_emitting_payload(self):
        for value in ("/synthetic/photo.jpg", "Cloud account", "12345678-4321-4321-4321-123456789ABC",
                      "😀", "action\n::warning::", "title ] extra", "a"*600, "\x1b[32m"):
            for i in range(len(self.rows)):
                bad = list(self.rows)
                bad[i] += value
                with self.assertRaises(Invalid):
                    self.parse(bad)
                self.assertNotIn(value, self.out.getvalue())

    def test_timeout_and_unavailable_cannot_become_zero_or_complete(self):
        for reason in ("unavailable", "limit"):
            body = [["open", "0"], ["fault", "101", "0", reason], ["end", "102", "partial"]]
            self.assertEqual(atlas.survey(body, False), "partial")
            body[-1][-1] = "ok"
            with self.assertRaises(Invalid):
                atlas.survey(body, False)
        self.assertEqual(atlas.settled([], 0, 0), "unknown")
        sampled = ["ms=4 event=sample active=1 controller=picker attached=1 moving=0"]
        self.assertEqual(atlas.settled(sampled, 0, 1), "unobserved")
        self.assertEqual(atlas.settled(sampled, 5, 7), "consistent")
        sampled.append("ms=6 event=sample active=1 controller=none attached=0 moving=0")
        self.assertEqual(atlas.settled(sampled, 5, 7), "unconfirmed")

    def test_failing_test_journal_independent_of_passing_status(self):
        failed = dict(case(CANCEL), result="Failed")
        with patch("collect.read_result", side_effect=[{"testNodes": [failed]}, packet(self.rows)]):
            self.assertIsNone(atlas.examine("cancel", Path("."), {}))
        self.assertIn("method-bound journal cancel cancel verified", self.out.getvalue())
        self.assertNotIn("Passed", self.out.getvalue())
