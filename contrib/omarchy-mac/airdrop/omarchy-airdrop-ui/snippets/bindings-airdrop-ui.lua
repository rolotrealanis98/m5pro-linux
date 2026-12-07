-- >>> omarchy-airdrop-ui (m5pro-linux contrib/omarchy-mac/airdrop/omarchy-airdrop-ui)
-- AirDrop and the AirPlay receiver. The panel and the receive switch are in the bar (plugin rolo.airdrop); these are the keys.
--   Super+Ctrl+Alt+A  AirDrop panel (Super+Ctrl+A is Audio)      Super+Alt+A       receive on or off (10 minutes)
--   Super+Ctrl+Alt+S  send the clipboard (copied files, image, link, text)         (Super+Ctrl+S is Share)
--   Super+Alt+C       screenshot, then pick the device           (Super+Ctrl+Alt+C is the plain screenshot)
--   Super+Ctrl+Alt+P  AirPlay receiver on or off (Super+Alt+P is the YouTube mini player, Super+Ctrl+P is Power)
o.bind("SUPER + CTRL + ALT + A", "AirDrop panel", { ipc = "rolo.airdrop.toggle" })
o.bind("SUPER + ALT + A", "AirDrop: receive on or off", "omarchy-airdrop-toggle")
o.bind("SUPER + CTRL + ALT + S", "AirDrop: send the clipboard", "omarchy-airdrop-clipboard")
o.bind("SUPER + ALT + C", "AirDrop: screenshot and send", "omarchy-airdrop-screenshot")
o.bind("SUPER + CTRL + ALT + P", "AirPlay receiver on or off", 'out=$(omarchy-airdrop airplay toggle 2>&1 >/dev/null) || omarchy-notification-send -u normal "AirPlay receiver" "$out"')
-- <<< omarchy-airdrop-ui
