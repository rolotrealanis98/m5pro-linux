-- m5pro lid-open wake (contrib/omarchy-mac/lid-open-wake): the lid locks without suspending here, so
-- opening it must light the panel itself. Replaces Omarchy's lid-open binding; the script still runs it.
o.rebind("switch:off:Apple SMC power/lid events", nil, os.getenv("HOME") .. "/.local/bin/m5pro-lid-open", { locked = true })
