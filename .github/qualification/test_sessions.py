"""Offline protocol tests. All identities, device responses and observations are synthetic."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import collect
import native
import sessions as s
from inventory import CANCEL, IMPORT, SAVE, Invalid, SESSIONS, audits, ids
from test_qualification import sample_record, sample_scope

MODEL = "com.apple.CoreSimulator.SimDeviceType.iPhone-Air"
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-26-5"
TOOLS = sample_record("files")["result"]["tools"]
DEVICE = "00000000-0000-0000-0000-000000000001"
OTHER = "00000000-0000-0000-0000-000000000002"


def device(uuid, name, base, **changes):
    return {**dict(udid=uuid, name=name, deviceTypeIdentifier=MODEL, dataPath=str(base),
                   isAvailable=True, state="Shutdown"), **changes}


def inv(*devices):
    return {"devices": {RUNTIME: list(devices)},
            "runtimes": [dict(identifier=RUNTIME, version="26.5", isAvailable=True)]}


def comparison(route="button", last=5):
    result = ["MKDiscover v=7 ms=5"]
    for index, stage, start in [(last-1, "first", 1100), (last, "second", 1400), (last, "fresh", 1450)]:
        result.append(f"MKScope v=7 stage={stage} i={index} from={start} to={start+25} "
                      f"owner=navigation route={route} witness=save semantic=cancel unique=1 same=1 "
                      "active=1 alerts=0 presenter=0 hit=11 conflict=0")
    return result + [f"MKChosen v=7 i={last} route={route}", f"MKExit v=7 route={route} phase=selected",
                     "MKAct v=7 ms=1500", "MKDone v=7 ms=1600", f"MKExit v=7 route={route} phase=returned ms=2000"]


def record(lane):
    flows = {k: {"requests": 2 if k == "save" else int(k in s.FLOWS[lane]),
                 "successes": 2 if k == "save" else 0} for k in s.probes(lane)}
    cases = dict(passed=ids(lane), audits=audits(lane))
    extra = {}
    if lane in ("sequence", "cancel"):
        cases["exit"] = "button"
        cases["source"] = {"method": CANCEL, "session": lane, "stream": "activities-v7"}
        last = 5 if lane == "sequence" else 3
        cases["comparison"] = comparison(last=last)
        journal = {CANCEL: ["cancel open 5"] + [
            f"cancel trial {i} {5+(i-1)*250} {5+(i-1)*250} noTarget 00 unknown --- unknown"
            for i in range(1, last-1)] + [
            f"cancel trial {last-1} 1100 1125 first 10 cancel 111 navigation",
            f"cancel trial {last} 1400 1425 repeat 10 cancel 111 navigation",
            f"cancel fresh {last} 1450 1475 verified 10 cancel 111 navigation",
            f"cancel action {last} 1476 1600 tapped 10 cancel 111 navigation",
            f"cancel end {last} 1601 tapped"]}
        if lane == "sequence":
            journal[IMPORT] = ["import probe 10 100 complete 1001000010 unknown", "import returned 500"]
            journal[SAVE] = ["save confirmed 1 15 20", "save confirmed 2 30 40"]
        extra["journal"] = journal
        clear = "ms=1550 event=cleared active=1 controller=none attached=0 moving=0 sheet=0 locked=0"
        rows = trace("launch", "request", "bound", "sample")
        for i in range(3):
            rows[i] = rows[i].replace("picker attached=1", "none attached=0").replace("sheet=1", "sheet=0")
        extra["cancellation"] = dict(trace=rows + [clear],
                                     cancelExports=0, matchedSaves=2 if lane=="sequence" else 0)
    return dict(lane=lane, scope=sample_scope(), prepared="provider" if s.FLOWS[lane] else "boot",
                launch={"screens":"installed", "sequence":"registry"}.get(lane, "standard"),
                cases=cases, original=True, flows=flows, **extra,
                exports=sample_record("files")["result"]["exports"] if "save" in flows else None)


def trace(*events):
    return [f"ms={i} event={event} active=1 controller=picker attached=1 moving=0 sheet=1 locked=0"
            for i, event in enumerate(events)]


class Protocol(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.log = io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(self.log))
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(patch.dict(os.environ, RUNNER_TEMP=str(self.root), SIMULATOR_ID=DEVICE))
        self.old = device(DEVICE, "iPhone Air", self.root / "old")
        self.new = device(OTHER, "MediaKit-CI7-cancel", self.root / "new")
        self.steps = {k: dict(outcome="success", conclusion="success") for k in s.STEPS}

    def test_exact_comparison_design(self):
        self.assertEqual(SESSIONS, ("sequence", "saves", "cancel", "importer", "screens"))
        self.assertEqual([ids(k) for k in SESSIONS[1:4]], [[SAVE], [CANCEL], [IMPORT]])
        self.assertEqual([len(audits(k)) for k in SESSIONS], [4, 1, 1, 0, 2])
        self.assertEqual(sorted(x for k in SESSIONS[1:] for x in ids(k)), ids("sequence"))
        for lane in SESSIONS:
            args = native.arguments(lane, "test", self.root / lane, OTHER, self.root)
            self.assertEqual(args[1], "test-without-building")
            self.assertEqual(args[args.index("-derivedDataPath")+1], str(self.root/"Derived"))
            self.assertEqual(args[args.index("-resultBundlePath")+1], str(self.root/lane/"suite.xcresult"))
            self.assertEqual([a.split(":", 1)[1] for a in args if a.startswith("-only-testing:")], ids(lane))
            self.assertEqual(args[args.index("-parallel-testing-enabled")+1], "NO")
            self.assertEqual(args[args.index("-test-timeouts-enabled")+1], "YES")
            self.assertNotIn("-retry-tests-on-failure", args)
            with self.assertRaises(Invalid):
                native.arguments(lane, "build", self.root, OTHER)

    def test_new_session_is_derived_from_verified_template(self):
        (self.root / "cancel").mkdir()
        ok = subprocess.CompletedProcess([], 0, OTHER.encode(), b"")
        with patch("sessions.inventory", side_effect=[inv(self.old), inv(self.old, self.new)]), \
                patch("exports.simctl", return_value=ok) as simctl:
            self.assertEqual(s.create(self.root, "cancel", TOOLS), (OTHER, self.root/"new"))
        simctl.assert_called_once_with("device-create", 120, "create", "MediaKit-CI7-cancel", MODEL, RUNTIME)
        self.assertNotIn(OTHER, self.log.getvalue())

    def test_create_refuses_reused_ambiguous_changed_or_active_simulator(self):
        variants = [dict(state="Booted"), dict(dataPath=self.old["dataPath"]), dict(isAvailable=False),
                    dict(deviceTypeIdentifier=MODEL+"-bad"), dict(name="private")]
        for entries in [[{**self.new, **v}] for v in variants] + [[], [self.new, self.new]]:
            with patch("sessions.inventory", side_effect=[inv(self.old), inv(self.old, *entries)]), \
                    patch("exports.simctl", return_value=subprocess.CompletedProcess([], 0, OTHER.encode())), \
                    self.assertRaises(Invalid):
                s.create(self.root, "cancel", TOOLS)
        for value in (None, subprocess.CompletedProcess([], 0, DEVICE.encode()),
                      subprocess.CompletedProcess([], 1, OTHER.encode())):
            with patch("sessions.inventory", return_value=inv(self.old)), patch("exports.simctl", return_value=value), \
                    self.assertRaises(Invalid):
                s.create(self.root, "cancel", TOOLS)

    def test_previously_owned_device_must_be_stopped(self):
        (self.root/"saves").mkdir()
        s.write(self.root/"saves/owned.json", {"id": OTHER, "path": str(self.root/"new")})
        with patch("sessions.inventory", return_value=inv(self.old, {**self.new, "state": "Booted"})), \
                patch("exports.simctl") as create, self.assertRaises(Invalid):
            s.create(self.root, "cancel", TOOLS)
        create.assert_not_called()

    def test_changed_runtime_and_path_rejected(self):
        with self.assertRaises(Invalid):
            s.template(inv(self.old), DEVICE, {**TOOLS, "runtime": "18.0"})
        s.write(self.root / "owned.json", dict(id=DEVICE, path=str(self.root), reported=str(self.root), model=MODEL,
                                              runtime=RUNTIME, name="sample"))
        changed = device(DEVICE, "sample", self.root/"other", state="Booted")
        (self.root/"other").mkdir()
        with patch("sessions.observe", return_value=json.dumps(inv(changed))), self.assertRaises(Invalid):
            s.require_same(DEVICE, self.root)

    def test_ordered_lifecycle_and_missing_cancellation_callback(self):
        request = ["request", "bound", "sample", "cleared"]
        for flow in ("cancel", "import"):
            self.assertEqual(s.transitions(flow, trace("launch", *request))["successes"], 0)
        both = ["launch"] + (request + ["success"])*2
        self.assertEqual(s.transitions("save", trace(*both))["successes"], 2)
        for bad in (both[:-1], both + ["failure"], both + ["cancelled"], both + ["bound"],
                    ["launch"] + request*2 + ["success", "success"], ["launch", "request", "request"]):
            with self.assertRaises(Invalid):
                s.transitions("save", trace(*bad))
        with self.assertRaises(Invalid):
            s.transitions("cancel", trace("launch", *request, "success"))

    def test_trace_and_xctest_redaction(self):
        valid = "\n".join(trace("launch", "request")).encode()
        self.assertEqual(len(s.trace_rows(valid)), 2)
        for raw in (b"", b"x"*17000, valid+b" /private/path", valid.replace(b"bound", b"hidden")+b"\nprivate",
                    b"\n".join(reversed(valid.splitlines())), valid.replace(b"event=request", b"event=freeText")):
            with self.assertRaises(Invalid):
                s.trace_rows(raw)
        collect.log_hints("MKBegin flow=save\nMKStep flow=second step=tapped active=1 /private/path\n"
                          "MKPoll ms=1234 complete=1 late=1 private\nMKStep flow=private step=tapped active=1\n"
                          "MKContext flow=export files=0 snapshot=1 windows=1 alerts=0 bars=2 sheets=1\n")
        for marker in ("MKBegin", "second", "late=1", "MKContext"):
            self.assertIn(marker, self.log.getvalue())
        self.assertNotIn("private", self.log.getvalue())

    def test_foreign_container_rejected(self):
        result = subprocess.CompletedProcess([], 0, b"/private/foreign")
        with patch("exports.simctl", return_value=result), self.assertRaises(Invalid):
            s.observations("cancel", OTHER, self.root)
        self.assertNotIn("foreign", self.log.getvalue())

    def test_observed_order_is_not_filter_order(self):
        log = self.root / "test.log"
        self.assertEqual(s.order(log), [])
        log.write_text("MKBegin flow=save\nMKBegin flow=private\nMKBegin flow=save\nMKBegin flow=import\n")
        self.assertEqual(s.order(log), ["save", "import"])

    def test_passed_activities_cannot_leak_arbitrary_fields(self):
        from test_qualification import sample_tree
        summary = dict(result="Passed", passedTests=1, totalTestCount=1, failedTests=0, skippedTests=0,
                       expectedFailures=0)
        data = {"details": "MKStep flow=second step=confirmed active=1 private-content"}
        with patch("collect.read_result", side_effect=[sample_tree("saves"), data, summary]):
            self.assertEqual(collect.collect("saves", self.root, 0), record("saves")["cases"])
        self.assertIn("step=confirmed", self.log.getvalue())
        self.assertNotIn("private-content", self.log.getvalue())

    def test_local_trace_binds_two_requests_to_one_session(self):
        app = self.root / "Containers/Data/Application/example"
        (app/"tmp").mkdir(parents=True)
        events = ["launch"] + ["request", "bound", "cleared", "success"]*2
        (app/"tmp/MKProbe-save").write_text("\n".join(trace(*events)))
        response = subprocess.CompletedProcess([], 0, str(app).encode())
        with patch("exports.simctl", return_value=response):
            self.assertEqual(s.observations("saves", OTHER, self.root), record("saves")["flows"])
            with self.assertRaises(Invalid):
                s.observations("sequence", OTHER, self.root)

    def test_prepare_failure_stops_lane_before_tests(self):
        with patch("exports.prepare", side_effect=SystemExit("blocked")), patch("native.run") as execute, \
                self.assertRaises(SystemExit):
            s.run_checks("saves", self.root, self.root, sample_scope(), OTHER, self.root)
        execute.assert_not_called()

    def test_failed_method_and_timeout_still_attempt_real_verification(self):
        for reason in [Invalid("failed XCTest"), subprocess.TimeoutExpired("private", 1)]:
            with patch("exports.prepare"), patch("sessions.require_same"), patch("sessions.pressure"), \
                    patch("native.run", side_effect=reason), patch("sessions.observations"), \
                    patch("sessions.verify_destination") as verify, self.assertRaises(Invalid):
                s.run_checks("saves", self.root, self.root, sample_scope(), OTHER, self.root)
            verify.assert_called_once_with("saves", OTHER, self.root, self.root, s.exports.fixture())
        self.assertNotIn("private", self.log.getvalue())

    def test_cancellation_never_becomes_success(self):
        with patch("exports.prepare"), patch("sessions.require_same"), patch("sessions.pressure"), \
                patch("native.run", side_effect=KeyboardInterrupt), patch("sessions.verify_destination") as verify, \
                self.assertRaises(KeyboardInterrupt):
            s.run_checks("saves", self.root, self.root, sample_scope(), OTHER, self.root)
        verify.assert_not_called()

    def test_cancellation_must_not_publish_a_file(self):
        with patch("exports.discover"), patch("exports.destination", return_value=[]), \
                patch("sessions.read", return_value=[]), patch("exports.copies", return_value=["unexpected"]), \
                self.assertRaises(Invalid):
            s.verify_destination("cancel", OTHER, self.root, self.root, b"")

    def test_missing_case_audit_proof_or_original_blocks_each_condition(self):
        for lane in SESSIONS:
            good = record(lane)
            s.validate(lane, good, sample_scope())
            for key in ("original", "lane", "cases", "scope", "prepared", "launch"):
                with self.assertRaises(Invalid):
                    s.validate(lane, {**good, key: None}, sample_scope())
            for key in ("passed", "audits"):
                if good["cases"][key]:
                    with patch.dict(good["cases"], {key: []}), self.assertRaises(Invalid):
                        s.validate(lane, good, sample_scope())
            if good["exports"]:
                for key in good["exports"]:
                    with patch.dict(good["exports"], {key: None}), self.assertRaises(Invalid):
                        s.validate(lane, good, sample_scope())

    def test_failed_steps_duplicate_device_and_missing_session_block_combination(self):
        for i, lane in enumerate(s.CURRENT):
            folder = self.root/lane
            folder.mkdir()
            s.write(folder/"owned.json", dict(id=DEVICE[:-1]+str(i), path=str(folder), reported=str(folder),
                                             name="MediaKit-CI7-"+lane, model=MODEL, runtime=RUNTIME))
            s.write(folder/"directory.json", [1, i+1])
            s.write(folder/"result.json", record(lane))
        def report():
            s.report(self.root, sample_scope(), TOOLS, self.steps)
        report()
        self.assertNotIn(str(self.root), self.log.getvalue())
        self.assertNotIn(DEVICE, self.log.getvalue())
        for step in s.STEPS:
            for state in ("failure", "cancelled", "skipped", None):
                with patch.dict(self.steps[step], outcome=state), self.assertRaises(Invalid):
                    report()
        for key, val in [("id", DEVICE), ("path", str(self.root/"cancel"))]:
            path = self.root/"sequence/owned.json"
            item = s.read(path)
            path.write_text(json.dumps({**item, key: val}))
            with self.assertRaises(Invalid):
                report()
            path.write_text(json.dumps(item))
        (self.root/"cancel/result.json").rename(self.root/"cancel/absent.json")
        with self.assertRaises(FileNotFoundError):
            report()


if __name__ == "__main__":
    unittest.main()
