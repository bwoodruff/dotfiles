"""Exercise Alfred migration and weekly upgrade policy without touching apps."""

import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]


class AlfredInstaller(unittest.TestCase):
    def run_case(self, *, existing="6", managed=False, dry_run=False,
                 upgrade=True, quiet=True, scheduled=True, failure="",
                 task="install", greedy=""):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            binaries = folder / "bin"
            binaries.mkdir()
            (folder / "app").write_text(existing)
            if managed:
                (folder / "receipt").touch()
            brew = binaries / "brew"
            brew.write_text(textwrap.dedent("""\
                #!/bin/bash
                case "$1" in
                    list) test -f "$ALFRED_TEST_DIR/receipt"; exit $? ;;
                esac
                printf '%s|greedy=%s\\n' "$*" "${HOMEBREW_UPGRADE_GREEDY_CASKS:-}" >> "$ALFRED_TEST_DIR/events"
                [ "$ALFRED_TEST_FAILURE" = command ] && exit 1
                if [ "$1" = install ]; then
                    printf '6' > "$ALFRED_TEST_DIR/app"
                    [ "$ALFRED_TEST_FAILURE" = bundle ] && : > "$ALFRED_TEST_DIR/app"
                    [ "$ALFRED_TEST_FAILURE" != receipt ] && touch "$ALFRED_TEST_DIR/receipt"
                fi
                exit 0
                """))
            brew.chmod(0o700)
            shell = textwrap.dedent("""\
                set -uo pipefail
                source "$1/lib/core.sh"
                source "$1/lib/packages.sh"
                source "$1/lib/apps.sh"
                PLATFORM=mac
                homebrew_available() { return 0; }
                dir_exists() {
                    local version="$(cat "$ALFRED_TEST_DIR/app")"
                    [ -n "$version" ] && [ "$1" = "/Applications/Alfred $version.app" ]
                }
                app_bundle_short_version() { printf '6.0.3\\n'; }
                clear_quarantine_if_present() {
                    printf 'clear\\n' >> "$ALFRED_TEST_DIR/events"
                    if [ "$ALFRED_TEST_FAILURE" = quarantine ]; then
                        mark_validated_fail
                        return 1
                    fi
                }
                homebrew_upgradable_count() {
                    printf 'count|greedy=%s\\n' "${HOMEBREW_UPGRADE_GREEDY_CASKS:-}" >> "$ALFRED_TEST_DIR/events"
                    if [ -f "$ALFRED_TEST_DIR/counted" ]; then
                        printf '0\\n'
                    else
                        touch "$ALFRED_TEST_DIR/counted"
                        printf '1\\n'
                    fi
                }
                printf 'found=%s\\n' "$(alfred_app_bundle_path || true)"
                if [ "$ALFRED_TEST_TASK" = upgrade ]; then
                    upgrade_packages
                else
                    install_alfred_macos
                fi
                result=$?
                printf 'result=%s failures=%s installed=%s upgraded=%s next_steps=%s greedy=%s\\n' \
                    "$result" "$VALIDATED_FAIL" "$INSTALLED_PACKAGES" "$UPGRADED_PACKAGES" \
                    "$ALFRED_INSTALLED_THIS_RUN" "${HOMEBREW_UPGRADE_GREEDY_CASKS:-}"
                """)
            env = dict(os.environ, PATH=str(binaries) + ":/usr/bin:/bin",
                       ALFRED_TEST_DIR=str(folder), ALFRED_TEST_FAILURE=failure,
                       ALFRED_TEST_TASK=task, LOG_DIR=str(folder), LOG_FILE=str(folder / "log"),
                       DOTFILES_DIR=str(ROOT), DRY_RUN=str(int(dry_run)),
                       UPGRADE_PACKAGES=str(int(upgrade)), QUIET=str(int(quiet)),
                       SCHEDULED=str(int(scheduled)), FORCE_BREW="0",
                       HOMEBREW_UPGRADE_GREEDY_CASKS=greedy)
            result = subprocess.run(["/bin/bash", "-c", shell, "test", str(ROOT)],
                                    env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            events = folder / "events"
            log = folder / "log"
            return (result.stdout, events.read_text().splitlines() if events.exists() else [],
                    log.read_text() if log.exists() else "")

    def test_standalone_alfred_6_is_detected_and_replaced_in_scheduled_mode(self):
        output, events, log = self.run_case()
        self.assertIn("found=/Applications/Alfred 6.app", output)
        self.assertEqual(events, ["install --cask --force alfred|greedy=", "clear"])
        self.assertIn("result=0 failures=0 installed=1 upgraded=0 next_steps=1", output)
        self.assertIn("Replacing the standalone Alfred", log)

    def test_legacy_copy_migrates_without_force_brew_flag(self):
        _, events, _ = self.run_case(existing="5")
        self.assertEqual(events[0], "install --cask --force alfred|greedy=")

    def test_managed_copy_is_left_for_shared_upgrade_task(self):
        output, events, _ = self.run_case(managed=True)
        self.assertEqual(events, [])
        self.assertIn("result=0 failures=0 installed=0 upgraded=0 next_steps=0", output)

    def test_missing_app_installs_without_force_even_with_no_upgrade(self):
        output, events, _ = self.run_case(existing="", upgrade=False)
        self.assertEqual(events, ["install --cask alfred|greedy=", "clear"])
        self.assertIn("installed=1", output)

    def test_no_upgrade_preserves_standalone_copy(self):
        output, events, log = self.run_case(upgrade=False)
        self.assertEqual(events, [])
        self.assertIn("installed=0", output)
        self.assertIn("disabled by --no-upgrade", log)

    def test_dry_run_does_not_replace_clear_validate_or_count_install(self):
        for existing in ["", "6"]:
            with self.subTest(existing=existing):
                output, events, log = self.run_case(existing=existing, dry_run=True)
                self.assertEqual(events, [])
                self.assertIn("result=0 failures=0 installed=0 upgraded=0 next_steps=0", output)
                self.assertIn("[DRY ] Install Alfred", log)

    def test_command_and_post_install_failures_are_validated_and_logged(self):
        for failure in ["command", "bundle", "receipt", "quarantine"]:
            with self.subTest(failure=failure):
                output, _, log = self.run_case(failure=failure)
                self.assertIn("result=1 failures=1 installed=0", output)
                self.assertIn("[RUN ] Install Alfred", log)

    def test_interactive_output_uses_existing_spinner(self):
        output, events, _ = self.run_case(quiet=False, scheduled=False)
        self.assertIn("Install Alfred via Homebrew cask", output)
        self.assertEqual(events, ["install --cask --force alfred|greedy=", "clear"])

    def test_weekly_count_upgrade_and_verification_share_alfred_policy(self):
        output, events, _ = self.run_case(task="upgrade", greedy="existing-cask")
        self.assertEqual(events, [
            "update|greedy=existing-cask alfred",
            "count|greedy=existing-cask alfred",
            "upgrade|greedy=existing-cask alfred",
            "count|greedy=existing-cask alfred",
        ])
        self.assertIn("result=0 failures=0 installed=0 upgraded=1", output)
        self.assertTrue(output.rstrip().endswith("greedy=existing-cask"))

    def test_no_upgrade_disables_weekly_brew_commands(self):
        _, events, _ = self.run_case(task="upgrade", upgrade=False)
        self.assertEqual(events, [])

    def test_weekly_dry_run_previews_upgrade_without_mutating(self):
        output, events, log = self.run_case(task="upgrade", dry_run=True)
        self.assertEqual(events, ["count|greedy=alfred"])
        self.assertIn("upgraded=0", output)
        self.assertIn("[DRY ] brew upgrade", log)


if __name__ == "__main__":
    unittest.main()
