#!/usr/bin/env bash
# ave-encode-test.sh: encode through the Apple AVE V4L2 stateful encoder and check every stream.
#
#   ave-encode-test.sh [--set daily|full|smoke] [--out DIR] [--dev /dev/videoN] [--keep]
#
# For each case: an NV12 (or P010) test pattern made by ffmpeg (testsrc2), encoded on the AVE through
# v4l2-ctl or ffmpeg's h264_v4l2m2m/hevc_v4l2m2m, then decoded in software by ffmpeg and compared with
# the input: decoded frame count, codec/profile/size, B pictures, luma/average PSNR, encode speed.
# The kernel log lines from apple-ave and the DARTs that appeared during the case are kept with it.
#
# Sets:
#   smoke  one 1080p30 H.264 Main encode with 3 B-frames through v4l2-ctl (the first frame).
#   daily  what the J716s daily kernel (j716s-ane2293) admits on the T6050 26C5035 firmware: 30 fps with
#          3 B-frames (plus H.264 Baseline, which has no B), H.264 and HEVC, up to the panel's native
#          3456x2234; plus one 60 fps session that must be refused (EXPECT=refuse).
#   full   daily's cases plus what branch ave-encode-t6050 adds: 60 fps, sessions without B-frames,
#          HEVC Main 10 from P010, CBR; the refusal case is expected to encode there.
#
# Needs: v4l2-ctl (v4l-utils), ffmpeg/ffprobe, read access to dmesg (root, or kernel.dmesg_restrict=0).
# Writes only under --out (default /tmp/ave-encode-<date>). Changes nothing else on the machine.
#
# AVE_TEST_SWENC=1: dry run of the tool itself on any Linux box with ffmpeg (libx264/libx265 in place of the
# v4l2m2m encoders, v4l2-ctl cases skipped); checks the probe/PSNR/summary plumbing, not the hardware.
set -uo pipefail

SET=daily; OUT=/tmp/ave-encode-$(date +%Y%m%d-%H%M%S); DEV=""; KEEP=0
while [ $# -gt 0 ]; do
	case $1 in
	--set) SET=$2; shift ;;
	--out) OUT=$2; shift ;;
	--dev) DEV=$2; shift ;;
	--keep) KEEP=1 ;;
	*) echo "unknown argument $1" >&2; exit 2 ;;
	esac
	shift
done
mkdir -p "$OUT" || exit 1
SUM=$OUT/summary.tsv
LOG=$OUT/run.log
exec > >(tee -a "$LOG") 2>&1

if [ -z "$DEV" ]; then
	for d in /sys/class/video4linux/video*; do
		[ "$(cat "$d/name" 2>/dev/null)" = apple-ave ] && DEV=/dev/$(basename "$d") && break
	done
fi
SWENC=${AVE_TEST_SWENC:-0}
[ -n "$DEV" ] || [ "$SWENC" = 1 ] || { echo "FAIL: no apple-ave video node"; exit 1; }

echo "== ave-encode-test set=$SET dev=$DEV out=$OUT"
echo "kernel $(uname -r); module $(modinfo -F srcversion apple_ave 2>/dev/null) $(modinfo -F filename apple_ave 2>/dev/null)"
dmesg 2>/dev/null | grep -m3 -E "apple-ave .*(firmware build|probe only|encoding disabled)"
v4l2-ctl -d "$DEV" --list-formats-out --list-formats 2>&1 | grep -E "\]: '" | tr -s ' \t' ' '
printf "case\ttool\tcodec\tprofile\tsize\tfps\tbframes\trc\texpect\tresult\tframes_in\tframes_out\tbpics\tpsnr_y\tpsnr_avg\tenc_fps\tbytes\tkbps\tkernel_lines\n" > "$SUM"

klines() { dmesg 2>/dev/null | wc -l; }
FAILS=0

# make_input W H FPS N FMT -> path (cached per geometry)
make_input() {
	local w=$1 h=$2 r=$3 n=$4 f=$5 p
	p=$OUT/in-${w}x${h}-${r}-${n}.$f
	[ -s "$p" ] || ffmpeg -nostdin -v error -f lavfi -i "testsrc2=size=${w}x${h}:rate=$r" -frames:v "$n" \
		-pix_fmt "$( [ "$f" = p010 ] && echo p010le || echo nv12 )" -f rawvideo -y "$p" || return 1
	echo "$p"
}

