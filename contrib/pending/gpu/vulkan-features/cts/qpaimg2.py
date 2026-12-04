# qpaimg2.py FILE.qpa : print each logged image (8-bit PNG, any channel count) as a grid of channel 0, stdlib only
import sys, re, base64, zlib, struct
def png(b):
    assert b[:8] == b'\x89PNG\r\n\x1a\n'; i = 8; idat = b''
    while i < len(b):
        n, = struct.unpack('>I', b[i:i+4]); t = b[i+4:i+8]; d = b[i+8:i+8+n]; i += 12 + n
        if t == b'IHDR': w, h, bd, ct = struct.unpack('>IIBB', d[:10])
        elif t == b'IDAT': idat += d
    ch = {0: 1, 2: 3, 4: 2, 6: 4}[ct]; bpp = ch * bd // 8; raw = zlib.decompress(idat); s = w * bpp; rows = []; prev = bytearray(s); p = 0
    for y in range(h):
        f = raw[p]; line = bytearray(raw[p+1:p+1+s]); p += 1 + s
        for x in range(s):
            a = line[x-bpp] if x >= bpp else 0; c = prev[x-bpp] if x >= bpp else 0; up = prev[x]
            if f == 1: line[x] = (line[x] + a) & 255
            elif f == 2: line[x] = (line[x] + up) & 255
            elif f == 3: line[x] = (line[x] + (a + up) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(up - c), abs(a - c), abs(a + up - 2 * c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else up if pb <= pc else c)) & 255
        rows.append(line); prev = line
    return w, h, bpp, rows
t = open(sys.argv[1]).read()
for m in re.finditer(r'<Image Name="([^"]+)" Width="(\d+)" Height="(\d+)"[^>]*>\s*([A-Za-z0-9+/=\s]+?)\s*</Image>', t):
    w, h, bpp, rows = png(base64.b64decode(m.group(4)))
    print(m.group(1), w, h, 'bpp', bpp)
    for r in rows: print(' '.join('%3d' % r[x*bpp] for x in range(w)))
