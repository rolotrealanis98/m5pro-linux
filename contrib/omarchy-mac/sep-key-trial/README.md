# sep-key-trial

Experiment plan and script for `sec.sep-keys`: one key sealed by the SEP, used once, with no change to disk encryption, LUKS, FileVault or macOS state.

**What is there (2026-11-24, read-only):**
- `apple_sep` loaded with `xart_writes=1 provision_keybag=1 xart_guard=1` (`/etc/modprobe.d/apple-sep.conf`); dmesg: `xART guard level 1: 10 session records exist, 0 created by Linux; the other 10 are protected`; `trusted` key type registered, source `applesep`; `/dev/sep-key`, `/dev/sep-bio`, `/dev/hwrng` (rng_current `apple-sep`) exist; `keyctl` 1.6.3 installed.
- Kernel: `TRUSTED_KEYS=y`, `DM_CRYPT=y`, `ENCRYPTED_KEYS` not set (so a trusted key cannot wrap other keys; dm-crypt can use the trusted key directly).
- `aurora-sep-userspace` (SEP-sealed LUKS2, SSH, FIDO) is not installed. This plan does not need it.

**Plan (each step stops on a failure):**
1. `m5pro-sep-key-trial check` (read-only).
2. `seal`: `keyctl add trusted sep_trial "new 32" @u` makes a 32-byte key inside the SEP and returns the sealed blob (saved to `~/m5pro-sep-trial/blob`, mode 600). Expect: key id, blob size.
3. `load` in the same session, then again **after a reboot** (the real test: the blob must open on the next boot; the old key must be gone from the keyring first).
4. `tamper`: one flipped byte must be refused.
5. Optional, as root: `volume` formats a 32 MiB loop file through dm-crypt with `:32:trusted:sep_trial`, writes a line, closes, reopens, reads it back, and checks the raw file has no plaintext.
6. Owner confirms Touch ID still works (lock screen) and macOS is untouched (nothing here writes to it).

**Risk, stated plainly:** the `trusted` key type talks to the SEP ref-key seal. Whether sealing writes anything to the xART gigalocker is not verified; `xart_guard=1` protects the macOS records but `xart_writes=1` allows Linux's own. The Aurora notes (`contrib/pending/platform/touchid-sep/FEASIBILITY.md` section 5) describe the worst case as macOS losing its Touch ID/keychain state. Whether sealing uses the same SEP call path as Touch ID is not verified. Run it attended and on the charger; macOS is not touched by any step.

| | |
|---|---|
| Scope | t6050 (SEP with the `trusted` key type) |
| Installed | `/usr/local/bin/m5pro-sep-key-trial`; working files in `~/m5pro-sep-trial/` only |
| Install | `sudo contrib/omarchy-mac/install-item.sh sep-key-trial` |
| Undo | `m5pro-sep-key-trial undo` (keys, loop device, dm device, folder), then `sudo contrib/omarchy-mac/install-item.sh --remove sep-key-trial` |
| Upstream | none; result informs `storage.encryption` (root on SEP-sealed LUKS) |
