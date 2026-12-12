#!/usr/bin/env python3
"""
Decode PaperPort 8-12 (.max / ViGFk) scans to PNG/JPEG — Python reference decoder.

Sibling to `vigb_max2pdf.py` (PaperPort 2 / ViGBe). ViGFk is a different
container generation (VZ chunks, tiled picture chunks) and cannot be read
by the ViGBe decoder; see docs/format-vigfk.md for the full specification
reverse-engineered and validated here.

Structure (per VZ picture chunk):
  base = chunk_start+32: width@+10, height@+12, dpiX@+14, dpiY@+16, bpp@+20, nblocks@+34
  block directory at base+36: [offset_from_base u32, size u32] * nblocks
  tile-directory block: u16@+0==14, tile_w@+4, tile_h@+6, tiles_per_row@+8, tiles_per_col@+10,
                        header@+12 (== tiles_per_block), then 10-byte tile records
                        [u16 header_len, u32 total_len, u16, u16]
  tile data starts at next block start; each tile record: [u16 idx][u8 type 'C'/'D'][u8 0][data]
    - bpp==1 (bilevel): 'C' -> coded (2-bit-mode lines + CCITT T.6), 'D' -> stored raw bitmap
                       tile width px = 8*tile_w_bytes, tile height = tile_h lines
    - jpeg: JPEG data at record+header_len
    - planes (bpp24/8, non-JPEG): 'C' -> zlib plane, 'D' -> stored plane (tile_w*tile_h bytes)

Provenance: clean-room implementation from the format documented in
docs/format-vigfk.md, validated bit-perfectly against 333 pages from 79
real ViGFk files and a 60-file sample (1,235 pages) from a second archive.
The container/tile layout was cross-checked against the behaviour of the
Innerscene PaperPort viewer's parser; CCITT T.4/T.6 tables are facts from
the public ITU-T Recommendations and TIFF 6.0 specification (same source
as vigb_max2pdf.py). No bytes from any PaperPort binary are included.

Licensed MIT OR Apache-2.0 (matches the Rust crate).

Requires Pillow. Usage:
    python vigfk_max2png.py scan.max [scan2.max ...] [-o out_dir]
Bilevel pages are written as PNG (lossless, DPI embedded); JPEG pages as
JPEG q92 (DPI embedded). Exit status is non-zero if any file fails to parse.
"""
import struct, io, zlib
from PIL import Image

# ---- CCITT T.4/T.6 tables (standard, same as vigb python reference) ----
WHITE_TERM = [
    (8,0x35),(6,0x07),(4,0x07),(4,0x08),(4,0x0B),(4,0x0C),(4,0x0E),(4,0x0F),(5,0x13),(5,0x14),(5,0x07),(5,0x08),(6,0x08),(6,0x03),(6,0x34),(6,0x35),(6,0x2A),(6,0x2B),(7,0x27),(7,0x0C),(7,0x08),(7,0x17),(7,0x03),(7,0x04),(7,0x28),(7,0x2B),(7,0x13),(7,0x24),(7,0x18),(8,0x02),(8,0x03),(8,0x1A),(8,0x1B),(8,0x12),(8,0x13),(8,0x14),(8,0x15),(8,0x16),(8,0x17),(8,0x28),(8,0x29),(8,0x2A),(8,0x2B),(8,0x2C),(8,0x2D),(8,0x04),(8,0x05),(8,0x0A),(8,0x0B),(8,0x52),(8,0x53),(8,0x54),(8,0x55),(8,0x24),(8,0x25),(8,0x58),(8,0x59),(8,0x5A),(8,0x5B),(8,0x4A),(8,0x4B),(8,0x32),(8,0x33),(8,0x34)]
WHITE_MAKEUP = [
    (5,0x1B),(5,0x12),(6,0x17),(7,0x37),(8,0x36),(8,0x37),(8,0x64),(8,0x65),(8,0x68),(8,0x67),(9,0xCC),(9,0xCD),(9,0xD2),(9,0xD3),(9,0xD4),(9,0xD5),(9,0xD6),(9,0xD7),(9,0xD8),(9,0xD9),(9,0xDA),(9,0xDB),(9,0x98),(9,0x99),(9,0x9A),(6,0x18),(9,0x9B),
    (11,0x08),(11,0x0C),(11,0x0D),(12,0x12),(12,0x13),(12,0x14),(12,0x15),(12,0x16),(12,0x17),(12,0x1C),(12,0x1D),(12,0x1E),(12,0x1F)]
