"""Run locally from the CI branch root with python3 -B .github/qualification/test_exports.py.

Simulate simctl only. These checks never write JPEGs or count as native results.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import exports

DEVICE = "sensitive-device"
PRIVATE = "untrusted-command-output"
LIST = ("list", "devices", "-j")
BOOT = ("bootstatus", DEVICE, "-b")
CONFIRM = ("bootstatus", DEVICE)
LAUNCH = ("launch", DEVICE, "com.apple.DocumentsApp")
LOOKUP = ("get_app_container", DEVICE, "com.apple.DocumentsApp",
          "group.com.apple.FileProvider.LocalStorage")
LIMITS = {LIST: 20, BOOT: 240, CONFIRM: 30, LAUNCH: 45, LOOKUP: 12}


class PreparationTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.data = Path(sandbox.name).resolve()
        self.groups = self.data / "Containers/Shared/AppGroup"
        self.groups.mkdir(parents=True)
        self.group = self.groups / "local"
        self.root = self.group / "File Provider Storage"
        self.folder = self.root / "MediaKit Local Test"
        self.script = []
        self.log = io.StringIO()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, RUNNER_ENVIRONMENT="github-hosted",
                                     RUNNER_OS="macOS", SIMULATOR_ID=DEVICE))
        stack.enter_context(contextlib.redirect_stdout(self.log))
        stack.enter_context(contextlib.redirect_stderr(self.log))
        self.run_command = stack.enter_context(patch("subprocess.run", side_effect=self.respond))
        self.sleep = stack.enter_context(patch("time.sleep"))

    def metadata(self, group, key=exports.GROUP):
        path = group / ".com.apple.mobile_container_manager.metadata.plist"
        path.write_bytes(plistlib.dumps({"MCMMetadataIdentifier": key}))

    def provider(self):
        self.root.mkdir(parents=True)
        self.metadata(self.group)

    def inventory(self, state="Booted", **changes):
        device = dict(udid=DEVICE, state=state, isAvailable=True, dataPath=str(self.data))
        device.update(changes)
        return json.dumps({"devices": {"iOS": [device]}}).encode()

    def expect(self, args, output=b"", status=0, effect=None):
        self.script.append((args, output, status, effect))

    def ready(self, status=0, state="Booted", **changes):
        self.expect(LIST, self.inventory("Shutdown"))
        self.expect(BOOT, status=status)
        self.expect(LIST, self.inventory(state, **changes))

    def respond(self, command, *, input, capture_output, timeout):
        args, output, status, effect = self.script.pop(0)
        self.assertEqual(command, ["xcrun", "simctl", *args])
        self.assertEqual(timeout, LIMITS[args])
        self.assertTrue(capture_output)
        self.assertIsNone(input)
        if effect:
            effect()
        if status == "timeout":
            raise subprocess.TimeoutExpired(command, timeout, PRIVATE.encode(), PRIVATE.encode())
        return subprocess.CompletedProcess(command, status, output, PRIVATE.encode())

    def check(self, error=None, mode="prepare"):
        expected_calls = len(self.script)
        if error is None:
            self.assertEqual(exports.run(mode), 0)
            self.assertEqual(list(self.folder.iterdir()), [])
        else:
            self.assertEqual(exports.run(mode), 1)
            self.assertIn(error, self.log.getvalue())
        self.assertEqual(self.run_command.call_count, expected_calls)
        self.assertEqual(self.script, [])
        self.assertLessEqual(self.sleep.call_count, 20)
        for sensitive in (DEVICE, PRIVATE, str(self.data)):
            self.assertNotIn(sensitive, self.log.getvalue())

    def test_non_hosted_runner_stops_before_simctl(self):
        os.environ["RUNNER_ENVIRONMENT"] = "self-hosted"
        self.check("Disposable hosted Mac")

    def test_ready_provider_avoids_launch_and_fallback(self):
        self.provider()
        self.ready()
        self.check()
        self.assertIn("local-root-already-present", self.log.getvalue())

    def test_inventory_timeout_is_sanitized(self):
        self.expect(LIST, status="timeout")
        self.check("inventory unavailable")
        self.assertIn("stage=inventory timeout", self.log.getvalue())

    def test_inventory_nonzero_rejects_even_valid_stdout(self):
        self.expect(LIST, self.inventory(), 1)
        self.check("inventory unavailable")

    def test_malformed_inventory_rejected(self):
        self.expect(LIST, PRIVATE.encode())
        self.check("invalid or unavailable simulator")

    def test_boot_timeout_recovers_only_after_confirmation(self):
        self.ready("timeout")
        self.expect(CONFIRM)
        self.expect(LAUNCH, effect=self.provider)
        self.check()
        self.assertIn("stage=bootstatus timeout", self.log.getvalue())
        self.assertIn("stage=boot-confirm recovered", self.log.getvalue())

    def test_failed_boot_still_booting_cannot_launch(self):
        self.ready(1, "Booting")
        self.check("selected simulator not ready")

    def test_booted_flag_alone_is_insufficient_after_timeout(self):
        self.ready("timeout")
        self.expect(CONFIRM, status="timeout")
        self.check("readiness unconfirmed")

    def test_device_changed_during_boot(self):
        self.ready(dataPath=str(self.groups))
        self.check("selected simulator not ready")

    def test_readiness_query_failure_stops_before_launch(self):
        self.expect(LIST, self.inventory())
        self.expect(BOOT)
        self.expect(LIST, status="timeout")
        self.check("stage=readiness inventory unavailable")

    def test_files_launch_can_time_out_after_provider_initializes(self):
        self.ready()
        self.expect(LAUNCH, status="timeout", effect=self.provider)
        self.check()
        self.assertIn("stage=files-launch timeout", self.log.getvalue())
        self.assertIn("recovered-by-verified-provider", self.log.getvalue())

    def test_launch_failure_and_no_provider_is_fatal(self):
        self.ready()
        self.expect(LAUNCH, status=3)
        self.expect(LOOKUP, status=1)
        self.expect(LOOKUP, status=1)
        self.check("local storage unconfirmed")
        self.assertIn("stage=files-launch exit=3", self.log.getvalue())

    def test_launch_timeout_without_provider_blocks_acceptance(self):
        self.ready()
        self.expect(LAUNCH, status="timeout")
        self.expect(LOOKUP, status=1)
        self.expect(LOOKUP, status=1)
        self.check("local storage unconfirmed")
        self.assertIn("stage=files-launch timeout", self.log.getvalue())
        self.assertNotIn("recovered", self.log.getvalue())

    def test_successful_launch_does_not_prove_provider_readiness(self):
        self.ready()
        self.expect(LAUNCH)
        self.expect(LOOKUP, status="timeout")
        self.expect(LOOKUP, status="timeout")
        self.check("local storage unconfirmed")
        self.assertEqual(self.log.getvalue().count("stage=container-lookup timeout"), 2)
        self.assertEqual(self.sleep.call_count, 10)

    def test_late_metadata_resolves_timed_out_lookup(self):
        self.ready()
        self.expect(LAUNCH)
        self.expect(LOOKUP, status="timeout", effect=self.provider)
        self.check()
        self.assertIn("local-root-confirmed scan=4", self.log.getvalue())

    def test_exact_container_lookup_without_metadata(self):
        self.root.mkdir(parents=True)
        self.ready()
        self.expect(LAUNCH)
        self.expect(LOOKUP, str(self.group).encode())
        self.check()

    def test_container_outside_group_directory_rejected(self):
        self.ready()
        self.expect(LAUNCH)
        self.expect(LOOKUP, str(self.data).encode())
        self.check("invalid group location")

    def test_distinct_provider_cannot_qualify(self):
        self.root.mkdir(parents=True)
        self.metadata(self.group, "group.example.other")
        self.ready()
        self.expect(LAUNCH)
        self.expect(LOOKUP, str(self.group).encode())
        self.check("conflicting group metadata")
        self.assertFalse(self.folder.exists())

    def test_provider_metadata_appearing_during_lookup_is_checked(self):
        self.root.mkdir(parents=True)
        self.ready()
        self.expect(LAUNCH)
        self.expect(LOOKUP, str(self.group).encode(), effect=lambda: self.metadata(self.group))
        self.check()

    def test_ambiguous_providers_rejected(self):
        self.provider()
        other = self.groups / "another"
        other.mkdir()
        self.metadata(other)
        self.ready()
        self.check("ambiguous local provider")

    def test_redirected_folder_rejected(self):
        self.provider()
        self.folder.symlink_to(self.data, target_is_directory=True)
        self.ready()
        self.check("redirected test destination")

    def test_preexisting_folder_never_reused_or_removed(self):
        self.provider()
        self.folder.mkdir()
        marker = self.folder / PRIVATE
        marker.mkdir()
        self.ready()
        self.check("exclusive folder creation failed")
        self.assertTrue(marker.is_dir())

    def test_empty_destination_cannot_be_accepted(self):
        self.provider()
        self.expect(LIST, self.inventory())
        self.check("Expected exactly two local Files exports", mode="verify")


if __name__ == "__main__":
    unittest.main(verbosity=2)
