#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# p10-measure.sh - power10 attended measurements on the J716s (MacBook Pro 16", M5 Pro). Run as root, detached:
#
#   setsid -f systemd-inhibit --what=idle:sleep --who=power10 --why=measurement \
#       timeout 3600 bash /root/p10-measure.sh MODE > /var/tmp/p10-launch.log 2>&1 < /dev/null
#
# MODE
#   info        kernel, knobs and sensors present; nothing changed
#   idle-aba    WFI-park target residency A-B-A-B: 1000 / $P10_PARK_B (250) us, $P10_WIN (300) s each, then 1000 again
#   pmc-aba     PMC DCS limit A-B-A-B: free (0) / pinned low (6), each with an idle window, a memcpy run and a 1-CPU load
#   boost       single-thread load on cpu0, cpu6, cpu12 (20 s each): highest state the hardware grants (T4)
#   pmgr        gate test: per armed domain, $P10_WIN_G (60) s on, gated, on again; stops at the first error line
#
#   cpm         cluster power-down only: p10-psread.py samples now (read-only), nothing changed
#
# Every knob it touches is put back by the EXIT trap (residency 1000, DCS limit 0, every gated domain raised,
# charge_behaviour and brightness as found). Results: /var/tmp/power10/<mode>-<time>/summary.txt, then DONE there.
# Silent (no audio). Power: SMC Total System Power and Heatpipe (SoC package) sensors and the battery's power_now;
# with P10_BATTERY=1 (default) the battery carries the system (force-discharge) so the numbers are not the charger's.
set -u
export LC_ALL=C
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
MODE=${1:-info}
WIN=${P10_WIN:-300}; WIN_G=${P10_WIN_G:-60}; PARK_B=${P10_PARK_B:-250}
OUT=/var/tmp/power10/$MODE-$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT"
exec > >(tee -a "$OUT/log.txt") 2>&1
SUM=$OUT/summary.txt
say() { echo "[$(date +%T)] $*"; }
sum() { echo "$*" | tee -a "$SUM"; }
kmsg() { echo "power10: $*" > /dev/kmsg 2>/dev/null || true; }
rd() { cat "$1" 2>/dev/null || echo NA; }

HW_SYS=""; HW_HPC=""
for l in /sys/class/hwmon/hwmon*/power*_label; do
    case "$(cat "$l" 2>/dev/null)" in
        "Total System Power") HW_SYS=${l%_label}_input ;;
        "Heatpipe Power") HW_HPC=${l%_label}_input ;;
    esac
