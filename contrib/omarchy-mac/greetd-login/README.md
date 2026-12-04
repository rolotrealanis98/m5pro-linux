# greetd-login

Omarchy 4.6's login (greetd) on the J716s, with autologin into the M5 Pro's own desktop launcher.

- Scope: `j716s`. Status: installed (2026-12-03, Omarchy 4.6.0rc3). Upstream: none/personal.
- `m5pro-login-switch greetd` runs `omarchy-system-login USER --autologin`, then points greetd's `[initial_session]` at
  `/usr/local/bin/m5pro-greetd-session`, enables `greetd.service` and disables the tty2 getty.
  `m5pro-greetd-session` starts `~/.local/bin/hypr-session` from a login shell (the Aurora Mesa GPU session with the DCP
  wait and the software fallback; the launcher the tty2 autologin ran), logging to `journalctl -t m5pro-session`.
- `m5pro-login-switch tty2` goes back to the tty2 autologin (`tty2-autologin` item, its drop-ins stay installed);
  `m5pro-login-switch status` shows which one the next boot uses. Both take effect at the next boot.
- Install: `sudo contrib/omarchy-mac/install-item.sh greetd-login`, then `sudo m5pro-login-switch greetd`.
- Known gap: the login screen (after a logout) starts Omarchy's `login-session` (plain uwsm Hyprland, hardcoded in
  `default/splash/ui/greeter.qml`), not this launcher. Autologin at boot and the lock screen are not affected.
- Re-running `omarchy-system-login` (a later Omarchy migration may) rewrites `/etc/greetd/config.toml` with Omarchy's
  session: run `m5pro-login-switch greetd` again.
- Touch ID after a boot: the Secure Enclave keeps biometry locked until the first password unlock
  (`biometry-lockout before-first-unlock` in the kernel log), as macOS does; the lock-at-login screen needs the password once.
