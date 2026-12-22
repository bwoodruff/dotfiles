```

▗▄▄▖  ▗▄▖  ▗▄▖▗▄▄▄▖▗▄▄▖▗▄▄▄▖▗▄▄▖  ▗▄▖ ▗▄▄▖ 
▐▌ ▐▌▐▌ ▐▌▐▌ ▐▌ █ ▐▌     █  ▐▌ ▐▌▐▌ ▐▌▐▌ ▐▌
▐▛▀▚▖▐▌ ▐▌▐▌ ▐▌ █  ▝▀▚▖  █  ▐▛▀▚▖▐▛▀▜▌▐▛▀▘ 
▐▙▄▞▘▝▚▄▞▘▝▚▄▞▘ █ ▗▄▄▞▘  █  ▐▌ ▐▌▐▌ ▐▌▐▌   


```

_Disclaimer: This repo is public primarily for convenience. It allows the bootstrap process to run without requiring prior authentication (for example, installing 1Password or configuring `gh` first)._

A cross-platform bootstrap script for bringing up a fresh machine with:

- shell + terminal setup
- developer tooling
- dotfiles symlinks
- macOS preferences
- applications (Alacritty, GitHub Desktop, 1Password, etc.)

Goals:

- **idempotent** (safe to re-run)
- **resilient** (keeps going when individual steps fail)
- **verifiable** (checks results after each action)
- **readable** (clear tagged output with a persistent progress bar)

---

## ━━ Quick Start

On macOS, grant your terminal app **Full Disk Access** before running the script:

_System Settings → Privacy & Security → Full Disk Access_

This is required for some settings writes, including Safari preferences.

```bash
git clone https://github.com/bwoodruff/dotfiles.git ~/dotfiles
cd ~/dotfiles
./install.sh
```

On the first run, if your `git` `origin` is behind the remote (same branch) and a fast-forward is possible, the script fetches, pulls, and **restarts itself once** so the rest of the run uses the current repo contents (including any updated `lib/*.sh` files). Use `--no-auto-update` to skip that.

---

## ━━ What It Does

The bootstrap script runs in phases for setup, tooling, configuration, and validation.

### Core Features

- Installs and updates packages via Homebrew (macOS) or the system package manager (Linux); on macOS, **package checks** also ensure the **`mas`** CLI is present (for Mac App Store installs). **`mas`** is skipped on Linux
- Installs apps like:
  - Alacritty
  - GitHub CLI (`gh`)
  - GitHub Desktop
  - Proxmark Studio (macOS; installs and updates from tagged GitHub releases)
  - Alfred 6 (Homebrew cask; replaces a standalone copy and participates in weekly upgrades)
  - 1Password (desktop, **1Password for Safari** via `mas` + Mac App Store, CLI)
  - GPG
- Sets up:
  - `.zshrc`, `.vimrc`, tmux config, etc.
  - Oh My Zsh + Powerlevel10k
- Applies macOS preferences through a declarative defaults engine (including menu bar clock and Dock)
- Applies Dock and Finder preferences through the same validation model
- Installs fonts
- Ensures `$HOME/.hushlogin` exists (suppresses shell login banners like "Last login")
- Verifies outcomes after each step
- Automatically clears macOS quarantine attributes for downloaded binaries when appropriate
- Supports scheduled maintenance runs

---

## ━━ Proxmark Maintenance

Run the manual updater once a month, or before taking the devices somewhere without internet:

```bash
~/dotfiles/proxmark-update
```

With internet access, every run checks upstream and selects the latest Homebrew **HEAD** client. It then prepares matching bootloader and main-firmware images for **RDV4/Blueshark, Easy 512 KB, and PM5/BWM**, plus the PM5 FPGA and BWM images. One shared client installation serves all three models. The host client retains the RDV4/Blueshark configuration; the Easy and PM5 images are built separately from that client's exact source revision. A stable installation is moved to HEAD when updating this setup.

The output groups client preparation, component status, backups and firmware writes into separate stages, followed by a verification summary and the backup/log location. Native flashing prompts and progress remain visible, and complete transcripts are retained in the backup directory. Colors are used only in an interactive terminal; set `NO_COLOR=1` to disable them.

