#!/bin/bash
# vkcts3.sh (vkcts2.sh plus PATTERN @FILE = a ready case list) TREE "ENVS" RESULTS_DIR GROUPFILE   (run as root on the MacBook; deqp-vk runs as rolo)
# GROUPFILE lines: TAG PATTERN. Each slice (<=SLICE cases) is one deqp-vk process (10 min timeout).
# After each process: dmesg check for GPU recovery + Hyprland pid. A case that loses the device, crashes or
# hangs is recorded in excluded.tsv, excluded, and the slice resumes after it. Stops everything if a recovery
# names a client other than deqp-vk or the Hyprland pid changes.
tree=$1 envs=$2 R=$3 G=$4; SLICE=${SLICE:-1000}
E=/opt/$tree; C=/home/rolo/vkcts/vulkan-cts; mkdir -p $R; chown rolo $R
H0=$(pgrep -x Hyprland); echo "start $(date -Is) tree=$tree envs=[$envs] hyprland=$H0 kernel=$(uname -r) boot=$(cat /proc/sys/kernel/random/boot_id)" >> $R/log
base=(runuser -u rolo -- env XDG_RUNTIME_DIR=/run/user/1001 HOME=/home/rolo LD_LIBRARY_PATH=$E/lib
      VK_DRIVER_FILES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json VK_ICD_FILENAMES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json $envs)
stop() { echo "STOP $(date -Is): $*" >> $R/log; touch $R/STOPPED; exit 3; }
runlist() { # runlist DIR LISTFILE NAME
  local d=$1 l=$2 n=$3 M rc rec clients last why next
  while [ -s $l ]; do
    M="vkcts2 mark $(basename $d) $n $(date +%s%N)"; echo "$M" > /dev/kmsg
    cd $C; "${base[@]}" timeout 600 ./deqp-vk --deqp-caselist-file=$l --deqp-log-images=disable --deqp-log-shader-sources=disable \
      --deqp-surface-type=fbo --deqp-visibility=hidden --deqp-log-filename=$d/$n.qpa > $d/$n.out 2>&1 &
    local job=$! last_size=-1 still=0 stalled=0
    # per-case watchdog: no new output for STALL seconds = the current case hangs; kill that deqp-vk (our child only)
    while kill -0 $job 2>/dev/null; do sleep 5; sz=$(stat -c %s $d/$n.out 2>/dev/null || echo 0)
      if [ "$sz" = "$last_size" ]; then still=$((still+5)); else still=0; last_size=$sz; fi
      if [ $still -ge ${STALL:-120} ]; then stalled=1; pkill -KILL -P $(pgrep -P $job -x timeout || echo 999999) deqp-vk 2>/dev/null; pkill -KILL -P $job -x timeout 2>/dev/null; break; fi
    done
    wait $job; rc=$?; [ $stalled = 1 ] && rc=124
    rec=$(dmesg | sed -n "/$M/,\$p" | grep -iE "aurora|g17|asahi" | grep -iE "recover|fault|timed out|submit failed|client" | grep -v "controller configuration")
    clients=$(echo "$rec" | grep -oE "client [^ ,)]+" | sort -u | grep -v "client deqp-vk")
    [ "$(pgrep -x Hyprland)" = "$H0" ] || stop "Hyprland pid changed after $d/$n (was $H0, now $(pgrep -x Hyprland))"
    [ -n "$clients" ] && stop "recovery hit another client after $d/$n: $clients"
    echo "  $n rc=$rc $(grep -E "Passed:|Failed:|Not supported:" $d/$n.out | tr -s ' ' | tr '\n' ' ') recovery_lines=$(echo -n "$rec" | grep -c .)" >> $R/log
    [ -n "$rec" ] && echo "$rec" | sed "s|^|    $n: |" | head -6 >> $R/log
    if grep -q "^DONE!" $d/$n.out && ! grep -q "ABORTED" $d/$n.out && [ $rc -ne 124 ]; then break; fi
    # aborted / crashed / timed out: blame the last started case, record it, continue after it
    last=$(grep -oE "^Test case '[^']+'" $d/$n.out | tail -1 | sed "s/^Test case '//; s/'$//")
    [ -n "$last" ] || { echo "  $n: no case started (rc=$rc); giving up on this list" >> $R/log; break; }
    why=crash; [ $rc -eq 124 ] && why=timeout; [ -n "$rec" ] && why=gpu-recovery
    grep -A1 -F "Test case '$last'" $d/$n.out | grep -q DeviceLost && why="device-lost${rec:+/recovery}"
    printf '%s\t%s\t%s\n' "$last" "$why" "$(echo "$rec" | grep -m1 -oE 'firmware blames queue [^;]*')" >> $R/excluded.tsv
    echo "  $n: excluded $last ($why)" >> $R/log
    next=$d/$n.r; awk -v c="$last" 'f{print} $0==c{f=1}' $l > $next; chown rolo $next
    l=$next; n=$n.r
  done; }
while read -r tag pat excl; do
  [ -z "$tag" ] && continue; [ -f $R/STOPPED ] && exit 3
  d=$R/$tag; mkdir -p $d; chown rolo $d; cd $C
  [ -f $d/DONE ] && continue
  if [ -s $d/list.txt ] && [ "${RESUME:-0}" = 1 ]; then
    { cat $d/*.qpa 2>/dev/null | sed -n 's/^#beginTestCaseResult //p'; cut -f1 $R/excluded.tsv 2>/dev/null; } | sort -u > $d/have.txt
    awk 'FNR==NR{h[$1]=1; next} !($1 in h)' $d/have.txt $d/list.txt > $d/resume.list; chown rolo $d/resume.list
    echo "=== $tag resume: $(wc -l < $d/resume.list) of $(wc -l < $d/list.txt) cases left $(date +%T)" >> $R/log
    k=$(date +%H%M%S); split -l $SLICE -d -a 3 $d/resume.list $d/res$k.; chown rolo $d/res$k.*
    for s in $d/res$k.???; do runlist $d $s $(basename $s); done
  else
  if [[ $pat == @* ]]; then cp ${pat#@} $d/list.txt; chown rolo $d/list.txt   # @FILE: a ready case list
  else
  "${base[@]}" ./deqp-vk --deqp-runmode=txt-caselist "--deqp-case=$pat" > /dev/null 2>&1
  mv -f $C/dEQP-VK-cases.txt $d/cases.txt 2>/dev/null; grep '^TEST:' $d/cases.txt | sed 's/^TEST: //' | { [ -n "$excl" ] && grep -vE "$excl" || cat; } > $d/list.txt
  fi
  cnt=$(wc -l < $d/list.txt); echo "=== $tag $pat: $cnt cases $(date +%T)" >> $R/log; [ "$cnt" -gt 0 ] || continue
  split -l $SLICE -d -a 3 $d/list.txt $d/slice.; chown rolo $d/slice.*
  for s in $d/slice.???; do runlist $d $s $(basename $s); done
  fi
  touch $d/DONE
  echo "=== $tag done $(date +%T)" >> $R/log
done < $G
echo "finished $(date -Is)" >> $R/log; touch $R/DONE
