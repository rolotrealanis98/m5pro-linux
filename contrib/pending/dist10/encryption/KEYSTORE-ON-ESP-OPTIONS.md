# Owner decision: where the SEP key store lives when the root is encrypted (J716s)

**Status: DECISION NEEDED from the owner. Nothing below is decided or implemented.** Written 2026-11-24 for storage.encryption
(DESIGN.md, DRAFT-MIGRATION.md gate, `contrib/pending/encryption/`). The tests encryption-2 and -3 can run first: they use scratch files
with a fixed, non-secret passphrase, so they expose nothing new. This decision must be made BEFORE the real root (p5) is converted.

## 1. What is exposed, in plain words
To open the root at boot with the Secure Enclave (SEP) instead of typing a passphrase, the early boot code (the initramfs) must load the SEP driver, and the driver needs
two small files that today live in `/var/lib` on the root: `aurora-sep-keybag.bin` (1.6 KB, the wrapped identity key bag, which includes the bag's secret state) and
`aurora-sep-refkey.bin` (258 B, the machine reference key). Once the root is encrypted those files cannot stay on it (the root is what we are trying to open), so
they are packed into the initramfs. The initramfs is inside `boot.bin` on the **unencrypted ESP** (a FAT partition anyone with the SSD can read; FAT has no file permissions).
If the optional sync service is installed, a second plain copy sits in `ESP/m5sep/`. Also, the encrypted root's header (which holds the SEP-sealed token) is readable on p5.

What someone holding **only the SSD** (stolen drive, chip-off, cloned image) can do with this:
- Read the two files and the sealed token. That alone does not open the disk: unsealing needs **this Mac's SEP**, answering for **this Linux OS identity** (the `apple_sep.os_uuid` pin or the
  boot's preboot UUID), plus the files. The keys that protect the bag live inside the SEP hardware, not in the files. So offline use of the files on another computer is not possible.
- They can still brute-force the passphrase slot offline (argon2id), exactly as for any LUKS volume: a strong passphrase is the defence there, as in every option.

What someone holding **the whole laptop** (SSD + SEP together) can do:
- Boot it. The sealed unlock needs no PIN, no Touch ID, no measurement of the boot chain (`boot-chain = audit`: encryption-1 on this Mac logged "boot chain unverified, first unverified link: aura kernel (off, measured)", so the chain is not enforced or signed).
  The disk opens by itself for any payload that reaches the SEP under this identity, and `boot.bin` on the ESP is unsigned: an attacker with physical access can replace it with their own kernel/initramfs
  (for example one that drops to a root shell after the unlock) and read the decrypted disk. So with the sealed unlock and nothing else, **a stolen running-capable laptop is not protected**; a stolen bare SSD is.
- This is the same limit as TPM2 auto-unlock without a PIN and without Secure Boot; upstream says so (luks-sep-initrd.md, "How this compares with TPM2" / "FileVault").

Comparison:
| | SSD stolen alone | Whole laptop stolen (powered off) | Cost to the owner |
|---|---|---|---|
| Today (plain root) | everything readable | everything readable | none |
| This design, sealed unlock only (a) | disk locked (files useless without the SEP) | **opens for whoever boots it** (unsigned payload, no PIN) | no typing at boot |
| TPM2 without PIN (reference) | locked | opens unless Secure Boot + PCR policy | no typing |
| TPM2 + PIN / passphrase-only LUKS (b) | locked | locked (needs the secret) | type at every boot |
| FileVault on a T2/Apple-silicon Mac | locked | locked: the user's password is checked by the SEP, attempts counted and rate-limited in hardware | type at boot (Touch ID after) |
Key point: today the same two files sit in the clear on the plain root, so the ESP copy is **not a new leak of the files**; it is that encrypting the root removes the one protection those
files had, and the sealed unlock replaces a passphrase with "whoever has the machine".

Facts measured 2026-11-24 (read-only on the Mac): xart_guard=1 and `keystore_only=1` are in use, the keybag content did not change across boots (only its mtime does), the kernel needs a rebuilt initramfs whenever its release changes (the module is bound to one release).

## 2. Options
Effort: S = hours, M = a day or two with tests, L = needs upstream/kernel work.

### (a) Accept as is: sealed unlock, no second factor
- What: current design. Key store in the initramfs (and optionally `ESP/m5sep/`). Documented trust model: protects against the SSD alone, not against the laptop.
- Pros: unattended boot, nothing new to build or lose; exactly upstream's initrd design; passphrase + recovery key remain as fallback.
- Cons: the laptop-theft hole above; every kernel change and any key store change needs an initramfs rebuild (stale copy = passphrase prompt, not data loss).
- Effort: S (docs/gate text only). Needs from the owner: an explicit written accept (DRAFT-MIGRATION.md gate item), a strong recovery passphrase, a printed recovery key stored off the Mac.
- Code/boot-file changes: none. Real migration uses `pack-enc.sh`/mk-daily with `--keystore`; DRAFT-MIGRATION.md step 5 stays; decide if the `rootside/m5pro-sep-keystore-sync` units get installed (a second plaintext copy on the ESP, but no stale-copy risk).

### (b) Passphrase-only LUKS for the root, no SEP token, no key store on the ESP
- What: root = LUKS2 with an argon2id passphrase slot (+ offline recovery key). No `aurora-sep-cryptenroll` on the root. The SEP stays in use after boot (Touch ID, login, SEP-sealed data volumes
  and SSH keys) through the normal path from `/var/lib` on the now-decrypted root.
- Pros: nothing sensitive on the ESP; protects against SSD theft and laptop theft (strength = the passphrase); smallest code; no SEP/xART/identity dependence at boot; no initramfs rebuild on kernel updates for the SEP module.
- Cons: type the passphrase at every boot on the built-in keyboard (the keyboard path is already built, tested in QEMU, attended hardware test = encryption-2); no unattended reboot (remote reboots stop at the prompt; `ssh root@10.55.0.2 m5-unlock` over the gadget is the way).
- Effort: S. Needs from the owner: choose a long passphrase, accept typing it; store the recovery key off the Mac.
- Code changes: build the initramfs WITHOUT `--keystore` (already supported: "omit = no SEP unlock, passphrase only"; `m5c_has_sep_token` is false so `apple_sep` is never loaded in the initrd and the root's own touchid-up takes the modprobe branch).
  `tools/pack-enc.sh`: add a `NOKS=1` switch (today it exits when the key store copies are missing). DRAFT-MIGRATION.md step 4: skip `aurora-sep-cryptenroll`, keep the recovery key. touchid-up v2 is harmless. The quiet-init port (section 4) is still required.

### (c) SEP token plus a second factor
Two ways, very different.
- **(c1) SEP-checked password (upstream "FileVault model", `aurora-sep-fde`).** The user's password unlocks a per-user SEP key bag; the SEP counts and limits attempts; the ESP files are useless without the password.
  This is the closest to FileVault. Blocker: upstream states Macs with the xART guard on (M2/M3 class) cannot unlock user bags in the initrd ("asks for the recovery key or a passphrase at boot until the guard design lands"),
  and this Mac runs `xart_guard=1`, `keystore_only=1` (read-only xART). Whether J716s can do it is unmeasured. Effort: L (kernel/upstream, or setting `keystore_only=2` and `xart_guard=0` in the initrd, which lets the initrd write the shared xART store: a risk to macOS's records).
  Needs from the owner: nothing now; a go/no-go for a measurement test (read-only first). Code if it works: `initramfs/m5-crypt.conf` SEP_OPTS (`keystore_only=2`, guard setting), `m5-crypt.sh` (the typed password already goes to a password-mode token as its PIN), enroll with `aurora-sep-fde enroll`, kernel/driver support.
- **(c2) Wrap the key store under a boot passphrase/PIN of our own.** The ESP copy is not the raw files but a small LUKS2 container file (1 MiB, argon2id) holding them; the initramfs asks for the PIN/passphrase first, opens it, copies the files to `/var/lib`, then runs the existing SEP unseal. The ESP copy alone is useless; the laptop alone is useless without the PIN.
  Pros: closes the laptop-theft hole with only our code; keeps hardware binding. Cons: you type at every boot anyway, so versus (b) the gain is the hardware binding (disk useless off this Mac) ONLY if the plain passphrase slot is removed (then a dead SEP / changed identity = data loss unless an offline recovery key exists);
  a short PIN can be brute-forced offline by someone who has BOTH the SSD and this SEP (no hardware attempt limit here, unlike c1), so it needs to be a real passphrase; every key-store refresh needs the passphrase (the sync service cannot run unattended).
  Effort: M (new QEMU tests; a container image built at pack time). Needs from the owner: a second secret (or accept reusing the root passphrase, which makes the SEP pointless), decision on keeping the passphrase slot.
  Code changes: `tools/build-initramfs.sh` (`--keystore-wrap`: create `/m5ks.img` LUKS2 file from the two files with a passphrase read at build time, drop the plain copies), `initramfs/m5-crypt.sh` (`m5c_keystore_load`: prompt, `cryptsetup open /m5ks.img`, mount ext4 or read via loop, copy to `/var/lib`, wipe, close; 3 tries, bounded), `tools/pack-enc.sh`, `rootside/m5pro-sep-keystore-sync` (write the wrapped file, needs the passphrase; or retire it), `tests/qemu` (T11 wrapped key store), DESIGN.md.

### (d) Keep the key store off the ESP; read it from the encrypted root in a second stage
- What: the root is opened by passphrase (stage 1, = option b); the SEP is used only after boot from the root's own `/var/lib`.
- Chicken-and-egg: the SEP unseal that would open the root needs the files, which are inside the root; so with this layout the SEP cannot unlock the root. It is (b) plus SEP-sealed data volumes/SSH keys/Touch ID after boot.
  A literal two-stage root (unlock a tiny volume with the passphrase, find the key store there, then SEP-open the big root) is just (c2) with an extra partition: no gain over (c2), more moving parts (a new partition on the shared disk: not recommended).
- Pros/cons/effort/code: as (b). Needs from the owner: nothing extra.

### (e) Other options found
- **(e1) Verified boot chain + `boot-chain = require`.** Makes the sealed unlock refuse unless Stage 1 -> payload is signed and enforced, which is what would close the "replace boot.bin" hole of (a). Not available today (chain "unverified", payload unsigned, ESP writable).
  Effort: L (stage 1/payload signing in the boot chain, outside this folder). Revisit if the boot chain ever verifies; then (a) + require becomes TPM-with-Secure-Boot equivalent.
- **(e2) Remote unlock from a trusted machine** (no key store on the ESP at all, unattended when the Studio/phone is attached). `m5-unlock` over the USB gadget (`ssh root@10.55.0.2`) already exists; the initramfs waits for the passphrase to be delivered. Effort: S-M (a signed/scripted push from the Studio at boot, and a failure path). Pros: no secret at rest on the Mac, no typing when the other machine is there. Cons: needs the other machine; the unlock passphrase lives on that machine.
- **(e3) A physical key**: key store (or a LUKS keyfile) on a USB stick the owner carries, read in the initramfs. Effort: M, unknown whether USB host/storage works that early on this kernel (unmeasured). Pros: unattended while the stick is inserted, nothing on the ESP.
- **(e4) Hybrid, recommended shape if unattended boot matters**: (a) for convenience on a machine that is not carried around, but only with the passphrase slot kept strong and a documented decision that physical theft of the whole laptop is out of scope.

## 3. Recommendation (a recommendation only; the owner decides)
1. For the real root of a laptop that travels: **(b) passphrase-only root** now. It is the only option that is both small and protects against laptop theft today; the SEP keeps doing Touch ID, login and data volumes after boot. The cost is typing at boot, which the built-in keyboard path already supports.
2. If unattended boot matters more than laptop-theft protection: **(a)** with the written accept, a printed recovery key, and the rebuild-on-kernel-change step in the release checklist.
3. **(c1)** is the right long-term answer (FileVault model) but is blocked on the xART guard in the initrd: ask for a read-only measurement, do not plan on it.
4. Do not do (c2) unless the owner will remove the passphrase slot and keep an offline recovery key; otherwise it is (b) with extra complexity.
The tests encryption-2/-3 stay valid for every option: they prove the keyboard prompt, the watchdog premise and the root-in-a-file boot; the SEP legs only matter for (a), (c).

## 4. Needed in every option (independent of the choice)
- A quiet-aware init: the daily initramfs is v5 (stdout to /dev/null under `quiet`), `init.v4` is based on v3. Port the crypt stage onto v5 so the passphrase prompt prints on the console under `quiet` (prompt and `m5c_log` to the saved console fd). Effort S-M, QEMU test with `quiet` on the cmdline.
- A LUKS header backup copied off the Mac; the recovery key stored off the Mac; `boot.bin.prev` must be a payload that can open the root (today's `boot.bin.prev` is the plain-root initramfs and would not).
- The decision recorded in `DRAFT-MIGRATION.md` (gate item 5) with the date.

## 5. What the owner must provide
Pick one of: (a) accept, (b) passphrase only, (c1) measure first, (c2) with a second secret, (e2)/(e3) investigate. For (a): the written accept. For (b)/(c2): the passphrase(s) (typed by the owner, never given to an agent or stored in this repository).
