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

    def test_scoped_decision_and_original_witness_types(self):
        for role in comparison.ROLES:
            for owner in ("navigation", "toolbar", "sheet"):
                for anchor in ("field","save"):
                    events = [m.replace("owner=navigation", "owner="+owner).replace("witness=save", "witness="+anchor)
                              for m in marks(role)]
                    self.assertEqual(comparison.extract(events, ""), role)
                    self.assertEqual(comparison.validate(events, role), (1100, 1500, 2000))

    def test_partial_split_conflicting_or_late_evidence(self):
        events = marks()
        def mirror(lines):
            return "\n".join("MK7D["+x+"]" for x in lines)
        self.assertEqual(comparison.extract(events, mirror(events)), "button")
        for i in range(len(events)):
            with self.assertRaises(Invalid):
                comparison.extract(events[:i]+events[i+1:], mirror(events))
            with self.assertRaises(Invalid):
                comparison.extract(events+[events[i]], "")
            with self.assertRaises(Invalid):
                comparison.extract(events, mirror([events[i]]*2))
        for bad in (events[::-1], [events[6].replace("1500","1550")], [events[4].replace("i=5","i=3")]):
            with self.assertRaises(Invalid):
                comparison.extract(events, mirror(bad))

    def test_live_ambiguity_and_lost_semantic_descendant(self):
        for i in (1,2,3):
            for old,new in (("hit=11","hit=10"),("conflict=0","conflict=1"),("active=1","active=0"),
                            ("route=child","route=button"),("unique=1","unique=0"),("save","other"),
                            ("same=1","same=0"),("cancel","save"),("navigation","toolbar"),("alerts=0","alerts=1")):
                events=marks("child")
                events[i]=events[i].replace(old,new)
                with self.assertRaises(Invalid):
                    comparison.validate(events,"child")

    def test_only_allowlisted_observations(self):
        text=io.StringIO()
        inputs=["MK7D["+m+"]" for m in marks()]
        inputs+=["MK7A[private]", "MKScan v=7 event=stop i=5 from=100 to=300 reason=changed bars=2 active=1"]
        with redirect_stdout(text):
            collect.ui_markers("\n".join(m + " /private/" + DEVICE for m in inputs))
        self.assertNotIn("private", text.getvalue())
        self.assertNotIn(DEVICE, text.getvalue())
        for expected in marks()+[inputs[-1]]:
            self.assertIn(expected, text.getvalue())

    def test_reject_unsettled_or_unrelated_lifecycle(self):
        for lane in s.CURRENT:
            for old,new in (("ms=1550","ms=1500"),("ms=2 ","ms=1200 "),("ms=3 ","ms=1101 "),
                            ("attached=1","attached=0"),("active=1","active=0"),
                            ("controller=none","controller=picker"),("moving=0","moving=1")):
                data=record(lane)
                proof=data["cancellation"]
                proof["trace"]=[m.replace(old,new) for m in proof["trace"]]
                with self.subTest(change=new), self.assertRaises(Invalid):
                    s.validate(lane,data,sample_scope())
            for k,v in (("trace",[]),("matchedSaves",1),("cancelExports",1),("cancelExports",False)):
                data=record(lane)
                data["cancellation"][k]=v
                with self.assertRaises(Invalid):
                    s.validate(lane,data,sample_scope())

    def test_activity_provenance_and_order(self):
        events = marks()
        method = s.CANCEL.split("/", 1)[1] + "()"
        activity = [{"title": "MK7A["+m+"]"} for m in events]
        data = {"testIdentifier":method, "activities":[{"title":"group", "childActivities": activity}]}
        self.assertEqual(comparison.activities(method, data), events)
        for wrong in ("other", "Other/"+method, method+"bad"):
            with self.assertRaises(Invalid):
                comparison.activities(wrong, data)
            with self.assertRaises(Invalid):
                comparison.activities(method, {**data,"testIdentifier":wrong})
        for invalid in (activity[::-1],activity*2,activity[:-1],activity+[{"title":"MK7A[unknown]"}]):
            with self.assertRaises(Invalid):
                comparison.extract(comparison.activities(method,invalid), "")
        for lane in s.CURRENT:
            for bad in ({}, {"session":"other"}, record("sequence" if lane=="cancel" else "cancel")["cases"]["source"]):
                r=record(lane)
                r["cases"]["source"]=bad
                with self.assertRaises(Invalid):
                    s.validate(lane,r,sample_scope())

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