done
BAT=""; for p in /sys/class/power_supply/*; do [ "$(cat "$p/type" 2>/dev/null)" = Battery ] && BAT=$p; done
BL=$(command ls -d /sys/class/backlight/* 2>/dev/null | head -1)
CLPC=$(command ls -d /sys/kernel/debug/*performance-controller* 2>/dev/null | head -1)
PMCD=$(command ls -d /sys/kernel/debug/apple-pmc/* 2>/dev/null | head -1)
PARK=/sys/module/cpuidle_apple/parameters/park_residency_us
DCS=""; for c in /sys/class/thermal/cooling_device*; do [ "$(cat "$c/type" 2>/dev/null)" = pmc-dcs ] && DCS=$c; done
POLICIES=$(command ls -d /sys/devices/system/cpu/cpufreq/policy* 2>/dev/null)
ERRPAT='stopping requests|DVFS (busy|completion) timeout|unexpected DVFS state|did not stick|SError|Internal error|Oops|BUG:|rcu_sched|rcu: INFO|timed out waiting|gate test refused'

# ------------------------------------------------------------------ restore on exit
BL_OLD=""; CB_OLD=""; GATED=""
restore() {
    [ -w "$PARK" ] && echo 1000 > "$PARK" 2>/dev/null
    [ -n "$DCS" ] && echo 0 > "$DCS/cur_state" 2>/dev/null
    for g in $GATED; do echo on > "$g/gate_test" 2>/dev/null; done
    [ -n "$BL_OLD" ] && echo "$BL_OLD" > "$BL/brightness" 2>/dev/null
    [ -n "$CB_OLD" ] && echo "$CB_OLD" > "$BAT/charge_behaviour" 2>/dev/null
    true
}
trap 'restore; say restored; kmsg "end $MODE"; touch "$OUT/DONE"' EXIT

snap() {
    {
        for s in /sys/devices/system/cpu/cpu[0-9]*/cpuidle/state*; do
            echo "idle $(basename "$s") $(rd "$s/usage") $(rd "$s/time")"
        done
        for p in $POLICIES; do
            echo "trans $(basename "$p") $(rd "$p/stats/total_trans")"
            [ -r "$p/park_stats" ] && echo "park $(basename "$p") $(rd "$p/park_stats")"
        done
    } > "$OUT/snap-$1.txt"
}
snapdiff() {
    awk -v a="$OUT/snap-$1.txt" -v lbl="$2" '
        BEGIN { while ((getline l < a) > 0) { n = split(l, x, " ");
                    if (x[1] == "idle") { u[x[2]] += x[3]; t[x[2]] += x[4] }
                    else if (x[1] == "trans") tr[x[2]] = x[3]
                    else if (x[1] == "park") { pk[x[2]] = x[4]; pm[x[2]] = x[6]; aw[x[2]] = x[19] } } }
        $1 == "idle" { du[$2] += $3; dt[$2] += $4 }
        $1 == "trans" { dtr[$2] = $3 - tr[$2] }
        $1 == "park" { dpk[$2] = $4 - pk[$2]; dpm[$2] = $6 - pm[$2]; daw[$2] = $19 - aw[$2] }
        END { for (s in du) printf "%s %s: entries %d, residency %.1f s (all CPUs)\n", lbl, s, du[s] - u[s], (dt[s] - t[s]) / 1e6
              for (p in dtr) printf "%s %s: transitions %d, parks %d, parked %.1f s, skip awake %d\n", lbl, p, dtr[p], dpk[p], dpm[p] / 1000, daw[p] }' \
        "$OUT/snap-$3.txt" | sort
}
sample() {
    local fr="" p
    for p in $POLICIES; do fr="$fr $(rd "$p/scaling_cur_freq")"; done
    echo "$(date +%s) $(rd "$HW_SYS") $(rd "$HW_HPC") $(rd "$BAT/power_now")$fr"
}
# window LABEL SECONDS [command run in the background for the window]
window() {
    local lbl=$1 secs=$2 f=$OUT/power-$1.txt i pid=""
    snap "$lbl-a"; dmesg > "$OUT/dmesg-$lbl-a.txt"
    [ $# -ge 3 ] && { bash -c "$3" > "$OUT/load-$lbl.txt" 2>&1 & pid=$!; }
    : > "$f"
    for i in $(seq 1 "$secs"); do sample >> "$f"; sleep 1; done
    [ -n "$pid" ] && { kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; }
    snap "$lbl-b"
    [ -n "$CLPC" ] && timeout 5 cat "$CLPC/status" > "$OUT/clpc-$lbl.txt" 2>&1
    [ -n "$PMCD" ] && timeout 5 cat "$PMCD/status" > "$OUT/pmc-$lbl.txt" 2>&1
    awk -v lbl="$lbl" '{ n++; s += $2; h += $3; if ($4 != "NA") { b += $4; nb++ } }
        END { printf "%s (%d s): system %.3f W, heatpipe %.3f W, battery %.3f W\n", lbl, n, s / n / 1e6, h / n / 1e6, nb ? b / nb / 1e6 : 0 }' "$f" | tee -a "$SUM"
    snapdiff "$lbl-a" "  $lbl" "$lbl-b" | tee -a "$SUM"
    grep -E 'last_vote|^dcs|^soc' "$OUT/clpc-$lbl.txt" 2>/dev/null | sed 's/^/  clpc: /' | tee -a "$SUM"
    dmesg | diff "$OUT/dmesg-$lbl-a.txt" - | grep '^>' | grep -E "$ERRPAT" | sed 's/^/  ERROR: /' | tee -a "$SUM"
    [ $# -lt 3 ] && cpm "$lbl"
}
# Cluster power-down observed (read-only PMGR reads, p10-psread.py next to this script): 10 s after the power window,
# the reader on a P core for the M clusters, then on an M core for the P cluster. Off with P10_PSREAD=0.
PSREAD=$(dirname "$(readlink -f "$0")")/p10-psread.py
cpm() {
    [ "${P10_PSREAD:-1}" = 1 ] && [ -r "$PSREAD" ] || return 0
    { taskset -c 13 timeout 30 python3 -I "$PSREAD" 1000 5 | grep -E '^  (mc0|mc1):'
      taskset -c 1 timeout 30 python3 -I "$PSREAD" 1000 5 | grep -E '^  pc:'; } 2>&1 | sed "s/^  /  cpm $1 /" | tee -a "$SUM"
}
errors_since_boot() { dmesg | grep -E "$ERRPAT" | grep -v 'gate test (off|on)' ; }

info() {
    {
        echo "kernel $(uname -r) slot $(tr -d '\0' < /proc/device-tree/chosen/m5pro,boot-slot 2>/dev/null)"
        echo "cmdline $(cat /proc/cmdline)"
        echo "cpuidle $(rd /sys/devices/system/cpu/cpuidle/current_driver)/$(rd /sys/devices/system/cpu/cpuidle/current_governor) park_residency_us=$(rd "$PARK")"
        for s in /sys/devices/system/cpu/cpu0/cpuidle/state*; do echo "  $(basename "$s") $(rd "$s/name") lat=$(rd "$s/latency") res=$(rd "$s/residency")"; done
        echo "idle_park=$(rd /sys/module/apple_soc_cpufreq/parameters/idle_park) rt_clamp=$(sysctl -n kernel.sched_util_clamp_min_rt_default 2>/dev/null)"
        echo "pmc-dcs cooling device: ${DCS:-none} $( [ -n "$DCS" ] && echo "state $(rd "$DCS/cur_state")/$(rd "$DCS/max_state")")"
        [ -n "$PMCD" ] && cat "$PMCD/status"
        [ -n "$CLPC" ] && timeout 5 cat "$CLPC/status"
        echo "gate-test domains:"; for g in /sys/bus/platform/devices/*/gate_test; do [ -e "$g" ] && echo "  $(basename "$(dirname "$g")"): $(cat "$g")"; done
        echo "sensors: system=${HW_SYS:-none} heatpipe=${HW_HPC:-none} battery=${BAT:-none} $(rd "$BAT/capacity")% $(rd "$BAT/status")"
        echo "errors since boot:"; errors_since_boot | tail -20
    } > "$OUT/info.txt" 2>&1
    cat "$OUT/info.txt"
}

setup_power() {
    if [ -n "$BL" ]; then BL_OLD=$(cat "$BL/brightness"); echo $(( $(cat "$BL/max_brightness") / 2 )) > "$BL/brightness"; fi
    if [ "${P10_BATTERY:-1}" = 1 ] && [ -n "$BAT" ] && grep -q force-discharge "$BAT/charge_behaviour" 2>/dev/null; then
        CB_OLD=$(sed -n 's/.*\[\([a-z-]*\)\].*/\1/p' "$BAT/charge_behaviour")
        echo force-discharge > "$BAT/charge_behaviour" && sum "battery carries the system (force-discharge; was $CB_OLD)"
    fi
    sum "backlight $(rd "$BL/brightness")/$(rd "$BL/max_brightness"), battery $(rd "$BAT/capacity")%"
    sleep 20
}

info
kmsg "start $MODE"
sum "power10 $MODE, kernel $(uname -r), $(date)"
case "$MODE" in
info) ;;
cpm) cpm now ;;
idle-aba)
    [ -w "$PARK" ] || { sum "no $PARK: not a power10 kernel"; exit 1; }
    setup_power
    for step in "1000 A1" "$PARK_B B1" "1000 A2" "$PARK_B B2" "1000 A3"; do
        set -- $step; echo "$1" > "$PARK"; sum "--- park_residency_us=$(cat "$PARK") ($2)"; sleep 10
        window "park$1-$2" "$WIN"
    done ;;