BLACK_TERM = [
    (10,0x37),(3,0x02),(2,0x03),(2,0x02),(3,0x03),(4,0x03),(4,0x02),(5,0x03),(6,0x05),(6,0x04),(7,0x04),(7,0x05),(7,0x07),(8,0x04),(8,0x07),(9,0x18),(10,0x17),(10,0x18),(10,0x08),(11,0x67),(11,0x68),(11,0x6C),(11,0x37),(11,0x28),(11,0x17),(11,0x18),(12,0xCA),(12,0xCB),(12,0xCC),(12,0xCD),(12,0x68),(12,0x69),(12,0x6A),(12,0x6B),(12,0xD2),(12,0xD3),(12,0xD4),(12,0xD5),(12,0xD6),(12,0xD7),(12,0x6C),(12,0x6D),(12,0xDA),(12,0xDB),(12,0x54),(12,0x55),(12,0x56),(12,0x57),(12,0x64),(12,0x65),(12,0x52),(12,0x53),(12,0x24),(12,0x37),(12,0x38),(12,0x27),(12,0x28),(12,0x58),(12,0x59),(12,0x2B),(12,0x2C),(12,0x5A),(12,0x66),(12,0x67)]
BLACK_MAKEUP = [
    (10,0x0F),(12,0xC8),(12,0xC9),(12,0x5B),(12,0x33),(12,0x34),(12,0x35),(13,0x6C),(13,0x6D),(13,0x4A),(13,0x4B),(13,0x4C),(13,0x4D),(13,0x72),(13,0x73),(13,0x74),(13,0x75),(13,0x76),(13,0x77),(13,0x52),(13,0x53),(13,0x54),(13,0x55),(13,0x5A),(13,0x5B),(13,0x64),(13,0x65),
    (11,0x08),(11,0x0C),(11,0x0D),(12,0x12),(12,0x13),(12,0x14),(12,0x15),(12,0x16),(12,0x17),(12,0x1C),(12,0x1D),(12,0x1E),(12,0x1F)]
# 2D modes: entries (payload_index, code_len, code) as in JS u table
TWO_D_U = [[3,1,1],[4,3,3],[2,3,2],[7,3,1],[8,4,1],[5,6,3],[1,6,2],[6,7,3],[0,7,2]]

def build_lookup(entries):
    # entries: list of (payload, code_len, code); table indexed by peek13/peek7
    bits = 13
    table = [0]*(1<<bits)  # (payload<<8)|len, 0 = invalid
    for payload, length, code in entries:
        shift = bits-length
        base = code<<shift
        for i in range(1<<shift):
            table[base|i] = (payload<<8)|length
    return table

def build_mode_table():
    table = [0]*(1<<7)
    for payload, length, code in TWO_D_U:
        shift = 7-length; base = code<<shift
        for i in range(1<<shift):
            table[base|i] = (payload<<8)|length
    return table

def build_run_table(term, makeup):
    entries = [(i, L, c) for i, (L, c) in enumerate(term)]
    for i, (L, c) in enumerate(makeup, start=1):
        entries.append((i*64, L, c))
    return build_lookup(entries)

WHITE_TABLE = build_run_table(WHITE_TERM, WHITE_MAKEUP)
BLACK_TABLE = build_run_table(BLACK_TERM, BLACK_MAKEUP)
MODE_TABLE = build_mode_table()

class BilevelError(Exception): pass

