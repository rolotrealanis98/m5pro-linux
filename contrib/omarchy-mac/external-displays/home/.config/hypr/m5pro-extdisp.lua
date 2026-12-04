-- External displays on the MacBook Pro (J716s). Loaded after hypr.monitors and before the m5pro profile:
--   require("hypr.m5pro-extdisp")   (README: external-displays)
-- monitors.lua gives EVERY output scale 2, which suits the 3456x2234 panel but shrinks a 1080p HDMI TV to 960x540.
-- Here every other output takes Hyprland's own pick (1 on a 1080p screen, 1.5-2 on 4K); the internal panel's
-- rules (m5pro-dcp.lua / m5pro.lua, loaded later) keep scale 2.
-- Pin one monitor by name in ~/.config/hypr/monitors.lua if the pick is wrong:
--   hl.monitor({ output = "HDMI-A-1", mode = "3840x2160@60", position = "auto", scale = 2 })
hl.monitor({ output = "", mode = "preferred", position = "auto", scale = "auto" })
-- The external screen goes to the right of the panel (position auto would put it at the next free x anyway).
-- Do NOT add a lid rule here: closed-lid behaviour with an external display is untested on this machine.
