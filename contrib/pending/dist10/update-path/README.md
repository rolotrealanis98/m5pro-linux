# desktop.update-path: the bar's update button, safe on the held J716s (dist10)

Scope (owner, 2026-11-24): the Quickshell update button (`SystemUpdate.qml` -> `omarchy-launch-floating-terminal-with-presentation omarchy-update`)
updates Omarchy, apps and Arch packages and brings new Omarchy features. **Kernel and boot are untouched** (IgnorePkg holds and
`00-m5pro-boot-guard.hook` stay). Local customizations survive. No payload/ESP update here. `/usr/bin/omarchy-update` is not edited.

Built and tested offline (13 tests, `python3 -I -B tests/test_guard.py`), `plan` run read-only on the Mac. **Not installed on the Mac.**

## How the button path works today (read on the Mac, 2026-11-24, read-only)

| Step in `/usr/bin/omarchy-update` (omarchy 4.5.0-3) | On this Mac | Guard |
|---|---|---|
| Button shows only when `omarchy-update-available` exits 0: `checkupdates` lists a new **`omarchy`** package (or a dev checkout is behind) | Other package updates alone never light the button (Omarchy design; `omarchy update` in a terminal still works) | none needed |
| `sudo true` in the floating terminal, then a keepalive loop | wheel needs a password or Touch ID (`pam_fprintd` is in `/etc/pam.d/sudo`), typed in the terminal window; `timestamp_timeout=10`, the keepalive renews it, so the later `sudo -n` hooks work (first native run 2026-11-19: clean) | none |
| `omarchy-snapshot create`, keyring, `pacman -Syu --noconfirm --overwrite '/usr/share/omarchy/*'` | pacman hooks in `/etc/pacman.d/hooks`: `00` boot guard, `10` safe-update snapshot, `50` Touch ID guard, `95` defer migrations; IgnorePkg holds 74 patterns; `--noconfirm` answers replace-prompts yes | **new `11`, `20`** |
| `omarchy-migrate` | DEFER-class migrations are marked done by hook `95`; REVIEW ones run | custom check re-applies what they overwrite |
| `omarchy-update-orphan-pkgs -y` | removes **every** orphan, no prompt | **finding: `patchelf` (needed by apple-dev/swift) is an orphan right now** and would be removed |
| `omarchy-hook post-update` | `post-update.d/90-m5pro-safe-update` (validation + system files back) | **new `92-m5pro-custom-verify`** |
| `omarchy-update-aur-pkgs` (`yay -Sua --noconfirm`) | runs after the post-update hook; `IgnorePkg` is honoured by yay | not checked after it (limit, below) |
| `omarchy-update-boot` | `omarchy-lifecycle-dispatch update-verify`: no `omarchy-mac-boot` -> prints a warning, verifies nothing, does not block | untouched on purpose |
| reboot prompt | always asks "kernel updated" (our modules are not package-owned); answer no | n/a |

Held-library risk, measured: `hyprland-m5pro` 0.57.1 (held) links 59 library packages that are **not** held (`libjxl` `libwebp` `libinput` `libxkbcommon`
`pango` `cairo` `icu` `glib2` `systemd-libs` `wayland` `mesa` ...: e.g. `hyprgraphics` needs `libjxl.so.0.13`, `aquamarine` `libinput.so.10`). A soname
bump in one of them breaks the compositor with no error until the next login: that is the earlier hyprgraphics/libjxl case. Before this change nothing
checked it at update time (`m5pro-safe-update` checks `/opt/mesa-aurora` only, after the fact). Pending upgrades on the Mac today: 0 (sync db of 2026-11-23).

## What was built