USB is optional for client updates and firmware preparation. If one device is connected, the updater identifies it and updates only that device after preparing the client and all images. Other devices can be connected and updated later. A device that was absent may be incompatible with the new client until its firmware is updated; preparation is not a claim that disconnected devices were checked or flashed.

When the network is unavailable, the **same command** automatically uses the installed client and its previously prepared firmware. No downloads or source builds are attempted offline. Complete one successful online run on each Mac before travel. A missing, incomplete, corrupted or different-revision firmware bundle stops before any flash write. Authentication, Homebrew source-trust, certificate and build failures remain errors and are not treated as offline operation. The upstream check has a twelve-second timeout; no extra operating-mode flags are needed. `--check` remains an optional read-only diagnostic and reports whether installed-client firmware is prepared for offline use.

Prepared firmware lives under `~/Applications/proxmark/firmware/<source-revision>/`. Its manifest records the exact revision, Homebrew options, file checksums, PM5 FPGA usercode and BWM version. All six processor ELF images are checked against their platform's memory regions, and the module images are checked against the selected client's validated SHA-512 files. A completed bundle is reused without rebuilding. Publication happens only after every image validates. The current bundle and two previous bundles are retained for client rollback; these build artifacts are separate from recovery backups.

The updater archives the current client and runtime libraries before a client change. With no USB device, this is a client-only recovery backup; with a connected device, a separate device backup contains the processor flash as well. Existing retained backup references protect the corresponding installed Homebrew client and runtime kegs from cleanup, so an older compatible client remains available for read-only device identification and backup offline. The selected latest client performs firmware writes. Homebrew `.keepme` retention metadata is excluded from backup-content comparisons so it does not trigger duplicate archives. Retention references cease protecting a keg when the referring backup is removed. Devices with unknown historical protocols still require a compatible retained client; the explicit 2020 Easy reader below handles its supported legacy protocol.

The weekly bootstrap continues to pin `proxmark3` and check that the client starts without opening a device. Weekly maintenance does not flash hardware or produce firmware-availability notifications. For a routine PM5 update, use the top USB-C port by the yellow button; its BWM can stay attached. Keep at most one USB Proxmark connected during device updates.

For the connected device, the normal command checks its **bootloader and main firmware**, plus the **FPGA and detected BWM on PM5**. An older bootloader revision is updated even when main firmware already matches the client. PM5 FPGA usercode is compared with the selected client's bundled image. Matching components are skipped; the updater reports success only after all selected components have been verified. No extra component flags are needed; an older Easy may need `--easy` for its first migration as described below. The previous `--bootloader` option remains accepted for compatibility.

The RDV4 uses the Homebrew firmware built with Blueshark support, including its bundled FPGA images, and the updater verifies Blueshark/FPC USART host support afterward. The PM5 bootloader and main firmware are built together in a fresh checkout of the exact Homebrew client revision. Both ELF images are checked against their separate memory regions before writing. When needed, the updater writes the bootloader alone first, waits for the original main firmware to restart, and verifies the bootloader readback and unchanged main firmware before continuing. It then updates main firmware and the PM5 FPGA as needed, followed by the BWM. The Blueshark module's own firmware and the RDV4 smartcard module's firmware are outside this updater.

For PM5 FPGA updates, the updater validates the bundled image's SHA-512 and usercode trailer and saves the target and any validated retained image matching the current usercode. After backing up, the updater selects the current Homebrew client before flashing; older compatible clients are retained for backup and recovery. The current PM5 flasher automatically updates the FPGA after main firmware, the same behavior used by `pm3-flash-fullimage`. The updater uses that integrated operation, running from the selected client's validated resource directory. Where the native flasher also supports automatic BWM updates, the updater disables that part so its separate BWM stage controls the upload and verification. An already matching FPGA is skipped with `--no-fpga`. The updater independently verifies the same device and target usercode afterward because the native flasher's successful exit status alone does not guarantee FPGA success. An incomplete integrated FPGA update stops without attempting a second FPGA write or continuing to the BWM.

FPGA-only updates use `pm5 fpga upgrade -f` without rewriting main firmware. BWM uploads use `pm5 bwm upgrade`. If a completed FPGA upload still reports the old image, the updater prompts for a power cycle and checks again. A failed upload never prompts for a power cycle. No RF operation or initial provisioning script is used. Saved FPGA recovery images are bundled binaries, not a raw dump of FPGA flash.