pmc-aba)
    [ -n "$DCS" ] || { sum "no pmc-dcs cooling device: not a power10 DTB"; exit 1; }
    # The DCS limit is a PMC write (the AP's vote and the rail enable). Held back unless the owner opts in.
    [ "${P10_PMC_OK:-0}" = 1 ] || { sum "pmc-aba writes the PMC: run it only with the owner's yes, as P10_PMC_OK=1"; exit 1; }
    setup_power
    MEM="perf bench mem memcpy -s 1GB -l 10 2>&1 | grep -E 'GB/sec|MB/sec'"
    for step in "0 A1" "6 B1" "0 A2" "6 B2"; do
        set -- $step; echo "$1" > "$DCS/cur_state"; sleep 5
        sum "--- DCS limit $(cat "$DCS/cur_state") ($2)"; [ -n "$PMCD" ] && grep -E 'rail0|dcs limit|agent1' "$PMCD/status" | sed 's/^/  pmc: /' | tee -a "$SUM"
        window "dcs$1-$2-idle" 120
        timeout 120 bash -c "$MEM" | sed "s/^/  memcpy dcs$1-$2: /" | tee -a "$SUM"
        window "dcs$1-$2-load1" 60 "taskset -c 6 sh -c 'while :; do :; done'"
    done
    echo 0 > "$DCS/cur_state" ;;
