"""Synthetic CI protocol tests. No Apple results, exported images or CI outputs are produced."""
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
import gate
import inventory
import native
import portable
from inventory import Invalid, audits, ids


def sample_tree(job):
    nodes = []
    for identity in ids(job):
        _, suite, method = identity.split("/")
        nodes.append({"nodeType": "Test Case", "name": method + "()",
                      "nodeIdentifier": suite + "/" + method + "()", "result": "Passed"})
    return {"testNodes": [{"nodeType": "Test Plan", "children": nodes}]}


def sample_record(job):
    if job == "portable":
        result = {"swift": "6.4.4", "runs": {
            m+"-"+g: inventory.portable(g) for m in inventory.MODES for g in ("core", "subset")}}
    else:
        result = {
            "cases": {"passed": ids(job), "audits": audits(job)},
            "tools": {"Xcode": "26.5", "build": "SAMPLE", "Swift": "6.3.2",
                      "iOS_sdk": "26.5", "simulator_sdk": "26.5", "runtime": "26.5",
                      "simulator": "iPhone Air"},
        }
        if job in ("files", "targeted"):
            result["exports"] = {"distinct": 2, "reopened": 2, "equal": True, "original": True,
                                 "pixels": True, "size": 123, "location": "folder"}
    return {"job": job, "result": result, "steps": dict.fromkeys(gate.STEPS[job], "success"),
            "scope": sample_scope()}


