"""Synthetic parser, lifecycle, orchestration and rejection tests. No native credit."""
from contextlib import ExitStack, redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import collect
import comparison
import exports
import gate
import journal
import lab
import lab_evidence as ev
import sessions
from inventory import CANCEL, IMPORT, SAVE, Invalid
from test_journal import source
from test_qualification import sample_scope, sample_record
from test_sessions import DEVICE, OTHER, record

BLOCKED = "0101100111"
ACTION = "1001110111"


def envelope(method, nodes):
    return {"testIdentifier": method.split("/", 1)[1] + "()", "testRuns": [{"activities": nodes}]}


def activity(mode, i, ms, event):
    return {"title": f"MK10A[{mode} {i} {ms} {event}]"}


def sample(mode):
    saving, swift = mode.endswith("Saves"), mode.startswith("swift")
    nodes = [activity(mode, 0, 0, "open")]
    nodes[0]["childActivities"] = [activity(mode, 0, 0, "schema")]
    trace = []
    profile = BLOCKED if saving else ACTION
    site = "folder" if saving else "cancel"
    for i, token in enumerate((DEVICE, OTHER) if saving else [DEVICE], start=1):
        def add(ms, key):
            trace.append(f"{mode} {i} {100*i+ms} {key}")
        add(2, "request MediaKit-" + token)
        if swift:
            add(3, "bound")
        add(5, "settled")
        if swift:
            add(10, "clear")
            if saving:
                add(11, "completionSave")
        else:
            add(11, "delegateSave" if saving else "delegateCancel")
        add(12, "gone")
        if not saving:
            add(14, "discard")
        for ms, key in [(1, "present"), (6, "profile "+profile), (7, "profile "+profile),
                        (8, "tap "+site+" "+profile), (9, "sent"), (13, "retained")]:
            nodes.append(activity(mode, i, 100*i+ms, key))
        if not saving:
            nodes.append(activity(mode, i, 115, "discarded"))
    nodes.append(activity(mode, 0, 300, "end"))
    return envelope(ev.method(mode), nodes), "\n".join(trace).encode("ascii")


def checked(mode):
    payload, signal = sample(mode)
    events = ev.events(mode, payload)
    app, names = ev.signals(mode, signal)
    return events, app, names


def result(mode, root):
    if mode in ev.METHODS:
        events, app, _ = checked(mode)
        proof = sample_record("files")["result"]["exports"] if mode.endswith("Saves") else None
        return dict(methods=[ev.method(mode)], app=app, ui=events, exports=proof,
                    sample=lab.sample_digest(root))
    legacy = record(mode)
    return dict(cases=legacy["cases"], flows=legacy["flows"], exports=legacy["exports"],
                journal=legacy.get("journal") or {k: record("sequence")["journal"][k]
                                                 for k in legacy["cases"]["passed"]},
                cancellation=legacy.get("cancellation"))


