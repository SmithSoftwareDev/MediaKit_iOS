"""Offline protocol tests. Never confer native evidence or drive a simulator."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import collect
import exports
import gate
from inventory import Invalid
import sessions
import visual
import visual_evidence as ev

KEYS = ("A0000001-0000-4000-8000-000000000001", "B0000002-0000-4000-8000-000000000002")
MODES = ("swiftVisual", "kitVisual")
CODE = "none literal wrapperBlocked buttonHit none unpaired aligned diagonal clear"
SCOPE = dict(app=gate.APP, tree=gate.TREE, run="3", attempt="1", ci="f"*40)
CLOCK = [2300, 5000, 180, 18]


def rows(index=0, code=CODE):
    return ["open " + KEYS[index], "schema", "calibrated 1", "baseline", "present 1000", "survey 2500 none literal",
            "frame 1 2600 2800 2900 0 " + code, "frame 2 3500 3800 3900 1 " + code, "end 2"]


def initialized(data):
    # Some existing transition scenarios use a synthetic launch origin of zero.
    return data[:2] + ["portrait request 0", "portrait returned 0"] + data[2:]


def with_scope(data):
    return initialized(launch_and_reference(data))


def launch_and_reference(data):
    ok = "foreground clear portrait valid "
    return data[:2] + [
        "scope launch 1 10 20 " + ok + "wait",
        "scope launch 2 270 280 " + ok + "ready",
        "handoff 290",
        "scope refBefore 1 300 310 " + ok + "ready",
        "scope refAfter 1 420 430 " + ok + "ready",
        "scope refVerify 1 700 710 " + ok + "ready",
    ] + data[2:]


def trace(index=0):
    return [[1, 1300, "request"]] + ([] if index else [[1, 1350, "bound"]]) + [[1, 2200, "settled"]]


def payload(index=0):
    mode = MODES[index]
    markers = [{"title": "MK14A[" + mode + " " + text + "]"} for text in with_scope(rows(index))]
    markers[0]["childActivities"] = [markers.pop(1)]
    return dict(testIdentifier=ev.method(mode)+"()", testRuns=[dict(activities=markers)])


def metrics():
    # No native credit. Match the synthetic reference and frame clocks above.
    def cost(key, time, peak, match, mark):
        calls = {"ref": 6, "baseline": 4, "survey": 2}.get(key, 28)
        # Three independently recorded ten-millisecond scope checks during calibration.
        scope = 30 if key == "ref" else 0
        return f"cost {key} 1 {time} 0 {scope} " + "0 "*11 + f"{calls} {peak} 0 {match} {mark} 0"
    return [cost("ref", "290 400 720", "anchors.lookup", "1 0 0", "diagonal"),
            cost("baseline", "730 800 850", "anchors.ready", "0 1 0", "noRegion"),
            cost("survey", "1000 2500 2550", "anchors.wait", "1 0 0", "noRegion"),
            cost("sample1", "2600 2800 2900", "save.hit", "1 0 1", "diagonal"),
            cost("sample2", "3500 3800 3900", "cancel.exists", "1 0 1", "diagonal"),
            "journal 16 40 6"]


def record(i):
    return dict(scope=SCOPE, mode=MODES[i], method=[ev.method(MODES[i])],
                sample="a"*64, original=exports.HEIC, providerEmpty=True,
                rows=with_scope(rows(i)), app=trace(i), token=KEYS[i].lower(), tick=CLOCK[:],
                partition=[2300, 2302, 2478], costs=metrics(),
                reading=["symbolHint", "wrapperBlocked", "none", "diagonal"],
                device=KEYS[1-i], directory=[12, 15+i], shutdown=True)


def verdict(data=None, beacon=None, events=None):
    return ev.outcome(MODES[0], with_scope(rows() if data is None else data),
                      trace() if events is None else events, CLOCK if beacon is None else beacon)


class Visibility(unittest.TestCase):
    def test_real_shape_with_two_native_path_types(self):
        for i, name in enumerate(MODES):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ev.journal(name, payload(i)), with_scope(rows(i)))

    def test_foreign_method_root_and_competing_run(self):
        data = payload()
        for extra in [dict(testIdentifier="bad"), dict(testRuns=[]), dict(testRuns=data["testRuns"]*2),
                      dict(activities=[]), dict(children=[]), dict(name="MK14A[foreign]"),
                      dict(other="MK9A[foreign]"), dict(other="MK14D[unbound]")]:
            with self.assertRaises(Invalid):
                ev.journal(MODES[0], {**data, **extra})

    def test_malformed_child_placement_and_misbound_marker(self):
        for i in range(3):
            data = payload()
            items = data["testRuns"][0]["activities"]
            if i == 0:
                items.insert(1, items[0].pop("childActivities")[0])
            elif i == 1:
                items[1]["title"] = "MK14A[kitVisual baseline]"
            else:
                items[0]["name"] = items[0]["title"]
            with self.assertRaises(Invalid):
                ev.journal(MODES[0], data)

    def test_every_required_receipt_and_chronology(self):
        data = rows()
        for i in range(len(data)):
            with self.assertRaises(Invalid):
                verdict(data[:i]+data[i+1:])
            with self.assertRaises(Invalid):
                verdict(data[:i]+[data[i]]+data[i:])
        for i in range(len(data)-1):
            wrong = data[:]
            wrong[i:i+2] = reversed(wrong[i:i+2])
            with self.assertRaises(Invalid):
                verdict(wrong)

    def test_only_observation_with_or_without_field(self):
        for index, name in enumerate(MODES):
            for field in ["none", "bound"]:
                data = rows(index, CODE.replace("buttonHit none", "buttonHit "+field))
                self.assertEqual(ev.outcome(name, with_scope(data), trace(index), CLOCK),
                                 ["symbolHint", "wrapperBlocked", field, "diagonal"])

    def test_absent_literal_never_means_absent_control(self):
        for hint in ["other", "lowContrast", "unlocated"]:
            self.assertEqual(verdict(rows(code=CODE.replace("diagonal", hint)))[0], "noLiteral")

    def test_literal_disabled_inert_and_enabled_are_distinct_observations(self):
        for role in ["wrapperBlocked", "wrapperDisabled", "wrapperHit", "buttonHit", "buttonDisabled"]:
            code = f"literal literal {role} buttonHit bound aligned aligned other clear"
            self.assertEqual(verdict(rows(code=code)), ["cancelText", role, "bound", "other"])

    def test_ambiguous_duplicate_or_conflicting(self):
        parts = CODE.split()
        for index, bad in enumerate([["multiple", "uncertain"], ["none", "multiple", "uncertain"],
                                     ["many", "changed", "conflict", "none"],
                                     ["many", "changed", "conflict", "buttonDisabled", "buttonBlocked",
                                      "wrapperHit", "wrapperDisabled", "none"],
                                     ["unbound", "changed", "many"], ["aligned", "disjoint"],
                                     ["unpaired", "disjoint"], ["uncalibrated", "bad"],
                                     ["overlap", "clipped", "obstruction", "busy"]]):
            for item in bad:
                code = " ".join(parts[:index]+[item]+parts[index+1:])
                with self.assertRaises(Invalid, msg=code):
                    verdict(rows(code=code))

    def test_contradictory_text_and_actions(self):
        for code in ["literal literal wrapperBlocked buttonHit none disjoint aligned diagonal clear",
                     "literal literal alternate buttonHit bound aligned aligned other clear",
                     "literal none buttonHit none none aligned unpaired other clear",
                     "literal literal none buttonHit bound aligned aligned other clear"]:
            with self.assertRaises(Invalid):
                verdict(rows(code=code))

    def test_survey_is_corroboration_only(self):
        data = rows()
        data[5] = "survey 2500 literal literal"
        self.assertEqual(verdict(data)[0], "symbolHint")
        with self.assertRaises(Invalid):
            verdict(data[:6]+["end 0"])
        for text in ["survey 999 none literal", "survey 3600 none literal", "survey 2500 unknown private"]:
            with self.assertRaises(Invalid):
                verdict(data[:5]+[text]+data[6:])

    def test_uncalibrated_mark_cannot_promote_symbol(self):
        data = rows()
        data[2] = "calibrated 0"
        with self.assertRaises(Invalid):
            verdict(data)
        self.assertEqual(verdict([r.replace("diagonal", "uncalibrated") for r in data])[0], "noLiteral")

    def test_stale_reversed_and_duplicate_screen_clocks(self):
        for stamps in ["2800 2800 2900", "3900 3800 4000", "3500 3600 3599",
                       "3500 3800 9001", "3500 3800 61000", "3500 13000 13010"]:
            data = rows()
            data[-2] = data[-2].replace("3500 3800 3900", stamps)
            with self.assertRaises(Invalid):
                verdict(data)

    def test_changed_ownership_or_gap(self):
        for tick in [[], [2300, 3700, 180, 10], [2700, 5000, 200, 14],
                     [2300, 5000, 2050, 2], [2300, 5000, 2090, 15], [2300, 5000, True, 15],
                     [2100, 5000, 200, 20]]:
            with self.assertRaises(Invalid):
                verdict(beacon=tick)

    def test_reject_nonconsecutive_or_false_stability(self):
        for index, source, replacement in [(-2, "3900 1", "3900 0"), (-3, "2900 0", "2900 1"),
                                           (-3, "diagonal", "other"), (-2, "frame 2", "frame 3")]:
            data = rows()
            data[index] = data[index].replace(source, replacement)
            with self.assertRaises(Invalid):
                verdict(data)

    def test_reject_every_unexpected_effect_or_dismissal_receipt(self):
        for name in ["gone", "discard", "invalid", "clear", "completionSave", "completionCancel",
                     "delegateSave", "delegateCancel", "settled", "retained", "sent", "tap cancel"]:
            with self.assertRaises(Invalid):
                verdict(events=trace()+[[1, 4111, name]])
            with self.assertRaises(Invalid):
                verdict(rows()[:-1]+[name, "end 2"])

    def test_no_implicit_success_on_missing_lifecycle(self):
        events = trace()
        for i in range(len(events)):
            with self.assertRaises(Invalid):
                verdict(events=events[:i]+events[i+1:])
        with self.assertRaises(Invalid):
            verdict(events=[[1, 990, "request"]]+events[1:])

    def test_privacy_reject_unknown_without_printing(self):
        sentinel = "PRIVATE_SENTINEL"
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            with self.assertRaises(Invalid):
                ev.frames(MODES[0], rows(code=CODE.replace("diagonal", sentinel)), emit=True)
            data = payload()
            data["testRuns"][0]["activities"].append({"title": sentinel})
            self.assertEqual(ev.journal(MODES[0], data), with_scope(rows()))
        self.assertNotIn(sentinel, stream.getvalue())
        self.assertNotIn(KEYS[0], stream.getvalue())


class Driver(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.steps = {name: dict(outcome="success", conclusion="success")
                      for name in ("pinned", "tools", "build", *MODES)}

    def fill(self):
        sessions.write(self.root / "visual-input.json", "a"*64)
        for i, mode in enumerate(MODES):
            p = record(i)
            folder = self.root / mode
            folder.mkdir()
            sessions.write(folder / "owned.json", dict(id=p["device"], name="PickerLab-CI14-"+mode,
                           path=str(self.root / str(i))))
            sessions.write(folder / "directory.json", p["directory"])
            sessions.write(folder / "visual.json", p)

    def report(self):
        with patch.object(visual.lab, "sample_digest", return_value="a"*64), contextlib.redirect_stdout(io.StringIO()):
            visual.report(self.root, SCOPE, self.steps)

    def test_command_exactly_one_observation_method(self):
        for mode in MODES:
            with patch.dict(os.environ, SIMULATOR_ID=KEYS[0]):
                args = visual.arguments(self.root, self.root / mode, mode)
            self.assertEqual(args[1], "test-without-building")
            self.assertEqual([i for i in args if i.startswith("-only-testing:")],
                             ["-only-testing:"+ev.method(mode)])
            self.assertIn("CODE_SIGNING_ALLOWED=NO", args)
            self.assertNotIn("-retry-tests-on-failure", args)

    def test_absence_of_export_is_insufficient(self):
        p = record(0)
        for field in p:
            with self.assertRaises(Invalid):
                visual.validate({k:v for k,v in p.items() if k != field}, MODES[0], SCOPE, "a"*64)
        for key, value in [("token", KEYS[1].lower()), ("shutdown", False), ("original", "wrong"),
                           ("providerEmpty", False), ("scope", {}), ("method", []), ("app", []),
                           ("reading", ["dismissed"]), ("cancel", True)]:
            with self.assertRaises(Invalid):
                visual.validate({**p, key:value}, MODES[0], SCOPE, "a"*64)

    def test_no_report_on_nonpassing_or_missing_steps(self):
        self.fill()
        self.report()
        for name in self.steps:
            for result in ["cancelled", "skipped", "failure", None]:
                for key in ["outcome", "conclusion"]:
                    with patch.dict(self.steps[name], {key:result}), self.assertRaises(Invalid):
                        self.report()

    def test_reject_reused_directory_token_or_device(self):
        self.fill()
        for field in ["directory", "device", "token"]:
            folder = self.root / MODES[1]
            bad = record(1)
            bad[field] = record(0)[field]
            if field == "token":
                bad["rows"][0] = rows()[0]
            if field == "device":
                owner = sessions.read(folder / "owned.json")
                (folder / "owned.json").write_text(json.dumps({**owner,"id":bad[field]}))
            (folder / "directory.json").write_text(json.dumps(bad["directory"]))
            (folder / "visual.json").write_text(json.dumps(bad))
            with self.assertRaises(Invalid):
                self.report()
            if field == "device":
                (folder / "owned.json").write_text(json.dumps(owner))

    def test_xctest_failure_preserves_diagnostic_data_without_credit(self):
        name = ev.method(MODES[0])
        def results(bundle, command, *extra):
            if command == "tests":
                return {"testNodes":[dict(nodeType="Test Case", name=name.split("/")[-1],
                                          nodeIdentifier=name, result="Failed")]}
            return payload()
        captured = {}
        with patch.object(collect, "read_result", side_effect=results), self.assertRaises(Invalid):
            visual.activities(self.root, MODES[0], 65, captured)
        self.assertEqual(captured["data"], payload())

    def test_xctest_must_pass_with_single_result(self):
        name = ev.method(MODES[0])
        tree = {"testNodes":[dict(nodeType="Test Case", name=name.split("/")[-1],
                                  nodeIdentifier=name, result="Passed")]}
        summary = dict(result="Passed", passedTests=1, totalTestCount=1, failedTests=0,
                       skippedTests=0, expectedFailures=0)
        for code, result in [(65,summary), (0,{**summary,"skippedTests":1}), (0,{**summary,"passedTests":2})]:
            with patch.object(collect, "read_result", side_effect=[tree, payload(), result]), self.assertRaises(Invalid):
                visual.activities(self.root, MODES[0], code, {})
        with patch.object(collect, "read_result", side_effect=[tree, payload(), summary]):
            self.assertEqual(visual.activities(self.root, MODES[0], 0, {}), [name])

    def test_no_provider_alias_or_renamed_output(self):
        (self.root / "nested").mkdir()
        (self.root / "nested" / "rogue.JPEG").write_bytes(b"synthetic")
        with self.assertRaises(Invalid):
            sessions.match_local(self.root, set())

    def test_primary_preserved_when_shutdown_fails(self):
        mode = MODES[0]
        with patch.dict(os.environ, RUNNER_TEMP=str(self.root)), \
                patch.object(exports, "fixture", return_value=b"original"), \
                patch.object(sessions, "create", return_value=(KEYS[0], self.root)), \
                patch.object(exports, "prepare", side_effect=Invalid("primary")), \
                patch.object(sessions, "shutdown", side_effect=Invalid("secondary")), \
                contextlib.redirect_stdout(io.StringIO()):
            import hashlib
            (self.root / "input.jpg").write_bytes(b"input")
            sessions.write(self.root / "visual-input.json", hashlib.sha256(b"input").hexdigest())
            with self.assertRaisesRegex(Invalid, "primary"):
                visual.session(self.root, mode, SCOPE, {})


class Witness(unittest.TestCase):
    """Temporary synthetic files only. No simulator, picker or native credit."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name).resolve()
        self.app = self.data / "Containers/Data/Application/example"
        self.tmp = self.app / "tmp"
        self.tmp.mkdir(parents=True)
        self.request, self.foreign = (self.tmp / ("MediaKit-" + k + ".jpg") for k in KEYS)
        self.sample = b"synthetic-input"
        self.token = KEYS[0].lower()
        self.output = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.output))
        self.enterContext(patch.object(sessions, "observe", return_value=str(self.app).encode()))

    def tearDown(self):
        for secret in (str(self.app), self.sample.decode(), *KEYS):
            self.assertNotIn(secret.lower(), self.output.getvalue().lower())

    def write_trace(self, index):
        records = [f"{MODES[index]} {i} {ms} {event}" for i, ms, event in trace(index)]
        records[0] += " MediaKit-" + KEYS[0]
        (self.tmp / "LabTrace").write_text("\n".join(records))
        (self.tmp / "VisualWitness").write_text(MODES[index] + " 2300 5000 180 18 2300 2302 2478")

    def test_trace_file_and_failure_predicate_are_distinct(self):
        for name, role in (("LabTrace", "lifecycle"), ("VisualWitness", "coverage")):
            for reason in ("absent", "link", "nonregular", "empty", "oversize"):
                self.write_trace(1)
                path = self.tmp / name
                path.unlink()
                if reason == "link":
                    path.symlink_to(self.request)
                elif reason == "nonregular":
                    path.mkdir()
                elif reason in ("empty", "oversize"):
                    path.write_bytes(b"x" * (4097 if reason == "oversize" else 0))
                start = self.output.tell()
                with self.assertRaises(Invalid):
                    visual.local_trace(MODES[1], KEYS[1], self.data, self.token)
                out = self.output.getvalue()[start:]
                self.assertIn(f"MK15 kitVisual trace {role} {reason}", out)
                self.assertEqual("lifecycle request@" in out, role == "coverage")
                if reason == "nonregular":
                    path.rmdir()
                elif path.is_symlink():
                    path.unlink()

    def test_unbound_trace_never_reaches_staging(self):
        self.write_trace(0)
        for token in (None, KEYS[1].lower()):
            with self.assertRaisesRegex(Invalid, "unbound request"):
                visual.local_trace(MODES[0], KEYS[1], self.data, token)
        self.assertNotIn("lifecycle request@", self.output.getvalue())

    def test_swift_staging_even_identical_is_rejected(self):
        visual.check_staging(MODES[0], self.tmp, self.token, self.sample)
        self.foreign.write_bytes(b"foreign")
        with patch.object(os, "open", side_effect=AssertionError("foreign read")), self.assertRaises(Invalid):
            visual.check_staging(MODES[0], self.tmp, self.token, self.sample)
        self.assertIn("count 1 identity foreign size unchecked content unchecked", self.output.getvalue())
        self.request.write_bytes(self.sample)
        for role in ("requestPlusOther", "request"):
            with self.assertRaisesRegex(Invalid, "staging policy mismatch"):
                visual.check_staging(MODES[0], self.tmp, self.token, self.sample)
            self.assertIn(f"identity {role} size equal content equal", self.output.getvalue())
            self.foreign.unlink(missing_ok=True)

    def test_kit_requires_only_the_exact_requested_sample(self):
        for payload, detail in ((None, "identity none"), (b"short", "size different content unchecked"),
                                (self.sample.upper(), "size equal content different")):
            if payload:
                self.request.write_bytes(payload)
            with self.assertRaises(Invalid):
                visual.check_staging(MODES[1], self.tmp, self.token, self.sample)
            self.assertIn(detail, self.output.getvalue())
        self.request.write_bytes(self.sample)
        visual.check_staging(MODES[1], self.tmp, self.token, self.sample)
        self.foreign.write_bytes(self.sample)
        with self.assertRaises(Invalid):
            visual.check_staging(MODES[1], self.tmp, self.token, self.sample)

    def test_staging_failure_preserves_continuity_without_passing_trial(self):
        self.write_trace(0)
        self.request.write_bytes(self.sample)
        (self.data / "input.jpg").write_bytes(self.sample)
        journal = payload()
        journal["testRuns"][0]["activities"].extend(
            {"title": "MK14A[swiftVisual " + row + "]"} for row in metrics())
        name = ev.method(MODES[0])
        tree = {"testNodes": [dict(nodeType="Test Case", name=name.split("/")[-1],
                                   nodeIdentifier=name, result="Passed")]}
        totals = dict(result="Passed", passedTests=1, totalTestCount=1, failedTests=0,
                      skippedTests=0, expectedFailures=0)
        with patch.dict(os.environ, SIMULATOR_ID=KEYS[1]), \
                patch.object(visual.subprocess, "run") as runner, \
                patch.object(collect, "read_result", side_effect=[tree, journal, totals]), \
                patch.object(sessions, "require_same"), patch.object(visual, "empty", return_value=True), \
                self.assertRaisesRegex(Invalid, "incomplete observation"):
            runner.return_value.returncode = 0
            visual.trial(self.data, self.data, MODES[0], SCOPE, KEYS[1], self.data, exports.fixture(), self.sample)
        out = self.output.getvalue()
        self.assertIn("max gap start end", out)
        self.assertIn("staging policy mismatch", out)
        self.assertNotIn("observation method passed", out)
        self.assertEqual(self.request.read_bytes(), self.sample)