def decode_bilevel_tile(data, width_px, height_lines):
    """Decode one coded bilevel tile. width_px must be multiple of 8.
    Returns bytearray of packed bits (1=black), width_px//8 bytes per line."""
    if width_px <= 0 or width_px % 8 != 0 or height_lines <= 0:
        raise BilevelError("bad tile size")
    h = width_px >> 3
    m = bytearray(h * height_lines)
    total_bits = 8 * len(data)
    pos = 0  # bit position
    def peek(bits):
        byte_idx = pos >> 3; shift = pos & 7
        n = 0
        for k in range(4):
            n = (n << 8) | (data[byte_idx+k] if byte_idx+k < len(data) else 0)
        return ((n << shift) & 0xFFFFFFFF) >> (32-bits) & ((1<<bits)-1) if bits < 32 else (n << shift) & 0xFFFFFFFF
    def read(bits):
        nonlocal pos
        v = peek(bits); pos += bits; return v
    def align():
        nonlocal pos
        pos = (pos + 7) & ~7
    # reference (v) and current (x) change lists, width+8 entries
    v = [0]*(width_px+8); x = [0]*(width_px+8); k = 0
    def set_sentinel(arr, idx):
        arr[idx] = arr[idx+1] = arr[idx+2] = width_px
    set_sentinel(v, 0)
    def read_run(colour):
        tab = BLACK_TABLE if colour else WHITE_TABLE
        run = 0
        for _ in range(32):
            entry = tab[peek(13)]
            clen = entry & 0xFF
            if not clen: raise BilevelError("bad run code")
            nonlocal_pos_inc(clen)
            run += entry >> 8
            if (entry >> 8) < 64:
                return run
        raise BilevelError("run too long")
    # python closure for pos increment inside read_run
    def nonlocal_pos_inc(nbits):
        nonlocal pos; pos += nbits
    A = 0
    while A < height_lines:
        if pos > total_bits: raise BilevelError("tile data ends early")
        mode = read(2); r = 0
        if mode == 3:
            e = read(6)
            if not e: raise BilevelError("empty blank run")
            A += e; k = 0; set_sentinel(v, 0)
            continue
        if mode == 0:
            align()
            nb = pos >> 3
            if nb + h > len(data): raise BilevelError("stored line ends early")
            m[A*h:(A+1)*h] = data[nb:nb+h]
            nonlocal_pos_inc(8*h)
            colour = 0
            for a in range(width_px):
                bit = (data[nb + (a>>3)] >> (7-(a&7))) & 1
                if bit != colour:
                    x[r] = a; r += 1; colour = bit
        elif mode == 1:
            align()
            e = -1
            while True:
                if pos + 16 > total_bits: raise BilevelError("change list ends early")
                val = read(16)
                if val >= width_px: break
                if val <= e or r >= width_px: raise BilevelError("change list out of order")
                x[r] = e = val; r += 1
        elif mode == 2:
            e = -1; col = 0; i = 0
            a_iter = 0
            while e < width_px:
                if a_iter > 2*width_px+8 or pos > total_bits: raise BilevelError("line does not end")
                a_iter += 1
                while i > 0 and v[i-1] > e: i -= 1
                while i < k and v[i] <= e: i += 1
                if (i & 1) != col: i += 1
                o = v[i]; l = v[i+1]
                s = MODE_TABLE[peek(7)]; clen = s & 0xFF
                if not clen: raise BilevelError("bad mode code")
                nonlocal_pos_inc(clen)
                u = s >> 8
                if u == 8:  # Pass
                    e = l
                elif u == 7:  # Horizontal
                    a1 = e + read_run(col); a2 = a1 + read_run(1-col)
                    if a1 < 0 or a2 < a1: raise BilevelError("bad runs")
                    if r+2 > width_px+4: raise BilevelError("too many changes")
                    x[r] = min(a1, width_px); x[r+1] = min(a2, width_px); r += 2; e = a2
                else:
                    a1 = o + u - 3
                    if a1 < 0 or a1 < e or a1 > width_px: raise BilevelError("bad vertical mode")
                    if r+1 > width_px+4: raise BilevelError("too many changes")
                    x[r] = a1; r += 1; e = a1
                    if a1 < width_px: col ^= 1
            while r > 0 and x[r-1] >= width_px: r -= 1
        # common tail for modes 0,1,2: fill black runs if mode != 0
        if mode != 0:
            base = A*h
            for n in range(0, r, 2):
                start = x[n]; end = x[n+1] if n+1 < r else width_px
                for t in range(start, end):
                    m[base + (t>>3)] |= (128 >> (7 & t))
        set_sentinel(x, r)
        v, x = x, v; k = r; A += 1
    return bytes(m)

def u16(d, o): return struct.unpack_from('<H', d, o)[0]
def u32(d, o): return struct.unpack_from('<I', d, o)[0]

def find_vz_chain(data):
    first = -1
    for n in range(6, min(len(data), 4096)-5):
        if data[n] == 86 and data[n+1] == 90:
            ln = u32(data, n+2)
            if ln >= 8 and n+ln <= len(data):
                first = n; break
    chunks = []
    if first < 0: return chunks
    r = first
    while r >= 0 and r+6 <= len(data) and data[r] == 86 and data[r+1] == 90 and len(chunks) < 100000:
        ln = u32(data, r+2)
        if ln < 8 or r+ln > len(data):
            chunks.append((r, len(data))); break
        chunks.append((r, r+ln)); r += ln
    return chunks

