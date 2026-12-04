# pngdiff.py A.png B.png OUTPREFIX : pixel diff stats, diff mask PNG, side-by-side crop of the worst region
import sys, numpy as np
from PIL import Image
a = np.asarray(Image.open(sys.argv[1]).convert('RGB')).astype(int)
b = np.asarray(Image.open(sys.argv[2]).convert('RGB')).astype(int)
d = np.abs(a - b).max(axis=2)
H, W = d.shape
for t in (0, 2, 8, 32, 64):
    print(f"pixels with max channel diff > {t}: {(d > t).sum()} ({(d > t).mean()*100:.3f}%)")
m = d > 32
Image.fromarray((m * 255).astype(np.uint8)).save(sys.argv[3] + '-mask.png')
if m.any():
    ys, xs = np.nonzero(m)
    print(f"diff>32 bbox x {xs.min()}..{xs.max()} y {ys.min()}..{ys.max()}")
    # densest 128x128 tile
    T = 128; best = (0, 0, 0)
    for y in range(0, H - T + 1, 32):
        for x in range(0, W - T + 1, 32):
            s = m[y:y+T, x:x+T].sum()
            if s > best[0]: best = (s, x, y)
    s, x, y = best; print(f"densest tile ({T}px) at x={x} y={y}: {s} px")
    crop = np.concatenate([a[y:y+T, x:x+T], b[y:y+T, x:x+T], np.repeat((m[y:y+T, x:x+T]*255)[..., None], 3, 2)], axis=1)
    Image.fromarray(crop.astype(np.uint8)).resize((T*3*3, T*3), Image.NEAREST).save(sys.argv[3] + '-crop.png')
    # mean luminance of differing pixels in each image (darker = more shadow/miss)
    la = a[m].mean(); lb = b[m].mean(); print(f"mean value of differing pixels: A {la:.1f} B {lb:.1f}")