The updater does not repeat `hw bwm setcap` or rewrite Wi-Fi/BLE settings. New main firmware may apply upstream charger/gauge defaults at boot. Initial setup still follows the [upstream PM5 guide](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/md/PM5_Start_Here/Getting_Started_With_PM5.md#assumptions), including BWM removal for the first full flash; routine updates leave it attached. If an older device protocol prevents the active client from connecting, the updater tries retained Homebrew clients and uses one that can communicate with that protocol for identification and backup. It archives that compatible client alongside the active client, then writes the selected current firmware without relinking the old client. RDV4 identity checks use its external-flash unique ID. If no compatible retained client exists, it stops before changing firmware unless the explicit legacy Easy migration below applies. RDV4 and PM5 still require their hardware unique IDs.

Native flasher prompts and progress are displayed live and saved in the recovery backup. Keep USB connected throughout flashing. Interrupts are disabled while a flasher runs to protect flash writes; cancel at an updater confirmation prompt before flashing starts. A failed component verification retains recovery files, prevents backup pruning, and does not report the complete update as verified.

The updater must be run locally and interactively. Without a connected device it updates the client and prepares all firmware, without flashing anything. Matching bootloader/main firmware do not prevent an FPGA-only or BWM-only update. If all checked components match (or the BWM is newer than its bundled image), it still checks/prepares all-model firmware but does not create another device backup or flash it. Each Mac keeps its own backups. Before creating a backup, the updater reads processor flash twice and checks existing local backups for matching device identity, client and runtime contents (including permissions and symlinks), processor flash, and PM5 FPGA/BWM versions. An identical, checksum-verified backup is reused; earlier attempt logs and metadata are preserved under its `attempts/` directory. Older backups without the required component metadata are kept but cannot be reused until that state can be verified. After a successful verified update, the updater retains the two latest verified update backups for that device (and separately two verified client-only backups), checking retained archives, processor-flash backups and saved component images before removing older ones. Failed attempts and one-off recovery archives are outside automatic rotation. The Homebrew pin is restored after the update.

### Proxmark3 Easy (512 KB)

For an Easy with substantially older Iceman firmware, including the September 2020 release, explicitly confirm the board type for its first migration:

```bash
~/dotfiles/proxmark-update --easy --check
~/dotfiles/proxmark-update --easy
```

Easy support requires the Homebrew **HEAD** client already used by this setup. The updater verifies the board reports 512 KB rather than relying on the model description. A 256 KB board stops before updating: it needs a separately reviewed reduced-feature firmware build.

The host client stays in its existing configuration, including Blueshark support for the RDV4. Easy bootloader and main firmware are built separately from that client's exact source revision with `PLATFORM=PM3GENERIC`, no platform extras, `LED_ORDER=PM3EASY`, and `PLATFORM_SIZE=512`. The Easy's FPGA images are embedded in main firmware, so there is no separate FPGA upload. It does not probe BWM, Blueshark, or RDV4 external-flash features on the Easy.

If no retained client can speak the old protocol, `--easy` enables a limited read-only USB reader for the 2020 Iceman version and memory-read commands. It requires a recognized AT91SAM7S512 processor ID and recognizable Iceman firmware. The old firmware returns only eight flash bytes per request, so the initial two independent 512 KB backup reads, plus readback after the bootloader update, may take several minutes each; progress is shown. Unsupported responses, changed firmware, or disagreeing backups stop the update. All firmware writes still use the selected current official flasher.

The sequence is: back up and update the host client if needed → prepare and validate all-model firmware → identify the old Easy with a compatible client or the legacy reader → verify/reuse its processor-flash backup → update the bootloader alone → restart and verify the bootloader and unchanged original main firmware → update main firmware and its embedded FPGA images → verify versions and processor-flash readback. The same backup reuse and retention rules apply. With current generic firmware, later runs can identify the Easy without `--easy`.

The Easy lacks the processor/external-flash unique IDs used by the other models. It does not require USB-socket binding: reconnecting through a different port is allowed. Its model, memory size, firmware versions, backup consistency, and flash readback are still checked. Keep the same board connected throughout the update, since these checks cannot distinguish otherwise identical Easy boards. Easy backups share a two-backup retention group on each Mac; reuse still requires matching flash, client, and runtime contents. Legacy backups include the host client and raw processor flash; that host client may not speak the old protocol, so inspecting restored old firmware requires this legacy reader or a matching historical client.

### PM5 BWM updates

The updater detects a responsive BWM through `hw status`, reads the version from the selected Homebrew client's bundled ESP32-C2 image, and validates its SHA-512 and chip/application headers before use. It rechecks the bundled image after a client upgrade. Matching or newer module versions are kept; unknown/custom versions or different builds at the same version stop for review instead of guessing. `--check` reports the current module against the installed client's image; if a newer client is available, the target is checked again after that client is installed.

Keep the BWM installed and the top USB-C port by the yellow button connected. The existing USB connection requirement applies to BWM updates too; there is no minimum battery charge requirement. A detected battery with an unresponsive BWM stops the module check. RDV4 updates never probe or update a BWM.

The updater calls `hw bwm upgrade --delay 20` and lets the official client handle the timing: the initial erase can take 20–40 seconds (75-second client wait), chunks are paced, and a failed upload restarts from the beginning rather than resuming (up to six native attempts, with an abort and settling delay). There is no outer process timeout or additional upload retry loop. Do not unplug or power-cycle during an erase/upload. Persistently failing uploads require review; the [BWM usage notes](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/md/PM5_Start_Here/PM5-BWM-USAGE.md#4-update-bwm-firmware--hw-bwm-upgrade) suggest increasing pacing, e.g. `--delay 40`.

After upload, the current client resets the PM5 to renegotiate the BWM link. The updater allows a three-second settling interval, then polls for up to 90 seconds, allowing the USB port name to change. It checks the same processor identity, matching client/main firmware and the expected running BWM version before marking the update verified. A client disconnect or missing final acknowledgement is not treated as proof of failure or success: the post-reboot version check decides. A failed BWM verification keeps the matching client and recovery files and prevents backup pruning; rerunning can perform only the remaining BWM update.

Each update backup includes the target BWM image and its checksums, the status output and upload log. When retained Homebrew kegs contain a verified image matching the running version, that image is saved too. **These are bundled recovery images, not a dump of the BWM's installed flash or settings**: the OTA interface does not provide flash readback. A fully unresponsive/bricked module needs the separate physical recovery procedure. The two-backup retention rule also checks retained BWM image hashes before pruning.

### Proxmark Studio

On macOS, the bootstrap installs [Proxmark Studio](https://github.com/RfidResearchGroup/ProxmarkStudio) into `/Applications/Proxmark Studio.app` and checks for updates on each normal/weekly run. It follows the latest **tagged release**, not the rolling development build, selects the Mac's architecture, and verifies the download against GitHub's SHA-256. `--no-upgrade` leaves an existing installation alone; `--dry-run` does not download or change anything. If Studio is open, replacement is deferred until a later bootstrap run.

The downloaded bundle is checked before replacement, and an installation failure restores the previous app. Upstream's first release has an incomplete ad-hoc bundle signature; the installer applies the same local ad-hoc signing step now used by upstream CI when necessary. It removes quarantine only from the downloaded app. This does not give the app Apple notarization. Release identity is recorded in `~/.local/state/dotfiles/proxmark-studio.json` (or under `XDG_STATE_HOME`).

Studio **embeds its own Proxmark client**; it does not use the pinned Homebrew executable. The bootstrap installs the GUI without connecting to or flashing a device. Check client/firmware compatibility before using a newly updated Studio, and handle device updates through the manual process above. Studio has its own workspace under `~/Library/Application Support/cn.forestweave.proxmarkstudio`; the CLI workspace is separate.

The upstream iOS download is an **unsigned app archive**, requiring separate signing/provisioning and installation on each device. The PM5 BWM can connect through BLE. Studio does not support iOS USB serial or Bluetooth SPP, so the PM3 Blueshark cannot connect directly through its classic Bluetooth link. See the [upstream build and iOS notes](https://github.com/RfidResearchGroup/ProxmarkStudio/blob/main/docs/DEVELOPMENT.md); the Mac bootstrap does not manage iOS signing or installation.

---

## ━━ Script Behavior

### Idempotent

You can safely run the script repeatedly:

```bash
./install.sh
./install.sh --pull-dotfiles
./install.sh --scheduled
```

Nothing should be duplicated or broken on re-run. The script checks current state first and only changes what needs changing.

### Self-update

By default, the bootstrap compares your checked-out branch to `origin` (no version tags or releases: it uses `git` commits on the current branch). If you are **behind** the remote, the working tree is **clean**, and a **fast-forward** is possible, it runs `git pull --ff-only` and **re-executes** `install.sh` with the same arguments so loaded shell code matches the tree on disk. The second run will not pull again in a loop.

Self-update is skipped when it would be unsafe or ambiguous, including: dry-run mode, **uncommitted or unstaged changes** in the dotfiles repo, local commits not on the remote, pull or fetch errors, a detached `HEAD`, and when `origin` is not a clone of this repo (unless you allow it; see the table below). The install script and `DOTFILES_DIR` are expected to point at the same repository.

`--pull-dotfiles` (for example in scheduled mode) still runs a pull during the **Git** task, but the **default self-update** runs earlier. If a self-update already pulled, the later pull is skipped as redundant.

| Variable | Default | Meaning |
|----------|---------|---------|
| `DOTFILES_AUTO_UPDATE` | `1` | Set to `0` to never fetch/restart for updates (same as `--no-auto-update`) |
| `DOTFILES_UPSTREAM_GITHUB` | `bwoodruff/dotfiles` | Expected `org/repo` for `origin` (after normalizing `https` / `git@` URLs) |
| `DOTFILES_SELF_UPDATE_ANY_ORIGIN` | `0` | Set to `1` to run self-update even when `origin` is not that GitHub path (for example a fork) |
| `DOTFILES_SPINNER_TIMEOUT_SEC` | *(unset)* | Unattended-only cap per `spinner_run` step using `timeout(1)`; unset uses **7200** when stdin is not a TTY or `--scheduled`; **`0`** disables |
| `DOTFILES_CURL_CONNECT_TIMEOUT_SEC` | `25` | Passed to every `curl` (via `dotfiles_curl` / inline flags) |
| `DOTFILES_CURL_MAX_TIME_SEC` | `3600` | Max wall-clock time per `curl` transfer (raise on very slow links) |
| `DOTFILES_GIT_LOW_SPEED_LIMIT` | `1000` | Git `http.lowSpeedLimit` (bytes/s); abort if download stays below this |
| `DOTFILES_GIT_LOW_SPEED_TIME` | `120` | Git `http.lowSpeedTime` (seconds) for the low-speed check |
| `GIT_SSH_COMMAND` | *(see install)* | Unattended runs default to `ssh -o BatchMode=yes -o ConnectTimeout=30 -o ConnectionAttempts=1` unless you pre-set this |

---

### Trust But Verify

Actions are validated where practical:

- install → check binary or app exists
- symlink → verify correct target
- defaults write → read back and verify expected value
- permissions/xattrs → re-check resulting state

Failures are logged, and execution continues when safe.

---

### Logging

Logs are written to:

```text
~/.local/state/dotfiles/install.log
```

Logging behavior:

- timestamped entries
- structured output
- command output grouped under the relevant action
- log retention
- clear end-of-run summary counters

---

### Visual Output

- sectioned output
- clean `[INFO] [RUN] [OK] [WARN] [FAIL] [SKIP]` tags
- persistent progress bar
- optional `fastfetch` block near the end
- readable spacing and grouping

---

### Next Steps

The script may print a **Next steps** section at the end of the run.

- Only shown when manual follow-up is required
- Organized by tool (for example GitHub CLI, 1Password, or GPG)
- Each subsection appears only when relevant

This keeps output concise while still surfacing manual follow-up.

---

## ━━ Flags

```bash
./install.sh [options]
```

| Flag | Description |
|------|-------------|
| `--force-brew` | Install configured Homebrew formulas even if the command already exists |
| `--dry-run` | Show what would happen without making changes |
| `--quiet` | Reduce terminal output |
| `--scheduled` | Non-interactive maintenance mode; implies `--pull-dotfiles` and skips prompts/runtime reloads |
| `--pull-dotfiles` | Run `git pull --ff-only` in `~/dotfiles` before applying changes |
| `--no-auto-update` | Do not fetch / fast-forward / re-exec at startup (see [Self-update](#self-update)) |
| `--strict-optional-configs` | Treat missing optional config sources as warnings |
| `--no-schedule` | Do not create/check the weekly scheduled run |
| `--no-upgrade` | Skip package-manager update/upgrade step |
| `-h`, `--help` | Show help |

---

## ━━ Platform Behavior Matrix

Quick reference for what runs where:

- **Runs on both macOS and Linux**
  - package checks and upgrades
  - Alacritty (Linux: `apt` / `dnf` / `pacman`; macOS: GitHub release DMG)
  - symlink/config setup
  - git / dotfiles update flow (default [self-update](#self-update) at startup, optional `--pull-dotfiles` in the Git task)
  - fonts, vim, tmux, GPG, 1Password, scheduling, fastfetch
- **macOS-only**
  - Homebrew bootstrap task
  - **`mas`** Homebrew formula during package checks (Mac App Store CLI; not used on Linux)
  - GitHub Desktop install
  - Alfred (Homebrew cask), **1Password for Safari** (`mas` + `sudo mas get`, requires Mac App Store Apple ID)
  - declarative macOS / Dock / Finder preferences
  - launchd scheduler path
- **Linux-only**
  - Linux package-manager install paths (`apt` / `dnf` / `pacman`)
  - cron scheduler path
- **Interactive-only behaviors**
  - prompt-driven hostname setup
  - macOS preference task execution
  - live progress UI

---

## ━━ Safety And Side Effects

Operational notes to know before running:

- **Privilege use**
  - some install and system-level operations use `sudo`
  - the script caches sudo credentials when required
  - in interactive terminals, `sudo` commands run in the foreground (with output mirrored to the install log) so password prompts are not mixed with the spinner line
  - when stdin is not a TTY or `--scheduled` is used, `sudo` is invoked as `sudo -n` so unattended runs fail fast instead of hanging on a password prompt (configure **passwordless sudo** or equivalent for fully unattended upgrades/installs)
- **Restarts and reloads**
  - Finder may be restarted if Finder preferences changed
  - Dock may be restarted if Dock preferences changed
  - tmux config reload is skipped in scheduled mode
- **Mac App Store (`mas`)**
  - installing App Store apps uses **`sudo`** (cached like Homebrew when possible) and an **Apple ID signed into the App Store**; there is no `mas sign-in` for current macOS. If install fails, next steps tell you to open the App Store and sign in, then re-run
- **Scheduled mode behavior**
  - `--scheduled` implies `--pull-dotfiles` and quiet/non-interactive behavior
  - prompt-driven actions are skipped
  - package-manager steps that need elevation rely on non-interactive sudo (`sudo -n`); ensure your environment allows that (for example NOPASSWD rules for `dnf`/`apt` where appropriate)
  - **`DEBIAN_FRONTEND=noninteractive`** is set when stdin is not a TTY or `--scheduled` is used, to reduce apt interactive prompts
  - **Hung subprocess guard:** when unattended (no TTY or scheduled), `spinner_run` wraps child processes with GNU **`timeout`** (default **7200s** per step) if `timeout` is on `PATH`. Override with **`DOTFILES_SPINNER_TIMEOUT_SEC`** (seconds; set to **`0`** to disable). Interactive full-terminal runs are uncapped unless you set that variable. If `timeout` is missing, the Environment task prints a warning on unattended runs
- **Network and git**
  - unless `--no-auto-update` or `DOTFILES_AUTO_UPDATE=0`, the script may contact `git` `origin` once at the start; it does not send telemetry beyond normal `git` operations
- **Write locations**
  - updates files under your dotfiles targets and writes logs to `~/.local/state/dotfiles/`
  - can modify package-manager state and installed applications

---

## ━━ Project Structure

```text
.
├── install.sh
└── lib/
    ├── core.sh        # logging, UI, progress bar, task runner, shared helpers
    ├── packages.sh    # package managers + package install/upgrade logic
    ├── config.sh      # symlinks, dotfiles self-update, fonts, vim, tmux
    ├── apps.sh        # app installs (Alacritty, GitHub Desktop, Alfred, 1Password + mas, fastfetch, etc.)
    ├── macos.sh       # macOS defaults, Dock, Finder prefs, hostname handling
    └── scheduling.sh  # launchd / cron setup
```

Each module is intentionally scoped to keep maintenance manageable and avoid one monolithic shell script.

---

## ━━ Task Runner

The bootstrap flow is driven by a task list in `install.sh`.

Each task defines:

- section name
- function(s) to run (comma-separated for multi-step sections)
- platform scope
- whether interactivity is required

This keeps the top-level flow easy to read and easy to change.

---

## ━━ Function Naming Conventions

To keep shell code readable and avoid over-verbose helper names, functions follow a simple verb-first pattern:

- `is_*` / `has_*` for predicates that return success/failure
- `get_*` for value retrieval
- `print_*` for user-facing output
- `ensure_*` for idempotent "make sure this state exists"
- `install_*`, `remove_*`, `configure_*`, `setup_*` for imperative actions
- `verify_*` / `confirm_*` for post-action checks
- `mark_*` for counter/state bookkeeping side effects

Guidelines:

- Prefer concise names that communicate intent in 2-4 words.
- Avoid encoding implementation details in names unless needed for clarity.
- Keep related naming consistent across modules (for example, all package-manager predicates end in `_available`).
- If a helper only exists to support one flow, still name it as if it were a teammate-facing API.

Examples from this repo:

- `mark_command_installed`
- `remove_neofetch_via`
- `mark_1password_cli_installed`
- `print_tagged`

---

## ━━ Applications

### Alacritty

Install method depends on platform:

- macOS: installed from the latest GitHub release DMG
- Linux: installed via the system package manager (`apt`, `dnf`, or `pacman`)

### GitHub CLI (`gh`)

Installed via the active package manager:

- macOS: Homebrew
- Linux: `apt`, `dnf`, or `pacman`

If newly installed, the script may suggest:

```bash
gh auth login
gh auth setup-git
```

### GitHub Desktop

On macOS, installed from GitHub’s official distribution if not already present.

### 1Password

Install order on macOS:

1. Desktop app via Homebrew cask (if not present)
2. **1Password for Safari** via Homebrew **`mas`** + **`sudo mas get`** on the Mac App Store ID `1569813296` (skipped if the app is already in `/Applications`)
3. CLI (`op`) via Homebrew cask or Linux packages

Notes:

- Desktop app uses its built-in auto-updater
- On macOS, CLI quarantine is cleared before checking its version on every run, including when it is already installed or was upgraded earlier in the run. If clearing fails, the CLI is not executed.
- The script does **not** modify 1Password application settings inside the apps
- **`mas`** is installed with Homebrew during **package checks** on macOS (same as `git`, `gh`, etc.); on Linux the installer **skips** `mas` because it is Mac App Store–only
- Mac App Store installs need an Apple ID session in the App Store app; the installer cannot sign in for you. If `mas` fails for account reasons, **Next steps** tells you to open the App Store, sign in, and re-run
- After a successful Safari app install, **Next steps** reminds you to enable the extension under Safari **Settings → Extensions**
- **Linux:** The bundled APT repo is **amd64-only**. RPM installs use `dnf repoquery` first; if **no desktop or CLI package** exists for your CPU (for example **aarch64**), the installer **skips** with a short message instead of failing—install the GUI or `op` yourself from [1Password’s Linux downloads](https://releases.1password.com/linux/) or other channels they document.

### Alfred

On macOS, **Alfred 6** is installed with **`brew install --cask alfred`**. An existing standalone copy is replaced using `--force` so Homebrew manages subsequent updates (see `install_alfred_macos` in `lib/apps.sh`). The normal Monday maintenance run includes Alfred in Homebrew's upgrade checks even though its cask declares automatic updates; other casks retain their existing upgrade policy. `--no-upgrade` skips migration of an existing copy and package upgrades, while still allowing installation when Alfred is missing. `--dry-run` previews the action without replacing the app. The script does not change Spotlight shortcuts or Alfred’s sync folder; **Next steps** points you at your **AlfredSync** folder in iCloud Drive and the usual Spotlight / Alfred hotkey setup.

### GPG

Installs:

```bash
gnupg
```

If GPG is installed but no secret keys are present, the script may suggest retrieving your key material from 1Password and importing it.

---

## ━━ macOS Configuration

macOS settings are applied only in interactive runs (not `--scheduled` / non-interactive contexts).

### Interactive-only preference

The only prompt-driven preference is one-time hostname setup.

Hostname prompting is cookie-controlled so it is not repeated on every run.

### Declarative defaults engine

Most macOS defaults are now applied through a reusable declarative engine that:

- reads the current value
- compares it to the desired state
- writes only when needed
- verifies after writing

This includes global defaults (for example appearance/accent, Safari, trackpad, save/print panel preferences, and **menu bar clock**) plus **Dock** and **Finder** preferences.

Clock-related keys in `MACOS_DEFAULTS_COMMON` include **`AppleICUForce24HourTime`** on `NSGlobalDomain` (this is what actually forces 24-hour time in the menu bar on many macOS versions), plus **`com.apple.menuextra.clock`** (`Show24Hour`, **`ShowAMPM` false**, **`ShowDate` 1**, **`DateFormat` `MM/dd/yyyy`**). **`ShowAMPM` false** removes AM/PM; if the time still looks 12-hour until you toggle **System Settings → General → Language & Region → 24-Hour Time**, the ICU default above is the usual fix.

**Date format:** Apple often shows the date as a short month name plus day (for example `Apr 24`) in the menu bar even when `DateFormat` is set, because **Control Center** / menu bar modules can override legacy `menuextra.clock` formatting. The script still sets `DateFormat` when the system accepts it; for a strict numeric `MM/dd/yyyy` in the menu bar you may need an extra step in **System Settings → Control Center → Clock** (or adjust keys again after an OS upgrade).

If a defaults line fails verification, check `defaults read com.apple.menuextra.clock` and `defaults read -g AppleICUForce24HourTime`, then adjust `MACOS_DEFAULTS_COMMON` in `lib/macos.sh`.

If the menu bar clock does not refresh immediately after changes, logging out and back in or restarting **SystemUIServer** (`killall SystemUIServer`) often applies them without a full reboot.

### Dock

Dock preferences (same engine):

- autohide enabled
- **Recent applications** in the Dock hidden (`show-recents` false)

Dock is restarted only if something changed (skipped in scheduled mode, same pattern as Finder).

### Finder

Finder preferences are applied through the same engine, including settings such as:

- List view by default
- path bar
- status bar
- tab bar
- showing all filename extensions
- Home as the default new-window target
- current-folder search scope
- folders on top
- hiding selected desktop items

Finder is restarted only if something actually changed and a restart is needed.

---

## ━━ Scheduling

The script can configure weekly maintenance runs.

- macOS → `launchd`
- Linux → `cron` (requires **cronie**—or equivalent—so `crontab` works; on Fedora: `sudo dnf install -y cronie` and enable **`crond`** if needed)

Runs weekly:

```text
Monday @ 00:00
```

Scheduling logic lives in its own module: `lib/scheduling.sh`.

---

## ━━ Design Philosophy

- **Never fail fast** → always continue as far as possible
- **Verify everything**
- **Readable output > clever output**
- **No hidden magic**
- **Respect existing system state**
- **Prefer official distribution methods when they are a better fit**
- **Refactor toward declarative patterns when it reduces repetition**

---

## ━━ Current Areas of Focus

Recent refactoring themes:

- a declarative task runner
- a declarative macOS defaults engine
- cleaner separation of concerns across `lib/`
- less duplicated imperative shell code
- more consistent validation and output

Refactoring is ongoing.

---

## ━━ Attribution

The persistent progress bar implementation in this project was inspired by:

- **pollev/bash_progress_bar**
  - https://github.com/pollev/bash_progress_bar

The borrowed/adapted progress bar code is covered by the **MIT License** consistent with that upstream project.

```text
MIT License

Copyright (c) 2018 Polle Vanhoof

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

All other code in this repository is intentionally left **unlicensed** unless stated otherwise.

---

## ━━ Author

Benjamin Woodruff with assistance from ChatGPT/Cursor