def sample_scope():
    return {"app": "synthetic", "tree": "sample", "run": "local", "ci": "fixture", "attempt": "1"}


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        redirect = contextlib.redirect_stdout(self.output)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.tree = sample_tree("ui")
        self.cases = self.tree["testNodes"][0]["children"]
        self.summary = {"result": "Passed", "totalTestCount": 2, "passedTests": 2,
                        "skippedTests": 0, "failedTests": 0, "expectedFailures": 0}

    def collected(self, status=0):
        with patch("collect.read_result", side_effect=[self.tree, self.summary]):
            return collect.collect("ui", Path("synthetic"), status)

    def test_inventory_exact_disjoint_partition(self):
        inventory.check_inventory()
        names = sum((ids(j) for j in inventory.NATIVE), [])
        self.assertEqual(len(set(names)), 50)
        self.assertEqual([len(ids(j)) for j in inventory.NATIVE], [45, 2, 3])
        self.assertEqual([len(audits(j)) for j in inventory.NATIVE], [0, 2, 2])
        self.assertEqual(ids("files"), [inventory.CANCEL, inventory.IMPORT, inventory.SAVE])
        self.assertEqual(audits("files"), [inventory.CANCEL, inventory.SAVE])

    def test_export_sheet_tests_share_one_serial_destination_and_both_audits(self):
        args = native.arguments("files", "test", Path("tmp"), "same")
        self.assertEqual(args[args.index("-parallel-testing-enabled") + 1], "NO")
        self.assertEqual([s for s in args if s.startswith("platform=")], ["platform=iOS Simulator,id=same"])
        self.assertEqual([a for a in args if a.startswith("-only-testing:")],
                         ["-only-testing:" + name for name in ids("files")])
        self.assertIn("MediaKitUITests/MediaKitUITests/testOpenFilesAndCancel", ids("files"))

    def test_neither_export_test_can_stand_in_for_the_other(self):
        for missing in (0, 1, 2):
            tree = sample_tree("files")
            del tree["testNodes"][0]["children"][missing]
            with self.assertRaises(Invalid):
                collect.extract("files", tree)

    def test_unmodified_ids_in_both_xcode_formats(self):
        self.cases[0]["nodeIdentifier"] = ids("ui")[0] + "()"
        self.assertEqual(self.collected(), {"passed": ids("ui"), "audits": audits("ui")})

    def test_duplicate_case_cannot_replace_missing_identity(self):
        self.cases[0] = self.cases[-1]
        with self.assertRaises(Invalid):
            self.collected()

    def test_unexpected_target_or_missing_class(self):
        for prefix in ("", "Foreign/", "Other/MediaKitUITests/"):
            self.cases[0]["nodeIdentifier"] = prefix + self.cases[0]["name"]
            with self.assertRaises(Invalid):
                self.collected()

    def test_another_partition_does_not_count(self):
        self.cases[0] = sample_tree("files")["testNodes"][0]["children"][0]
        with self.assertRaises(Invalid):
            self.collected()

    def test_missing_cases(self):
        for count in (1, 0):
            del self.cases[count:]
            with self.assertRaises(Invalid):
                self.collected()

    def test_skip_or_failure(self):
        for result in ("Failed", "Skipped", "Expected Failure", None):
            self.cases[0]["result"] = result
            with self.assertRaises(Invalid):
                collect.extract("ui", self.tree)

    def test_repeated_run(self):
        self.cases[0]["children"] = [{"nodeType": "Test Case Run", "result": "Failed"}]
        with self.assertRaises(Invalid):
            self.collected()

    def test_plan_result_conflict(self):
        self.tree["testNodes"][0]["result"] = "Failed"
        with self.assertRaises(Invalid):
            self.collected()

    def test_summary_conflict(self):
        for key, value in (("result", "Failed"), ("totalTestCount", 5), ("failedTests", 1),
                           ("passedTests", 1), ("skippedTests", 1), ("expectedFailures", 1),
                           ("testFailures", ["unexpected"]), ("totalTestCount", None)):
            with patch.dict(self.summary, {key: value}), self.assertRaises(Invalid):
                self.collected()

    def test_nonzero_or_cancelled_xcode_exit(self):
        for code in (65, 130, -15):
            with self.assertRaises(Invalid):
                self.collected(code)

    def test_result_timeout_cannot_pass(self):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("untrusted", 45)):
            with self.assertRaises(subprocess.TimeoutExpired):
                collect.collect("ui", Path("synthetic"), 0)

    def test_redacted_failure(self):
        collect.log_hints("error: MediaKitUITests.swift:81 sensitive-value not hittable\n"
                          "MKFiles matches=1 enabled=0 actionable=0 secret")
        self.assertIn("actionability", self.output.getvalue())
        self.assertIn("actionable=0", self.output.getvalue())
        for marker in ("sensitive-value", "secret"):
            self.assertNotIn(marker, self.output.getvalue())

    def test_failed_container_and_failed_child_are_not_a_parser_conflict(self):
        self.tree["testNodes"][0]["result"] = "Failed"
        self.cases[0]["result"] = "Failed"
        with self.assertRaisesRegex(Invalid, "failed XCTest"):
            collect.extract("ui", self.tree)
        self.assertIn("includes a failed method", self.output.getvalue())
        self.assertNotIn("Evidence conflict", self.output.getvalue())

    def test_failure_in_another_suite_cannot_explain_this_container(self):
        first, second = self.cases
        first["result"] = "Failed"
        tree = {"testNodes": [{"nodeType": "Test Suite", "result": "Failed", "children": [c]}
                              for c in (first, second)]}
        with self.assertRaises(Invalid):
            collect.extract("ui", tree)
        self.assertIn("without matching failed method", self.output.getvalue())

    def test_passed_container_or_case_cannot_hide_child_failure(self):
        self.tree["testNodes"][0]["result"] = "Passed"
        self.cases[0]["children"] = [{"nodeType": "Failure Message", "name": "private"}]
        with self.assertRaisesRegex(Invalid, "conflicting"):
            self.collected()
        self.cases[0]["result"] = "Failed"
        with self.assertRaises(Invalid):
            collect.extract("ui", self.tree)
        self.assertIn("passed container has unsuccessful methods", self.output.getvalue())

    def test_marker_categories_and_counts_are_allowlisted(self):
        collect.log_hints(
            "MKSheet flow=export scope=toolbar matches=1 enabled=1 actionable=0 /private/path\n"
            "MKDismiss flow=import label=0 identifier=1 private\n"
            "MKSaved settled=1 confirmed=1 statuses=1 private\n"
            "MKAudit screen=saved detection=1 description=0 role=save private\n"
            "MKAudit screen=saved detection=0 description=1 role=status private\n"
            "MKAudit screen=saved detection=1 description=1 role=private\n"
            "MKSheet flow=save scope=private matches=9 enabled=9 actionable=9")
        out = self.output.getvalue()
        for item in ("scope=toolbar", "actionable=0", "label=0 identifier=1", "statuses=1",
                     "elementDetection role save", "sufficientElementDescription role status"):
            self.assertIn(item, out)
        self.assertNotIn("private", out)

    def test_failure_activities_when_stdout_and_details_unavailable(self):
        self.cases[0]["result"] = "Failed"
        events = {"activities": [{"title": "MKAudit screen=saved detection=1 description=0 role=other"}]}
        with patch("collect.read_result", side_effect=[self.tree, Invalid("private"), events]) as reader:
            with self.assertRaises(Invalid):
                collect.collect("ui", Path("synthetic"), 65)
        self.assertEqual(reader.call_args.args[1], "activities")
        self.assertIn("elementDetection role other", self.output.getvalue())
        self.assertNotIn("private", self.output.getvalue())

    def test_targeted_build_and_test_filter_exactly_the_ui_target(self):
        build, test = (native.arguments("targeted", op, Path("tmp"), "same") for op in ("build", "test"))
        self.assertEqual(build[-1], "-only-testing:MediaKitUITests")
        self.assertEqual(build[2:-1], test[2:len(build)-1])
        filters = [a.split(":", 1)[1] for a in test if a.startswith("-only-testing:")]
        self.assertEqual(filters, sorted(ids("ui") + ids("files")))
        self.assertEqual(len(set(filters)), 5)
        self.assertTrue(all(i.startswith("MediaKitUITests/MediaKitUITests/") for i in filters))
        self.assertNotIn("-retry-tests-on-failure", test)
        self.assertEqual(test[test.index("-parallel-testing-enabled") + 1], "NO")

    def test_targeted_observation_requires_five_clean_leaves_and_four_audits(self):
        tree = sample_tree("targeted")
        summary = dict(self.summary, passedTests=5, totalTestCount=5)
        with patch("collect.read_result", side_effect=[tree, summary]):
            record = collect.collect("targeted", Path("synthetic"), 0)
        self.assertEqual(record, {"passed": ids("targeted"), "audits": audits("targeted")})
        self.assertEqual(len(record["audits"]), 4)
        for n in range(5):
            incomplete = sample_tree("targeted")
            del incomplete["testNodes"][0]["children"][n]
            with self.assertRaises(Invalid):
                collect.extract("targeted", incomplete)

    def test_files_failures_emit_reviewed_categories_only(self):
        collect.diagnostic("Missing Files save action untrusted-output")
        collect.diagnostic("The Files export sheet did not present a unique dismissal control secret")
        self.assertIn("missing Files save action", self.output.getvalue())
        self.assertIn("export sheet dismissal not unique", self.output.getvalue())
        for marker in ("untrusted-output", "secret"):
            self.assertNotIn(marker, self.output.getvalue())

    def test_filters_and_local_build_reuse(self):
        for job in inventory.NATIVE:
            build, test = (native.arguments(job, op, Path("tmp"), "same") for op in ("build", "test"))
            self.assertEqual(build[1], "build-for-testing")
            self.assertEqual(test[1], "test-without-building")
            self.assertEqual(build[2:], test[2:len(build)])
            self.assertEqual([a.split(":", 1)[1] for a in test if a.startswith("-only-testing:")], ids(job))

    def test_xcode_timeout_is_not_a_test_result(self):
        for operation in ("build", "test"):
            with tempfile.TemporaryDirectory() as folder:
                with patch.dict(os.environ, RUNNER_TEMP=folder, SIMULATOR_ID="sample"):
                    timeout = subprocess.TimeoutExpired("untrusted", 1)
                    with patch("subprocess.run", side_effect=timeout), self.assertRaises(subprocess.TimeoutExpired):
                        native.run("ui", operation)
                self.assertFalse(Path(folder, "cases.json").exists())

    def test_cancellation_does_not_emit_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, RUNNER_TEMP=folder, SIMULATOR_ID="sample"):
                with patch("subprocess.run", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                    native.run("unit", "test")
            self.assertFalse(Path(folder, "cases.json").exists())

    def test_portable_duplicate_omission_and_skip(self):
        names = [x.split("/", 1)[1].replace("/", ".") for x in inventory.portable("core")]
        lines = [f"Test Case '{i}' passed " for i in names]
        summary = "\nExecuted 22 tests, with 0 failures"
        self.assertEqual(len(portable.parsed("core", "\n".join(lines) + summary)), 22)
        for rows in (lines[:-1], lines[:-1] + lines[:1], lines + [lines[0].replace("passed", "skipped")]):
            with self.assertRaises(Invalid):
                portable.parsed("core", "\n".join(rows) + summary)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.records = {job: sample_record(job) for job in gate.JOBS}

    def needs(self):
        return {j: {"result": "success", "outputs": {"evidence": json.dumps(r)}}
                for j, r in self.records.items()}

    def test_complete_synthetic_protocol(self):
        result = gate.aggregate(self.needs(), sample_scope())
        self.assertEqual(set(result["results"]), set(gate.JOBS))

    def test_targeted_receipt_does_not_qualify_the_full_suite(self):
        record = sample_record("targeted")
        gate.validate("targeted", record, sample_scope())
        self.assertNotIn("targeted", gate.JOBS)
        needs = self.needs()
        needs["files"]["outputs"]["evidence"] = json.dumps(record)
        with self.assertRaises(Invalid):
            gate.aggregate(needs, sample_scope())
        for attr in ("passed", "audits"):
            with patch.dict(record["result"]["cases"], {attr: []}), self.assertRaises(Invalid):
                gate.validate("targeted", record, sample_scope())
        for key in ("reopened", "distinct", "original", "pixels", "equal"):
            with patch.dict(record["result"]["exports"], {key: False}), self.assertRaises(Invalid):
                gate.validate("targeted", record, sample_scope())

    def test_missing_or_skipped_job(self):
        for job in gate.JOBS:
            needs = self.needs()
            del needs[job]
            with self.assertRaises(Invalid):
                gate.aggregate(needs, sample_scope())
            for status in ("failure", "skipped", "cancelled", ""):
                needs = self.needs()
                needs[job]["result"] = status
                with self.assertRaises(Invalid):
                    gate.aggregate(needs, sample_scope())

    def test_all_prerequisites_mandatory(self):
        for job, names in gate.STEPS.items():
            steps = {s: {"outcome": "success", "conclusion": "success"} for s in names}
            record = sample_record(job) if job == "targeted" else self.records[job]
            self.assertEqual(gate.prerequisites(job, steps), record["steps"])
            for name in names:
                for status in ("skipped", "failure", "cancelled", "unknown"):
                    with patch.dict(steps[name], outcome=status), self.assertRaises(Invalid):
                        gate.prerequisites(job, steps)
                    with patch.dict(record["steps"], {name: status}), self.assertRaises(Invalid):
                        if job == "targeted":
                            gate.validate(job, record, sample_scope())
                        else:
                            gate.aggregate(self.needs(), sample_scope())
                with patch.dict(steps[name], clear=True), self.assertRaises(Invalid):
                    gate.prerequisites(job, steps)

    def test_incomplete_or_wrong_partition(self):
        for job in inventory.NATIVE:
            case = self.records[job]["result"]["cases"]
            for new in (case["passed"][:-1], case["passed"]*2, ids("core"), []):
                with patch.dict(case, passed=new), self.assertRaises(Invalid):
                    gate.aggregate(self.needs(), sample_scope())

    def test_scope_mismatch(self):
        for key in sample_scope():
            with patch.dict(self.records["ui"]["scope"], {key: "different"}), self.assertRaises(Invalid):
                gate.aggregate(self.needs(), sample_scope())

    def test_jobs_cannot_exchange_records(self):
        needs = self.needs()
        needs["unit"]["outputs"] = needs["ui"]["outputs"]
        with self.assertRaises(Invalid):
            gate.aggregate(needs, sample_scope())

    def test_missing_audit(self):
        for job in ("ui", "files"):
            with patch.dict(self.records[job]["result"]["cases"], audits=[]), self.assertRaises(Invalid):
                gate.aggregate(self.needs(), sample_scope())

    def test_incomplete_portable_evidence(self):
        del self.records["portable"]["result"]["runs"]["release-subset"]
        with self.assertRaises(Invalid):
            gate.aggregate(self.needs(), sample_scope())

    def test_export_proofs_not_interchangeable(self):
        proof = self.records["files"]["result"]["exports"]
        for key, invalid in (("distinct", 1), ("equal", 1), ("reopened", 1), ("size", 0),
                             ("location", "other"), ("original", False), ("pixels", False)):
            with patch.dict(proof, {key: invalid}), self.assertRaises(Invalid):
                gate.aggregate(self.needs(), sample_scope())
        del self.records["files"]["result"]["exports"]
        with self.assertRaises(Invalid):
            gate.aggregate(self.needs(), sample_scope())

    def test_conflicting_keys_or_missing_job_output(self):
        with self.assertRaises(Invalid):
            gate.decode('{"marks":{"unit":"failure","unit":"success"}}')
        needs = self.needs()
        needs["files"]["outputs"].clear()
        with self.assertRaises(Invalid):
            gate.aggregate(needs, sample_scope())

    def test_unsupported_environment(self):
        self.records["ui"]["result"]["tools"]["simulator_sdk"] = "17.0"
        with self.assertRaises(Invalid):
            gate.aggregate(self.needs(), sample_scope())


if __name__ == "__main__":
    unittest.main(verbosity=2)