class Lab(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.log = io.StringIO()
        quiet = redirect_stdout(self.log)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def test_nested_v9_proofs_keep_order(self):
        for mode in ("sequence", "cancel"):
            v = record(mode)
            capsules = {m: envelope(m, data["activities"]) for m, data in source(mode).items()}
            self.assertEqual(journal.examine(mode, capsules, v["cases"]["comparison"], ""), v["journal"])

    def test_ci9_counts_traversal_only(self):
        # Replicate the reported shape/counts, never invent a successful historical receipt.
        for method, qty, titles, names, children in [
                (CANCEL, 40, 555, 7, 13), (IMPORT, 2, 88, 0, 8),
                (SAVE, 0, 103, 19, 20), (CANCEL, 41, 580, 7, 13)]:
            entries = [{"title": "MK9A[partial]"} for _ in range(qty)]
            entries.extend({"title": "ordinary"} for _ in range(titles-qty))
            for row in entries[:children]:
                row["childActivities"] = []
            for row in entries[-names:] if names else []:
                row["name"] = "unrelated"
            packet = envelope(method, entries)
            self.assertEqual(comparison.ordered(packet, method, "both"), ["MK9A[partial]"] * qty)
            with self.assertRaises(Invalid):
                journal.examine({CANCEL: "cancel", IMPORT: "importer", SAVE: "saves"}[method],
                                {method: packet}, None, "")

    def test_reject_ambiguous_method_containers(self):
        raw = envelope(IMPORT, source("sequence")[IMPORT]["activities"])
        for altered in [{**raw, "testRuns": v} for v in (None, [], raw["testRuns"]*2, [{}])] + [
                {**raw, "testIdentifier": SAVE}, {"testRuns": raw["testRuns"]},
                {**raw, "childActivities": []}, {**raw, "activities": []}, {"children": [raw]},
                {**raw, "other": {"testIdentifier": SAVE}}, {**raw, "note": "MK9A[noise]"}]:
            with self.assertRaises(Invalid):
                comparison.ordered(altered, IMPORT, "both")

    def test_nested_invalid_child_shapes_or_names_rejected(self):
        for node in ({"name": "MK9A[one]"}, {"childActivities": {}}, {"childActivities": None},
                     {"childActivities": [[]]}, {"childActivities": ["foreign"]}):
            with self.assertRaises(Invalid):
                comparison.ordered(envelope(IMPORT, [node]), IMPORT, "both")

    def test_partial_ci9_shape_never_proves_interaction(self):
        # Synthetic order/times inside the reported endpoints. No reconstructed native receipts.
        for start, end, blocked, absent in [(20369, 110389, 33, 2), (46956, 137322, 35, 1)]:
            observed = (["noTarget 00 unknown --- unknown"]*absent
                        + ["unavailable 00 unknown --- unknown"]
                        + ["blockedWrapper 01 cancel 011 unknown"]*blocked
                        + ["deadlineAfter 01 cancel 011 unknown"])
            rows = [f"cancel open {start}"]
            for i, value in enumerate(observed, 1):
                t = start + (i-1)*2000
                stop = end if i == len(observed) else t+1000
                rows.append(f"cancel trial {i} {t} {stop} {value}")
            rows += [f"cancel end {len(observed)} {end} deadlineAfter",
                     f"cancel probe {end} {end+1} complete 0100006010 unknown"]
            nodes = [{"title": f"MK7A[MKDiscover v=7 ms={start}]"}]
            nodes += [{"title": "MK9A["+r+"]"} for r in rows]
            source = envelope(CANCEL, nodes)
            self.assertEqual(comparison.ordered(source, CANCEL, "MK9A"), rows)
            self.assertFalse(journal.scan(rows, None))
            with self.assertRaisesRegex(Invalid, "missing validated journal"):
                journal.examine("cancel", {CANCEL: source}, None, "")
            self.assertIn("unresolved or partial", self.log.getvalue())

    def test_no_mirror_completion_or_method_splice(self):
        raw = envelope(SAVE, [])
        rows = record("sequence")["journal"][SAVE]
        log = "\n".join("MK9D["+r+"]" for r in rows)
        with self.assertRaises(Invalid):
            journal.examine("saves", {SAVE: raw}, None, log)
        raw = envelope(SAVE, [{"title": "MK9A["+r+"]"} for r in reversed(rows)])
        with self.assertRaises(Invalid):
            journal.examine("saves", {SAVE: raw}, None, log)

    def test_partial_requests_have_named_rejection(self):
        for private in ({"cancel": {DEVICE}}, {"cancel": {DEVICE}, "save": {OTHER}},
                        {"cancel": {DEVICE}, "save": {"private", OTHER}}):
            with self.assertRaisesRegex(Invalid, "missing-or-invalid-save-requests"):
                sessions.verify_names("sequence", self.root, private)
        with self.assertRaisesRegex(Invalid, "missing-or-invalid-cancel-requests"):
            sessions.verify_names("sequence", self.root, {})
        self.assertNotIn(DEVICE, self.log.getvalue())

    def test_trace_required_even_for_empty_provider(self):
        with patch.object(exports, "discover", return_value=self.root), \
                patch.object(exports, "destination", return_value=[]), patch.object(sessions, "read", return_value=[]):
            with self.assertRaisesRegex(Invalid, "missing-cancellation-trace"):
                sessions.cancellation("cancel", DEVICE, self.root, self.root, {"cancel": {OTHER}})

    def test_calibration_requires_nested_child(self):
        mode = "swiftCancel"
        raw, _ = sample(mode)
        a = raw["testRuns"][0]["activities"]
        a.insert(1, a[0].pop("childActivities")[0])
        with self.assertRaisesRegex(Invalid, "calibration"):
            ev.events(mode, raw)

    def test_schema_conflicts_fail_closed(self):
        mode = "kitCancel"
        raw, _ = sample(mode)
        for altered in [{**raw, "testRuns": raw["testRuns"]*2}, {**raw, "testIdentifier": "other"},
                        {**raw, "foo": "MK10A[foreign]"}, {**raw, "foo": "MK9A[foreign]"},
                        {**raw, "name": raw["testRuns"][0]["activities"][0]["title"]}]:
            with self.assertRaises(Invalid):
                ev.events(mode, altered)
        with self.assertRaises(Invalid):
            gate.decode('{"testRuns":[],"testRuns":[]}')

    def test_four_reference_protocols(self):
        for mode in ev.METHODS:
            ui, app, names = checked(mode)
            saving = mode.endswith("Saves")
            self.assertEqual(ev.correlate(mode, ui, app), "folder" if saving else "cancel")
            self.assertEqual(len(names), 2 if saving else 1)
        self.assertNotIn(DEVICE, self.log.getvalue())
        self.assertNotIn(OTHER, self.log.getvalue())

    def test_swift_explicit_or_silent_cancellation(self):
        mode = "swiftCancel"
        ui, app, _ = checked(mode)
        app.insert(-2, (1, 111, "completionCancel"))
        self.assertEqual(ev.correlate(mode, ui, app), "cancel")
        app.insert(-2, (1, 111, "completionCancel"))
        with self.assertRaises(Invalid):
            ev.correlate(mode, ui, app)

    def test_missing_changed_or_duplicate_events(self):
        for mode in ev.METHODS:
            ui, app, _ = checked(mode)
            for which, rows in enumerate((ui, app)):
                for j in range(len(rows)):
                    for changed in (rows[:j]+rows[j+1:], rows[:j]+rows[j:j+1]+rows[j:]):
                        # Additional identical measurements are permitted. Interaction markers are unique.
                        if len(changed) > len(rows) and rows[j][-1].startswith("profile "):
                            continue
                        with self.subTest(mode=mode, stream=which, index=j), self.assertRaises(Invalid):
                            ev.correlate(mode, ui if which else changed, changed if which else app)

    def test_nonhittable_wrapper_ambiguity_and_false_tap(self):
        self.assertFalse(ev.actionable(BLOCKED, False))
        self.assertTrue(ev.actionable(BLOCKED, True))
        for v in [BLOCKED, "1101110111", "2001110111", "1001100111", "1001110110",
                  "1001110101", "1011110111", "1001111111", "1001210111"]:
            mode = "swiftCancel"
            ui, app, _ = checked(mode)
            replacement = [(i, ms, e.replace(ACTION, v)) for i, ms, e in ui]
            with self.assertRaises(Invalid):
                ev.correlate(mode, replacement, app)

    def test_wrong_delegate_or_conflicting_result(self):
        for mode in ev.METHODS:
            ui, app, _ = checked(mode)
            for bad in ["invalid", "delegateSave", "completionSave", "delegateCancel", "completionCancel"]:
                with self.assertRaises(Invalid):
                    ev.correlate(mode, ui, app[:2]+[(1, 104, bad)]+app[2:])

    def test_reject_premature_and_stale_action(self):
        ui, app, _ = checked("kitCancel")
        for ms in [101, 113, 100001]:
            with self.assertRaises(Invalid):
                ev.correlate("kitCancel", [(i, ms if k.startswith("tap") else t, k) for i, t, k in ui], app)
        with self.assertRaises(Invalid):
            ev.correlate("kitCancel", ui, [(i, 107 if k == "settled" else t, k) for i, t, k in app])

    def test_token_and_clock_spoof(self):
        _, signal = sample("kitSaves")
        for bad in (signal.replace(OTHER.encode(), DEVICE.encode()), signal.replace(b"102", b"999"),
                    signal.replace(b"kitSaves", b"swiftSaves"), signal + b" private-string"):
            with self.assertRaises(Invalid):
                ev.signals("kitSaves", bad)
        self.assertNotIn("private-string", self.log.getvalue())

    def test_ui_result_rejects_wrong_class_skips_or_duplicates(self):
        mode = "kitSaves"
        method = ev.method(mode)
        leaf = dict(nodeType="Test Case", name=ev.METHODS[mode]+"()", result="Passed",
                    nodeIdentifier=method.split("/", 1)[1]+"()")
        self.assertEqual(collect.exact_cases([method], {"testNodes": [leaf]}), [method])
        for bad in [[], [leaf, leaf], [dict(leaf, result="Skipped")], [dict(leaf, nodeIdentifier=SAVE)]]:
            with self.assertRaises(Invalid):
                collect.exact_cases([method], {"testNodes": bad})

    def test_commands_single_method_and_no_signing(self):
        with patch.dict(os.environ, SIMULATOR_ID=DEVICE):
            for mode in ev.METHODS:
                args = lab.command(self.root, self.root, mode)
                self.assertEqual([a for a in args if a.startswith("-only-testing:")],
                                 ["-only-testing:"+ev.method(mode)])
                self.assertIn("test-without-building", args)
                self.assertIn("CODE_SIGNING_ALLOWED=NO", args)
                self.assertNotIn("-retry-tests-on-failure", args)
            self.assertIn("build-for-testing", lab.command(self.root, self.root))

    def test_host_checks_independent_of_missing_tokens(self):
        with patch.object(sessions, "verify_destination") as verify, \
                patch.object(exports, "discover", return_value=self.root), \
                patch.object(exports, "destination", return_value=[]), patch.object(sessions, "read", return_value=[]):
            with self.assertRaisesRegex(Invalid, "missing-or-invalid-request"):
                lab.host("saves", self.root, DEVICE, self.root, b"synthetic", None)
            verify.assert_called_once()

    def test_independent_host_requires_byte_identity(self):
        with patch.object(sessions, "verify_destination", return_value={}), \
                patch.object(exports, "discover", return_value=self.root), \
                patch.object(exports, "destination", return_value=[]), patch.object(sessions, "read", return_value=[]):
            for uid in [OTHER, DEVICE]:
                (self.root / ("MediaKit-"+uid+".jpg")).write_bytes(b"nonimage")
            with self.assertRaisesRegex(Invalid, "differs from sample"):
                lab.host("kitSaves", self.root, DEVICE, self.root, b"synthetic", {DEVICE, OTHER}, b"other")

    def test_known_incomplete_cancellation_cannot_be_hidden(self):
        failures = []
        def fail():
            raise Invalid("missing interaction")
        lab.attempt(failures, "cancel", fail)
        lab.attempt(failures, "save", lambda: True)
        self.assertEqual(failures, ["cancel"])

    def test_shape_diagnostics_do_not_emit_arbitrary_keys_or_text(self):
        ev.schema_shape({"private-key": [{"title": "MK10A[private text]"}]})
        self.assertNotIn("private", self.log.getvalue())
        self.assertIn("?.[].title", self.log.getvalue())

    def test_real_partition_can_supply_activities_after_failure_without_credit(self):
        mode = "swiftCancel"
        packet, _ = sample(mode)
        leaf = dict(nodeType="Test Case", name=ev.METHODS[mode]+"()", result="Failed",
                    nodeIdentifier=ev.method(mode).split("/", 1)[1]+"()")
        captured = {"status": 65}
        with patch.object(collect, "read_result", side_effect=[{"testNodes":[leaf]}, packet]), \
                self.assertRaisesRegex(Invalid, "missing, skipped or failed"):
            lab.read_lab(self.root, mode, captured)
        self.assertEqual(captured["payload"], packet)

    def arrangements(self):
        (self.root / "ci").mkdir()
        (self.root / "ci/reopen.swift").touch()
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, RUNNER_TEMP=str(self.root)))
        stack.enter_context(patch.object(sessions, "create", return_value=(DEVICE, self.root)))
        stack.enter_context(patch.object(sessions, "require_same", return_value="Shutdown"))
        stack.enter_context(patch.object(exports, "prepare"))
        stack.enter_context(patch.object(exports, "discover", return_value=self.root))
        stack.enter_context(patch.object(exports, "fixture", return_value=b"unit input"))
        return stack

    def test_order_preserves_failure_and_still_observes_save(self):
        stack = self.arrangements()
        sequence = []
        def observe(mode, root, folder, device, data, source, failures, private):
            sequence.append(mode)
            if mode == "cancel":
                failures.append("cancel")
                private.update(trace=["controller=picker attached=1 moving=0"], cancel={DEVICE})
            return {}
        stack.enter_context(patch.object(lab, "control_trial", side_effect=observe))
        stop = stack.enter_context(patch.object(sessions, "shutdown"))
        with self.assertRaisesRegex(Invalid, "incomplete session evidence"):
            lab.session("afterCancel", self.root, sample_scope(), lab.TOOLS)
        self.assertEqual(sequence, ["cancel", "saves"])
        self.assertIn("missing-or-invalid-save-requests", self.log.getvalue())
        stop.assert_called_once()
        self.assertFalse((self.root / "afterCancel/verified.json").exists())

    def test_no_unmeasured_order_or_false_success_on_cleanup_failure(self):
        stack = self.arrangements()
        trial = stack.enter_context(patch.object(lab, "control_trial", return_value={}))
        stack.enter_context(patch.object(sessions, "shutdown", side_effect=Invalid("secondary")))
        with self.assertRaisesRegex(Invalid, "no settled preceding picker"):
            lab.session("afterCancel", self.root, sample_scope(), lab.TOOLS)
        trial.assert_called_once()
        self.assertIn("secondary-cleanup", self.log.getvalue())
        self.assertFalse((self.root / "afterCancel/verified.json").exists())

    def test_missing_toolchain_never_builds(self):
        with patch.dict(os.environ, GITHUB_JOB="targeted", RUNNER_OS="macOS", RUNNER_TEMP=str(self.root),
                        RUNNER_ENVIRONMENT="github-hosted"), patch.object(gate, "context"), \
                patch.object(sessions, "tools", return_value={**lab.TOOLS, "runtime":"26.4"}), \
                patch.object(lab, "fixture") as prep, self.assertRaisesRegex(Invalid, "toolchain"):
            lab.main("build")
        prep.assert_not_called()

    def matrix(self):
        (self.root / "input.jpg").write_bytes(b"synthetic protocol only")
        for i, lane in enumerate(lab.LANES):
            base = self.root / lane
            base.mkdir()
            sessions.write(base / "owned.json", dict(id=DEVICE[:-1]+str(i), path=str(base.resolve()),
                           name="PickerLab-CI10-"+lane, model="model", runtime="runtime"))
            sessions.write(base / "directory.json", [1, i])
            results = {m: result(m, self.root) for m in lab.CONTROL.get(lane, (lane,))}
            sessions.write(base / "verified.json", dict(lane=lane, scope=sample_scope(), results=results,
                           original=exports.HEIC, shutdown=True, device=DEVICE[:-1]+str(i), directory=[1,i]))
        return {k: dict(outcome="success", conclusion="success")
                for k in ("pinned", "tools", "control", "build", *lab.LANES)}

    def test_distinct_complete_matrix_and_missing_steps(self):
        steps = self.matrix()
        lab.report(self.root, sample_scope(), steps)
        for k in steps:
            for outcome in ["skipped", "failure", "cancelled", None]:
                with self.assertRaises(Invalid):
                    lab.report(self.root, sample_scope(), {**steps, k: dict(outcome=outcome, conclusion="success")})

    def test_reused_directory_or_unattributed_session(self):
        steps = self.matrix()
        for k, v in [("lane", "other"), ("scope", {}), ("shutdown", False), ("results", {}),
                     ("original", "bad")]:
            path = self.root / "kitSaves/verified.json"
            good = sessions.read(path)
            path.write_text(json.dumps({**good, k:v}))
            with self.assertRaises(Invalid):
                lab.report(self.root, sample_scope(), steps)
            path.write_text(json.dumps(good))
        (self.root / "kitSaves/directory.json").write_text("[1,0]")
        with self.assertRaises(Invalid):
            lab.report(self.root, sample_scope(), steps)
        path = self.root / "kitSaves/verified.json"
        path.write_text(json.dumps({**sessions.read(path), "directory": [1, 0]}))
        with self.assertRaises(Invalid):
            lab.report(self.root, sample_scope(), steps)

    def test_missing_export_or_incomplete_reopening(self):
        steps = self.matrix()
        path = self.root / "afterCancel/verified.json"
        good = sessions.read(path)
        for bad in [None, {}, {"reopened":0}]:
            obj = deepcopy(good)
            obj["results"]["saves"]["exports"] = bad
            path.write_text(json.dumps(obj))
            with self.assertRaises(Invalid):
                lab.report(self.root, sample_scope(), steps)
