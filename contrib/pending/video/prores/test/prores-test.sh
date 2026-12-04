#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# prores-test.sh: the J716s ProRes (APR, T6050) checks for request prores-1. Runs on the MacBook as root, on the
# prores-1 test boot. Non-interactive; every step has its own timeout. Writes /var/tmp/prores-1/<step>/ and prints a
# summary line per step (PASS / FAIL / INFO). Changes nothing outside /var/tmp/prores-1.
#
#   bash prores-test.sh info     # probe, nodes, power, faults (seconds)
#   bash prores-test.sh enc      # hardware encode: 6 profiles at 1080p, 422 HQ at 4K, decoded by the system FFmpeg (~3 min)
#   bash prores-test.sh dec      # hardware decode of prores_ks streams vs the system FFmpeg's software decode (~3 min)
#   bash prores-test.sh ff       # the prores_v4l2m2m FFmpeg decoder and encoder (static build in /root/prores-bin) (~3 min)
#   bash prores-test.sh rate     # throughput, 1080p and 4K, encode and decode (~2 min)
#   bash prores-test.sh all
#
# Tools: /root/prores-bin/{prores-enc,prores-dec,ffmpeg} (static, built on the Studio); /usr/bin/ffmpeg (Arch n9.1) is
# the independent reference (software prores decoder, prores_ks encoder, psnr filter).
set -uo pipefail
B=/root/prores-bin; FF=/usr/bin/ffmpeg; O=/var/tmp/prores-1; mkdir -p "$O"
say() { echo "$*" | tee -a "$O/summary.txt"; }
node() { local d; for d in /sys/class/video4linux/video*; do [ "$(cat "$d/name")" = "$1" ] && { echo "/dev/${d##*/}"; return 0; }; done; return 1; }
ENC=$(node apple-prores || true); DEC=$(node apple-prores-decode || true)
faults() { journalctl -k -b --no-pager | grep -c -i -E 'dart.*(fault|error)|prores.*(timeout|hung|reset|error)' ; }
psnr() {   # psnr REF_ARGS... -- TEST_ARGS... -> "y=.. u=.. v=.. avg=.." (min over frames for y)
	local log=$1; shift
	timeout 300 "$FF" -hide_banner -nostdin "$@" -lavfi "[1:v][0:v]psnr=stats_file=$log.stats" -f null - > "$log" 2>&1
	grep -o 'PSNR y:[^ ]* u:[^ ]* v:[^ ]* average:[^ ]*' "$log" | tail -1
	[ -s "$log.stats" ] && awk '{for(i=1;i<=NF;i++) if($i ~ /^psnr_y:/){split($i,a,":"); if(m==""||a[2]<m) m=a[2]}} END{print "min psnr_y " m}' "$log.stats"
	return 0
}
psnr1() { psnr "$@" | paste -sd' ' -; }

info() {
	local D=$O/info; mkdir -p "$D"
	{ uname -r; cat /proc/cmdline; } > "$D/kernel.txt"
	journalctl -k -b --no-pager | grep -i -E 'prores|scodec|48d000000|dart-apr' > "$D/prores-journal.txt"
	for d in /sys/class/video4linux/video*; do echo "$d $(cat "$d/name")"; done > "$D/nodes.txt"
	[ -n "$ENC" ] && timeout 10 v4l2-ctl -d "$ENC" --all > "$D/enc-all.txt" 2>&1
	[ -n "$DEC" ] && timeout 10 v4l2-ctl -d "$DEC" --all > "$D/dec-all.txt" 2>&1
	[ -n "$ENC" ] && timeout 10 v4l2-ctl -d "$ENC" --list-formats-ext --list-formats-out-ext -L > "$D/enc-formats.txt" 2>&1
	[ -n "$DEC" ] && timeout 10 v4l2-ctl -d "$DEC" --list-formats-ext --list-formats-out-ext > "$D/dec-formats.txt" 2>&1
	P=/sys/bus/platform/devices/48d000000.prores/power
	{ echo "runtime_status $(cat $P/runtime_status 2>&1)"; echo "runtime_active_time $(cat $P/runtime_active_time 2>&1)"; } > "$D/power.txt"
	journalctl -k -b --no-pager | grep -i 'sync_state() pending' > "$D/sync-state.txt"
	say "info: kernel $(uname -r)"
	say "info: $(grep -m1 -o -E 'ProRes codec, id 0x[0-9a-f]+|initialization rows from [^ ]+|no apple/prores-t6050-init.bin and no built-in rows, engine not used' "$D/prores-journal.txt" | paste -sd' ' -)"
	say "info: encoder ${ENC:-MISSING} decoder ${DEC:-MISSING}; $(tr '\n' ' ' < "$D/power.txt")"
	say "info: sync_state pending lines naming prores: $(grep -c prores "$D/sync-state.txt"); fault/timeout lines: $(faults)"
}