boost)
    for cpu in 0 6 12; do
        p=$(readlink -f /sys/devices/system/cpu/cpu$cpu/cpufreq)
        cp "$p/stats/time_in_state" "$OUT/tis-cpu$cpu-a.txt" 2>/dev/null
        taskset -c "$cpu" sh -c 'while :; do :; done' & pid=$!
        hw=$(for i in $(seq 1 100); do rd "$p/cpuinfo_cur_freq"; sleep 0.2; done | sort -n | uniq -c | sort -k2 -n | tail -4 | tr '\n' ' ')
        kill $pid; wait $pid 2>/dev/null
        cp "$p/stats/time_in_state" "$OUT/tis-cpu$cpu-b.txt" 2>/dev/null
        sum "cpu$cpu ($(basename "$p")): max $(rd "$p/scaling_max_freq") boost list [$(rd "$p/scaling_boost_frequencies")]; hardware kHz (count kHz, top 4 of 100 reads): $hw"
        sleep 5
    done ;;
pmgr)
    DOMS=$(for g in /sys/bus/platform/devices/*/gate_test; do [ -e "$g" ] && dirname "$g"; done)
    [ -n "$DOMS" ] || { sum "no gate_test domains: not the power10-pmgr DTB"; exit 1; }
    P10_PSREAD=${P10_PSREAD_PMGR:-0}
    ORDER="spi0 spi1 spi3 spi4 spi5 i2c0 i2c4 i2c5 i2c8 uart1 uart2 uart3 uart4 uart5 uart6 ${P10_TIER2:-}"
    setup_power
    window "pmgr-base" "$WIN_G"
    for name in $ORDER; do
        d=""; for x in $DOMS; do [ "$(tr -d '\0' < "$x/of_node/label" 2>/dev/null)" = "$name" ] && d=$x; done
        [ -n "$d" ] || { sum "--- $name: not armed, skipped"; continue; }
        sum "--- $name ($(basename "$d")): $(cat "$d/gate_test")"
        window "$name-on1" "$WIN_G"
        if echo off > "$d/gate_test"; then GATED="$GATED $d"; fi
        sum "  after off: $(cat "$d/gate_test")"
        window "$name-off" "$WIN_G"
        echo on > "$d/gate_test"; sum "  after on: $(cat "$d/gate_test")"
        window "$name-on2" "$WIN_G"
        if grep -q ERROR "$SUM"; then sum "STOP: an error line appeared (see above)"; break; fi
    done
    if [ "${P10_ALLOFF:-0}" = 1 ]; then
        sum "--- all armed tier-1 domains gated together"
        for name in $ORDER; do for x in $DOMS; do [ "$(tr -d '\0' < "$x/of_node/label" 2>/dev/null)" = "$name" ] && { echo off > "$x/gate_test" && GATED="$GATED $x"; }; done; done
        window "all-off" "$WIN"
        for g in $GATED; do echo on > "$g/gate_test"; done
        window "all-on" "$WIN"
    fi ;;
*) sum "unknown mode $MODE"; exit 2 ;;
esac
sum "errors since boot (whole boot):"; errors_since_boot | tail -20 | sed 's/^/  /' | tee -a "$SUM"