| File | Role |
|---|---|
| `m5pro-update-guard` (python3, stdlib) -> `/usr/local/sbin` | `hook`, `snapshot-pre`, `verify [--apply]`, `bless`, `plan [--json]` |
| `files/etc/pacman.d/hooks/20-m5pro-soname-guard.hook` | PreTransaction, `AbortOnFail`, `NeedsTargets`: for each held/protected/foreign package and `/opt/mesa-aurora*` it reads the ELF `DT_NEEDED` sonames, finds the owning package, and refuses an upgrade whose new `Provides` no longer has `lib.so=N-64` that the old one had. Nothing is installed when it refuses; the message names the package and the consumer and says how to hold it or `soname-allow` it. A bug in the guard itself lets the transaction through with a warning. 0.5 s on the Mac (59 guarded library packages) |
| `files/etc/pacman.d/hooks/11-m5pro-custom-baseline.hook` + `usr/local/sbin/m5pro-update-guard-as-user` | before the first package change, as the desktop user: copy the user-level customizations (`custom-paths.conf`) to `~/.local/state/m5pro-custom/pre/<stamp>`; reused for 30 min within one update, a new one after a verify consumed it. Never aborts |
| `files/home/.config/omarchy/hooks/post-update.d/92-m5pro-custom-verify` | after migrations: `verify --apply`, prints the report in the update window, writes `last-report.txt`, `notify-send` if something was re-applied |
| `files/etc/m5pro/safe-update/custom-paths.conf` | policy per path: `restore` (plugin dirs `rolo.*`, `m5pro.touchid`, `m5w.*`, `morf.g502x`, `~/.local/bin/m5pro-*`, user units), `json-ids` (`shell.json`: Omarchy's new JSON is kept, our `{"id": ...}` entries that vanished are re-inserted after their old neighbour), `keep-lines REGEX` (`bindings.lua` / `hypr/*.lua`, `omarchy-menu.jsonc`: our single-line statements, e.g. the lid-open `o.rebind(...)`, are re-appended), `report` |
| `files/etc/m5pro/safe-update/{guard.conf,keep-pkgs.txt}` | `elf-dir /opt/mesa-aurora*`, `soname-allow`, keep list (26 packages from INVENTORY `pkg:` rows + `patchelf`, `mkinitcpio`) |
| `m5pro-update-dry-run` | the dry run: `m5pro-safe-update --dry-run` + `plan` + `verify` (no apply). `plan` exits 1 on a soname break or a keep-listed orphan |
| `install.sh [--dry-run] [--remove] --user NAME` | install/undo; keeps originals as `.before-update-guard`; blesses the first baseline |

Re-apply never silently loses Omarchy's side: the replaced file is kept as `FILE.omarchy-new`, and a `verify` without a pre-update baseline (only the blessed one)
reports and changes nothing.

## Findings to fix on the Mac (attended request has the commands)

1. `patchelf` is `Installed as a dependency` with nobody requiring it: `omarchy-update-orphan-pkgs -y` removes it and breaks the Swift/apple-dev path. Fix: `sudo pacman -D --asexplicit patchelf` (also in `keep-pkgs.txt`, so `plan` says FAIL while it stays an orphan).
2. Any package installed `--asdeps` that INVENTORY lists has the same exposure: `m5pro-update-dry-run` lists orphans against the keep list.

## Limits (own them)

- The AUR step and anything after the post-update hook (yay builds, mise) are not re-verified; a manual `m5pro-update-guard verify` runs the check again (dry).
- `keep-lines` handles single-line Lua/JSONC statements only; a multi-line custom block rewritten by a migration is reported, not rebuilt (the `.omarchy-new` copy is there).
- A migration that deletes a plugin directory is restored file by file; `verify --apply` runs `omarchy-restart-shell` after re-applying anything under `~/.config/omarchy` (the update restarts the shell before the post-update hooks, so it would otherwise run without them).
- The guard trusts `Provides: lib.so=N-64` in the sync database; a package without soname provides is reported as "cannot confirm" (warn, not block).
- Held programs outside pacman and outside `elf-dir` (a hand-built binary in `/usr/local`) are not scanned: add an `elf-dir`.
- Not tested on the Mac: pacman hook behaviour inside a live transaction (`NeedsTargets` stdin, `runuser`), `notify-send` from the hook, the bar window's rendering of the report.