# run_case NAME TOOL CODEC PROFILE W H FPS B N RC EXPECT
#   TOOL v4l2-ctl|ffmpeg; CODEC h264|hevc; PROFILE baseline|main|high|main10; RC vbr|cbr; EXPECT ok|refuse
run_case() {
	local name=$1 tool=$2 codec=$3 prof=$4 w=$5 h=$6 r=$7 b=$8 n=$9 rc=${10} expect=${11}
	local d=$OUT/$name fmt=nv12 in out k0 k1 t0 t1 rcv=0 result frames bpics psy psa efps bytes kbps kl
	mkdir -p "$d"
	[ "$prof" = main10 ] && fmt=p010
	if [ "$SWENC" = 1 ] && { [ "$tool" = v4l2-ctl ] || [ "$expect" = refuse ]; }; then echo "-- $name: SKIP (AVE_TEST_SWENC)"; return; fi
	in=$(make_input "$w" "$h" "$r" "$n" "$fmt") || { echo "FAIL $name: cannot make input"; FAILS=$((FAILS + 1)); return; }
	out=$d/out.$codec
	echo "-- $name: $tool $codec $prof ${w}x${h}@$r B=$b $rc n=$n expect=$expect"
	k0=$(klines); t0=$(date +%s.%N)
	if [ "$tool" = v4l2-ctl ]; then
		local pf=H264 ctrls="video_b_frames=$b,video_bitrate=8000000"
		[ "$codec" = hevc ] && pf=HEVC
		case $codec/$prof in
		h264/baseline) ctrls+=",h264_profile=0" ;; h264/main) ctrls+=",h264_profile=2" ;; h264/high) ctrls+=",h264_profile=4" ;;
		hevc/main10) ctrls+=",hevc_profile=2" ;;
		esac
		[ "$rc" = cbr ] && ctrls+=",video_bitrate_mode=1"
		timeout 120 v4l2-ctl -d "$DEV" \
			--set-fmt-video=pixelformat=$pf \
			--set-fmt-video-out=width=$w,height=$h,pixelformat=$( [ $fmt = p010 ] && echo P010 || echo NV12 ) \
			--set-output-parm="$r" --set-ctrl="$ctrls" \
			--stream-mmap --stream-out-mmap --stream-from="$in" --stream-to="$out" --stream-count="$n" \
			> "$d/tool.log" 2>&1 || rcv=$?
	else
		local enc=h264_v4l2m2m pargs=() rcargs=(-b:v 8M)
		[ "$codec" = hevc ] && enc=hevc_v4l2m2m
		[ "$SWENC" = 1 ] && { enc=libx264; [ "$codec" = hevc ] && enc=libx265; }
		case $codec/$prof in
		h264/baseline) pargs=(-profile:v 66) ;; h264/main) pargs=(-profile:v 77) ;; h264/high) pargs=(-profile:v 100) ;;
		hevc/main10) pargs=(-profile:v 2) ;;
		esac
		[ "$SWENC" = 1 ] && pargs=()
		timeout 180 ffmpeg -nostdin -hide_banner -y -f rawvideo -pix_fmt "$( [ $fmt = p010 ] && echo p010le || echo nv12 )" \
			-s "${w}x${h}" -r "$r" -i "$in" -c:v $enc "${pargs[@]}" -bf "$b" -g 60 "${rcargs[@]}" \
			-f "$( [ "$codec" = hevc ] && echo hevc || echo h264 )" "$out" > "$d/tool.log" 2>&1 || rcv=$?
	fi
	t1=$(date +%s.%N); k1=$(klines)
	dmesg 2>/dev/null | tail -n $((k1 - k0)) | grep -iE "apple-ave|apple-dart|dart.*2283|2283[0-9a-f]*\.(video|iommu|dart)" > "$d/kernel.log"
	kl=$(wc -l < "$d/kernel.log")
	bytes=$(stat -c %s "$out" 2>/dev/null || echo 0)

	frames=0; bpics=0; psy=-; psa=-; efps=-; kbps=-
	if [ "$bytes" -gt 0 ]; then
		ffprobe -v error -select_streams v:0 -count_frames -show_entries stream=codec_name,profile,width,height,pix_fmt,nb_read_frames \
			-of default=nw=1 "$out" > "$d/probe.txt" 2>&1
		frames=$(sed -n 's/^nb_read_frames=//p' "$d/probe.txt"); frames=${frames:-0}
		bpics=$(ffprobe -v error -select_streams v:0 -show_entries frame=pict_type -of csv=p=0 "$out" 2>/dev/null | grep -c '^B')
		ffmpeg -nostdin -hide_banner -i "$out" -f rawvideo -pix_fmt "$( [ $fmt = p010 ] && echo p010le || echo nv12 )" -s "${w}x${h}" -r "$r" -i "$in" \
			-lavfi "[0:v][1:v]psnr" -f null - > "$d/psnr.log" 2>&1
		psy=$(grep -o 'PSNR y:[0-9.inf]*' "$d/psnr.log" | tail -1 | cut -d: -f2); psy=${psy:--}
		psa=$(grep -o 'average:[0-9.inf]*' "$d/psnr.log" | tail -1 | cut -d: -f2); psa=${psa:--}
		efps=$(awk -v n="$frames" -v a="$t0" -v b="$t1" 'BEGIN { if (b > a) printf "%.1f", n / (b - a); else print "-" }')
		# Stream bit rate at the nominal frame rate: the CBR row should land near the 8 Mbit/s asked for. A frame-rate
		# word the firmware reads somewhere else shows up as about half or double the rate.
		kbps=$(awk -v by="$bytes" -v n="$frames" -v r="$r" 'BEGIN { if (n > 0) printf "%.0f", by * 8 * r / n / 1000; else print "-" }')
	fi

	# Pass: frames decode (all but the last few a B-frame drain may hold back), PSNR at least 30 dB,
	# no fault/timeout/broken line. A refusal case passes when nothing is produced and the kernel says why.
	if grep -qiE "fault|timed out|timeout|broken|hung|did not answer|cannot start" "$d/kernel.log"; then
		result=FAIL-KERNEL
	elif [ "$expect" = refuse ]; then
		if [ "$frames" -eq 0 ] && grep -q "qualified" "$d/kernel.log"; then result=PASS-REFUSED
		elif [ "$frames" -gt 0 ]; then result=ENCODED-UNEXPECTED
		else result=FAIL-NO-REASON; fi
	elif [ "$frames" -ge $((n - 4)) ] && awk -v p="$psy" 'BEGIN { exit !(p == "inf" || p + 0 >= 30) }'; then
		result=PASS
	elif [ "$frames" -gt 0 ]; then
		result=FAIL-QUALITY
	else
		result=FAIL-NO-OUTPUT
	fi
	case $result in PASS*) ;; *) FAILS=$((FAILS + 1)) ;; esac
	printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n" "$name" "$tool" "$codec" "$prof" \
		"${w}x${h}" "$r" "$b" "$rc" "$expect" "$result" "$n" "$frames" "$bpics" "$psy" "$psa" "$efps" "$bytes" "$kbps" "$kl" >> "$SUM"
	echo "   $result: frames $frames/$n, B $bpics, PSNR y $psy avg $psa, $efps fps, $bytes bytes ($kbps kbit/s), tool rc $rcv, $kl kernel lines"
	[ "$kl" -gt 0 ] && sed 's/^/   k: /' "$d/kernel.log" | head -8
	[ $KEEP = 1 ] || rm -f "$d"/*.yuv
}

run_case smoke-h264-main-1080p30-b3 v4l2-ctl h264 main 1920 1080 30 3 30 vbr ok
if [ "$SET" != smoke ]; then
	run_case v4l2-hevc-main-1080p30-b3 v4l2-ctl hevc main 1920 1080 30 3 30 vbr ok
	run_case ff-h264-high-1080p30-b3 ffmpeg h264 high 1920 1080 30 3 120 vbr ok
	run_case ff-hevc-main-1080p30-b3 ffmpeg hevc main 1920 1080 30 3 120 vbr ok
	run_case ff-h264-baseline-720p30 ffmpeg h264 baseline 1280 720 30 0 60 vbr ok
	run_case ff-h264-main-panel-3456x2234p30-b3 ffmpeg h264 main 3456 2234 30 3 60 vbr ok
	run_case ff-hevc-main-panel-3456x2234p30-b3 ffmpeg hevc main 3456 2234 30 3 60 vbr ok
	if [ "$SET" = daily ]; then
		run_case refuse-h264-main-1080p60-b3 v4l2-ctl h264 main 1920 1080 60 3 30 vbr refuse
	fi
fi
if [ "$SET" = full ]; then
	run_case v4l2-h264-main-1080p60-b3 v4l2-ctl h264 main 1920 1080 60 3 60 vbr ok
	run_case ff-h264-high-1080p60-b0 ffmpeg h264 high 1920 1080 60 0 120 vbr ok
	run_case ff-hevc-main-1080p60-b0 ffmpeg hevc main 1920 1080 60 0 120 vbr ok
	run_case ff-hevc-main-1080p60-b3 ffmpeg hevc main 1920 1080 60 3 120 vbr ok
	# CBR through v4l2-ctl: ffmpeg's v4l2m2m wrapper sets the bit rate but never the bit-rate mode.
	run_case v4l2-h264-high-2560x1440p60-cbr v4l2-ctl h264 high 2560 1440 60 3 120 cbr ok
	run_case ff-h264-main-panel-3456x2234p60-b0 ffmpeg h264 main 3456 2234 60 0 120 vbr ok
	run_case v4l2-hevc-main10-1080p30-b3 v4l2-ctl hevc main10 1920 1080 30 3 30 vbr ok
	run_case ff-hevc-main10-1080p30-b3 ffmpeg hevc main10 1920 1080 30 3 60 vbr ok
fi

echo "== summary ($SUM)"
column -t -s $'\t' "$SUM"
echo "== apple-ave state after the run"
dmesg 2>/dev/null | grep -E "apple-ave" | tail -5
[ $KEEP = 1 ] || rm -f "$OUT"/in-*.nv12 "$OUT"/in-*.p010
echo "RESULT: $FAILS failing case(s)"
exit $((FAILS > 0))