# raw 4:2:2 8-bit (nv16) and 4:4:4 (nv24) test inputs from testsrc2 (moving pattern), 30 frames
mkraw() {   # mkraw W H PIXFMT OUT
	[ -s "$4" ] || timeout 120 "$FF" -hide_banner -nostdin -loglevel error -f lavfi -i "testsrc2=s=$1x$2:r=30:d=1" \
		-pix_fmt "$3" -f rawvideo "$4"
}

enc() {
	local D=$O/enc; mkdir -p "$D"; [ -n "$ENC" ] || { say "enc: FAIL no encoder node"; return 1; }
	mkraw 1920 1080 nv16 "$D/src-1080-nv16.yuv"; mkraw 1920 1080 nv24 "$D/src-1080-nv24.yuv"; mkraw 3840 2160 nv16 "$D/src-2160-nv16.yuv"
	local p f s src name
	for spec in "0 nv16 1920x1080 1080-nv16 proxy" "1 nv16 1920x1080 1080-nv16 lt" "2 nv16 1920x1080 1080-nv16 422" \
	            "3 nv16 1920x1080 1080-nv16 hq" "4 nv24 1920x1080 1080-nv24 4444" "5 nv24 1920x1080 1080-nv24 4444xq" \
	            "3 nv16 3840x2160 2160-nv16 hq-4k"; do
		set -- $spec; p=$1 f=$2 s=$3 src=$D/src-$4.yuv name=$5
		mkdir -p "$D/$name"
		timeout 120 "$B/prores-enc" -d "$ENC" -f "$f" -s "$s" -p "$p" -i "$src" -n 30 -o "$D/$name" > "$D/$name/enc.txt" 2>&1
		local rc=$? n; n=$(ls "$D/$name"/frame-*.prores 2>/dev/null | wc -l)
		local q; q=$(psnr1 "$D/$name/psnr.log" -f rawvideo -pix_fmt "$f" -s "$s" -r 30 -i "$src" \
			-f image2 -c:v prores -framerate 30 -start_number 0 -i "$D/$name/frame-%04u.prores")
		local verdict=FAIL; [ $rc -eq 0 ] && [ "$n" -eq 30 ] && echo "$q" | grep -q 'PSNR y' && verdict=PASS
		say "enc $name: $verdict rc=$rc frames=$n $(tail -1 "$D/$name/enc.txt") | $q"
	done
	# same input twice: the engine must be deterministic (upstream saw byte-identical output across jobs)
	mkdir -p "$D/repeat"; timeout 60 "$B/prores-enc" -d "$ENC" -f nv16 -s 1920x1080 -p 2 -i "$D/src-1080-nv16.yuv" -n 30 -o "$D/repeat" > "$D/repeat/enc.txt" 2>&1
	if cmp -s <(cat "$D/422"/frame-*.prores) <(cat "$D/repeat"/frame-*.prores); then say "enc repeat: PASS byte-identical"; else say "enc repeat: INFO differs from the first 422 run"; fi
	say "enc: fault/timeout lines now $(faults)"
}

dec() {
	local D=$O/dec; mkdir -p "$D"; [ -n "$DEC" ] || { say "dec: FAIL no decoder node"; return 1; }
	local p pf out name s
	for spec in "0 yuv422p10le p216 1920x1080 proxy" "2 yuv422p10le p216 1920x1080 422" "3 yuv422p10le p216 1920x1080 hq" \
	            "4 yuv444p10le p416 1920x1080 4444" "3 yuv422p10le p216 3840x2160 hq-4k" "2 yuv422p10le p216 1280x720 422-720" ; do
		set -- $spec; p=$1 pf=$2 out=$3 s=$4 name=$5; mkdir -p "$D/$name"
		timeout 120 "$FF" -hide_banner -nostdin -loglevel error -f lavfi -i "testsrc2=s=$s:r=30:d=1" -pix_fmt "$pf" \
			-c:v prores_ks -profile:v "$p" -f mov "$D/$name/sw.mov"
		timeout 60 "$FF" -hide_banner -nostdin -loglevel error -i "$D/$name/sw.mov" -c copy -f data "$D/$name/frames.prores"
		timeout 60 "$FF" -hide_banner -nostdin -loglevel error -i "$D/$name/sw.mov" -pix_fmt "${out}le" -f rawvideo "$D/$name/ref.yuv"
		timeout 120 "$B/prores-dec" -d "$DEC" -f "$out" -i "$D/$name/frames.prores" -o "$D/$name/hw.yuv" > "$D/$name/dec.txt" 2>&1
		local rc=$? same=differs q
		cmp -s "$D/$name/ref.yuv" "$D/$name/hw.yuv" && same=bit-exact
		q=$(psnr1 "$D/$name/psnr.log" -f rawvideo -pix_fmt "${out}le" -s "$s" -r 30 -i "$D/$name/ref.yuv" \
			-f rawvideo -pix_fmt "${out}le" -s "$s" -r 30 -i "$D/$name/hw.yuv")
		local verdict=FAIL; [ $rc -eq 0 ] && echo "$q" | grep -q 'PSNR y' && verdict=PASS
		say "dec $name: $verdict rc=$rc vs software decode: $same | $(tail -1 "$D/$name/dec.txt") | $q"
	done
	say "dec: fault/timeout lines now $(faults)"
}

