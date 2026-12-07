-- >>> omarchy-airdrop-ui-windows (m5pro-linux contrib/omarchy-mac/airdrop/omarchy-airdrop-ui)
-- AirPlay receiver: UxPlay's video window is a native Wayland window from GStreamer's waylandsink; its class is the
-- program name and its title is empty. It opens full screen on its own workspace "AirPlay" and stays out of the way
-- ("silent": the view does not jump there; the bar panel's Show button goes there). Take " silent" out of the rule to be
-- taken there as soon as a device starts mirroring.
o.window("^uxplay$", { workspace = "name:AirPlay silent", fullscreen = true })
-- <<< omarchy-airdrop-ui-windows
