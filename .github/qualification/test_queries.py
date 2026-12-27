"""Offline, synthetic rejection tests. No simulator, Files interaction or native credit."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import collect
import comparison
import sessions as s
from inventory import Invalid
from test_qualification import sample_scope
from test_sessions import comparison as marks, record, DEVICE, OTHER


class Queries(unittest.TestCase):
    def test_only_two_targeted_conditions(self):
        self.assertEqual(s.CURRENT, ("sequence", "cancel"))
        self.assertEqual(s.STEPS, ("pinned", "tools", "build", "sequence", "cancel"))
        with self.assertRaises(Invalid):
            s.session("saves", None, None, None)

    def test_root_omission_and_positive_live_witness(self):
        for route in ("navigation", "child"):
            lines = marks(route)
            text = "\n".join(lines)
            self.assertEqual(comparison.extract([text, text], route), lines)
            field = [m.replace("save=1", "save=0").replace("1001 field=0", "1000 field=1") for m in lines]
            self.assertEqual(comparison.validate(field, route)[-2:], [30, 42])
            last = [m.replace("i=2", "i=3").replace("i=1", "i=2") for m in lines]
            self.assertEqual(comparison.extract(["\n".join(last)], route), last)

    def test_partial_split_conflicting_or_late_evidence(self):
        lines = marks()
        for i in range(len(lines)):
            with self.assertRaises(Invalid):
                comparison.extract(["\n".join(lines[:i] + lines[i+1:]), lines[i]], "navigation")
        for bad in ("MKAct ms=33", "MKDone ms=29", "MKChosen i=3 route=button",
                    lines[0].replace("b=0", "b=1")):
            with self.assertRaises(Invalid):
                comparison.extract(["\n".join(lines), bad], "navigation")
        for old, new in (("ms=30", "ms=19"), ("ms=42", "ms=25"), ("i=1", "i=2"),
                         ("active=1", "active=0"), ("save=1", "save=0"), ("blocked=0", "blocked=1"),
                         ("alerts=0", "alerts=1"), ("n=1", "n=2"), ("hit=0001001", "hit=0000001"),
                         ("hit=0001001", "hit=0001000"), ("label=1", "label=0"), ("b=0", "b=1")):
            with self.subTest(change=new), self.assertRaises(Invalid):
                comparison.validate([m.replace(old, new) for m in lines], "navigation")

    def test_live_ambiguity_and_lost_semantic_descendant(self):
        for index in (1, 3):
            for token in ("c=0", "w=0", "b=1", "id=1", "hit=0010001"):
                lines = marks("child")
                key = token.split("=")[0]
                lines[index] = " ".join(token if m.startswith(key + "=") else m for m in lines[index].split())
                with self.assertRaises(Invalid):
                    comparison.validate(lines, "child")

    def test_only_allowlisted_observations(self):
        text = io.StringIO()
        inputs = marks() + ["MKMultiple role=save", "MKMultiple role=private", "MKPair unavailable=root"]
        with redirect_stdout(text):
            collect.ui_markers("\n".join(m + " /private/" + DEVICE for m in inputs))
        self.assertNotIn("private", text.getvalue())
        self.assertNotIn(DEVICE, text.getvalue())
        for expected in marks() + ["MKMultiple role=save", "MKPair unavailable=root"]:
            self.assertIn(expected, text.getvalue())

    def test_reject_unsettled_or_unrelated_lifecycle(self):
        for lane in s.CURRENT:
            for old, new in (("ms=39", "ms=25"), ("ms=2 ", "ms=21 "), ("ms=3 ", "ms=29 "),
                             ("attached=1", "attached=0"), ("active=1", "active=0"),
                             ("sheet=1", "sheet=0"), ("locked=0", "locked=1"),
                             ("controller=none", "controller=picker"), ("moving=0", "moving=1")):
                data = record(lane)
                proof = data["cancellation"]
                proof["trace"] = [m.replace(old, new) for m in proof["trace"]]
                with self.subTest(change=new), self.assertRaises(Invalid):
                    s.validate(lane, data, sample_scope())
            for k, v in (("trace", []), ("matchedSaves", 1), ("cancelExports", 1), ("cancelExports", False)):
                data = record(lane)
                data["cancellation"][k] = v
                with self.assertRaises(Invalid):
                    s.validate(lane, data, sample_scope())

    def test_only_intentional_synthetic_outputs(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            root = Path(tmp)
            private = {"cancel": {DEVICE}, "save": {OTHER, OTHER[:-1] + "3"}}
            self.assertEqual(s.verify_names("cancel", root, private)["cancelExports"], 0)
            paths = [root / ("MediaKit-" + uid + ".jpg") for uid in sorted(private["save"])]
            for path in paths:
                path.touch()
            self.assertEqual(s.verify_names("sequence", root, private)["matchedSaves"], 2)
            with self.assertRaises(Invalid):
                s.verify_names("cancel", root, private)
            with self.assertRaises(Invalid):
                s.verify_names("sequence", root, {**private, "cancel": {OTHER}})
            paths[0].rename(root / ("MediaKit-" + DEVICE + ".jpg"))
            with self.assertRaises(Invalid):
                s.verify_names("sequence", root, private)
            self.assertNotIn(DEVICE, out.getvalue())
            self.assertNotIn(OTHER, out.getvalue())

    def test_renamed_nested_jpeg_or_redirected_token_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "tmp"
            folder.mkdir()
            path = folder / "MKProbe-cancel.tokens"
            path.write_text(DEVICE)
            self.assertEqual(s.tokens(root, "cancel"), {DEVICE})
            for bad in (DEVICE + "\n" + OTHER, "not-a-token", "", DEVICE + " " * 50):
                path.write_text(bad)
                with self.assertRaises(Invalid):
                    s.tokens(root, "cancel")
            (folder / "image.jpeg").touch()
            with self.assertRaises(Invalid):
                s.verify_names("cancel", root, {"cancel": {DEVICE}})
            (folder / "MKProbe-save.tokens").symlink_to(path)
            path.write_text(DEVICE + "\n" + OTHER)
            with self.assertRaises(Invalid):
                s.tokens(root, "save")

    def test_failed_xctest_preserves_independent_host_attempts(self):
        for lane in s.CURRENT:
            with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()), \
                    patch("sessions.exports.prepare"), patch("sessions.require_same"), \
                    patch("sessions.launch_readiness", return_value="standard"), \
                    patch("sessions.native.run", side_effect=Invalid("failed method")), \
                    patch("sessions.observations"), patch("sessions.verify_destination") as reopen, \
                    patch("sessions.cancellation") as cancel, self.assertRaises(Invalid):
                root = Path(tmp)
                try:
                    s.run_checks(lane, root, root, sample_scope(), OTHER, root)
                finally:
                    reopen.assert_called_once()
                    cancel.assert_called_once()
