"""Synthetic protocol exercises. No Apple process, device, UI result or export."""
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import collect
import sessions as s
from inventory import Invalid
from test_qualification import sample_scope, sample_tree
from test_sessions import DEVICE, MODEL, OTHER, RUNTIME, TOOLS, comparison, device, inv, record, trace


def reply(payload=b"ok", code=0):
    return subprocess.CompletedProcess([], code, payload, b"private-stderr")


class Reliability(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.data = self.base/"data"
        self.data.mkdir()
        self.log = io.StringIO()
        stack.enter_context(redirect_stdout(self.log))
        stack.enter_context(patch.dict(os.environ, RUNNER_TEMP=str(self.base), SIMULATOR_ID=DEVICE))
        self.owner = dict(id=DEVICE, path=str(self.data), reported=str(self.data),
                          runtime=RUNTIME, model=MODEL, name="MediaKit-CI6-cancel")
        self.entry = device(DEVICE, self.owner["name"], self.data, state="Booted")
        s.write(self.base/"owned.json", self.owner)
        self.fresh = reply(json.dumps(inv(self.entry)).encode())

    def tearDown(self):
        for value in (str(self.base), "private-", DEVICE, OTHER):
            self.assertNotIn(value, self.log.getvalue())

    def test_timeout_then_second_fresh_match(self):
        with patch("exports.simctl", side_effect=[None, self.fresh]) as command, \
                patch("sessions.time.monotonic", side_effect=[0, 0, 60.3, 60.3, 63.4]):
            self.assertEqual(s.require_same(DEVICE, self.data), "Booted")
        self.assertEqual([tuple(x.args) for x in command.call_args_list],
                         [("continuity", 60, "list", "devices", "-j")]*2)

    def test_only_missing_observation_can_recover(self):
        for bad in [reply(b""), reply(b"private-stdout", 1), reply(b"not json"),
                    reply(b'{"devices":{},"devices":{}}'), reply(b'{"devices":{}}')]:
            with patch("exports.simctl", side_effect=[bad, self.fresh]) as command, \
                    self.assertRaises((Invalid, ValueError)):
                s.require_same(DEVICE, self.data)
            self.assertEqual(command.call_count, 1)

    def test_recovery_never_accepts_substitution_or_shutdown(self):
        variants = [{"udid":OTHER}, {"isAvailable":False}, {"deviceTypeIdentifier":"other"},
                    {"name":"other"}, {"state":"Booting"}, {"state":"Shutdown"},
                    {"dataPath":str(self.base)}]
        for case in [inv({**self.entry, **v}) for v in variants] + [
                inv(self.entry, self.entry), {"devices":{"wrong-runtime":[self.entry]}}]:
            with patch("exports.simctl", side_effect=[None, reply(json.dumps(case).encode())]), \
                    self.assertRaises(Invalid):
                s.require_same(DEVICE, self.data)

    def test_time_budget_and_probe_count(self):
        with patch("exports.simctl", side_effect=[None, None, self.fresh]) as p, self.assertRaises(Invalid):
            s.require_same(DEVICE, self.data)
        self.assertEqual(p.call_count, 2)
        with patch("sessions.time.monotonic", side_effect=[0, 0, 61, 66, 126]), \
                patch("exports.simctl", side_effect=[None, self.fresh]) as p, self.assertRaises(Invalid):
            s.require_same(DEVICE, self.data)
        self.assertEqual(p.call_args.args[1], 59)

    def test_directory_replacement_during_or_between_reads(self):
        def replace(*args):
            self.data.rename(self.base/"previous")
            self.data.mkdir()
            return self.fresh
        with patch("exports.simctl", side_effect=replace), self.assertRaises(Invalid):
            s.require_same(DEVICE, self.data)
        with patch("exports.simctl", return_value=self.fresh):
            s.require_same(DEVICE, self.data)
            self.data.rename(self.base/"previous2")
            self.data.mkdir()
            with self.assertRaises(Invalid):
                s.require_same(DEVICE, self.data)

    def test_provider_rebound_after_recovery_rejected(self):
        s.write(self.base/"destination.json", [[1,2],[1,3]])
        with patch("exports.simctl", side_effect=[None, self.fresh]), patch("exports.discover") as lookup, \
                patch("exports.destination", return_value=[[1,2],[1,4]]), self.assertRaises(Invalid):
            s.require_same(DEVICE, self.data, provider=True)
        lookup.assert_called_once_with(self.data, DEVICE)

    def test_shutdown_needs_positive_identity(self):
        with patch("exports.simctl", side_effect=[None, None]) as cmd, self.assertRaises(Invalid):
            s.shutdown(DEVICE, self.data)
        self.assertFalse(any(x.args[2]=="shutdown" for x in cmd.call_args_list))
        stopped = reply(json.dumps(inv({**self.entry, "state":"Shutdown"})).encode())
        with patch("exports.simctl", side_effect=[self.fresh, None, stopped]) as cmd:
            s.shutdown(DEVICE, self.data)
        self.assertEqual(sum(x.args[2]=="shutdown" for x in cmd.call_args_list), 1)

    def invoke(self, first, cleanup):
        (self.base/"ci").mkdir()
        (self.base/"ci/reopen.swift").write_text("// unused")
        with patch("sessions.create", return_value=(DEVICE, self.data)), \
                patch("sessions.run_checks", return_value=record("cancel"), side_effect=first), \
                patch("sessions.shutdown", side_effect=cleanup):
            s.session("cancel", self.base, sample_scope(), TOOLS)

    def test_primary_failure_survives_cleanup_error(self):
        primary = Invalid("continuity failed")
        with self.assertRaises(Invalid) as caught:
            self.invoke(primary, OSError("private-path"))
        self.assertIs(caught.exception, primary)
        self.assertIn("primary continuity failed", self.log.getvalue())
        self.assertIn("secondary-cleanup OSError", self.log.getvalue())
        self.assertFalse((self.base/"cancel/result.json").exists())

    def test_cleanup_error_alone_blocks_receipt(self):
        with self.assertRaises(Invalid):
            self.invoke(None, Invalid("cleanup failed"))
        self.assertFalse((self.base/"cancel/result.json").exists())

    def test_interrupted_test_stays_cancelled(self):
        with self.assertRaises(KeyboardInterrupt):
            self.invoke(KeyboardInterrupt(), Invalid("cleanup failed"))
        self.assertFalse((self.base/"cancel/result.json").exists())

    def app(self, folder, binary=b"sample"):
        path = folder/"MediaKit.app"
        path.mkdir(parents=True)
        (path/"Info.plist").write_bytes(plistlib.dumps(dict(CFBundleIdentifier=s.APP_ID,
            CFBundleExecutable="MediaKit", CFBundleSupportedPlatforms=["iPhoneSimulator"])))
        (path/"MediaKit").write_bytes(binary)
        (path/"MediaKit.debug.dylib").write_bytes(binary)
        return path

    def setup_install(self):
        built = self.app(self.base/"Derived/Build/Products/Debug-iphonesimulator")
        installed = self.app(self.data/"Containers/Bundle/Application/example")
        return built, installed

    def test_cold_sequence_never_installs_or_launches(self):
        with patch("exports.simctl", return_value=reply(b"CFBundleIdentifier com.apple.test")) as cmd:
            self.assertEqual(s.launch_readiness("sequence", self.base, DEVICE, self.data), "registry")
            for lane in ("saves", "cancel", "importer"):
                self.assertEqual(s.launch_readiness(lane, self.base, DEVICE, self.data), "standard")
        cmd.assert_called_once_with("app-registry", 60, "listapps", DEVICE)

    def test_single_screens_install_verifies_product_without_launching(self):
        built, installed = self.setup_install()
        with patch("exports.simctl", side_effect=[reply(b"CFBundleIdentifier com.apple.test"),
                                                  reply(), reply(str(installed).encode())]) as cmd:
            self.assertEqual(s.launch_readiness("screens", self.base, DEVICE, self.data), "installed")
        self.assertEqual([x.args[2] for x in cmd.call_args_list], ["listapps","install","get_app_container"])
        self.assertEqual(cmd.call_args_list[1].args[3:], (DEVICE, str(built)))

    def test_failed_install_never_retried(self):
        self.setup_install()
        for failure in (None, reply(code=1)):
            with patch("exports.simctl", side_effect=[reply(b"CFBundleIdentifier com.apple.test"),failure]) as cmd, \
                    self.assertRaises(Invalid):
                s.launch_readiness("screens", self.base, DEVICE, self.data)
            self.assertEqual(cmd.call_count, 2)

    def test_stale_registry_or_foreign_or_mutated_installation_blocked(self):
        built, installed = self.setup_install()
        for registry in (b"other", b"com.apple.demo CFBundleIdentifier org.example.MediaKit"):
            with patch("exports.simctl", return_value=reply(registry)) as cmd, self.assertRaises(Invalid):
                s.launch_readiness("screens", self.base, DEVICE, self.data)
            self.assertEqual(cmd.call_count, 1)
        (installed/"MediaKit.debug.dylib").write_bytes(b"mutated")
        for path in (built, installed):
            with patch("exports.simctl", side_effect=[reply(b"CFBundleIdentifier com.apple.test"),
                                                      reply(), reply(str(path).encode())]), self.assertRaises(Invalid):
                s.launch_readiness("screens", self.base, DEVICE, self.data)

    def test_alert_or_motion_cannot_prove_picker_presentation(self):
        rows=trace("launch","request","bound","sample","cleared")
        self.assertEqual(s.transitions("cancel",rows)["successes"], 0)
        for before, after in (("picker","alert"), ("attached=1","attached=0"), ("moving=0","moving=1"),
                              ("active=1","active=0")):
            with self.assertRaises(Invalid):
                s.transitions("cancel",[row.replace(before,after) for row in rows])

    def test_screen_and_launch_classification(self):
        s.transitions("preview",trace("launch","inspected"))
        for events in [("launch",),("launch","launch","inspected"),("launch","inspected","request")]:
            with self.assertRaises(Invalid):
                s.transitions("preview", trace(*events))
        collect.diagnostic("Failed to launch private-file timeout")
        self.assertNotIn("installation",self.log.getvalue())
        self.assertIn("launch",self.log.getvalue())
        collect.diagnostic("failed to install private-file")
        self.assertIn("installation",self.log.getvalue())

    def test_complete_exit_pair_required_with_one_unambiguous_route(self):
        a="MKExit route=navigation phase=selected"
        b="MKExit route=navigation phase=returned"
        both=a+"\n"+b
        self.assertEqual(collect.exit_route([both,both]),"navigation")
        for case in [[],[a],[b],[a,b],[b+"\n"+a],[both, a.replace("navigation","child")]]:
            with self.assertRaises(Invalid):
                collect.exit_route(case)

    def test_xcresult_comparison_requires_exit_and_redacts_diagnostics(self):
        summary=dict(result="Passed", passedTests=1, totalTestCount=1, failedTests=0, skippedTests=0,
                     expectedFailures=0)
        data={"details": [*comparison("child"), "MKExit route=child phase=selected private-name", "MKExit route=child phase=returned",
                          "MKLaunch flow=preview stage=returned active=1 private-file",
                          "MKRoles button=0 wrapper=1 child=1 navigation=1 toolbar=0 sheet=0 save=1 blocked=0"]}
        with patch("collect.read_result",side_effect=[sample_tree("cancel"),data,summary]):
            self.assertEqual(collect.collect("cancel", self.base, 0)["exit"],"child")
        with patch("collect.read_result",side_effect=[sample_tree("cancel"),{},summary]), self.assertRaises(Invalid):
            collect.collect("cancel", self.base, 0)
        for token in ("MKExit","MKLaunch","MKRoles"):
            self.assertIn(token,self.log.getvalue())

    def test_missing_route_or_screen_proof_refused(self):
        for lane in ("sequence","cancel"):
            row=record(lane)
            for missing in (None,"unknown"):
                with patch.dict(row["cases"],exit=missing), self.assertRaises(Invalid):
                    s.validate(lane,row,sample_scope())
        for lane in ("screens","sequence"):
            row=record(lane)
            del row["flows"]["preview"]
            with self.assertRaises(Invalid):
                s.validate(lane,row,sample_scope())


if __name__=="__main__":
    unittest.main()