def parse_picture_chunk(data, start, end):
    base = start + 32
    if base + 36 > end: return None
    width = u16(data, base+10); height = u16(data, base+12)
    dpiX = u16(data, base+14); dpiY = u16(data, base+16)
    bpp = u16(data, base+20); nblocks = u16(data, base+34)
    if not (width > 0 and height > 0): return None
    if bpp not in (1,2,4,8,16,24,32): return None
    if not (1 <= nblocks <= 64): return None
    if base + 36 + 8*nblocks > end: return None
    blocks = []
    for r in range(nblocks):
        off = u32(data, base+36+8*r); sz = u32(data, base+40+8*r)
        bs = base + off
        if bs > end: return None
        blocks.append((bs, min(end, bs+sz)))
    return {"start": start, "end": end, "base": base, "width": width, "height": height,
            "dpiX": dpiX, "dpiY": dpiY, "bpp": bpp, "blocks": blocks}

def parse_tile_directory(data, page):
    """Return (encoding, tile_w_px, tile_h, tiles) or None / 'foreign'.
    tiles: list of dicts with x,y, kind ('jpeg'|'bilevel_coded'|'bilevel_stored'|'plane_zlib'|'plane_stored'), data, plane_index"""
    base = page["base"]; bpp = page["bpp"]
    for bi, (bs, be) in enumerate(page["blocks"]):
        if bs + 14 > len(data) or u16(data, bs) != 14: continue
        l = u16(data, bs+4); s = u16(data, bs+6); c = u16(data, bs+8); u = u16(data, bs+10)
        if not (l>0 and s>0 and c>0 and u>0): continue
        f = c*u; dcount = (be-bs-14)//10
        if dcount == 3*f and bpp == 24:
            count = 3*f
        else:
            if u16(data, bs+12) != f and dcount != f: continue
            count = f
        if bs + 14 + 10*count > len(data): continue
        bplanes = 3 if bpp==24 else (1 if bpp==8 else 0)
        w = count // f if f else 0
        is_bilevel = (bpp == 1 and w == 1)
        tile_w_px = 8*l if is_bilevel else l
        # tile data starts at next block start, or after directory if last block
        x = page["blocks"][bi+1][0] if bi+1 < len(page["blocks"]) else bs+14+10*count
        tiles = []; encoding = None; ok = True
        planes_by_index = {}
        for t in range(count):
            entry = bs+14+10*t
            hdr_len = u16(data, entry); total_len = u32(data, entry+2)
            if total_len <= hdr_len or total_len <= 4 or x+total_len > len(data):
                break
            M = t % f; S = t // f; Acol = M % c; Crow = M // c
            typ = data[x+2]
            kind = None; payload = None
            if is_bilevel and typ in (67, 68):
                kind = "bilevel_coded" if typ == 67 else "bilevel_stored"
                payload = data[x+4:x+total_len]
            elif w == 1 and data[x+hdr_len:x+hdr_len+3] == b'\xff\xd8\xff':
                kind = "jpeg"; payload = data[x+hdr_len:x+total_len]
            elif bplanes == w and typ == 67 and is_zlib(data[x+4:x+min(total_len, x+6)]):
                kind = "plane_zlib"; payload = data[x+4:x+total_len]
            elif bplanes == w and typ == 68 and total_len >= 4 + l*s:
                kind = "plane_stored"; payload = data[x+4:x+4+l*s]
            else:
                return "foreign"
            if encoding is None: encoding = kind_kind_group(kind)
            elif encoding != kind_kind_group(kind):
                return "foreign"
            if kind.startswith("plane"):
                if S == 0:
                    tile = {"x": Acol*l, "y": Crow*s, "planes": []}
                    tiles.append(tile); planes_by_index[M] = tile
                tile = planes_by_index.get(M)
                if tile is None or len(tile["planes"]) != S: return "foreign"
                tile["planes"].append((kind, payload))
            elif kind.startswith("bilevel"):
                tiles.append({"x": Acol*tile_w_px, "y": Crow*s, "kind": kind, "data": payload})
            else:
                tiles.append({"x": Acol*l, "y": Crow*s, "kind": kind, "data": payload})
            x += total_len
        if encoding == "plane_zlib" or (tiles and "planes" in tiles[0]):
            tiles = [t for t in tiles if len(t.get("planes", [])) == bplanes]
            if tiles:
                return ("planes", l, s, tiles)
            return None
        if tiles and encoding:
            return (encoding, tile_w_px, s, tiles)
    return None

def kind_kind_group(kind):
    return "bilevel" if kind.startswith("bilevel") else ("planes" if kind.startswith("plane") else kind)

def is_zlib(b):
    return len(b) >= 2 and (b[0] & 0x0F) == 8 and ((b[0]<<8 | b[1]) % 31) == 0

