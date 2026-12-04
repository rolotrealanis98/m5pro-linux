#!/bin/bash
# table.sh RESULTS_DIR... : one row per group: cases, pass, fail, notsupported, other (timeouts/crashes from excluded.tsv)
printf '%-26s %7s %7s %6s %7s %6s  %s\n' group cases pass fail notsup other run
for R in "$@"; do
  for d in $R/*/; do g=$(basename $d); [ -f $d/list.txt ] || continue
    n=$(wc -l < $d/list.txt)
    read p f ns o < <(awk -F'\t' '{s[$2]++} END{print s["Pass"]+0, s["Fail"]+0, s["NotSupported"]+0, NR-s["Pass"]-s["Fail"]-s["NotSupported"]}' $d/results.tsv)
    x=$(awk -F'\t' 'FNR==NR{l[$1]=1; next} ($1 in l)' $d/list.txt $R/excluded.tsv 2>/dev/null | wc -l)
    printf '%-26s %7d %7d %6d %7d %6d  %s\n' $g $n $p $f $ns $((o + x)) $(basename $R)
  done
done
