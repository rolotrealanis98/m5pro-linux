#!/bin/bash
# summarize.sh RESULTS_DIR : per group, case<TAB>status from the .qpa logs (+ excluded.tsv), counts per group and per subgroup
R=$1
for d in $R/*/; do g=$(basename $d); [ -f $d/list.txt ] || continue
  awk '/^#beginTestCaseResult /{c=$2} /<Result StatusCode="/{match($0,/StatusCode="[^"]+"/); s=substr($0,RSTART+12,RLENGTH-13); if(c!=""){print c"\t"s; c=""}} /^#terminateTestCaseResult /{print $2"\t"$3; c=""}' $d/*.qpa 2>/dev/null | sort -u -k1,1 > $d/results.tsv
  [ -f $R/excluded.tsv ] && awk -F'\t' -v g="$g" 'FNR==NR{x[$1]=$2; next} ($1 in x){next} {print}' $d/results.tsv /dev/null >/dev/null
  tot=$(wc -l < $d/list.txt); got=$(wc -l < $d/results.tsv)
  echo "== $g: $tot cases, $got with a result: $(cut -f2 $d/results.tsv | sort | uniq -c | sort -rn | awk '{printf "%s %s, ", $2, $1}')"
done