def render_page(data, page, parsed):
    encoding, tile_w, tile_h, tiles = parsed
    W, H = page["width"], page["height"]
    canvas = Image.new("RGB", (W, H), (255,255,255))
    failed = 0
    for t in tiles:
        x, y = t["x"], t["y"]
        if x >= W or y >= H: continue
        try:
            if t.get("kind") == "bilevel_coded":
                pw = min(tile_w, W-x); ph = min(tile_h, H-y)
                # JS renderer: decode at clipped/padded visible size
                decoded_w = (pw + 7) & ~7
                raw = decode_bilevel_tile(t["data"], decoded_w, ph)
                tile_img = Image.frombytes("1", (decoded_w, ph), raw)
                # PIL '1' convention: bit1=white; our raw bit1=black -> invert via point on L
                tile_img = tile_img.convert("L").point(lambda v: 0 if v else 255).convert("RGB")
                canvas.paste(tile_img.crop((0,0,pw,ph)), (x,y))
            elif t.get("kind") == "bilevel_stored":
                pw = min(tile_w, W-x); ph = min(tile_h, H-y)
                raw = t["data"].ljust((tile_w//8)*tile_h, b'\x00')
                tile_img = Image.frombytes("1", (tile_w, tile_h), raw).convert("L").point(lambda v: 0 if v else 255).convert("RGB")
                canvas.paste(tile_img.crop((0,0,pw,ph)), (x,y))
            elif t.get("kind") == "jpeg":
                im = Image.open(io.BytesIO(t["data"])); im.load()
                canvas.paste(im.convert("RGB").crop((0,0,min(im.width,W-x),min(im.height,H-y))), (x,y))
            elif "planes" in t:
                planes = []
                for kind, payload in t["planes"]:
                    if kind == "plane_stored":
                        planes.append(payload)
                    else:
                        try:
                            planes.append(zlib.decompress(payload))
                        except zlib.error:
                            planes.append(zlib.decompress(payload[2:], wbits=-15))
                if len(planes) == 1:
                    im = Image.frombytes("L", (tile_w, tile_h), planes[0][:tile_w*tile_h]).convert("RGB")
                else:
                    im = Image.merge("RGB", [Image.frombytes("L",(tile_w,tile_h),p[:tile_w*tile_h]) for p in planes[:3]])
                canvas.paste(im.crop((0,0,min(tile_w,W-x),min(tile_h,H-y))), (x,y))
            else:
                failed += 1
        except Exception:
            failed += 1
    return canvas, failed

def parse_max_bytes(data):
    pages = []
    for (start, end) in find_vz_chain(data):
        if end-start < 512: continue
        page = parse_picture_chunk(data, start, end)
        if page is None: continue
        if page["width"]*page["height"] > 80000000: continue
        parsed = parse_tile_directory(data, page)
        if parsed == "foreign" or parsed is None:
            continue
        pages.append((page, parsed))
    return pages


def main(argv=None):
    import argparse, os, sys
    ap = argparse.ArgumentParser(description='Convert PaperPort 8-12 (.max / ViGFk) files to PNG/JPEG.')
    ap.add_argument('inputs', nargs='+', help='one or more .max files')
    ap.add_argument('-o', '--output-dir', help='write pages into this directory '
                    '(default: alongside each input, in a <stem>/ folder)')
    args = ap.parse_args(argv)
    status = 0
    for path in args.inputs:
        data = open(path, 'rb').read()
        if data[:5] not in (b'ViGFk', b'ViGEm'):
            print(f"{path}: not a PaperPort 8-12 file (magic={data[:5]!r})", file=sys.stderr)
            status = 1; continue
        pages = parse_max_bytes(data)
        if not pages:
            print(f"{path}: no decodable picture chunks found", file=sys.stderr)
            status = 1; continue
        stem = os.path.splitext(os.path.basename(path))[0]
        outdir = os.path.join(args.output_dir, stem) if args.output_dir else os.path.join(os.path.dirname(os.path.abspath(path)), stem)
        os.makedirs(outdir, exist_ok=True)
        for pi, (page, parsed) in enumerate(pages, 1):
            canvas, failed = render_page(data, page, parsed)
            if parsed[0] == "bilevel":
                outp = os.path.join(outdir, f"page-{pi:03d}.png")
                canvas.convert("L").save(outp, dpi=(page["dpiX"] or 300, page["dpiY"] or 300))
            else:
                outp = os.path.join(outdir, f"page-{pi:03d}.jpg")
                canvas.save(outp, quality=92, dpi=(page["dpiX"] or 200, page["dpiY"] or 200))
            print(f"{path} p{pi}: {page['width']}x{page['height']} {parsed[0]} "
                  f"failed_tiles={failed} -> {outp}")
            if failed:
                status = 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
