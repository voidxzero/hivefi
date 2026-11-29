"""The program run *on the server* (with its own python3, standard library only, Python 3.5+) to pick out the bytes of
each music file that hold its tags, leaving out embedded pictures.

Input on stdin: one path per line (relative to the current folder). Output for each file:
    #HF <size>\n                         (size -1: the file is gone)
    #P <offset> <length>\n                (optional: where the embedded cover's image bytes are)
    #R <offset> <length>\n<bytes>        (any number of ranges)
    #E\n                                 (end of this file)
Kept free of anything newer than Python 3.5 (NAS systems ship old versions): no f-strings, no walrus."""
SCRIPT = r'''
import os, struct, sys
out = sys.stdout.buffer
LIMIT = 8 * 1024 * 1024

def ss(b):
    return (b[0] & 0x7F) << 21 | (b[1] & 0x7F) << 14 | (b[2] & 0x7F) << 7 | (b[3] & 0x7F)

def rd(f, off, n):
    f.seek(off)
    return f.read(n)

def id3(f, size, R, pics):
    h = rd(f, 0, 10)
    ver, flags = h[3], h[5]
    end = 10 + ss(h[6:10]) + (10 if flags & 0x10 else 0)
    end = min(end, size)
    if flags & 0x80 or ver not in (2, 3, 4):        # unsynchronised tag: no frame map, send it whole
        R.append((0, min(end, LIMIT)))
        return end
    tag = rd(f, 0, min(end, LIMIT))
    pos = 10
    if flags & 0x40:                                  # extended header
        pos += (ss(tag[10:14]) if ver == 4 else 4 + struct.unpack(">I", tag[10:14])[0])
    R.append((0, pos))
    hl = 6 if ver == 2 else 10
    while pos + hl <= len(tag):
        fid = tag[pos:pos + (3 if ver == 2 else 4)]
        if not fid.strip(b"\0"):
            break                                     # padding
        if ver == 2:
            n = int.from_bytes(tag[pos + 3:pos + 6], "big")
        elif ver == 4:
            n = ss(tag[pos + 4:pos + 8])
        else:
            n = struct.unpack(">I", tag[pos + 4:pos + 8])[0]
        body = pos + hl
        if fid in (b"APIC", b"PIC"):
            d = tag[body:body + n]
            enc = d[0:1]
            if ver == 2:
                i = 4
            else:
                i = d.find(b"\0", 1) + 1
            ptype = d[i:i + 1]
            i += 1
            if enc in (b"\x01", b"\x02"):            # UTF-16 description: ends with \0\0 on an even byte
                j = i
                while j + 1 < len(d) and d[j:j + 2] != b"\0\0":
                    j += 2
                i = j + 2
            else:
                i = d.find(b"\0", i) + 1
            R.append((pos, hl + i))
            if n - i > 0 and (not pics or ptype == b"\x03"):
                pics[:] = [(body + i, n - i)]
        else:
            R.append((pos, hl + n))
        pos = body + n
    return end

def flac(f, start, size, R, pics):
    R.append((start, 4))
    pos = start + 4
    while pos + 4 <= size:
        h = rd(f, pos, 4)
        last, typ, n = h[0] & 0x80, h[0] & 0x7F, int.from_bytes(h[1:4], "big")
        if typ == 6:                                  # PICTURE: everything but the image itself
            b = rd(f, pos + 4, min(n, 4096))
            ml = struct.unpack(">I", b[4:8])[0]
            dl = struct.unpack(">I", b[8 + ml:12 + ml])[0]
            hdr = 12 + ml + dl + 16 + 4
            R.append((pos, 4 + hdr))
            if not pics or b[0:4] == b"\0\0\0\x03":
                pics[:] = [(pos + 4 + hdr, n - hdr)]
        elif typ in (1, 3):                           # padding, seek table: not needed
            R.append((pos, 4))
        else:
            R.append((pos, 4 + min(n, LIMIT)))
        pos += 4 + n
        if last:
            break

CONTAINERS = (b"moov", b"udta", b"ilst", b"trak", b"mdia", b"minf", b"stbl")

def mp4_walk(f, start, end, R, pics, inside_covr=False):
    pos = start
    while pos + 8 <= end:
        h = rd(f, pos, 16)
        n, typ = struct.unpack(">I4s", h[:8])
        hl = 8
        if n == 1:
            n, hl = struct.unpack(">Q", h[8:16])[0], 16
        elif n == 0:
            n = end - pos
        if n < hl:
            break
        if typ in CONTAINERS or typ == b"covr":
            R.append((pos, hl))
            mp4_walk(f, pos + hl, pos + n, R, pics, typ == b"covr")
        elif typ == b"meta":
            R.append((pos, hl + 4))
            mp4_walk(f, pos + hl + 4, pos + n, R, pics)
        elif typ == b"data" and inside_covr:
            R.append((pos, hl + 8))
            if not pics:
                pics[:] = [(pos + hl + 8, n - hl - 8)]
        else:
            R.append((pos, min(n, LIMIT)))
        pos += n

def mp4(f, size, R, pics):
    pos = 0
    while pos + 8 <= size:
        h = rd(f, pos, 16)
        n, typ = struct.unpack(">I4s", h[:8])
        hl = 8
        if n == 1:
            n, hl = struct.unpack(">Q", h[8:16])[0], 16
        elif n == 0:
            n = size - pos
        if n < hl:
            break
        if typ == b"moov":
            R.append((pos, hl))
            mp4_walk(f, pos + hl, pos + n, R, pics)
        elif typ != b"mdat":
            R.append((pos, min(n, 65536)))
        else:
            R.append((pos, hl))
        pos += n

def ranges(f, size):
    R, pics = [], []
    head = rd(f, 0, 16)
    if head[:3] == b"ID3":
        end = id3(f, size, R, pics)
        if rd(f, end, 4) == b"fLaC":
            flac(f, end, size, R, pics)
        else:
            R.append((end, 32768))                    # the first audio frames: the length is worked out there
            R.append((max(0, size - 4096), 4096))     # ID3v1 / APE at the end
    elif head[:4] == b"fLaC":
        flac(f, 0, size, R, pics)
    elif head[4:8] == b"ftyp":
        mp4(f, size, R, pics)
    elif head[:4] == b"OggS":
        R.append((0, 65536)); R.append((max(0, size - 66000), 66000))   # (a page is at most ~65 kB)
    else:
        R.append((0, 65536)); R.append((max(0, size - 16384), 16384))
    merged = []
    for o, n in sorted((o, min(n, size - o)) for o, n in R if o < size and n > 0):
        if merged and o <= merged[-1][0] + merged[-1][1] + 512:
            lo, ln = merged[-1]
            merged[-1] = (lo, max(ln, o + n - lo))
        else:
            merged.append((o, n))
    return merged, pics

for line in sys.stdin.buffer:
    p = line.rstrip(b"\n")
    try:
        size = os.path.getsize(p)
        f = open(p, "rb")
    except OSError:
        out.write(b"#HF -1\n#E\n")
        continue
    with f:
        try:
            R, pics = ranges(f, size)
        except Exception:
            R, pics = [(0, min(size, 262144))], []
            if size > 262144:
                R.append((size - 65536, 65536))
        out.write(("#HF %d\n" % size).encode())
        for o, n in pics[:1]:
            out.write(("#P %d %d\n" % (o, n)).encode())
        for o, n in R:
            out.write(("#R %d %d\n" % (o, n)).encode())
            out.write(rd(f, o, n).ljust(n, b"\0"))
        out.write(b"#E\n")
    out.flush()
'''
