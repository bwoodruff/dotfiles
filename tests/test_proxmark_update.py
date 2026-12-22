"""Safety guards for the manual updater; never opens a device or invokes Homebrew."""

from contextlib import ExitStack, nullcontext
import importlib.machinery
import importlib.util
import hashlib
import io
import subprocess
import sys
import json
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "proxmark-update"
loader = importlib.machinery.SourceFileLoader("proxmark_update", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
updater = importlib.util.module_from_spec(spec)
loader.exec_module(updater)

VERSION = """ [ Client ]
  Iceman/master/v4.23346-282-g992811293-suspect 2026-11-07 13:03:05 f9d0f1f89
 [ Model ]
  Firmware.................. PM5
 [ ARM ]
  Bootrom.... Iceman/HEAD/v4.23346-282-g992811293-suspect 2026-11-07 08:25:04 f9d0f1f89
 [ FPGA ]
  Usercode... 0x00001234
 [ ARM ]
  OS......... Iceman/HEAD/v4.23346-282-g992811293-suspect 2026-11-07 08:25:05 f9d0f1f89
  --= Nonvolatile Program Memory Size: 1024 KB, Used: 374795 bytes (36%)
  --= Processor Unique ID: 0x123456789ABC
"""


OUTDATED_REPORT = json.dumps({"formulae": [{"name": updater.FORMULA,
    "installed_versions": ["4.23346", "HEAD-9928112"], "current_version": "HEAD-88e84f9",
    "pinned": True, "pinned_version": "HEAD-9928112"}], "casks": []})


def elf(address=0x08004000, payload=b"firmware"):
    header = struct.pack("<16sHHIIIIIHHHHHH", b"\x7fELF\x01\x01" + b"\0" * 10,
                         2, 40, 1, address, 52, 0, 0, 52, 32, 1, 0, 0, 0)
    program = struct.pack("<IIIIIIII", 1, 84, address, address, len(payload), len(payload), 5, 4)
    return header + program + payload


OLD_BWM = """[#] Battery / BWM
[#]   Battery SoC......... 79 %
[#]   Full charge cap..... 476 mAh (design 500)
[#]   BWM fw version...... V1-12-g23bfa7b
"""
NEW_BWM = """[#] Battery
[#]   Charge.............. 83 %  4.07 V  34.7 C  charge done
[#]   Gauge............... 4070 mV, 0 mA, design 500 mAh, empty at 3300 mV
[#] BWM
[#]   Firmware............ V5 on ESP32-C2, link 1.5 Mbps, BLE off
[#] Power
[#]   Power save.......... on, auto-off on USB unplug
"""


def esp_image(keg, version="V5", *, chip=12):
    resources = keg / "share/proxmark3/resources"
    resources.mkdir(parents=True, exist_ok=True)
    data = bytearray(256)
    data[0] = 0xE9
    struct.pack_into("<H", data, 12, chip)
    struct.pack_into("<I", data, 32, 0xABCD5432)
    data[48:48 + len(version)] = version.encode("ascii")
    image = resources / updater.BWM_IMAGE
    image.write_bytes(data)
    image.with_name("proxmark5_ble_wifi_module.sha512.txt").write_text(
        hashlib.sha512(data).hexdigest() + "  " + updater.BWM_IMAGE + "\n")
    return image


def fpga_fixture(keg, usercode=0x1234):
    resources = keg / "share/proxmark3/resources"
    resources.mkdir(parents=True, exist_ok=True)
    image = resources / "fpga_pm5.bin"
    image.write_bytes(b"\xff" * 128 + b"\x0a\x00\x00\x00" + usercode.to_bytes(4, "big") + b"\xff" * 16)
    image.with_suffix(".sha512.txt").write_text(hashlib.sha512(image.read_bytes()).hexdigest() + "  fpga_pm5.bin\n")
    return updater.fpga_image(keg)


RDV4_OLD = """ [ Client ]
  Iceman/master/v4.21611-suspect 2026-04-14 10:19:30 389522379
 [ Model ]
  FPC USART for BT add-on... present
  Device.................... RDV4
  Firmware.................. RDV4
 [ ARM ]
  Bootrom.... Iceman/master/v4.19552-suspect 2024-11-22 12:15:19 a3319015f
  OS......... Iceman/master/v4.21611-suspect 2026-04-14 10:19:30 389522379
 [ Hardware ]
  --= Embedded flash memory 512K bytes ( 82% used )
"""
RDV4_NEW = (RDV4_OLD.replace("v4.21611", "v4.23346").replace("389522379", "123456789")
            .replace("v4.19552", "v4.23346").replace("a3319015f", "123456789"))
RDV4_STATUS = """[#] Flash memory
[#]   Init.................... ok
[#]   Unique ID (be).......... 0x1234567890ABCDEF
"""


def prepared_transaction(model, *, build=True):
    """Isolate existing component transactions from all-model preparation tests."""
    def prepare(brew, prefix, keg, state, env, **kwargs):
        root = state / "test-prepared"
        target = root / model
        target.mkdir(parents=True, exist_ok=True)
        if model == "RDV4":
            for name in ("bootrom.elf", "fullimage.elf"):
                updater.shutil.copy2(keg / "share/proxmark3/firmware" / name, target / name)
        elif build:
            receipt = updater.read_json(keg / "INSTALL_RECEIPT.json")
            options = {"bootloader": True}
            if model == "EASY":
                options["platform"] = "PM3GENERIC"
            image = updater.firmware_image(brew, prefix, receipt, state, env, target, **options)
            if image != target / "fullimage.elf":
                updater.shutil.copy2(image, target / "fullimage.elf")
        else:
            (target / "fullimage.elf").write_bytes(elf())
            (target / "bootrom.elf").write_bytes(elf(0x08000000))
        return root
    return prepare


class Rdv4Compatibility(unittest.TestCase):
    def test_real_at91_format_uses_stable_flash_identity_and_rejects_missing_or_invalid_id(self):
        expected = {"model": "RDV4", "bytes": 512 * 1024, "id": "0X1234567890ABCDEF"}
        self.assertEqual(updater.identify(RDV4_OLD + RDV4_STATUS), expected)
        for text in [RDV4_OLD, RDV4_OLD.replace("512K", "256K") + RDV4_STATUS,
                     RDV4_OLD.replace("Firmware.................. RDV4", "Firmware.................. GENERIC") + RDV4_STATUS,
                     RDV4_OLD + RDV4_STATUS.replace("1234567890ABCDEF", "0000000000000000"),
                     RDV4_OLD + RDV4_STATUS.replace("1234567890ABCDEF", "FFFFFFFFFFFFFFFF")]:
            with self.subTest(text=text), self.assertRaises(updater.Stop):
                updater.identify(text)

    def test_protocol_mismatch_selects_retained_matching_client_without_relinking(self):
        with tempfile.TemporaryDirectory() as directory:
            keg = Path(directory) / "4.23346"
            old = keg.with_name("4.21611")
            for path in [keg, old]:
                (path / "bin").mkdir(parents=True)
                (path / "bin/proxmark3").touch()
            def command(client, port, text, **kwargs):
                if client == keg / "bin/proxmark3":
                    raise updater.Stop("Capabilities structure version sent by Proxmark3: v7 != v11")
                return RDV4_OLD if text == "hw version" else RDV4_STATUS
            with patch.object(updater, "command", side_effect=command), patch.object(updater, "link_client") as link:
                selected, output, device = updater.select_backup_client(keg, "usb")
            self.assertEqual(selected, old)
            self.assertTrue(updater.matching_versions(output))
            self.assertEqual(device["model"], "RDV4")
            link.assert_not_called()
            with patch.object(updater, "command", side_effect=updater.Stop("USB disconnected")) as call:
                with self.assertRaisesRegex(updater.Stop, "USB disconnected"):
                    updater.select_backup_client(keg, "usb")
            self.assertEqual(call.call_count, 1)
            with patch.object(updater, "command", side_effect=lambda client, port, text:
                    command(client, port, text).replace("OS......... Iceman/master/v4.21611", "OS......... Iceman/master/v4.19552")):
                selected, output, device = updater.select_backup_client(keg, "usb")
                self.assertEqual(selected, old)
                self.assertFalse(updater.matching_versions(output))
                self.assertEqual(device["model"], "RDV4")

    def test_retained_client_backup_then_installed_current_image_and_same_device_verification(self):
        for changed in [False, True]:
            with self.subTest(changed_device=changed), tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
                root = Path(temporary).resolve()
                prefix = root / "brew"
                keg = prefix / "Cellar/proxmark3/4.23346"
                old = keg.with_name("4.21611")
                recipe = root / "proxmark3.rb"
                recipe.write_text('url "https://example.com/tags/v4.23346.tar.gz"')
                for path in [keg, old]:
                    (path / "bin").mkdir(parents=True)
                    (path / "bin/proxmark3").write_text("client fixture")
                    (path / "INSTALL_RECEIPT.json").write_text(json.dumps({"used_options": ["--with-blueshark"],
                        "source": {"spec": "head", "scm_revision": "a" * 40, "path": str(recipe)}, "runtime_dependencies": []}))
                active = prefix / "opt/proxmark3"
                active.parent.mkdir(parents=True)
                active.symlink_to(keg)
                image = keg / "share/proxmark3/firmware/fullimage.elf"
                image.parent.mkdir(parents=True)
                image.write_bytes(elf(0x00102000))
                (image.parent / "bootrom.elf").write_bytes(elf(0x00100000, b"new boot"))
                before = RDV4_OLD + RDV4_STATUS
                device = updater.identify(before)
                flashed = False
                boot_written = False
                calls, reads = [], []
                def run(args, **kwargs):
                    nonlocal flashed, boot_written
                    calls.append([str(arg) for arg in args])
                    if "ls-remote" in args:
                        return "a" * 40 + "\tHEAD\n"
                    if "outdated" in args:
                        return '{"formulae":[],"casks":[]}'
                    if "--flash" in args:
                        if "--unlock-bootloader" in args:
                            boot_written = True
                        else:
                            flashed = True
                    return ""
                def command(client, port, text, **kwargs):
                    if text == "hw version":
                        return RDV4_OLD if client == old / "bin/proxmark3" else RDV4_NEW
                    if text == "hw status":
                        return RDV4_STATUS.replace("1234567890ABCDEF", "FEDCBA0987654321") if changed and flashed else RDV4_STATUS
                    raise AssertionError(text)
                def read_flash(client, port, path, size):
                    reads.append(client)
                    memory = bytearray(size)
                    if boot_written:
                        memory[:8] = b"new boot"
                    if flashed:
                        memory[0x2000:0x2008] = b"firmware"
                    path.write_bytes(memory)
                stack.enter_context(patch.object(updater, "prepare_firmware", side_effect=prepared_transaction("RDV4", build=True)))
                stack.enter_context(patch.object(updater.Path, "home", return_value=root))
                stack.enter_context(patch.object(updater, "run", side_effect=run))
                stack.enter_context(patch.object(updater, "command", side_effect=command))
                stack.enter_context(patch.object(updater, "read_flash", side_effect=read_flash))
                stack.enter_context(patch.object(updater, "confirm"))
                stack.enter_context(patch.object(updater, "require_idle"))
                stack.enter_context(patch.object(updater, "usb_port", return_value="usb"))
                stack.enter_context(patch.object(updater.time, "sleep"))
                stack.enter_context(patch.object(updater, "uninterrupted_flash", return_value=nullcontext()))
                rotate = stack.enter_context(patch.object(updater, "rotate_backups"))
                probe = stack.enter_context(patch.object(updater, "probe_bwm"))
                error = None
                try:
                    updater.perform(SimpleNamespace(check=False), "brew", prefix, "pm3", "usb", keg, before, device, {}, old)
                except updater.Stop as exc:
                    error = exc
                backups = list((root / "Applications/proxmark/backups").glob("*/manifest.json"))
                self.assertEqual(len(backups), 1, str(error))
                manifest = json.loads(backups[0].read_text())
                with updater.tarfile.open(backups[0].parent / "client-and-runtime.tar.gz") as archive:
                    archived = archive.getnames()
                for path in [keg, old]:
                    self.assertIn(str((path / "bin/proxmark3").relative_to(prefix)), archived)
                self.assertEqual(reads[:2], [old / "bin/proxmark3"] * 2)
                self.assertTrue(flashed)
                self.assertFalse(any("upgrade" in call for call in calls))
                self.assertEqual(sum("--unlock-bootloader" in call for call in calls), 1)
                self.assertEqual(calls[-1], ["brew", "pin", updater.FORMULA])
                self.assertEqual(active.resolve(), keg)
                probe.assert_not_called()
                if changed:
                    self.assertIsInstance(error, updater.Stop)
                    self.assertFalse(manifest.get("verified", False))
                    rotate.assert_not_called()
                else:
                    self.assertIsNone(error)
                    self.assertTrue(manifest["verified"])
                    self.assertEqual(reads[-1], keg / "bin/proxmark3")
                    rotate.assert_called_once()


EASY_OLD = RDV4_OLD.replace("Device.................... RDV4", "Device.................... GENERIC").replace(
    "Firmware.................. RDV4", "Firmware.................. PM3 GENERIC").replace(
    "  FPC USART for BT add-on... present\n", "")
EASY_NEW = RDV4_NEW.replace("Device.................... RDV4", "Device.................... GENERIC").replace(
    "Firmware.................. RDV4", "Firmware.................. PM3 GENERIC").replace(
    "  FPC USART for BT add-on... present\n", "")
LEGACY_TEXT = " [ ARM ]\n  bootrom: RRG/Iceman/master/v4.9237 2020-09-24\n  os: RRG/Iceman/master/v4.9237 2020-09-24 abcdef123\n"


def legacy_version_payload(text=LEGACY_TEXT, chip=0x270B0A40):
    data = text.encode() + b"\0"
    return struct.pack("<III", chip, 180000, len(data)) + data


class EasyCompatibility(unittest.TestCase):
    def test_generic_easy_requires_measured_memory_but_no_usb_location_or_uid(self):
        self.assertEqual(updater.identify(EASY_OLD), {"model": "EASY", "bytes": 512 * 1024, "id": None})
        for invalid in [EASY_OLD.replace("512K", "256K"), EASY_OLD.replace("512K", "1024K"),
                        EASY_OLD.replace("Embedded flash memory 512K bytes", "unknown memory")]:
            with self.subTest(invalid=invalid), self.assertRaises(updater.Stop):
                updater.identify(invalid)

    def test_easy_mode_rejects_confirmed_rdv4_or_pm5(self):
        for output in [RDV4_OLD, VERSION]:
            with self.subTest(output=output), patch.object(updater, "command", return_value=output):
                with self.assertRaises(updater.Stop):
                    updater.device_version(Path("client"), "usb", easy=True)

    def test_native_generic_never_probes_usb_location_external_flash_or_bwm(self):
        with patch.object(updater, "command", return_value=EASY_OLD) as command, \
                patch.object(updater, "run", side_effect=AssertionError("Unexpected system probe")):
            output = updater.device_version(Path("client"), "usb")
        command.assert_called_once_with(Path("client"), "usb", "hw version")
        self.assertEqual(updater.identify(output)["model"], "EASY")

    def test_legacy_path_requires_explicit_easy_mode_and_no_native_match(self):
        with tempfile.TemporaryDirectory() as directory:
            keg=Path(directory)/"HEAD-current"
            (keg/"bin").mkdir(parents=True);(keg/"bin/proxmark3").touch()
            reader=updater.LegacyEasyClient(keg/"bin/proxmark3")
            with patch.object(updater, "legacy_easy_link", return_value=nullcontext(lambda *args:legacy_version_payload())):
                legacy=reader.version("usb")
            with patch.object(updater, "command", side_effect=updater.Stop("Capabilities structure version mismatch")), \
                    patch.object(updater.LegacyEasyClient, "version", return_value=legacy) as version:
                with self.assertRaisesRegex(updater.Stop, "No retained client"):
                    updater.select_backup_client(keg,"usb")
                version.assert_not_called()
                selected, output, device=updater.select_backup_client(keg,"usb",easy=True)
                self.assertEqual(selected,keg);self.assertEqual(device["model"],"EASY")
                self.assertIsInstance(updater.backup_reader(selected,output),updater.LegacyEasyClient)


class LegacyEasyReads(unittest.TestCase):
    def test_version_validates_processor_and_detects_changed_os(self):
        reader=updater.LegacyEasyClient(Path("client"))
        with patch.object(updater, "run", side_effect=AssertionError("Unexpected system probe")):
            with patch.object(updater,"legacy_easy_link",return_value=nullcontext(lambda *args:legacy_version_payload())):
                output=reader.version("usb")
                self.assertEqual(updater.identify(output)["bytes"],512*1024)
            for payload in [legacy_version_payload(chip=0x270B0943), legacy_version_payload("not an OS"),
                            legacy_version_payload(LEGACY_TEXT.replace("v4.9237","v4.9999")),b"short"]:
                with patch.object(updater,"legacy_easy_link",return_value=nullcontext(lambda *args:payload)):
                    with self.assertRaises(updater.Stop):reader.version("usb")

    def test_full_flash_uses_only_version_and_bounded_memory_reads(self):
        reader=updater.LegacyEasyClient(Path("client"));requests=[]
        def exchange(command,payload=b""):
            if command==0x0107:return legacy_version_payload()
            self.assertEqual(command,0x0106)
            address=struct.unpack("<I",payload)[0];requests.append(address)
            self.assertGreaterEqual(address,0x00100000);self.assertLess(address,0x00180000)
            return b"\x01\0"+format(address,"x").encode()+b": 00 01 02 03 04 05 06 07"
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(updater,"legacy_easy_link",return_value=nullcontext(exchange)), \
                patch("sys.stdout",new=io.StringIO()):
            dump=Path(temporary)/"flash.bin"
            updater.read_flash(reader,"usb",dump,512*1024)
            self.assertEqual(dump.read_bytes(),bytes(range(8))*(512*1024//8))
        self.assertEqual(len(requests),65536)
        self.assertEqual(requests[-1],0x0017FFF8)

    def test_wrong_address_or_short_data_stops_the_backup(self):
        for block in [b"100008: 00 01 02 03 04 05 06 07",b"100000: 00 01"]:
            reader=updater.LegacyEasyClient(Path("client"))
            def exchange(command,payload=b""):
                return legacy_version_payload() if command==0x0107 else b"\x01\0"+block
            with tempfile.TemporaryDirectory() as temporary, \
                    patch.object(updater,"legacy_easy_link",return_value=nullcontext(exchange)), \
                    patch("sys.stdout",new=io.StringIO()):
                with self.assertRaises(updater.Stop):reader.dump("usb",Path(temporary)/"flash.bin",512*1024)

    def test_wire_format_fragmentation_and_command_allowlist(self):
        payload=legacy_version_payload()
        incoming=bytearray(struct.pack("<IHhH",0x62334D50,0x8000|len(payload),0,0x0107)+payload+b"b3")
        writes=[]
        def read(fd,length):
            result=bytes(incoming[:min(length,3)]);del incoming[:len(result)];return result
        with ExitStack() as stack:
            stack.enter_context(patch.object(updater,"require_idle"))
            stack.enter_context(patch.object(updater.os,"open",return_value=999))
            close=stack.enter_context(patch.object(updater.os,"close"))
            stack.enter_context(patch.object(updater.os,"read",side_effect=read))
            stack.enter_context(patch.object(updater.os,"write",side_effect=lambda fd,data:writes.append(data) or len(data)))
            stack.enter_context(patch.object(updater.select,"select",return_value=([999],[],[])))
            stack.enter_context(patch.object(updater.termios,"tcgetattr",return_value=[0,0,0,0,0,0,[]]))
            restore=stack.enter_context(patch.object(updater.termios,"tcsetattr"))
            stack.enter_context(patch.object(updater.termios,"tcflush"))
            stack.enter_context(patch.object(updater.tty,"setraw"))
            with updater.legacy_easy_link("usb") as exchange:
                self.assertEqual(exchange(0x0107),payload)
                with self.assertRaises(updater.Stop):exchange(0x0001)
                for command, data in [(0x0107, b"payload"), (0x0106, b""),
                                      (0x0106, struct.pack("<I", 0x00180000)),
                                      (0x0106, struct.pack("<I", 0x00100001))]:
                    with self.assertRaises(updater.Stop):exchange(command, data)
        self.assertEqual(writes,[b"PM3a\0\x80\x07\x01a3"])
        close.assert_called_once_with(999);self.assertEqual(restore.call_count,2)

    def test_bad_frames_timeouts_and_disconnects_close_the_read_only_connection(self):
        payload = legacy_version_payload()
        good_header = struct.pack("<IHhH", 0x62334D50, 0x8000 | len(payload), 0, 0x0107)
        cases = {
            "magic": struct.pack("<IHhH", 0, 0x8000 | len(payload), 0, 0x0107),
            "not NG": struct.pack("<IHhH", 0x62334D50, len(payload), 0, 0x0107),
            "oversize": struct.pack("<IHhH", 0x62334D50, 0x8000 | 513, 0, 0x0107),
            "checksum": good_header + payload + b"xx",
            "status": struct.pack("<IHhH", 0x62334D50, 0x8000 | len(payload), -1, 0x0107) + payload + b"b3",
            "disconnect": b"",
            "timeout": b"",
        }
        for case, wire in cases.items():
            with self.subTest(case=case), ExitStack() as stack:
                incoming = bytearray(wire)
                def read(fd, size):
                    block = bytes(incoming[:size])
                    del incoming[:len(block)]
                    return block
                stack.enter_context(patch.object(updater, "require_idle"))
                stack.enter_context(patch.object(updater.os, "open", return_value=999))
                close = stack.enter_context(patch.object(updater.os, "close"))
                stack.enter_context(patch.object(updater.os, "read", side_effect=read))
                write = stack.enter_context(patch.object(updater.os, "write", side_effect=lambda fd, data: len(data)))
                stack.enter_context(patch.object(updater.select, "select", return_value=([] if case == "timeout" else [999], [], [])))
                stack.enter_context(patch.object(updater.termios, "tcgetattr", return_value=[0, 0, 0, 0, 0, 0, []]))
                restore = stack.enter_context(patch.object(updater.termios, "tcsetattr"))
                stack.enter_context(patch.object(updater.termios, "tcflush"))
                stack.enter_context(patch.object(updater.tty, "setraw"))
                with self.assertRaises(updater.Stop):
                    with updater.legacy_easy_link("usb") as exchange:
                        exchange(0x0107)
                close.assert_called_once_with(999)
                self.assertEqual(restore.call_count, 2)
                self.assertEqual(write.call_args.args[1], b"PM3a\0\x80\x07\x01a3")


class EasyTransactions(unittest.TestCase):
    def exercise(self, *, check=False, invalid_image=False, changed_port=False,
                 damage_main=False, wrong_target=False, legacy=True):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary).resolve()
            prefix = root / "brew"
            old = prefix / "Cellar/proxmark3/HEAD-old"
            new = old.with_name("HEAD-new")
            recipe = root / "proxmark3.rb"
            recipe.write_text("recipe fixture")
            for keg, revision in ((old, "1" * 40), (new, "2" * 40)):
                (keg / "bin").mkdir(parents=True)
                (keg / "bin/proxmark3").write_text("client fixture")
                (keg / "INSTALL_RECEIPT.json").write_text(json.dumps({
                    "used_options": ["--with-blueshark"], "runtime_dependencies": [],
                    "source": {"spec": "head", "path": str(recipe), "scm_revision": revision}}))
            active = prefix / "opt/proxmark3"
            active.parent.mkdir(parents=True)
            active.symlink_to(old)
            memory = bytearray(b"\x11" * (512 * 1024))
            events, writes = [], []
            boot_written = main_written = False
            def exchange(command_id, payload=b""):
                self.assertEqual(command_id, 0x0107)
                events.append("legacy version")
                return legacy_version_payload()
            def run(args, **kwargs):
                nonlocal boot_written, main_written
                if args[:2] == ["git", "ls-remote"]:
                    return "2" * 40 + "\tHEAD\n"
                if "upgrade" in args:
                    events.append("client update")
                    active.unlink()
                    active.symlink_to(new)
                if "--flash" in args:
                    self.assertEqual(args[0], new / "bin/proxmark3")
                    boot = "--unlock-bootloader" in args
                    writes.append("boot" if boot else "main")
                    events.append(writes[-1] + " write")
                    image = Path(args[args.index("--image") + 1])
                    for offset, data in updater.load_segments(image, device, bootloader=boot):
                        memory[offset:offset + len(data)] = data
                    if boot:
                        boot_written = True
                        if damage_main:
                            memory[0x2000] ^= 1
                    else:
                        main_written = True
                return ""
            def build(brew, build_prefix, receipt, state, env, folder, **kwargs):
                events.append("generic build")
                self.assertEqual(receipt["source"]["scm_revision"], "2" * 40)
                self.assertEqual(kwargs, {"bootloader": True, "platform": "PM3GENERIC"})
                (folder / "bootrom.elf").write_bytes(elf(0x00100000, b"new bootloader"))
                image = folder / "fullimage.elf"
                image.write_bytes(elf(0x00100000 if invalid_image else 0x00102000))
                return image
            def read_flash(client, port, path, size):
                events.append(path.name)
                self.assertEqual(size, len(memory))
                self.assertEqual(isinstance(client, updater.LegacyEasyClient), legacy and not main_written)
                path.write_bytes(memory)
            def command(client, port, text, **kwargs):
                self.assertEqual(text, "hw version")
                self.assertTrue(main_written or not legacy)
                if not main_written:
                    return modern_before
                self.assertEqual(client, new / "bin/proxmark3")
                return RDV4_NEW if wrong_target else EASY_NEW
            stack.enter_context(patch.object(updater, "prepare_firmware", side_effect=prepared_transaction("EASY", build=True)))
            stack.enter_context(patch.object(updater.Path, "home", return_value=root))
            stack.enter_context(patch.object(updater, "legacy_easy_link", return_value=nullcontext(exchange)))
            modern_before = EASY_OLD.replace("[ Client ]\n  Iceman/master/v4.21611", "[ Client ]\n  Iceman/master/v4.23346")
            before = (updater.LegacyEasyClient(old / "bin/proxmark3").version("usb") if legacy else
                      modern_before)
            device = updater.identify(before)
            stack.enter_context(patch.object(updater, "run", side_effect=run))
            stack.enter_context(patch.object(updater, "command", side_effect=command))
            stack.enter_context(patch.object(updater, "read_flash", side_effect=read_flash))
            builder = stack.enter_context(patch.object(updater, "firmware_image", side_effect=build))
            stack.enter_context(patch.object(updater, "python315_recipe", return_value=nullcontext()))
            confirm = stack.enter_context(patch.object(updater, "confirm"))
            stack.enter_context(patch.object(updater, "require_idle"))
            stack.enter_context(patch.object(updater, "usb_port", return_value="usb-reconnected" if changed_port else "usb"))
            stack.enter_context(patch.object(updater.time, "sleep"))
            stack.enter_context(patch.object(updater, "uninterrupted_flash", return_value=nullcontext()))
            rotate = stack.enter_context(patch.object(updater, "rotate_backups"))
            bwm = stack.enter_context(patch.object(updater, "probe_bwm"))
            fpga = stack.enter_context(patch.object(updater, "fpga_image"))
            blueshark = stack.enter_context(patch.object(updater, "require_blueshark"))
            stack.enter_context(patch.object(updater, "link_client"))
            stack.enter_context(patch.object(updater, "cached_head", return_value=None))
            error = None
            try:
                updater.perform(SimpleNamespace(check=check), "brew", prefix, "pm3", "usb",
                                old, before, device, {})
            except updater.Stop as exc:
                error = exc
            bwm.assert_not_called()
            fpga.assert_not_called()
            blueshark.assert_not_called()
            if check:
                self.assertIsNone(error)
                builder.assert_not_called()
                confirm.assert_not_called()
                self.assertEqual(writes, [])
                self.assertFalse((root / "Applications").exists())
                self.assertEqual(active.resolve(), old)
                return
            folder = next((root / "Applications/proxmark/backups").iterdir())
            manifest = updater.read_json(folder / "manifest.json")
            if invalid_image:
                self.assertIsNotNone(error)
                self.assertIn("boundary", str(error).lower())
                builder.assert_called_once()
                self.assertEqual(writes, [])
            elif damage_main:
                self.assertIn("Main firmware changed", str(error))
                self.assertEqual(writes, ["boot"])
            elif wrong_target:
                self.assertIsNotNone(error)
                self.assertEqual(writes, ["boot", "main"])
            else:
                self.assertIsNone(error)
                self.assertTrue(manifest["verified"])
                self.assertTrue(manifest["bootloader"]["verified"])
                self.assertEqual(manifest["firmware_platform"], "PM3GENERIC")
                self.assertEqual(writes, ["boot", "main"])
                self.assertLess(events.index("main-before-verify.bin"), events.index("client update"))
                self.assertLess(events.index("client update"), events.index("generic build"))
                self.assertLess(events.index("generic build"), events.index("boot write"))
                self.assertLess(events.index("boot write"), events.index("bootloader-after.bin"))
                self.assertLess(events.index("bootloader-after.bin"), events.index("main write"))
                if legacy:
                    self.assertIn("legacy version", events[events.index("boot write") + 1:events.index("main write")])
                rotate.assert_called_once()
            if error:
                self.assertFalse(manifest.get("verified", False))
                rotate.assert_not_called()

    def test_2020_migration_backs_up_then_updates_client_bootrom_and_main_in_order(self):
        self.exercise()

    def test_compatible_protocol_with_older_os_preserves_that_os_during_bootrom_update(self):
        self.exercise(legacy=False)

    def test_check_never_builds_backs_up_installs_or_flashes(self):
        self.exercise(check=True)

    def test_invalid_image_stops_before_bootloader_write(self):
        self.exercise(invalid_image=True)

    def test_reconnect_with_changed_usb_port_does_not_block_the_update(self):
        self.exercise(changed_port=True)

    def test_changed_original_main_stops_before_main_write(self):
        self.exercise(damage_main=True)

    def test_non_generic_firmware_cannot_report_success(self):
        self.exercise(wrong_target=True)


class HomebrewRecipeCompatibility(unittest.TestCase):
    def test_python315_override_handles_both_layouts_and_restores_recipe_on_failure(self):
        for migrated in (False, True):
            with self.subTest(migrated=migrated), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                recipe = root / ("Formula/proxmark3.rb" if migrated else "proxmark3.rb")
                recipe.parent.mkdir(parents=True, exist_ok=True)
                original = ('  depends_on "python@3.14"\n      PYTHON3_PKGCONFIG=python-3.14\n' if migrated else
                            '  depends_on "python@3.14" => :build\n      BREW_PREFIX=#{HOMEBREW_PREFIX}\n')
                recipe.write_text(original)
                def run(args, **kwargs):
                    if args[0] == "brew":
                        return str(root)
                    self.assertEqual(args[-1], str(recipe.relative_to(root)))
                    return ""
                with patch.object(updater, "run", side_effect=run):
                    self.assertEqual(updater.recipe_path(root / "proxmark3.rb"), recipe)
                    with self.assertRaisesRegex(RuntimeError, "build failed"):
                        with updater.python315_recipe("brew", {}, root / "saved.rb"):
                            self.assertIn('depends_on "python@3.15"', recipe.read_text())
                            self.assertIn("PYTHON3_PKGCONFIG=python-3.15", recipe.read_text())
                            self.assertNotIn("python-3.14", recipe.read_text())
                            raise RuntimeError("build failed")
                self.assertEqual(recipe.read_text(), original)
                self.assertEqual((root / "saved.rb").read_text(), original)


class BwmGuards(unittest.TestCase):
    def test_old_and_new_status_and_absence_are_distinguished(self):
        self.assertEqual(updater.parse_bwm_status(OLD_BWM),
                         {"version": "V1-12-g23bfa7b", "soc": 79, "capacity": 500})
        self.assertEqual(updater.parse_bwm_status(NEW_BWM),
                         {"version": "V5", "soc": 83, "capacity": 500})
        self.assertIsNone(updater.parse_bwm_status(VERSION))
        unknown = NEW_BWM.replace("V5 on", "unknown on")
        with patch.object(updater, "command", return_value=unknown) as command, \
                patch.object(updater.time, "sleep"):
            with self.assertRaisesRegex(updater.Stop, "does not respond"):
                updater.probe_bwm("client", "usb")
        self.assertEqual(command.call_count, 3)

    def test_matching_newer_and_ambiguous_versions_never_trigger_a_downgrade(self):
        for running, target in [("V5", "V5"), ("23bfa7b", "V1-12-g23bfa7b"), ("V6", "V5")]:
            self.assertFalse(updater.bwm_needs_update(running, target))
        self.assertTrue(updater.bwm_needs_update("V1-12-g23bfa7b", "V5"))
        for running, target in [("custom", "V5"), ("V5-2-gaaaaaaa", "V5-2-gbbbbbbb"), ("V5-dirty", "V6")]:
            with self.assertRaises(updater.Stop):
                updater.bwm_needs_update(running, target)

    def test_wrong_chip_bad_descriptor_and_checksum_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            keg = Path(temporary)
            esp_image(keg, chip=5)
            with self.assertRaisesRegex(updater.Stop, "ESP32-C2"):
                updater.bwm_image(keg)
            image = esp_image(keg)
            data = bytearray(image.read_bytes())
            data[32] ^= 1
            image.write_bytes(data)
            image.with_name("proxmark5_ble_wifi_module.sha512.txt").write_text(
                hashlib.sha512(data).hexdigest() + "  " + updater.BWM_IMAGE)
            with self.assertRaisesRegex(updater.Stop, "ESP32-C2"):
                updater.bwm_image(keg)
            esp_image(keg)
            image.write_bytes(b"corrupt")
            with self.assertRaisesRegex(updater.Stop, "SHA-512"):
                updater.bwm_image(keg)

    def test_low_or_unknown_battery_is_recorded_without_blocking_usb_updates(self):
        with tempfile.TemporaryDirectory() as temporary:
            keg = Path(temporary)
            esp_image(keg)
            target = updater.bwm_image(keg)
            for soc in (None, 1, 49):
                with self.subTest(soc=soc):
                    record = updater.prepare_bwm(target, {"version": "V5", "soc": soc, "capacity": 500}, keg, keg)
                    self.assertEqual(record["battery_soc_before"], soc)
                    self.assertEqual(updater.digest(keg / "bwm-target.bin"), target["sha256"])
                    self.assertEqual((keg / "bwm-target.sha512.txt").read_text().split(),
                                     [hashlib.sha512((keg / "bwm-target.bin").read_bytes()).hexdigest(), "bwm-target.bin"])
                    self.assertEqual((keg / "bwm-before.sha512.txt").read_text().split(),
                                     [target["sha512"], "bwm-before.bin"])

    def test_bwm_checksum_failures_stop_before_upload_or_restart_wait(self):
        for failure in ("missing", "corrupt", "native"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                folder = Path(temporary)
                esp_image(folder)
                target = updater.bwm_image(folder)
                current = {"version": "V5", "soc": 83, "capacity": 500, "status_output": NEW_BWM}
                record = updater.prepare_bwm(target, current, folder, folder)
                manifest = {"bwm": record}
                checksum = folder / "bwm-target.sha512.txt"
                if failure == "missing":
                    checksum.unlink()
                elif failure == "corrupt":
                    checksum.write_text("0" * 128 + "  bwm-target.bin\n")
                calls = []
                def command(client, port, text, **kwargs):
                    calls.append(text)
                    if text == "hw version":
                        return VERSION
                    self.assertEqual(failure, "native")
                    self.assertTrue(text.startswith("pm5 bwm upgrade "))
                    return "Checking integrity bwm-target.sha512.txt ( fail )\nSHA-512 file not found or locked."
                with patch.object(updater, "require_idle"), \
                        patch.object(updater, "command", side_effect=command), \
                        patch.object(updater, "probe_bwm", return_value=current), \
                        patch.object(updater, "uninterrupted_flash", return_value=nullcontext()), \
                        patch.object(updater, "verify_bwm_restart") as restart:
                    with self.assertRaisesRegex(updater.Stop, "SHA-512|integrity check"):
                        updater.update_bwm("client", "pm3", "usb", updater.identify(VERSION), folder, manifest)
                restart.assert_not_called()
                self.assertFalse(record["flash_started"])
                self.assertFalse(record["verified"])
                self.assertEqual(len(calls), 2 if failure == "native" else 1)

    def test_reconnect_waits_for_module_and_checks_identity_before_status(self):
        device = updater.identify(VERSION)
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            stack.enter_context(patch.object(updater.time, "sleep"))
            stack.enter_context(patch.object(updater, "usb_port", side_effect=[None, "new-usb", "new-usb"]))
            stack.enter_context(patch.object(updater, "require_idle"))
            command = stack.enter_context(patch.object(updater, "command", side_effect=[VERSION, OLD_BWM, VERSION, NEW_BWM]))
            port, info = updater.verify_bwm_restart("client", "pm3", device, "V5", Path(temporary))
            self.assertEqual((port, info["version"]), ("new-usb", "V5"))
            self.assertEqual([c.args[2] for c in command.call_args_list],
                             ["hw version", "hw status", "hw version", "hw status"])
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(updater.time, "sleep"), \
                patch.object(updater, "usb_port", return_value="other-usb"), \
                patch.object(updater, "require_idle"), \
                patch.object(updater, "command", return_value=VERSION.replace("0x123456789ABC", "0xDEADBEEF")) as command:
            with self.assertRaisesRegex(updater.Stop, "device changed"):
                updater.verify_bwm_restart("client", "pm3", device, "V5", Path(temporary))
            command.assert_called_once()

    def test_failed_reconnect_is_bounded_and_never_restarts_or_reflashes(self):
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(updater.time, "sleep"), \
                patch.object(updater.time, "monotonic", side_effect=[0, 1, 100]), \
                patch.object(updater, "usb_port", return_value="usb"), \
                patch.object(updater, "require_idle"), \
                patch.object(updater, "command", side_effect=[VERSION, OLD_BWM]) as command:
            with self.assertRaisesRegex(updater.Stop, "could not be verified"):
                updater.verify_bwm_restart("client", "pm3", updater.identify(VERSION), "V5", Path(temporary))
            self.assertEqual([c.args[2] for c in command.call_args_list], ["hw version", "hw status"])


class FirmwareGuards(unittest.TestCase):
    def test_unknown_model_memory_or_identity_is_rejected(self):
        for invalid in (VERSION.replace("PM5", "GENERIC"), VERSION.replace("1024 KB", "512 KB"),
                        VERSION.replace("Processor Unique ID", "No unique ID")):
            with self.subTest(invalid=invalid), self.assertRaises(updater.Stop):
                updater.identify(invalid)

    def test_branch_label_does_not_require_false_reflash(self):
        self.assertTrue(updater.matching_versions(VERSION))
        self.assertFalse(updater.matching_versions(VERSION.replace("OS......... Iceman/HEAD/v4.23346-282-g992811293", "OS......... Iceman/HEAD/v4.23346-282-g111111111")))
        self.assertFalse(updater.matching_versions(VERSION.replace("08:25:05 f9d0f1f89", "08:25:05 111111111")))

    def test_bootloader_wrong_platform_and_truncated_images_are_rejected(self):
        device = updater.identify(VERSION)
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "firmware.elf"
            for content in (elf(0x08000000), elf(0x00102000), elf(0x08100000), elf()[:-1]):
                image.write_bytes(content)
                with self.subTest(content=content[:20]), self.assertRaises(updater.Stop):
                    updater.load_segments(image, device)
            image.write_bytes(elf())
            segments = updater.load_segments(image, device)
            readback = Path(folder) / "readback.bin"
            memory = bytearray(device["bytes"])
            memory[0x4000:0x4008] = b"firmware"
            readback.write_bytes(memory)
            updater.verify_readback(readback, segments, device["bytes"])
            memory[0x4000] ^= 1
            readback.write_bytes(memory)
            with self.assertRaises(updater.Stop):
                updater.verify_readback(readback, segments, device["bytes"])

    def test_zero_or_multiple_usb_devices_never_selects_arbitrarily(self):
        with patch.object(updater, "run", return_value=""):
            self.assertIsNone(updater.usb_port("pm3"))
        with patch.object(updater, "run", return_value="1: /dev/tty.usbmodem1\n2: /dev/tty.usbmodem2"):
            with self.assertRaises(updater.Stop):
                updater.usb_port("pm3")


class FirmwareBuild(unittest.TestCase):
    def exercise(self, platform):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "proxmark3--git"
            repo.mkdir()
            updater.run(["git", "init", "-q"], cwd=repo)
            commit = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                      "-c", "commit.gpgsign=false", "commit", "-qm"]
            makefile = repo / "Makefile"
            makefile.write_text("fullimage:\n\tmkdir -p armsrc/obj\n\tprintf first > armsrc/obj/fullimage.elf\nbootrom:\n\tmkdir -p bootrom/obj\n\tprintf first-boot > bootrom/obj/bootrom.elf\n")
            updater.run(["git", "add", "Makefile"], cwd=repo)
            updater.run(commit + ["first"], cwd=repo)
            revision = updater.run(["git", "rev-parse", "HEAD"], cwd=repo).strip()
            makefile.write_text(makefile.read_text().replace("first", "second"))
            updater.run(["git", "add", "Makefile"], cwd=repo)
            updater.run(commit + ["second"], cwd=repo)
            state = root / "state"
            builds = state / "builds"
            builds.mkdir(parents=True)
            stale = builds / revision
            updater.run(["git", "clone", "--no-checkout", repo, stale])
            before = updater.run(["git", "status", "--porcelain"], cwd=stale)
            self.assertIn("D  Makefile", before)
            folder = root / "backup"
            folder.mkdir()
            real_run = updater.run
            def local_run(args, **kwargs):
                if args == ["brew", "--cache"]:
                    return str(root)
                if args[0] == "make":
                    if platform == "PM3GENERIC":
                        for flag in ("PLATFORM=PM3GENERIC", "PLATFORM_EXTRAS=", "LED_ORDER=PM3EASY", "PLATFORM_SIZE=512"):
                            self.assertIn(flag, args)
                        self.assertNotIn("PLATFORM_EXTRAS=BWM", args)
                    else:
                        self.assertIn("PLATFORM=PM5", args)
                        self.assertIn("PLATFORM_EXTRAS=BWM", args)
                return real_run(args, **kwargs)
            receipt = {"source": {"spec": "head", "scm_revision": revision}}
            with patch.object(updater, "run", side_effect=local_run):
                image = updater.firmware_image("brew", root, receipt, state, os.environ, folder,
                                               bootloader=True, platform=platform)
            self.assertEqual(image.read_bytes(), b"first")
            self.assertEqual((folder / "bootrom.elf").read_bytes(), b"first-boot")
            self.assertEqual(list(builds.iterdir()), [stale])
            self.assertEqual(updater.run(["git", "status", "--porcelain"], cwd=stale), before)

    def test_fresh_pm5_checkout_builds_exact_revision_despite_old_partial_clone(self):
        self.exercise("PM5")

    def test_easy_build_uses_generic_target_without_rdv4_or_bwm_extras(self):
        self.exercise("PM3GENERIC")


class BackupRotation(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.device = updater.identify(VERSION)

    def backup(self, day, *, device=None, verified=True):
        path = self.root / ("202611{:02d}T120000Z-PM5-manual-update".format(day))
        path.mkdir()
        archive = path / "client-and-runtime.tar.gz"
        firmware = path / "main-before.bin"
        archive.write_bytes(b"client archive")
        firmware.write_bytes(b"main flash")
        (path / "manifest.json").write_text(json.dumps({
            "device": self.device if device is None else device, "verified": verified,
            "archive_sha256": updater.digest(archive), "main_before_sha256": updater.digest(firmware),
        }))
        return path

    def test_keeps_two_verified_backups_only_for_this_device(self):
        oldest, previous, current = (self.backup(day) for day in (1, 2, 3))
        unrelated = self.backup(4, device=dict(self.device, id="0X456"))
        failed = self.backup(5, verified=False)
        factory = self.root / "20261107T130516Z-PM5"
        factory.mkdir()
        linked = self.root / "20261106T120000Z-PM5-manual-update"
        linked.symlink_to(previous, target_is_directory=True)
        updater.rotate_backups(current, self.device)
        self.assertFalse(oldest.exists())
        for retained in (previous, current, unrelated, failed, factory, linked):
            self.assertTrue(retained.exists(), retained)

    def test_corrupted_retained_backup_prevents_removal(self):
        oldest, previous, current = (self.backup(day) for day in (1, 2, 3))
        (previous / "client-and-runtime.tar.gz").write_bytes(b"corrupt")
        with self.assertRaisesRegex(updater.Stop, "checksum"):
            updater.rotate_backups(current, self.device)
        self.assertTrue(oldest.exists())

    def test_corrupted_retained_bwm_image_prevents_removal(self):
        oldest, previous, current = (self.backup(day) for day in (1, 2, 3))
        image = previous / "bwm-target.bin"
        image.write_bytes(b"module image")
        manifest = updater.read_json(previous / "manifest.json")
        manifest["bwm"] = {"target_sha256": updater.digest(image)}
        (previous / "manifest.json").write_text(json.dumps(manifest))
        image.write_bytes(b"corrupt")
        with self.assertRaisesRegex(updater.Stop, "BWM image failed its checksum"):
            updater.rotate_backups(current, self.device)
        self.assertTrue(oldest.exists())


    def test_corrupt_retained_bootloader_artifacts_prevent_rotation(self):
        oldest, previous, current = (self.backup(day) for day in (1, 2, 3))
        image = previous / "bootrom.elf"
        readback = previous / "bootloader-after.bin"
        image.write_bytes(b"boot image")
        readback.write_bytes(b"boot readback")
        manifest = updater.read_json(previous / "manifest.json")
        manifest["bootloader"] = {"target_image_sha256": updater.digest(image),
                                  "after_flash_sha256": updater.digest(readback)}
        (previous / "manifest.json").write_text(json.dumps(manifest))
        for artifact in [image, readback]:
            saved = artifact.read_bytes()
            artifact.write_bytes(b"corrupt")
            with self.subTest(artifact=artifact.name), self.assertRaisesRegex(updater.Stop, "bootloader image"):
                updater.rotate_backups(current, self.device)
            self.assertTrue(oldest.exists())
            artifact.write_bytes(saved)

    def test_corrupt_retained_fpga_image_prevents_rotation(self):
        oldest, previous, current = (self.backup(day) for day in (1, 2, 3))
        image = previous / "fpga-target.bin"
        image.write_bytes(b"fpga")
        manifest = updater.read_json(previous / "manifest.json")
        manifest["fpga"] = {"target_sha256": updater.digest(image)}
        (previous / "manifest.json").write_text(json.dumps(manifest))
        image.write_bytes(b"corrupt")
        with self.assertRaisesRegex(updater.Stop, "FPGA image"):
            updater.rotate_backups(current, self.device)
        self.assertTrue(oldest.exists())


class BackupReuse(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.prefix = self.root / "brew"
        self.keg = self.prefix / "Cellar/proxmark3/HEAD-test"
        self.dep = self.prefix / "Cellar/readline/1.0"
        self.backups = self.root / "backups"
        self.recipe = self.root / "proxmark3.rb"
        self.recipe.write_text("recipe")
        for path in (self.keg, self.dep):
            (path / "bin").mkdir(parents=True)
            (path / "bin/tool").write_bytes(b"executable")
            (path / "bin/tool").chmod(0o755)
            (path / "bin/link").symlink_to("tool")
            (path / "INSTALL_RECEIPT.json").write_text(json.dumps({"source":{"path":str(self.recipe)},
                "runtime_dependencies":[{"full_name":"readline"}] if path == self.keg else []}))
        (self.prefix / "opt").mkdir()
        (self.prefix / "opt/readline").symlink_to(self.dep)
        self.device = updater.identify(VERSION)
        self.memory = b"firmware"
        self.components = {"fpga":0x1234,"bwm":"V5"}
        self.count = 0
        self.reads = []

    def backup(self, *, disagree=False):
        self.count += 1
        def read(client, port, destination, size):
            self.reads.append(destination.name)
            destination.write_bytes(self.memory + (b"different" if disagree and "verify" in destination.name else b""))
        with patch.object(updater, "read_flash", side_effect=read), patch.object(updater, "datetime") as clock:
            clock.now.return_value.strftime.return_value = "202612{:02d}T120000Z".format(self.count)
            return updater.recovery_backup(self.prefix, self.keg, self.keg, self.backups,
                                           self.device, VERSION, "usb", self.components)

    def test_identical_retry_reuses_one_archive_and_preserves_previous_attempt(self):
        folder, manifest = self.backup()
        original = (folder / "client-and-runtime.tar.gz").read_bytes()
        manifest.update(verified=True, main_verified=True, fpga={"flash_started":True,"verified":True})
        (folder / "manifest.json").write_text(json.dumps(manifest))
        (folder / "flash.txt").write_text("previous attempt")
        with patch.object(updater, "snapshot", wraps=updater.snapshot) as snapshot:
            reused, metadata = self.backup()
        self.assertEqual(reused, folder)
        snapshot.assert_not_called()
        self.assertEqual(len(list(self.backups.iterdir())), 1)
        self.assertEqual((folder / "client-and-runtime.tar.gz").read_bytes(), original)
        self.assertNotIn("verified", metadata)
        self.assertNotIn("fpga", metadata)
        histories = list((folder / "attempts").iterdir())
        self.assertEqual(len(histories), 1)
        self.assertTrue(updater.read_json(histories[0] / "manifest.json")["verified"])
        self.assertEqual((histories[0] / "flash.txt").read_text(), "previous attempt")
        self.assertEqual(self.reads, ["main-before.bin", "main-before-verify.bin"] * 2)

    def test_changed_client_or_dependency_content_requires_new_backup(self):
        for keg in (self.keg, self.dep):
            with self.subTest(keg=keg):
                before, _ = self.backup()
                tool = keg / "bin/tool"
                tool.write_bytes(tool.read_bytes() + b"change")
                after, _ = self.backup()
                self.assertNotEqual(before, after)

    def test_added_file_permissions_and_symlink_changes_require_new_backup(self):
        before, _ = self.backup()
        (self.dep / "added").write_bytes(b"new")
        added, _ = self.backup()
        self.assertNotEqual(before, added)
        (self.dep / "bin/tool").chmod(0o700)
        chmod, _ = self.backup()
        self.assertNotEqual(added, chmod)
        link = self.dep / "bin/link"
        link.unlink();link.symlink_to("../added")
        changed, _ = self.backup()
        self.assertNotEqual(chmod, changed)

    def test_changed_processor_fpga_or_bwm_requires_new_backup(self):
        before, _ = self.backup()
        self.memory += b"changed"
        main, _ = self.backup()
        self.assertNotEqual(before, main)
        self.components["fpga"] += 1
        fpga, _ = self.backup()
        self.assertNotEqual(main, fpga)
        self.components["bwm"] = "V6"
        bwm, _ = self.backup()
        self.assertNotEqual(fpga, bwm)

    def test_corrupted_archive_or_flash_cannot_be_reused(self):
        for filename in ("client-and-runtime.tar.gz", "main-before.bin"):
            with self.subTest(filename=filename):
                before, _ = self.backup()
                (before / filename).write_bytes(b"corrupt")
                after, _ = self.backup()
                self.assertNotEqual(before, after)

    def test_missing_or_unreadable_metadata_requires_new_backup(self):
        before, _ = self.backup()
        (before / "manifest.json").write_text("invalid JSON")
        after, _ = self.backup()
        self.assertNotEqual(before, after)
        (after / "manifest.json").unlink()
        final, _ = self.backup()
        self.assertNotEqual(after, final)

    def test_disagreeing_flash_reads_stop_before_creating_or_reusing_backup(self):
        folder, _ = self.backup()
        manifest = (folder / "manifest.json").read_bytes()
        with self.assertRaisesRegex(updater.Stop, "independent processor-flash backups differ"):
            self.backup(disagree=True)
        self.assertEqual((folder / "manifest.json").read_bytes(), manifest)
        self.assertEqual(len(list(self.backups.iterdir())), 1)

    def test_unchanged_hardlinks_are_compared_by_content(self):
        updater.os.link(self.dep / "bin/tool", self.dep / "bin/hardlink")
        folder, _ = self.backup()
        reused, _ = self.backup()
        self.assertEqual(folder, reused)

    def test_legacy_rdv4_backup_is_reused_without_new_component_metadata(self):
        self.device = dict(self.device, model="RDV4")
        self.components = {}
        folder, manifest = self.backup()
        del manifest["backup_components"]
        (folder / "manifest.json").write_text(json.dumps(manifest))
        reused, metadata = self.backup()
        self.assertEqual(reused, folder)
        self.assertEqual(metadata["backup_components"], {})

    def test_legacy_pm5_backup_requires_recorded_component_versions(self):
        folder, manifest = self.backup()
        del manifest["backup_components"]
        (folder / "manifest.json").write_text(json.dumps(manifest))
        new, _ = self.backup()
        self.assertNotEqual(folder, new)
        # If the older updater recorded the BWM version, the before-version
        # transcript supplies the other missing component (FPGA usercode).
        manifest["bwm"] = {"before_version":"V5"}
        (folder / "manifest.json").write_text(json.dumps(manifest))
        (new / "manifest.json").unlink()
        reused, _ = self.backup()
        self.assertEqual(reused, folder)

    def test_another_device_cannot_reuse_the_backup(self):
        before, _ = self.backup()
        self.device = dict(self.device, id="another device")
        after, _ = self.backup()
        self.assertNotEqual(before, after)


class TransactionGuards(unittest.TestCase):
    def setUp(self):
        # Existing main-firmware transaction cases model a PM5 without a BWM.
        module = patch.object(updater, "probe_bwm", return_value=None)
        module.start()
        self.addCleanup(module.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.prefix = self.home / "homebrew"
        self.keg = self.prefix / "Cellar" / "proxmark3" / "HEAD-9928112"
        self.keg.mkdir(parents=True)
        (self.prefix / "opt").mkdir()
        (self.prefix / "opt" / "proxmark3").symlink_to(self.keg)
        self.receipt = {"used_options": ["--with-blueshark"], "source": {
            "spec": "head", "scm_revision": "a" * 40}}
        self.device = updater.identify(VERSION)
        fpga = fpga_fixture(self.keg)
        mock_fpga = patch.object(updater, "fpga_image", return_value=fpga)
        mock_fpga.start()
        self.addCleanup(mock_fpga.stop)

    def perform(self, check):
        updater.perform(SimpleNamespace(check=check), "brew", self.prefix, "pm3", "/dev/cu.usbmodem1",
                        self.keg, VERSION, self.device, {})

    def test_check_is_noop_with_current_client_and_firmware(self):
        calls = []
        def run(args, **kwargs):
            calls.append([str(arg) for arg in args])
            return "a" * 40 + "\tHEAD\n"
        with patch.object(updater, "read_json", return_value=self.receipt), \
                patch.object(updater, "run", side_effect=run), \
                patch.object(updater, "confirm") as confirm, \
                patch.object(updater, "snapshot") as snapshot:
            self.perform(True)
        self.assertEqual(calls, [["git", "ls-remote", updater.REPOSITORY, "HEAD"]])
        confirm.assert_not_called()
        snapshot.assert_not_called()

    def test_rdv4_never_probes_or_updates_a_bwm(self):
        self.device["model"] = "RDV4"
        with patch.object(updater, "read_json", return_value=self.receipt), \
                patch.object(updater, "run", return_value="a" * 40 + "\tHEAD\n"), \
                patch.object(updater, "probe_bwm") as probe:
            self.perform(True)
        probe.assert_not_called()

    def test_rejects_generic_configuration_before_any_update(self):
        self.receipt["used_options"].append("--with-generic")
        with patch.object(updater, "read_json", return_value=self.receipt), \
                patch.object(updater, "run") as run:
            with self.assertRaises(updater.Stop):
                self.perform(False)
        run.assert_not_called()

    def test_stable_host_is_offered_a_head_upgrade_before_confirmation(self):
        self.receipt["source"]["spec"] = "stable"
        with patch.object(updater, "read_json", return_value=self.receipt), \
                patch.object(updater, "run", return_value="b" * 40 + "\tHEAD\n"), \
                patch.object(updater, "cached_head", return_value=None), \
                patch.object(updater, "confirm", side_effect=updater.Stop("declined")) as confirm:
            with self.assertRaisesRegex(updater.Stop, "declined"):
                self.perform(False)
        confirm.assert_called_once()

    def test_invalid_remote_or_trust_failure_stops_before_confirmation(self):
        for error in ["Error: source not trusted", "Error: authentication failed", "invalid remote output"]:
            with self.subTest(error=error), patch.object(updater, "read_json", return_value=self.receipt), \
                    patch.object(updater, "run", side_effect=updater.Stop(error)), \
                    patch.object(updater, "confirm") as confirm:
                with self.assertRaises(updater.Stop):
                    self.perform(False)
                confirm.assert_not_called()

    def transaction_failure(self, fail_during_flash, reuse=False):
        calls = []
        active = self.prefix / "opt" / "proxmark3"
        newer = self.keg.with_name("HEAD-bbbbbbb")
        next_receipt = dict(self.receipt, source={"spec": "head", "scm_revision": "b" * 40})
        if reuse:
            (newer / "bin").mkdir(parents=True)
            (newer / "bin" / "proxmark3").touch()
            (newer / "INSTALL_RECEIPT.json").write_text(json.dumps(next_receipt))

        def activate(brew, selected, env):
            active.unlink()
            active.symlink_to(selected)

        read_json = updater.read_json
        image = self.home / "image.elf"
        image.write_bytes(elf())
        def run(args, **kwargs):
            calls.append([str(arg) for arg in args])
            if "ls-remote" in args:
                return "b" * 40 + "\tHEAD\n"
            if "upgrade" in args:
                activate("brew", newer, {})
            if "--flash" in args:
                raise updater.Stop("simulated flasher failure")
            return ""
        def read_flash(client, port, destination, size):
            destination.write_bytes(b"\0" * size)
        def build(*args, **kwargs):
            (args[5] / "bootrom.elf").write_bytes(elf(0x08000000))
            return image
        with ExitStack() as stack:
            stack.enter_context(patch.object(updater, "prepare_firmware", side_effect=prepared_transaction("PM5")))
            stack.enter_context(patch.object(updater.Path, "home", return_value=self.home))
            stack.enter_context(patch.object(updater, "read_json", side_effect=lambda path:
                self.receipt if path.parent.resolve() == self.keg.resolve() else read_json(path) if reuse else next_receipt))
            stack.enter_context(patch.object(updater, "run", side_effect=run))
            stack.enter_context(patch.object(updater, "confirm"))
            stack.enter_context(patch.object(updater, "snapshot", return_value={}))
            stack.enter_context(patch.object(updater, "read_flash", side_effect=read_flash))
            stack.enter_context(patch.object(updater, "python315_recipe", return_value=nullcontext()))
            stack.enter_context(patch.object(updater, "uninterrupted_flash", return_value=nullcontext()))
            stack.enter_context(patch.object(updater, "firmware_image", side_effect=build))
            stack.enter_context(patch.object(updater, "update_bootloader", side_effect=lambda *a: a[3]))
            stack.enter_context(patch.object(updater, "usb_port", return_value="/dev/cu.usbmodem1"))
            stack.enter_context(patch.object(updater, "require_idle"))
            current = VERSION if fail_during_flash else VERSION.replace("0x123456789ABC", "0xDEADBEEF")
            stack.enter_context(patch.object(updater, "command", return_value=current))
            rotate = stack.enter_context(patch.object(updater, "rotate_backups"))
            link = stack.enter_context(patch.object(updater, "link_client", side_effect=activate))
            with self.assertRaises(updater.Stop):
                self.perform(False)
            expected = ([newer] if reuse else []) + ([] if fail_during_flash else [self.keg])
            self.assertEqual([call.args[1] for call in link.call_args_list], expected)
            self.assertEqual(any("upgrade" in call for call in calls), not reuse)
        rotate.assert_not_called()
        self.assertEqual(calls[-1], ["brew", "pin", updater.FORMULA])
        self.assertEqual(any("--flash" in call for call in calls), fail_during_flash)

    def test_changed_device_prevents_flash_and_restores_previous_client(self):
        self.transaction_failure(False)

    def test_retry_reuses_already_installed_exact_head_and_restores_on_failure(self):
        self.transaction_failure(False, reuse=True)

    def test_failed_flash_keeps_new_client_and_repins_it(self):
        self.transaction_failure(True)


class BwmTransactions(unittest.TestCase):
    def exercise(self, *, check=False, client_upgrade=False, failed=False, current=False, soc=79,
                 disconnected=False):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            prefix = root / "brew"
            keg = prefix / "Cellar/proxmark3/HEAD-aaaaaaa"
            next_keg = keg.with_name("HEAD-bbbbbbb")
            receipt = {"used_options": ["--with-blueshark"],
                       "source": {"spec": "head", "scm_revision": "a" * 40}}
            next_receipt = dict(receipt, source={"spec": "head", "scm_revision": "b" * 40})
            for path, record, target in [(keg, receipt, "V4" if client_upgrade else "V5"),
                                         (next_keg, next_receipt, "V5")]:
                esp_image(path, target)
                (path / "INSTALL_RECEIPT.json").write_text(json.dumps(record))
            esp_image(keg.with_name("HEAD-older"), "V1-12-g23bfa7b")
            active = prefix / "opt/proxmark3"
            active.parent.mkdir(parents=True)
            active.symlink_to(keg)
            image = root / "fullimage.elf"
            image.write_bytes(elf())
            device = updater.identify(VERSION)
            fpga = fpga_fixture(keg)
            calls, commands = [], []
            flashed, uploaded = False, current

            def run(args, **kwargs):
                nonlocal flashed
                calls.append([str(arg) for arg in args])
                if "ls-remote" in args:
                    return ("b" if client_upgrade else "a") * 40 + "\tHEAD\n"
                if "upgrade" in args:
                    active.unlink()
                    active.symlink_to(next_keg)
                if "--flash" in args:
                    flashed = True
                return ""

            def command(client, port, text, timeout=90, live_log=None):
                nonlocal uploaded
                commands.append((text, timeout))
                if text == "hw version":
                    return VERSION
                if text == "hw status":
                    return NEW_BWM if uploaded else OLD_BWM.replace("79 %", str(soc) + " %" if soc is not None else "unknown")
                if text.startswith("pm5 bwm upgrade "):
                    path = Path(json.loads(text.split(" -f ", 1)[1]))
                    self.assertEqual(path.with_suffix(".sha512.txt").read_text().split(),
                                     [hashlib.sha512(path.read_bytes()).hexdigest(), path.name])
                    uploaded = True
                    if disconnected:
                        error = updater.Stop("USB link dropped during reset")
                        error.output = "start of OTA\n" + "progress\n" * 1000 + "resetting PM5\n"
                        raise error
                    return "BWM firmware uploaded; resetting the PM5 to re-sync the link..."
                raise AssertionError("Unexpected device command: " + text)

            def read_flash(client, port, destination, size):
                memory = bytearray(size)
                if flashed:
                    memory[0x4000:0x4008] = b"firmware"
                destination.write_bytes(memory)

            def snapshot(*args):
                return {"device": device}

            def build(*args, **kwargs):
                (args[5] / "bootrom.elf").write_bytes(elf(0x08000000))
                return image

            def boot_step(*args):
                folder = args[5]
                (folder / "bootloader-after.bin").write_bytes((folder / "main-before.bin").read_bytes())
                return args[3]

            stack.enter_context(patch.object(updater, "prepare_firmware", side_effect=prepared_transaction("PM5", build=client_upgrade)))
            stack.enter_context(patch.object(updater.Path, "home", return_value=root))
            stack.enter_context(patch.object(updater, "run", side_effect=run))
            stack.enter_context(patch.object(updater, "command", side_effect=command))
            stack.enter_context(patch.object(updater, "read_flash", side_effect=read_flash))
            stack.enter_context(patch.object(updater, "snapshot", side_effect=snapshot))
            stack.enter_context(patch.object(updater, "require_idle"))
            stack.enter_context(patch.object(updater, "usb_port", return_value="/dev/cu.usbmodemNEW"))
            stack.enter_context(patch.object(updater.time, "sleep"))
            stack.enter_context(patch.object(updater, "python315_recipe", return_value=nullcontext()))
            stack.enter_context(patch.object(updater, "uninterrupted_flash", return_value=nullcontext()))
            stack.enter_context(patch.object(updater, "cached_head", return_value=None))
            stack.enter_context(patch.object(updater, "fpga_image", return_value=fpga))
            stack.enter_context(patch.object(updater, "update_bootloader", side_effect=boot_step))
            build = stack.enter_context(patch.object(updater, "firmware_image", side_effect=build))
            confirm = stack.enter_context(patch.object(updater, "confirm"))
            rotate = stack.enter_context(patch.object(updater, "rotate_backups"))
            link = stack.enter_context(patch.object(updater, "link_client"))
            if failed:
                stack.enter_context(patch.object(updater, "verify_bwm_restart", side_effect=updater.Stop("unconfirmed BWM")))
            error = None
            try:
                updater.perform(SimpleNamespace(check=check), "brew", prefix, "pm3", "/dev/cu.usbmodemOLD",
                                keg, VERSION, device, {})
            except updater.Stop as exc:
                error = exc
            manifests = list((root / "Applications/proxmark/backups").glob("*/manifest.json"))
            record = json.loads(manifests[0].read_text()) if manifests else None
            recovery = (manifests[0].parent / "bwm-before.bin").exists() if manifests else False
            log = manifests[0].parent / "bwm-update.txt" if manifests else None
            return {"calls": calls, "commands": commands, "error": error, "manifest": record,
                    "recovery": recovery, "rotated": rotate.called, "built": build.called,
                    "confirmed": confirm.called, "linked": link.called,
                    "new_client": active.resolve() == next_keg.resolve(),
                    "log": log.read_text() if log and log.exists() else ""}

    def test_check_reports_bwm_only_update_without_installing_or_flashing(self):
        result = self.exercise(check=True)
        self.assertIsNone(result["error"])
        self.assertEqual(result["commands"], [("hw status", 20)])
        self.assertFalse(result["confirmed"])
        self.assertIsNone(result["manifest"])
        self.assertFalse(any("update" in call for call in result["calls"]))

    def test_bwm_only_update_uses_native_pacing_without_reflashing_main(self):
        result = self.exercise()
        self.assertIsNone(result["error"])
        self.assertFalse(result["built"])
        self.assertFalse(any("--flash" in call for call in result["calls"]))
        uploads = [(command, timeout) for command, timeout in result["commands"] if command.startswith("pm5 bwm upgrade ")]
        self.assertEqual(len(uploads), 1)
        self.assertIn("--delay 20", uploads[0][0])
        self.assertIsNone(uploads[0][1])
        self.assertTrue(result["manifest"]["verified"])
        self.assertTrue(result["manifest"]["bwm"]["verified"])
        self.assertTrue(result["recovery"])
        self.assertTrue(result["rotated"])

    def test_new_client_bundled_image_is_selected_after_main_update(self):
        result = self.exercise(client_upgrade=True)
        self.assertIsNone(result["error"])
        self.assertTrue(result["built"])
        self.assertTrue(result["new_client"])
        self.assertEqual(result["manifest"]["bwm"]["target_version"], "V5")
        self.assertTrue(result["manifest"]["verified"])

    def test_bwm_only_update_uses_renamed_command_with_new_client(self):
        result = self.exercise()
        self.assertIsNone(result['error'])
        self.assertTrue(result['manifest']['bwm']['verified'])
        self.assertFalse(any('--flash' in call for call in result['calls']))
        self.assertTrue(any(text.startswith('pm5 bwm upgrade --delay 20 -f ') for text,_ in result['commands']))

    def test_failed_bwm_keeps_verified_main_and_client_without_pruning(self):
        result = self.exercise(client_upgrade=True, failed=True)
        self.assertIsInstance(result["error"], updater.Stop)
        self.assertTrue(result["manifest"]["main_verified"])
        self.assertTrue(result["manifest"]["bwm"]["flash_started"])
        self.assertFalse(result["manifest"]["bwm"]["verified"])
        self.assertFalse(result["manifest"].get("verified", False))
        self.assertTrue(result["new_client"])
        self.assertFalse(result["linked"])
        self.assertFalse(result["rotated"])
        self.assertEqual(result["calls"][-1], ["brew", "pin", updater.FORMULA])

    def test_current_bwm_is_not_reflashed(self):
        result = self.exercise(current=True)
        self.assertIsNone(result["error"])
        self.assertFalse(result["confirmed"])
        self.assertIsNone(result["manifest"])

    def test_client_disconnect_after_upload_is_confirmed_without_another_upload(self):
        result = self.exercise(disconnected=True)
        self.assertIsNone(result["error"])
        self.assertTrue(result["manifest"]["bwm"]["verified"])
        self.assertTrue(result["log"].startswith("start of OTA\n"))
        self.assertGreater(len(result["log"]), 6000)
        self.assertEqual(sum(command.startswith("pm5 bwm upgrade ") for command, _ in result["commands"]), 1)

    def test_usb_bwm_updates_accept_low_or_unknown_battery_without_extra_power_queries(self):
        for soc in (1, None):
            with self.subTest(soc=soc):
                result = self.exercise(soc=soc)
                self.assertIsNone(result["error"])
                self.assertTrue(result["manifest"]["bwm"]["verified"])
                self.assertEqual(result["manifest"]["bwm"]["battery_soc_before"], soc)
                self.assertEqual(sum(command.startswith("pm5 bwm upgrade ") for command, _ in result["commands"]), 1)
                self.assertFalse(any(command.startswith("hw bwm autooff") for command, _ in result["commands"]))


class LiveFlasherOutput(unittest.TestCase):
    def test_partial_prompt_is_visible_before_input_and_transcript_survives_failure(self):
        # A real child waits for input without printing a newline, like the native flasher.
        real_popen = subprocess.Popen
        process = []
        popen_options = []
        class Display(io.StringIO):
            def write(self, text):
                result = super().write(text)
                if 'Press ENTER:' in self.getvalue() and process[0].stdin is not None:
                    process[0].stdin.write(b'\n')
                    process[0].stdin.close()
                    process[0].stdin = None
                return result
        def spawn(*args, **kwargs):
            popen_options.append(kwargs.copy())
            child = real_popen(*args, stdin=subprocess.PIPE, **kwargs)
            process.append(child)
            return child
        display = Display()
        with tempfile.TemporaryDirectory() as temporary:
            transcript = Path(temporary) / 'flash.txt'
            child = [sys.executable, '-c',
                     'import sys; print("Press ENTER:",end="",flush=True); '
                     'sys.stdin.readline(); print(" finished ✓",flush=True); sys.exit(3)']
            with patch.object(updater.subprocess, 'Popen', side_effect=spawn), \
                    patch.object(updater.sys, 'stdout', display):
                with self.assertRaises(updater.Stop) as caught:
                    updater.run(child, timeout=None, live_log=transcript)
            self.assertNotIn('stdin', popen_options[0])  # Production inherits the Terminal.
            self.assertEqual(transcript.read_text(), display.getvalue())
            self.assertIn('Press ENTER: finished ✓', caught.exception.output)


class Rdv4BootloaderTransactions(unittest.TestCase):
    def exercise(self, *, main_needed=True, already_current=False, invalid_main=False,
                 damage_main=False, missing_blueshark=False, changed_device=False):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary).resolve()
            prefix = root / 'brew'
            keg = prefix / 'Cellar/proxmark3/4.23346'
            old = keg.with_name('4.21611') if main_needed else keg
            recipe = root / 'proxmark3.rb'
            recipe.write_text('url "https://example.com/tags/v4.23346.tar.gz"')
            for path in set((keg, old)):
                (path / 'bin').mkdir(parents=True)
                (path / 'bin/proxmark3').write_text('client fixture')
                (path / 'INSTALL_RECEIPT.json').write_text(json.dumps({
                    'used_options': ['--with-blueshark'], 'runtime_dependencies': [],
                    'source': {'spec': 'head', 'scm_revision': 'a' * 40, 'path': str(recipe)}}))
            active = prefix / 'opt/proxmark3'
            active.parent.mkdir(parents=True)
            active.symlink_to(keg)
            images = keg / 'share/proxmark3/firmware'
            images.mkdir(parents=True)
            (images / 'bootrom.elf').write_bytes(elf(0x00100000, b'new bootloader'))
            (images / 'fullimage.elf').write_bytes(elf(0x00100000 if invalid_main else 0x00102000))
            memory = bytearray(b'\x11' * (512 * 1024))
            if already_current:
                memory[:14] = b'new bootloader'
            before = (RDV4_OLD if main_needed else RDV4_NEW) + RDV4_STATUS
            device = updater.identify(before)
            events, writes = [], []
            main_written = False
            def run(args, **kwargs):
                nonlocal main_written
                if "ls-remote" in args:
                    return "a" * 40 + "\tHEAD\n"
                if 'outdated' in args:
                    return '{"formulae":[],"casks":[]}'
                if '--flash' in args:
                    boot = '--unlock-bootloader' in args
                    events.append('boot write' if boot else 'main write')
                    writes.append([str(a) for a in args])
                    self.assertIn('--flush', args)
                    self.assertIsNone(kwargs['timeout'])
                    self.assertIn('live_log', kwargs)
                    image = Path(args[args.index('--image') + 1])
                    for offset, data in updater.load_segments(image, device, bootloader=boot):
                        memory[offset:offset + len(data)] = data
                    if boot and damage_main:
                        memory[0x2000] ^= 1
                    if not boot:
                        main_written = True
                return ''
            def command(client, port, text, **kwargs):
                if text == 'hw version':
                    events.append('version')
                    output = RDV4_NEW if main_written or not main_needed else RDV4_OLD
                    if main_written and missing_blueshark:
                        output = output.replace('FPC USART for BT add-on... present', 'FPC USART for BT add-on... absent')
                    return output
                if text == 'hw status':
                    return RDV4_STATUS.replace('1234567890ABCDEF', 'FEDCBA0987654321') if changed_device else RDV4_STATUS
                raise AssertionError(text)
            def read_flash(client, port, path, size):
                events.append(path.name)
                self.assertEqual(size, len(memory))
                path.write_bytes(memory)
            stack.enter_context(patch.object(updater, "prepare_firmware", side_effect=prepared_transaction("RDV4", build=True)))
            stack.enter_context(patch.object(updater.Path, 'home', return_value=root))
            stack.enter_context(patch.object(updater, 'run', side_effect=run))
            stack.enter_context(patch.object(updater, 'command', side_effect=command))
            stack.enter_context(patch.object(updater, 'read_flash', side_effect=read_flash))
            stack.enter_context(patch.object(updater, 'confirm'))
            stack.enter_context(patch.object(updater, 'require_idle'))
            stack.enter_context(patch.object(updater, 'usb_port', return_value='usb'))
            stack.enter_context(patch.object(updater.time, 'sleep'))
            stack.enter_context(patch.object(updater, 'uninterrupted_flash', return_value=nullcontext()))
            rotate = stack.enter_context(patch.object(updater, 'rotate_backups'))
            probe = stack.enter_context(patch.object(updater, 'probe_bwm'))
            error = None
            try:
                updater.perform(SimpleNamespace(check=False, bootloader=True), 'brew', prefix, 'pm3',
                                'usb', keg, before, device, {}, old)
            except updater.Stop as exc:
                error = exc
            folder = next((root / 'Applications/proxmark/backups').iterdir())
            manifest = updater.read_json(folder / 'manifest.json')
            probe.assert_not_called()
            if invalid_main or changed_device:
                self.assertIsNotNone(error)
                self.assertEqual(writes, [])
            elif damage_main:
                self.assertIn('Main firmware changed', str(error))
                self.assertEqual(len(writes), 1)
            elif missing_blueshark:
                self.assertIn('Blueshark', str(error))
                self.assertEqual(len(writes), 2)
            else:
                self.assertIsNone(error)
                self.assertTrue(manifest['bootloader']['verified'])
                self.assertEqual(manifest['bootloader']['changed'], not already_current)
                self.assertTrue(manifest['verified'])
                self.assertEqual(len(writes), int(not already_current) + int(main_needed))
                rotate.assert_called_once()
                if not already_current and main_needed:
                    self.assertLess(events.index('boot write'), events.index('bootloader-after.bin'))
                    self.assertLess(events.index('bootloader-after.bin'), events.index('main write'))
                    self.assertIn('version', events[events.index('boot write') + 1:events.index('bootloader-after.bin')])
                    self.assertIn('--unlock-bootloader', writes[0])
                    self.assertNotIn('--unlock-bootloader', writes[1])
            if error:
                self.assertFalse(manifest.get('verified', False))
                rotate.assert_not_called()

    def test_bootloader_restarts_and_is_verified_before_main_flash(self):
        self.exercise()

    def test_bootloader_only_preserves_already_current_main(self):
        self.exercise(main_needed=False)

    def test_matching_bootloader_is_not_reflashed(self):
        self.exercise(already_current=True)

    def test_invalid_main_image_stops_before_any_bootloader_write(self):
        self.exercise(invalid_main=True)

    def test_main_damage_during_bootloader_update_blocks_main_flash(self):
        self.exercise(damage_main=True)

    def test_device_identity_change_blocks_bootloader_flash(self):
        self.exercise(changed_device=True)

    def test_missing_blueshark_support_blocks_success_and_backup_rotation(self):
        self.exercise(missing_blueshark=True)

    def test_bootloader_image_is_restricted_to_rdv4_boot_region(self):
        device = updater.identify(RDV4_OLD + RDV4_STATUS)
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / 'boot.elf'
            image.write_bytes(elf(0x00100000))
            self.assertEqual(updater.load_segments(image, device, bootloader=True), [(0, b'firmware')])
            for address in [0x00102000, 0x08000000, 0x00101FFC]:
                image.write_bytes(elf(address))
                with self.subTest(address=address), self.assertRaises(updater.Stop):
                    updater.load_segments(image, device, bootloader=True)
            image.write_bytes(elf(0x08000000))
            self.assertEqual(updater.load_segments(image, updater.identify(VERSION), bootloader=True), [(0, b'firmware')])
            image.write_bytes(elf(0x08004000))
            with self.assertRaises(updater.Stop):
                updater.load_segments(image, updater.identify(VERSION), bootloader=True)


class Pm5Components(unittest.TestCase):
    def exercise(self, *, check=False, boot_old=True, fpga_old=True, main_old=False,
                 client_upgrade=False, bwm_old=False, bad_boot=False, bad_main=False, bad_fpga=False,
                 wrong_fpga_after_cycle=False, changed_after_cycle=False, upload_failure=False,
                 requires_power_cycle=False, native_skipped=False):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary).resolve()
            prefix = root / 'brew'
            keg = prefix / 'Cellar/proxmark3/HEAD-aaaaaaa'
            old = keg.with_name('HEAD-older') if main_old else keg
            recipe = root / 'recipe.rb';recipe.write_text('fixture')
            receipt = {'used_options':['--with-blueshark'], 'runtime_dependencies':[],
                       'source':{'spec':'head', 'scm_revision':'a'*40, 'path':str(recipe)}}
            for path in set((keg,old)):
                esp_image(path)
                fpga_fixture(path)
                (path/'bin').mkdir();(path/'bin/proxmark3').write_text('client')
                (path/'INSTALL_RECEIPT.json').write_text(json.dumps(receipt))
            recovery = keg.with_name('HEAD-recovery')
            fpga_fixture(recovery,0x1111)
            active = prefix/'opt/proxmark3';active.parent.mkdir(parents=True);active.symlink_to(keg)
            if bad_fpga:
                (keg/'share/proxmark3/resources/fpga_pm5.bin').write_bytes(b'corrupt')
            next_keg = keg.with_name('HEAD-bbbbbbb')
            if client_upgrade:
                esp_image(next_keg)
                fpga_fixture(next_keg,0x5678)
                (next_keg/'bin').mkdir();(next_keg/'bin/proxmark3').write_text('new client')
                (next_keg/'INSTALL_RECEIPT.json').write_text(json.dumps(dict(receipt,source=dict(receipt['source'],scm_revision='b'*40))))
            target = VERSION if not (main_old or client_upgrade) else VERSION.replace('-282-g992811293','-283-gabcdef123').replace('f9d0f1f89','aaaaaaaaa')
            memory=bytearray(b'\xff'*(1024*1024))
            memory[:8]=b'old boot' if boot_old else b'new boot'
            memory[0x4000:0x4008]=b'old main' if main_old or client_upgrade else b'firmware'
            state={'boot':not boot_old,'main':not (main_old or client_upgrade),
                   'fpga_code':0x1111 if fpga_old else 0x1234,'uploaded':False,'bwm':not bwm_old}
            events=[]
            standalone_uploads=[]

            def upload_fpga():
                events.append('fpga');state['uploaded']=True
                if upload_failure:return 'FPGA firmware upgrade failed ( -8 )'
                if not (requires_power_cycle or wrong_fpga_after_cycle or changed_after_cycle):
                    state['fpga_code']=0x5678 if client_upgrade else 0x1234
                return 'FPGA firmware upgrade successful ( 2 s )'

            def version(client):
                output=VERSION if client==old/'bin/proxmark3' and (main_old or client_upgrade) else target
                os_line=next(line for line in (target if state['main'] else VERSION).splitlines() if line.strip().startswith('OS.'))
                boot_line=next(line for line in target.splitlines() if line.strip().startswith('Bootrom.'))
                if not state['boot']:
                    boot_line=boot_line.replace('-282-g992811293','-200-g111111111').replace('-283-gabcdef123','-200-g111111111')
                output=updater.re.sub(r'^  OS\..*$',os_line,output,flags=updater.re.MULTILINE)
                output=updater.re.sub(r'^  Bootrom\..*$',boot_line,output,flags=updater.re.MULTILINE)
                output=output.replace('0x00001234','0x{:08X}'.format(state['fpga_code']))
                if changed_after_cycle and 'cycle' in events:
                    output=output.replace('0x123456789ABC','0xDEADBEEF')
                return output
            def run(args,**kwargs):
                if 'ls-remote' in args:return ('b' if client_upgrade else 'a')*40+'\tHEAD\n'
                if 'upgrade' in args:
                    active.unlink();active.symlink_to(next_keg)
                if '--flash' in args:
                    boot='--unlock-bootloader' in args
                    events.append('boot' if boot else 'main')
                    self.assertIsNone(kwargs['timeout']);self.assertIn('live_log',kwargs)
                    image=Path(args[args.index('--image')+1])
                    for offset,data in updater.load_segments(image,updater.identify(VERSION),bootloader=boot):
                        memory[offset:offset+len(data)]=data
                    state['boot' if boot else 'main']=True
                    if not boot:
                        self.assertEqual(kwargs['cwd'],active.resolve()/'share/proxmark3/resources')
                        pending=fpga_old or client_upgrade
                        self.assertEqual('--no-fpga' in args,not pending)
                        if pending:
                            if native_skipped:return 'No answer from the new firmware, FPGA not checked'
                            return upload_fpga()
                return ''
            def command(client,port,text,**kwargs):
                if text=='hw version':return version(client)
                if text=='hw status':return NEW_BWM if state['bwm'] else OLD_BWM
                if text.startswith('pm5 fpga upgrade -f '):
                    standalone_uploads.append(text)
                    self.assertIsNone(kwargs['timeout']);self.assertIn('live_log',kwargs)
                    return upload_fpga()
                if text.startswith('pm5 bwm upgrade '):
                    events.append('bwm');state['bwm']=True;return 'uploaded'
                raise AssertionError(text)
            def read_flash(client,port,path,size):
                events.append(path.name);path.write_bytes(memory)
            def build(*args,**kwargs):
                events.append('build')
                folder=args[5]
                if kwargs['bootloader']:
                    (folder/'bootrom.elf').write_bytes(elf(0x00100000 if bad_boot else 0x08000000,b'new boot'))
                image=folder/'fullimage.elf'
                image.write_bytes(elf(0x00102000 if bad_main else 0x08004000))
                return image
            def confirm(text):
                events.append('confirm')
                if 'power cycle?' in text:
                    events.append('cycle')
                    if not wrong_fpga_after_cycle:state['fpga_code']=0x5678 if client_upgrade else 0x1234
            stack.enter_context(patch.object(updater, "prepare_firmware", side_effect=prepared_transaction("PM5", build=boot_old or main_old or client_upgrade)))
            stack.enter_context(patch.object(updater.Path,'home',return_value=root))
            stack.enter_context(patch.object(updater,'run',side_effect=run))
            stack.enter_context(patch.object(updater,'command',side_effect=command))
            stack.enter_context(patch.object(updater,'read_flash',side_effect=read_flash))
            stack.enter_context(patch.object(updater,'require_idle'))
            stack.enter_context(patch.object(updater,'usb_port',return_value='usb'))
            stack.enter_context(patch.object(updater,'confirm',side_effect=confirm))
            stack.enter_context(patch.object(updater.time,'sleep'))
            stack.enter_context(patch.object(updater,'python315_recipe',return_value=nullcontext()))
            stack.enter_context(patch.object(updater,'cached_head',return_value=None))
            stack.enter_context(patch.object(updater,'firmware_image',side_effect=build))
            stack.enter_context(patch.object(updater,'uninterrupted_flash',return_value=nullcontext()))
            rotate=stack.enter_context(patch.object(updater,'rotate_backups'))
            link=stack.enter_context(patch.object(updater,'link_client'))
            error=None
            try:
                updater.perform(SimpleNamespace(check=check), 'brew',prefix,'pm3','usb',keg,
                                version(old/'bin/proxmark3'),updater.identify(VERSION),{},old)
            except updater.Stop as exc:error=exc
            manifests=list((root/'Applications/proxmark/backups').glob('*/manifest.json'))
            manifest=updater.read_json(manifests[0]) if manifests else None
            if check or not (boot_old or fpga_old or main_old or bwm_old):
                self.assertIsNone(error);self.assertIsNone(manifest)
                self.assertFalse(any(e in events for e in ['confirm','build','boot','main','fpga','bwm']))
            elif bad_boot or bad_main or bad_fpga:
                self.assertIsNotNone(error)
                self.assertFalse(any(e in events for e in ['boot','main','fpga','bwm']))
            elif wrong_fpga_after_cycle or changed_after_cycle or upload_failure or native_skipped:
                self.assertIsNotNone(error);self.assertFalse(manifest.get('verified',False))
                rotate.assert_not_called();link.assert_not_called()
                self.assertNotIn('bwm',events)
                if upload_failure or native_skipped:self.assertNotIn('cycle',events)
            else:
                self.assertIsNone(error)
                self.assertTrue(manifest['verified']);rotate.assert_called_once()
                self.assertEqual('boot' in events,boot_old)
                self.assertEqual('main' in events,main_old or client_upgrade)
                self.assertEqual('fpga' in events,fpga_old or client_upgrade)
                self.assertEqual('bwm' in events,bwm_old)
                if boot_old:
                    self.assertTrue(manifest['bootloader']['verified'])
                    self.assertLess(events.index('boot'),events.index('bootloader-after.bin'))
                    self.assertLess(events.index('bootloader-after.bin'),events.index('main-after.bin'))
                if fpga_old or client_upgrade:
                    self.assertTrue(manifest['fpga']['verified'])
                    self.assertEqual(manifest['fpga']['after_usercode'],0x5678 if client_upgrade else 0x1234)
                    self.assertIn('recovery_sha256',manifest['fpga'])
                    self.assertEqual('cycle' in events, requires_power_cycle)
                    self.assertEqual(manifest['fpga']['power_cycle_required'],requires_power_cycle)
                if bwm_old:
                    self.assertTrue(manifest['bwm']['verified'])
                    if fpga_old:self.assertLess(events.index('fpga'),events.index('bwm'))
                if main_old:
                    self.assertLess(events.index('bootloader-after.bin'),events.index('main'))
            if (main_old or client_upgrade) and manifest and manifest.get('fpga',{}).get('flash_started'):
                self.assertEqual(standalone_uploads,[])
                self.assertEqual(manifest['fpga']['update_method'],'main-flash')
            if native_skipped or upload_failure:
                if main_old or client_upgrade:self.assertEqual(standalone_uploads,[])
            if error and manifest:self.assertFalse(manifest.get('verified',False))

    def test_current_main_still_updates_older_bootloader_and_fpga_by_default(self):
        self.exercise()

    def test_all_components_run_in_order_and_are_verified(self):
        self.exercise(main_old=True,bwm_old=True)

    def test_new_client_fpga_image_is_rechecked_after_homebrew_upgrade(self):
        self.exercise(client_upgrade=True,fpga_old=False)

    def test_native_main_flash_updates_fpga_once_and_verifies_before_bwm(self):
        self.exercise(main_old=True,bwm_old=True)

    def test_native_flash_uses_upgraded_clients_fpga_and_resource_directory(self):
        self.exercise(client_upgrade=True,fpga_old=False)

    def test_native_main_flash_opts_out_when_fpga_already_matches(self):
        self.exercise(main_old=True,fpga_old=False)

    def test_native_fpga_failure_or_skip_cannot_be_hidden_by_successful_main_flash(self):
        for failure in ['upload_failure','native_skipped']:
            with self.subTest(failure=failure):
                self.exercise(main_old=True,bwm_old=True,**{failure:True})

    def test_native_success_with_old_usercode_requests_cycle_without_second_upload(self):
        self.exercise(main_old=True,requires_power_cycle=True)

    def test_native_wrong_usercode_after_cycle_blocks_success_and_bwm(self):
        self.exercise(main_old=True,bwm_old=True,wrong_fpga_after_cycle=True)

    def test_fpga_only_update_uses_modern_command_without_reflashing_main(self):
        self.exercise(boot_old=False)

    def test_current_upload_success_message_is_required(self):
        self.assertTrue(updater.fpga_upload_succeeded('FPGA firmware upgrade successful ( 2 s )'))
        self.assertFalse(updater.fpga_upload_succeeded('FPGA firmware upgrade failed ( -8 )'))

    def test_bootloader_only_does_not_rewrite_current_main_or_fpga(self):
        self.exercise(fpga_old=False)

    def test_fpga_only_does_not_rewrite_current_processor_firmware(self):
        self.exercise(boot_old=False)

    def test_power_cycle_is_requested_only_when_native_reload_keeps_reporting_old_fpga(self):
        self.exercise(requires_power_cycle=True)

    def test_check_reports_old_components_without_building_backing_up_or_flashing(self):
        self.exercise(check=True)

    def test_matching_components_exit_without_backup_or_flash(self):
        self.exercise(boot_old=False,fpga_old=False)

    def test_invalid_targets_stop_before_any_firmware_write(self):
        for option in ['bad_boot','bad_main','bad_fpga']:
            with self.subTest(option=option):self.exercise(**{option:True})

    def test_failed_fpga_upload_never_prompts_for_power_cycle_or_reports_success(self):
        self.exercise(upload_failure=True,bwm_old=True)

    def test_old_fpga_after_power_cycle_blocks_success_and_bwm_update(self):
        self.exercise(wrong_fpga_after_cycle=True,bwm_old=True)

    def test_changed_device_after_power_cycle_blocks_success_and_bwm_update(self):
        self.exercise(changed_after_cycle=True,bwm_old=True)

    def test_fpga_image_rejects_wrong_checksum_and_missing_footer(self):
        with tempfile.TemporaryDirectory() as temporary:
            keg=Path(temporary);fpga_fixture(keg)
            image=keg/'share/proxmark3/resources/fpga_pm5.bin'
            image.write_bytes(b'bad image')
            with self.assertRaisesRegex(updater.Stop,'SHA-512'):updater.fpga_image(keg)
            image.with_suffix('.sha512.txt').write_text(hashlib.sha512(image.read_bytes()).hexdigest())
            with self.assertRaisesRegex(updater.Stop,'usercode trailer'):updater.fpga_image(keg)
        with self.assertRaises(updater.Stop):updater.fpga_usercode(' [ FPGA ] unknown')


if __name__ == "__main__":
    unittest.main()
