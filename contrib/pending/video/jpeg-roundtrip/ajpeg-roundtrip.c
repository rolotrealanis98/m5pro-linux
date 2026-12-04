// SPDX-License-Identifier: MIT
/*
 * ajpeg-roundtrip: one frame through the Apple JPEG engine's V4L2 mem2mem node and back out
 * for checking.
 *
 *   ajpeg-roundtrip [-d /dev/videoN] [-w W] [-h H] [-q QUALITY] [-n COUNT] [-o out.jpg] [-s src.pgm]
 *   ajpeg-roundtrip --psnr src.pgm decoded.pgm
 *
 * The first form fills an NV12 frame with a fixed test pattern (gradient, bars, a checker patch,
 * deterministic noise), queues it on the OUTPUT queue, waits for the JPEG on the CAPTURE queue
 * and writes it to -o; -s also writes the source luma as a binary PGM. Decode the JPEG with
 *   djpeg -grayscale -pnm out.jpg > dec.pgm        (luma only, no range conversion)
 * and compare with --psnr (luma PSNR in dB; exit 0 when >= 30 dB at quality 75+, 1 otherwise).
 * The engine is an encoder (NV12/NV16 in, JPEG out); there is no decode node, so the "round trip"
 * is encode here, decode in userspace.
 *
 * Build: cc -O2 -Wall -o ajpeg-roundtrip ajpeg-roundtrip.c -lm
 */
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <linux/videodev2.h>

static int xioctl(int fd, unsigned long req, void *arg)
{
	int r;

	do {
		r = ioctl(fd, req, arg);
	} while (r < 0 && errno == EINTR);
	return r;
}

static int qbuf(int fd, enum v4l2_buf_type t, size_t bytesused)
{
	struct v4l2_buffer b = { .type = t, .memory = V4L2_MEMORY_MMAP, .index = 0, .length = 1 };
	struct v4l2_plane pl[VIDEO_MAX_PLANES] = {0};

	pl[0].bytesused = bytesused;
	b.m.planes = pl;
	return xioctl(fd, VIDIOC_QBUF, &b);
}

static int dqbuf(int fd, enum v4l2_buf_type t, size_t *bytesused, int *flags)
{
	struct v4l2_buffer b = { .type = t, .memory = V4L2_MEMORY_MMAP, .length = 1 };
	struct v4l2_plane pl[VIDEO_MAX_PLANES] = {0};
	int r;

	b.m.planes = pl;
	r = xioctl(fd, VIDIOC_DQBUF, &b);
	if (!r) { *bytesused = pl[0].bytesused; *flags = b.flags; }
	return r;
}

static double now(void)
{
	struct timespec t;

	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec * 1e-9;
}

static uint8_t *read_pgm(const char *path, int *w, int *h)
{
	FILE *f = fopen(path, "rb");
	int max;
	uint8_t *p;

	if (!f || fscanf(f, "P5 %d %d %d", w, h, &max) != 3 || max != 255) {
		fprintf(stderr, "%s: not a binary 8-bit PGM\n", path);
		exit(2);
	}
	fgetc(f);
	p = malloc((size_t)*w * *h);
	if (!p || fread(p, 1, (size_t)*w * *h, f) != (size_t)*w * *h) {
		fprintf(stderr, "%s: short read\n", path);
		exit(2);
	}
	fclose(f);
	return p;
}

static int psnr_mode(const char *a, const char *b)
{
	int wa, ha, wb, hb;
	uint8_t *pa = read_pgm(a, &wa, &ha), *pb = read_pgm(b, &wb, &hb);
	double se = 0, mse, psnr;
	size_t n = (size_t)wa * ha;

	if (wa != wb || ha != hb) {
		printf("FAIL size %dx%d vs %dx%d\n", wa, ha, wb, hb);
		return 1;
	}
	for (size_t i = 0; i < n; i++) {
		double d = (double)pa[i] - pb[i];

		se += d * d;
	}
	mse = se / n;
	psnr = mse == 0 ? 99.0 : 10 * log10(255.0 * 255.0 / mse);
	printf("luma PSNR %.2f dB (%dx%d, mse %.3f) %s\n", psnr, wa, ha, mse, psnr >= 30 ? "PASS" : "FAIL");
	return psnr >= 30 ? 0 : 1;
}

