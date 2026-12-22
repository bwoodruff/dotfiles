"""All-device preparation and offline migration; no device or real Homebrew writes."""
from contextlib import ExitStack, nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import hashlib
import io
import json
import tempfile
import unittest

from test_proxmark_update import (updater, elf, esp_image, fpga_fixture, EASY_OLD, EASY_NEW,
                                  RDV4_OLD, RDV4_NEW, RDV4_STATUS, VERSION)


class FleetPreparation(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.prefix = self.root / "brew"
        self.keg = self.prefix / "Cellar/proxmark3/HEAD-current"
        (self.keg / "bin").mkdir(parents=True)
        (self.keg / "bin/proxmark3").write_text("client")
        recipe = self.root / "recipe.rb"
        recipe.write_text("fixture")
        self.receipt = {"used_options": ["--with-blueshark"], "runtime_dependencies": [],
                        "source": {"spec": "head", "scm_revision": "a" * 40, "path": str(recipe)}}
        (self.keg / "INSTALL_RECEIPT.json").write_text(json.dumps(self.receipt))
        self.rdv4 = self.keg / "share/proxmark3/firmware"
        self.rdv4.mkdir(parents=True)
        (self.rdv4 / "bootrom.elf").write_bytes(elf(0x00100000, b"new bootloader"))
        (self.rdv4 / "fullimage.elf").write_bytes(elf(0x00102000))
        fpga_fixture(self.keg)
        esp_image(self.keg)
        self.state = self.root / "Applications/proxmark"
        active = self.prefix / "opt/proxmark3"
        active.parent.mkdir(parents=True)
        active.symlink_to(self.keg)
        self.builds = []
        self.expected_revision = "a" * 40

    def build(self, brew, prefix, receipt, state, env, folder, **options):
        self.assertEqual(receipt["source"]["scm_revision"], self.expected_revision)
        self.assertTrue(options["bootloader"])
        platform = options["platform"]
        self.builds.append(platform)
        (folder / "bootrom.elf").write_bytes(elf(0x08000000 if platform == "PM5" else 0x00100000, b"new bootloader"))
        image = folder / "fullimage.elf"
        image.write_bytes(elf(0x08004000 if platform == "PM5" else 0x00102000))
        return image

    def prepare(self, offline=False):
        with patch.object(updater, "firmware_image", side_effect=self.build):
            return updater.prepare_firmware("brew", self.prefix, self.keg, self.state, {}, offline=offline)

    def test_prepares_all_models_modules_and_reuses_without_builds_or_network(self):
        bundle = self.prepare()
        self.assertEqual(self.builds, ["PM3GENERIC", "PM5"])
        self.assertEqual(set(updater.read_json(bundle / "manifest.json")["sha256"]), set(updater.fleet_files()))
        with patch.object(updater, "run", side_effect=AssertionError("Unexpected command")), \
                patch.object(updater, "firmware_image", side_effect=AssertionError("Unexpected offline build")):
            self.assertEqual(updater.prepare_firmware("brew", self.prefix, self.keg, self.state, {}, offline=True), bundle)

    def test_missing_offline_bundle_stops_without_any_build_or_directory_write(self):
        with patch.object(updater, "firmware_image") as build:
            with self.assertRaisesRegex(updater.Stop, "online once"):
                updater.prepare_firmware("brew", self.prefix, self.keg, self.state, {}, offline=True)
        build.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_corrupted_or_different_revision_images_cannot_be_used_offline(self):
        bundle = self.prepare()
        image = bundle / "EASY/fullimage.elf"
        original = image.read_bytes()
        image.write_bytes(original + b"corrupt")
        with self.assertRaisesRegex(updater.Stop, "checksum"):
            self.prepare(offline=True)
        image.write_bytes(original)
        manifest = updater.read_json(bundle / "manifest.json")
        manifest["revision"] = "b" * 40
        (bundle / "manifest.json").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(updater.Stop, "does not match"):
            self.prepare(offline=True)

    def test_failed_build_never_publishes_partial_bundle(self):
        def fail(*args, **kwargs):
            if kwargs["platform"] == "PM5":
                raise updater.Stop("simulated build failure")
            return self.build(*args, **kwargs)
        with patch.object(updater, "firmware_image", side_effect=fail):
            with self.assertRaisesRegex(updater.Stop, "build failure"):
                updater.prepare_firmware("brew", self.prefix, self.keg, self.state, {})
        self.assertEqual(list((self.state / "firmware").iterdir()), [])

    def test_matching_client_without_device_can_prepare_all_models(self):
        output = io.StringIO()
        calls = []
        def run(args, **kwargs):
            calls.append(args)
            return "a" * 40 + "\tHEAD\n" if args[0] == "git" else ""
        with patch.object(updater.Path, "home", return_value=self.root), \
                patch.object(updater, "run", side_effect=run), \
                patch.object(updater, "command", side_effect=AssertionError("No device")), \
                patch.object(updater, "firmware_image", side_effect=self.build), redirect_stdout(output):
            updater.perform(SimpleNamespace(check=False), "brew", self.prefix, "pm3", None,
                            self.keg, "client", None, {})
        self.assertEqual(self.builds, ["PM3GENERIC", "PM5"])
        self.assertTrue(any(args[:2] == ["brew", "update"] for args in calls))
        self.assertFalse((self.state / "backups").exists())
        self.assertIn("before checking the USB device", output.getvalue())
        self.assertNotIn("No USB", output.getvalue())
        self.assertNotIn("No device was flashed", output.getvalue())

    def offline_update(self, model):
        self.prepare()
        after = {"EASY": EASY_NEW, "RDV4": RDV4_NEW + RDV4_STATUS, "PM5": VERSION}[model]
        if model == "PM5":
            before = "\n".join(line.replace("-282-g992811293", "-200-g111111111")
                               if line.strip().startswith(("OS.", "Bootrom.")) else line
                               for line in VERSION.splitlines())
        else:
            old = EASY_OLD if model == "EASY" else RDV4_OLD + RDV4_STATUS
            before = old.replace(old.splitlines()[1], after.splitlines()[1])
        device = updater.identify(before)
        memory = bytearray(b"\x11" * device["bytes"])
        written = []
        def run(args, **kwargs):
            if args[0] == "git":
                raise updater.Stop("Could not resolve host: github.com")
            if args[0] == "brew":
                self.assertEqual(args, ["brew", "pin", updater.FORMULA])
            if "--help" in args:
                return "--no-bwm" if model == "PM5" else ""
            if "--flash" in args:
                boot = "--unlock-bootloader" in args
                image = Path(args[args.index("--image") + 1])
                written.append("boot" if boot else "main")
                if model == "PM5" and not boot:
                    self.assertIn("--no-bwm", args)
                for offset, data in updater.load_segments(image, device, bootloader=boot):
                    memory[offset:offset + len(data)] = data
            return ""
        def command(client, port, text, **kwargs):
            if text == "hw status":
                return RDV4_STATUS if model == "RDV4" else "No module"
            self.assertEqual(text, "hw version")
            return after if "main" in written else before
        def read_flash(client, port, path, size):
            self.assertEqual(size, len(memory))
            path.write_bytes(memory)
        with ExitStack() as stack:
            stack.enter_context(patch.object(updater.Path, "home", return_value=self.root))
            stack.enter_context(patch.object(updater, "run", side_effect=run))
            stack.enter_context(patch.object(updater, "command", side_effect=command))
            stack.enter_context(patch.object(updater, "read_flash", side_effect=read_flash))
            stack.enter_context(patch.object(updater, "confirm"))
            stack.enter_context(patch.object(updater, "usb_port", return_value="usb"))
            stack.enter_context(patch.object(updater, "require_idle"))
            stack.enter_context(patch.object(updater.time, "sleep"))
            stack.enter_context(patch.object(updater, "uninterrupted_flash", return_value=nullcontext()))
            builder = stack.enter_context(patch.object(updater, "firmware_image", side_effect=AssertionError("Offline build")))
            updater.perform(SimpleNamespace(check=False), "brew", self.prefix, "pm3", "usb",
                            self.keg, before, device, {})
        builder.assert_not_called()
        self.assertEqual(written, ["boot", "main"])
        manifest = next((self.state / "backups").glob("*/manifest.json"))
        self.assertTrue(updater.read_json(manifest)["verified"])

    def test_offline_easy_update_uses_prepared_images_without_builds_or_homebrew_update(self):
        self.offline_update("EASY")

    def test_offline_rdv4_update_preserves_blueshark_with_prepared_images(self):
        self.offline_update("RDV4")

    def test_offline_pm5_update_uses_prepared_images_and_verifies_fpga(self):
        self.offline_update("PM5")

    def test_online_no_usb_upgrade_prepares_new_revision_and_keeps_old_runtime(self):
        new = self.keg.with_name("HEAD-new")
        updater.shutil.copytree(self.keg, new)
        receipt = dict(self.receipt, source=dict(self.receipt["source"], scm_revision="b" * 40))
        (new / "INSTALL_RECEIPT.json").write_text(json.dumps(receipt))
        self.expected_revision = "b" * 40
        active = self.prefix / "opt/proxmark3"
        def activate(*args):
            active.unlink()
            active.symlink_to(new)
        def run(args, **kwargs):
            if args[0] == "git":
                return "b" * 40 + "\tHEAD\n"
            if "upgrade" in args:
                activate()
            return ""
        with patch.object(updater.Path, "home", return_value=self.root), \
                patch.object(updater, "run", side_effect=run), \
                patch.object(updater, "command", side_effect=AssertionError("No USB")), \
                patch.object(updater, "confirm"), \
                patch.object(updater, "cached_head", return_value=None), \
                patch.object(updater, "python315_recipe", return_value=nullcontext()), \
                patch.object(updater, "firmware_image", side_effect=self.build):
            updater.perform(SimpleNamespace(check=False), "brew", self.prefix, "pm3", None,
                            self.keg, "old client", None, {})
        self.assertEqual(active.resolve(), new)
        bundle = self.state / "firmware" / ("b" * 40)
        self.assertTrue((bundle / "manifest.json").is_file())
        metadata = next((self.state / "backups").glob("*/manifest.json"))
        self.assertTrue(updater.read_json(metadata)["verified"])
        self.assertIn(str(metadata), (self.keg / ".keepme").read_text())

    def test_host_backup_reused_and_runtime_kept_while_backup_reference_exists(self):
        root = self.state / "backups"
        folder, record = updater.host_backup(self.prefix, self.keg, root, "before")
        updater.protect_backup_runtime(self.prefix, root)
        marker = self.keg / ".keepme"
        self.assertIn(str(folder / "manifest.json"), marker.read_text())
        self.assertEqual(updater.host_backup(self.prefix, self.keg, root, "before")[0], folder)
        self.assertTrue(updater.archive_matches_live(folder / "client-and-runtime.tar.gz", self.prefix, [self.keg]))
        self.assertIsNone(record["device"])
        self.assertFalse((folder / "main-before.bin").exists())

    def test_read_only_check_without_usb_never_prepares_or_backs_up(self):
        with patch.object(updater.Path, "home", return_value=self.root), \
                patch.object(updater, "run", return_value="b" * 40 + "\tHEAD\n"), \
                patch.object(updater, "prepare_firmware") as prepare, \
                patch.object(updater, "confirm") as confirm:
            updater.perform(SimpleNamespace(check=True), "brew", self.prefix, "pm3", None,
                            self.keg, "client", None, {})
        prepare.assert_not_called()
        confirm.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_preparation_failure_restores_old_client_before_any_device_write(self):
        new = self.keg.with_name("HEAD-new")
        updater.shutil.copytree(self.keg, new)
        receipt = dict(self.receipt, source=dict(self.receipt["source"], scm_revision="b" * 40))
        (new / "INSTALL_RECEIPT.json").write_text(json.dumps(receipt))
        active = self.prefix / "opt/proxmark3"
        def activate(brew, selected, env):
            active.unlink()
            active.symlink_to(selected)
        def run(args, **kwargs):
            self.assertNotIn("--flash", args)
            if args[0] == "git":
                return "b" * 40 + "\tHEAD\n"
            if "upgrade" in args:
                activate("brew", new, {})
            return ""
        with patch.object(updater.Path, "home", return_value=self.root), \
                patch.object(updater, "run", side_effect=run), \
                patch.object(updater, "confirm"), \
                patch.object(updater, "cached_head", return_value=None), \
                patch.object(updater, "python315_recipe", return_value=nullcontext()), \
                patch.object(updater, "link_client", side_effect=activate) as link, \
                patch.object(updater, "prepare_firmware", side_effect=updater.Stop("build failed")):
            with self.assertRaisesRegex(updater.Stop, "build failed"):
                updater.perform(SimpleNamespace(check=False), "brew", self.prefix, "pm3", None,
                                self.keg, "before", None, {})
        self.assertEqual(active.resolve(), self.keg)
        link.assert_called_once_with("brew", self.keg, {})

    def test_client_only_backup_rotation_keeps_two_verified_archives_without_flash_files(self):
        folder, record = updater.host_backup(self.prefix, self.keg, self.state / "backups", "before")
        record["verified"] = True
        (folder / "manifest.json").write_text(json.dumps(record))
        copies = []
        for day in (1, 2, 3):
            target = folder.with_name("2099010{}T120000Z-HOST-manual-update".format(day))
            updater.shutil.copytree(folder, target)
            copies.append(target)
        updater.rotate_backups(copies[-1], None)
        self.assertEqual(set((self.state / "backups").iterdir()), set(copies[1:]))

    def test_missing_offline_bundle_stops_before_backup_or_confirmation(self):
        with patch.object(updater.Path, "home", return_value=self.root), \
                patch.object(updater, "run", side_effect=updater.Stop("Could not resolve host")), \
                patch.object(updater, "confirm") as confirm, \
                patch.object(updater, "host_backup") as backup:
            with self.assertRaisesRegex(updater.Stop, "online once"):
                updater.perform(SimpleNamespace(check=False), "brew", self.prefix, "pm3", None,
                                self.keg, "before", None, {})
        confirm.assert_not_called()
        backup.assert_not_called()

    def test_main_reports_usb_presence_after_preparation_and_updates_connected_rdv4(self):
        (self.prefix / "bin").mkdir()
        (self.prefix / "bin/pm3").write_text("wrapper")
        for connected in (True, False):
            with self.subTest(connected=connected):
                events = []
                output = io.StringIO()
                def run(args, **kwargs):
                    return str(self.prefix) if args[1:] == ["--prefix"] else "before"
                def perform(*args, **kwargs):
                    events.append("host" if args[7] is None else "device")
                    if args[7] is not None:
                        self.assertEqual(args[7]["model"], "RDV4")
                        self.assertEqual(kwargs["selected"], (False, None, False))
                    return self.keg, False
                def identify(*args, **kwargs):
                    events.append("identify")
                    return self.keg, RDV4_NEW, updater.identify(RDV4_NEW + RDV4_STATUS)
                with patch.object(updater.shutil, "which", return_value="brew"), \
                        patch.object(updater, "run", side_effect=run), \
                        patch.object(updater, "usb_port", return_value="usb" if connected else None), \
                        patch.object(updater, "require_idle"), \
                        patch.object(updater, "select_backup_client", side_effect=identify), \
                        patch.object(updater, "install_lock", return_value=nullcontext()), \
                        patch.object(updater, "perform", side_effect=perform), \
                        patch.object(updater.sys.stdin, "isatty", return_value=True), \
                        redirect_stdout(output), \
                        patch.object(output, "isatty", return_value=True):
                    self.assertEqual(updater.main([]), 0)
                self.assertEqual(events, ["host", "identify", "device"] if connected else ["host"])
                self.assertIn("Client and firmware ready; checking for a USB Proxmark.", output.getvalue())
                if connected:
                    self.assertIn("USB Proxmark detected at usb", output.getvalue())
                    self.assertNotIn("No USB", output.getvalue())
                    self.assertNotIn("no device was flashed", output.getvalue())
                else:
                    self.assertIn("No USB Proxmark detected", output.getvalue())
                    self.assertIn("no device was flashed", output.getvalue())


class NetworkPolicy(unittest.TestCase):
    def test_only_network_failures_trigger_offline_fallback(self):
        receipt = {"source": {"spec": "head", "scm_revision": "a" * 40}}
        for error in ["Could not resolve host: github.com", "Connection timed out", "timed out after 12 seconds"]:
            with self.subTest(error=error), patch.object(updater, "run", side_effect=updater.Stop(error)) as run:
                self.assertEqual(updater.update_available(SimpleNamespace(check=False), "brew", receipt, {}), (False, None, True))
                self.assertEqual(run.call_count, 1)
        for error in ["source is not trusted", "SSL certificate problem", "authentication failed", "permission denied",
                      "tap is not trusted; another source failed to connect"]:
            with self.subTest(error=error), patch.object(updater, "run", side_effect=updater.Stop(error)):
                with self.assertRaises(updater.Stop):
                    updater.update_available(SimpleNamespace(check=False), "brew", receipt, {})

    def test_brew_network_failure_falls_back_but_trust_failure_stops(self):
        receipt = {"source": {"spec": "head", "scm_revision": "a" * 40}}
        for error, offline in [("Could not resolve host", True), ("tap is not trusted", False)]:
            with self.subTest(error=error), patch.object(updater, "run", side_effect=["b" * 40 + "\tHEAD\n", updater.Stop(error)]):
                if offline:
                    self.assertEqual(updater.update_available(SimpleNamespace(check=False), "brew", receipt, {}), (False, None, True))
                else:
                    with self.assertRaises(updater.Stop):
                        updater.update_available(SimpleNamespace(check=False), "brew", receipt, {})