ff() {
	local D=$O/ff; mkdir -p "$D"
	"$B/ffmpeg" -hide_banner -encoders 2>/dev/null | grep -i prores > "$D/encoders.txt"; "$B/ffmpeg" -hide_banner -decoders 2>/dev/null | grep -i prores > "$D/decoders.txt"
	[ -s "$O/dec/hq/sw.mov" ] || { say "ff: run dec first"; return 1; }
	# decoder: hardware-decoded frames from a MOV, compared with the system FFmpeg's software decode
	timeout 120 "$B/ffmpeg" -hide_banner -nostdin -c:v prores_v4l2m2m -i "$O/dec/hq/sw.mov" -pix_fmt p216le -f rawvideo "$D/dec-hq.yuv" > "$D/dec.log" 2>&1
	local rc=$? q; q=$(psnr1 "$D/dec-psnr.log" -f rawvideo -pix_fmt p216le -s 1920x1080 -r 30 -i "$O/dec/hq/ref.yuv" -f rawvideo -pix_fmt p216le -s 1920x1080 -r 30 -i "$D/dec-hq.yuv")
	local v=FAIL; [ $rc -eq 0 ] && echo "$q" | grep -q 'PSNR y' && v=PASS; say "ff dec prores_v4l2m2m: $v rc=$rc | $q"
	# encoder: raw nv16 in, MOV out, decoded by the system FFmpeg
	mkraw 1920 1080 nv16 "$O/enc/src-1080-nv16.yuv"
	for p in 0 2 3; do
		timeout 120 "$B/ffmpeg" -hide_banner -nostdin -f rawvideo -pix_fmt nv16 -s 1920x1080 -r 30 -i "$O/enc/src-1080-nv16.yuv" \
			-c:v prores_v4l2m2m -profile:v $p -f mov -y "$D/enc-p$p.mov" > "$D/enc-p$p.log" 2>&1
		rc=$?; q=$(psnr1 "$D/enc-p$p-psnr.log" -f rawvideo -pix_fmt nv16 -s 1920x1080 -r 30 -i "$O/enc/src-1080-nv16.yuv" -i "$D/enc-p$p.mov")
		local tag; tag=$(timeout 20 ffprobe -v error -select_streams v:0 -show_entries stream=codec_tag_string,profile -of csv=p=0 "$D/enc-p$p.mov" 2>&1 | tr '\n' ' ')
		v=FAIL; [ $rc -eq 0 ] && echo "$q" | grep -q 'PSNR y' && v=PASS; say "ff enc prores_v4l2m2m profile $p: $v rc=$rc tag/profile: $tag| $q"
	done
	say "ff: fault/timeout lines now $(faults)"
}

rate() {
	local D=$O/rate; mkdir -p "$D"
	[ -s "$O/enc/src-2160-nv16.yuv" ] || { say "rate: run enc first"; return 1; }
	say "rate enc 1080 422: $(timeout 120 "$B/prores-enc" -d "$ENC" -f nv16 -s 1920x1080 -p 2 -i "$O/enc/src-1080-nv16.yuv" -n 30 -l 20 2>&1 | tail -1)"
	say "rate enc 2160 hq:  $(timeout 120 "$B/prores-enc" -d "$ENC" -f nv16 -s 3840x2160 -p 3 -i "$O/enc/src-2160-nv16.yuv" -n 30 -l 10 2>&1 | tail -1)"
	say "rate dec 1080 hq:  $(timeout 120 "$B/prores-dec" -d "$DEC" -i "$O/dec/hq/frames.prores" -l 20 2>&1 | tail -1)"
	say "rate dec 2160 hq:  $(timeout 120 "$B/prores-dec" -d "$DEC" -i "$O/dec/hq-4k/frames.prores" -l 10 2>&1 | tail -1)"
	say "rate: fault/timeout lines now $(faults); $(cat /sys/bus/platform/devices/48d000000.prores/power/runtime_status 2>&1) after"
}

case "${1:-}" in
	info) info ;; enc) enc ;; dec) dec ;; ff) ff ;; rate) rate ;;
	all) info; enc; dec; ff; rate; sleep 5; say "end: runtime_status $(cat /sys/bus/platform/devices/48d000000.prores/power/runtime_status 2>&1)" ;;
	*) echo "usage: $0 info|enc|dec|ff|rate|all"; exit 2 ;;
esac