static void pattern(uint8_t *y, uint8_t *uv, int w, int h, int stride)
{
	uint32_t s = 12345;

	for (int r = 0; r < h; r++)
		for (int c = 0; c < w; c++) {
			int v = (c * 255) / w;		/* horizontal gradient */

			if (r > h / 2)			/* lower half: 8 bars */
				v = (c * 8 / w) * 36;
			if (r > h / 4 && r < h / 4 + 64 && c > w / 4 && c < w / 4 + 64)
				v = (((r >> 3) + (c >> 3)) & 1) ? 235 : 20;	/* checker patch */
			s = s * 1664525u + 1013904223u;
			v += (int)((s >> 24) & 7) - 3;	/* mild noise */
			y[(size_t)r * stride + c] = v < 0 ? 0 : v > 255 ? 255 : v;
		}
	for (int r = 0; r < h / 2; r++)
		for (int c = 0; c < w; c += 2) {
			uv[(size_t)r * stride + c] = 128 + (c * 60 / w) - 30;
			uv[(size_t)r * stride + c + 1] = 128 + (r * 60 / (h / 2)) - 30;
		}
}

int main(int argc, char **argv)
{
	const char *dev = "/dev/video10", *out = "ajpeg-out.jpg", *src = NULL;
	int w = 1920, h = 1080, q = 75, count = 1, fd, i;
	struct v4l2_capability cap = {0};
	struct v4l2_format fo = {0}, fc = {0};
	struct v4l2_requestbuffers rb = {0};
	struct v4l2_buffer b = {0};
	struct v4l2_plane pl[VIDEO_MAX_PLANES];
	struct v4l2_control ctl = { .id = V4L2_CID_JPEG_COMPRESSION_QUALITY };
	enum v4l2_buf_type to = V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE, tc = V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE;
	void *mo, *mc;
	size_t so, sc;
	uint8_t *y;
	struct pollfd pfd;
	double t0, dt, best = 1e9;
	int stride;

	if (argc == 4 && !strcmp(argv[1], "--psnr"))
		return psnr_mode(argv[2], argv[3]);
	for (i = 1; i + 1 < argc; i += 2) {
		if (!strcmp(argv[i], "-d")) dev = argv[i + 1];
		else if (!strcmp(argv[i], "-w")) w = atoi(argv[i + 1]);
		else if (!strcmp(argv[i], "-h")) h = atoi(argv[i + 1]);
		else if (!strcmp(argv[i], "-q")) q = atoi(argv[i + 1]);
		else if (!strcmp(argv[i], "-n")) count = atoi(argv[i + 1]);
		else if (!strcmp(argv[i], "-o")) out = argv[i + 1];
		else if (!strcmp(argv[i], "-s")) src = argv[i + 1];
		else { fprintf(stderr, "unknown option %s\n", argv[i]); return 2; }
	}
	fd = open(dev, O_RDWR);
	if (fd < 0) { perror(dev); return 2; }
	if (xioctl(fd, VIDIOC_QUERYCAP, &cap)) { perror("QUERYCAP"); return 2; }
	printf("%s: driver %s, card %s, caps 0x%08x\n", dev, cap.driver, cap.card, cap.device_caps);

	fo.type = to;
	fo.fmt.pix_mp.width = w; fo.fmt.pix_mp.height = h;
	fo.fmt.pix_mp.pixelformat = V4L2_PIX_FMT_NV12; fo.fmt.pix_mp.num_planes = 1;
	if (xioctl(fd, VIDIOC_S_FMT, &fo)) { perror("S_FMT OUTPUT"); return 1; }
	w = fo.fmt.pix_mp.width; h = fo.fmt.pix_mp.height; stride = fo.fmt.pix_mp.plane_fmt[0].bytesperline;
	printf("OUTPUT  NV12 %dx%d stride %d sizeimage %u\n", w, h, stride, fo.fmt.pix_mp.plane_fmt[0].sizeimage);
	fc.type = tc;
	fc.fmt.pix_mp.width = w; fc.fmt.pix_mp.height = h;
	fc.fmt.pix_mp.pixelformat = V4L2_PIX_FMT_JPEG; fc.fmt.pix_mp.num_planes = 1;
	if (xioctl(fd, VIDIOC_S_FMT, &fc)) { perror("S_FMT CAPTURE"); return 1; }
	printf("CAPTURE JPEG sizeimage %u\n", fc.fmt.pix_mp.plane_fmt[0].sizeimage);
	ctl.value = q;
	if (xioctl(fd, VIDIOC_S_CTRL, &ctl)) perror("S_CTRL quality (continuing)");

	for (int k = 0; k < 2; k++) {
		enum v4l2_buf_type t = k ? tc : to;
		void **m = k ? &mc : &mo;
		size_t *sz = k ? &sc : &so;

		rb = (struct v4l2_requestbuffers){ .count = 1, .type = t, .memory = V4L2_MEMORY_MMAP };
		if (xioctl(fd, VIDIOC_REQBUFS, &rb) || !rb.count) { perror("REQBUFS"); return 1; }
		memset(&b, 0, sizeof b); memset(pl, 0, sizeof pl);
		b.type = t; b.memory = V4L2_MEMORY_MMAP; b.index = 0; b.length = 1; b.m.planes = pl;
		if (xioctl(fd, VIDIOC_QUERYBUF, &b)) { perror("QUERYBUF"); return 1; }
		*sz = pl[0].length;
		*m = mmap(NULL, *sz, PROT_READ | PROT_WRITE, MAP_SHARED, fd, pl[0].m.mem_offset);
		if (*m == MAP_FAILED) { perror("mmap"); return 1; }
	}
	y = mo;
	memset(y, 0, so);
	pattern(y, y + (size_t)stride * h, w, h, stride);
	if (src) {
		FILE *f = fopen(src, "wb");

		fprintf(f, "P5\n%d %d\n255\n", w, h);
		for (int r = 0; r < h; r++) fwrite(y + (size_t)r * stride, 1, w, f);
		fclose(f);
	}
	if (xioctl(fd, VIDIOC_STREAMON, &to) || xioctl(fd, VIDIOC_STREAMON, &tc)) { perror("STREAMON"); return 1; }

	for (int n = 0; n < count; n++) {
		size_t used = 0;
		int got_o = 0, got_c = 0;

		if (qbuf(fd, tc, 0) || (t0 = now(), qbuf(fd, to, fo.fmt.pix_mp.plane_fmt[0].sizeimage))) {
			perror("QBUF");
			return 1;
		}
		while (!got_o || !got_c) {
			size_t bu;
			int fl;

			pfd = (struct pollfd){ .fd = fd, .events = POLLIN | POLLOUT };
			if (poll(&pfd, 1, 5000) <= 0) {
				printf("FAIL: no completion in 5 s (frame %d)\n", n);
				return 1;
			}
			if (!got_c && dqbuf(fd, tc, &bu, &fl) == 0) {
				got_c = 1; used = bu;
				if (fl & V4L2_BUF_FLAG_ERROR) { printf("FAIL: error flag on the JPEG buffer\n"); return 1; }
			}
			if (!got_o && dqbuf(fd, to, &bu, &fl) == 0) {
				got_o = 1;
				if (fl & V4L2_BUF_FLAG_ERROR) { printf("FAIL: error flag on the NV12 buffer\n"); return 1; }
			}
		}
		dt = now() - t0;
		if (dt < best) best = dt;
		printf("frame %d: %.2f ms, JPEG %zu bytes\n", n, dt * 1e3, used);
		if (used < 4 || ((uint8_t *)mc)[0] != 0xff || ((uint8_t *)mc)[1] != 0xd8) {
			printf("FAIL: no JPEG SOI at the start of the capture buffer\n");
			return 1;
		}
		if (n == count - 1) {
			FILE *f = fopen(out, "wb");

			fwrite(mc, 1, used, f);
			fclose(f);
			printf("wrote %s; SOI ffd8, last two bytes %02x%02x\n", out,
			       ((uint8_t *)mc)[used - 2], ((uint8_t *)mc)[used - 1]);
		}
	}
	printf("best %.2f ms\n", best * 1e3);
	xioctl(fd, VIDIOC_STREAMOFF, &to);
	xioctl(fd, VIDIOC_STREAMOFF, &tc);
	close(fd);
	return 0;
}
