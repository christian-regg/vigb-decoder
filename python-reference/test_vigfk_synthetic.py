#!/usr/bin/env python3
"""Synthetic ViGFk encoder + round-trip tests for vigfk_max2png.py.

Generates minimal .max files (bilevel coded/stored, JPEG tiles, colour
planes, multi-page) from scratch, decodes them with the decoder in this
directory, and asserts pixel-perfect round-trips. No real PaperPort files
are used, so these fixtures are freely redistributable.
Run: python test_vigfk_synthetic.py
"""
import io, os, struct, sys, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image, ImageDraw
import vigfk_max2png as dec

# ---------- T.4 run code tables (inverse of decoder tables) ----------
def _run_maps(term, makeup):
    term_map = {i: (c, L) for i, (L, c) in enumerate(term)}
    makeup_map = {(i+1)*64: (c, L) for i, (L, c) in enumerate(makeup)}
    return term_map, makeup_map
WHITE_TERM_MAP, WHITE_MAKEUP_MAP = _run_maps(dec.WHITE_TERM, dec.WHITE_MAKEUP)
BLACK_TERM_MAP, BLACK_MAKEUP_MAP = _run_maps(dec.BLACK_TERM, dec.BLACK_MAKEUP)

class BitWriter:
    def __init__(self):
        self.buf = bytearray(); self.pos = 0
    def write(self, value, nbits):
        for i in range(nbits-1, -1, -1):
            bit = (value >> i) & 1
            byte_idx = self.pos >> 3
            while byte_idx >= len(self.buf): self.buf.append(0)
            if bit: self.buf[byte_idx] |= (128 >> (self.pos & 7))
            self.pos += 1
    def align(self):
        while self.pos % 8: self.write(0, 1)
    def bytes(self):
        self.align(); return bytes(self.buf)

def write_run(bw, run, term_map, makeup_map):
    while run >= 64:
        m = min(run//64*64, max(makeup_map))
        code, ln = makeup_map[m]; bw.write(code, ln); run -= m
    code, ln = term_map[run]; bw.write(code, ln)

def encode_bilevel_tile_coded(rows_bits):
    """rows_bits: list of bytes objects (packed MSB, 1=black), all same length.
    Width in pixels = 8*len(row). Uses blank/stored/change-list/H-mode lines."""
    h = len(rows_bits); wpx = len(rows_bits[0])*8 if h else 0
    bw = BitWriter(); blank = 0
    def flush_blank():
        nonlocal blank
        while blank > 0:
            # ViGFk bilevel blank-run: 6-bit count is the literal line count
            # (1..63; 0 is invalid) -- unlike ViGBe's byte marker (count-1).
            n = min(blank, 63)
            bw.write(3, 2); bw.write(n, 6); blank -= n
    for y, row in enumerate(rows_bits):
        if not any(row):
            blank += 1; continue
        flush_blank()
        mode = y % 4
        # transitions: positions where bit differs from previous (start white)
        trans = []
        colour = 0
        for x in range(wpx):
            bit = (row[x>>3] >> (7-(x&7))) & 1
            if bit != colour:
                trans.append(x); colour = bit
        if mode == 0:
            bw.write(0, 2); bw.align()
            for b in row: bw.write(b, 8)
        elif mode == 1:
            bw.write(1, 2); bw.align()
            for t in trans: bw.write(t, 16)
            bw.write(wpx, 16)  # terminator >= width
        else:
            # T.6 H-mode line: pairs of (white run, black run) from a0=-1
            bw.write(2, 2)
            points = trans + [wpx]
            a0 = -1; idx = 0
            # segments alternate white, black, starting white
            while a0 < wpx:
                white_end = points[idx] if idx < len(points) else wpx
                white_run = white_end - a0
                bw.write(0b001, 3)  # H code
                write_run(bw, white_run, WHITE_TERM_MAP, WHITE_MAKEUP_MAP)
                if idx < len(trans):
                    black_end = points[idx+1]
                    black_run = black_end - white_end
                    idx += 2
                else:
                    black_run = 0; idx += 1
                write_run(bw, black_run, BLACK_TERM_MAP, BLACK_MAKEUP_MAP)
                a0 = white_end + black_run
                if white_run == 0 and black_run == 0: break
    flush_blank()
    return bw.bytes()

def vz_chunk(total_len):
    return b'VZ' + struct.pack('<I', total_len)

def build_picture_chunk(page):
    """page: dict(width,height,dpi,bpp,enc_class,subtype,tile_w,tile_h,cols,rows,
                 tiles=[(type_byte,payload),...] in directory order)"""
    tiles = page["tiles"]; ntiles = len(tiles)
    tile_dir = struct.pack('<7H', 14, 0x9845, page["tile_w"], page["tile_h"],
                           page["cols"], page["rows"], ntiles)
    for (typ, payload) in tiles:
        tile_dir += struct.pack('<H I H H', 4, 4+len(payload), 0, 0)
    tile_data = bytearray()
    for i, (typ, payload) in enumerate(tiles):
        tile_data += struct.pack('<H', i) + bytes([typ, 0]) + payload
    # blocks: 0 palette(1052), 1 preview(2640 zeros), 2 tiny(102), 3 tile_dir, 4 tile_data
    blocks = [struct.pack('<I', 1052) + bytes(1052-4),
              bytes(2640),
              struct.pack('<I', 102) + bytes(102-4),
              tile_dir, bytes(tile_data)]
    offsets = []; off = 136
    # block offsets are from base (=chunk+32); first block at base+136?
    # Real files: block0 offset=136 from base. Directory ends at base+68+8*5=base+108,
    # then padding to 136.
    for b in blocks:
        offsets.append(off); off += len(b)
    total_len = 32 + offsets[-1] + len(blocks[-1])
    chunk = bytearray(total_len)
    chunk[0:2] = b'VZ'; struct.pack_into('<I', chunk, 2, total_len)
    struct.pack_into('<HH', chunk, 8, 1, 1)
    struct.pack_into('<HH', chunk, 20, 0, 2)
    struct.pack_into('<I', chunk, 24, 0x10000000)
    # Descriptor fields are at chunk-relative offsets (base = chunk+32 in parser terms):
    struct.pack_into('<HH', chunk, 32, 136, 136)
    struct.pack_into('<H', chunk, 36, 1)
    struct.pack_into('<H', chunk, 38, page["enc_class"])
    struct.pack_into('<H', chunk, 40, page["subtype"])
    struct.pack_into('<H', chunk, 42, page["width"])
    struct.pack_into('<H', chunk, 44, page["height"])
    struct.pack_into('<H', chunk, 46, page["dpi"])
    struct.pack_into('<H', chunk, 48, page["dpi"])
    struct.pack_into('<H', chunk, 52, page["bpp"])
    struct.pack_into('<HH', chunk, 56, 102, 129)  # preview dims (ignored by parser)
    struct.pack_into('<H', chunk, 66, 5)
    for i, (o, b) in enumerate(zip(offsets, blocks)):
        struct.pack_into('<II', chunk, 68+8*i, o, len(b))
        chunk[32+o:32+o+len(b)] = b
    return bytes(chunk)

def build_file(pages, path):
    out = bytearray(200)
    out[0:5] = b'ViGFk'; out[5] = 0x1a
    out += vz_chunk(64) + bytes(58)  # metadata chunk, len 64 total (6 hdr + 58)
    for page in pages:
        out += build_picture_chunk(page)
    out += vz_chunk(32) + bytes(26)  # trailer, len 32 total
    open(path, 'wb').write(bytes(out))

def pack_bits_row(bits):  # list of 0/1 -> bytes MSB first
    out = bytearray((len(bits)+7)//8)
    for x, b in enumerate(bits):
        if b: out[x>>3] |= (128 >> (x & 7))
    return bytes(out)

def tiles_for_bilevel(img_bits, tile_w_px, tile_h, coded=True):
    """img_bits: PIL '1' image (255=white). Returns (tiles, cols, rows, tile_w_bytes)"""
    W, H = img_bits.size
    cols = (W + tile_w_px - 1)//tile_w_px; rows = (H + tile_h - 1)//tile_h
    tile_w_bytes = tile_w_px//8
    tiles = []
    px = img_bits.convert("L").load()
    for r in range(rows):
        for c in range(cols):
            x0, y0 = c*tile_w_px, r*tile_h
            aw = min(tile_w_px, W-x0); ah = min(tile_h, H-y0)
            pw = (aw+7)//8*8  # decoder width for edge tiles (padded)
            rows_bits = []
            for yy in range(ah):
                row = []
                for xx in range(pw):
                    v = 1 if (xx < aw and px[x0+xx, y0+yy] < 128) else 0
                    row.append(v)
                rows_bits.append(pack_bits_row(row))
            if coded:
                payload = encode_bilevel_tile_coded(rows_bits)
                tiles.append((67, payload))  # 'C'
            else:
                payload = b''.join(rows_bits)
                # stored tiles in real files are full tile_w_bytes wide; pad
                payload = payload.ljust(tile_w_bytes*((ah+7)//8)*0 + tile_w_bytes*ah, b'\x00') if False else b''.join(
                    row.ljust(tile_w_bytes, b'\x00') for row in rows_bits)
                tiles.append((68, payload))  # 'D'
    return tiles, cols, rows, tile_w_bytes

def tiles_for_jpeg(img_rgb, tile_w, tile_h):
    W, H = img_rgb.size
    cols = (W+tile_w-1)//tile_w; rows = (H+tile_h-1)//tile_h; tiles = []
    for r in range(rows):
        for c in range(cols):
            tile = img_rgb.crop((c*tile_w, r*tile_h, min(W,(c+1)*tile_w), min(H,(r+1)*tile_h)))
            buf = io.BytesIO(); tile.save(buf, "JPEG", quality=95)
            tiles.append((67, buf.getvalue()))
    return tiles, cols, rows

def tiles_for_planes(img_rgb, tile_w, tile_h):
    """bpp24 planes: 3 planes x tiles, zlib ('C') payloads, full-size padded edge tiles."""
    W, H = img_rgb.size
    cols = (W+tile_w-1)//tile_w; rows = (H+tile_h-1)//tile_h
    planes = img_rgb.split(); tiles = []
    for plane in planes:
        for r in range(rows):
            for c in range(cols):
                tile = Image.new("L", (tile_w, tile_h), 0)
                crop = plane.crop((c*tile_w, r*tile_h, min(W,(c+1)*tile_w), min(H,(r+1)*tile_h)))
                tile.paste(crop, (0,0))
                tiles.append((67, zlib.compress(tile.tobytes())))
    # directory tile count f must satisfy count==3*f via header@+12==f check in parser:
    # parser uses u16@+12 as f when dcount==3*f too (see parse_tile_directory).
    return tiles, cols, rows

def test_roundtrip(name, pages_spec, expected):
    """pages_spec: list of page dicts for build_file; expected: list of PIL images."""
    import tempfile
    path = os.path.join(tempfile.mkdtemp(prefix="vigfk-test-"), f"{name}.max")
    build_file(pages_spec, path)
    data = open(path, 'rb').read()
    pages = dec.parse_max_bytes(data)
    assert len(pages) == len(expected), f"{name}: {len(pages)} pages != {len(expected)}"
    for i, ((pg, parsed), exp) in enumerate(zip(pages, expected), 1):
        canvas, failed = dec.render_page(data, pg, parsed)
        assert failed == 0, f"{name} p{i}: {failed} failed tiles"
        assert canvas.size == exp.size, f"{name} p{i}: size {canvas.size} != {exp.size}"
        if parsed[0] == "jpeg":
            # compare against assembling the same JPEG tiles (encoder side)
            same = canvas.convert("RGB").tobytes() == exp.convert("RGB").tobytes()
            assert same, f"{name} p{i}: jpeg pixels differ"
        elif parsed[0] == "planes":
            same = canvas.convert("RGB").tobytes() == exp.convert("RGB").tobytes()
            assert same, f"{name} p{i}: plane pixels differ"
        else:
            a = canvas.convert("L").point(lambda v: 0 if v < 128 else 255)
            b = exp.convert("L").point(lambda v: 0 if v < 128 else 255)
            assert a.tobytes() == b.tobytes(), f"{name} p{i}: bilevel pixels differ"
        print(f"OK {name} p{i} {exp.size} {parsed[0]}")

def main():
    # --- bilevel page 500x300, coded tiles 128x128 ---
    img = Image.new("1", (500, 300), 1)  # PIL '1': 1=white255? draw with L then threshold instead
    imgL = Image.new("L", (500, 300), 255)
    d = ImageDraw.Draw(imgL)
    d.rectangle([10, 10, 489, 289], outline=0, width=3)
    d.ellipse([100, 60, 300, 220], outline=0, width=5)
    d.line([50, 250, 450, 40], fill=0, width=4)
    for x in range(20, 480, 40): d.rectangle([x, 240, x+15, 275], fill=0)
    tiles, cols, rows, twb = tiles_for_bilevel(imgL, 128, 128, coded=True)
    page_bw = dict(width=500, height=300, dpi=300, bpp=1, enc_class=1, subtype=2,
                   tile_w=twb, tile_h=128, cols=cols, rows=rows, tiles=tiles)
    # --- bilevel stored page 256x128 ---
    img2 = Image.new("L", (256, 128), 255); d2 = ImageDraw.Draw(img2)
    d2.text((20, 40), "Stored", fill=0)
    d2.rectangle([150, 20, 240, 110], fill=0)
    tiles2, cols2, rows2, twb2 = tiles_for_bilevel(img2, 128, 128, coded=False)
    page_bw2 = dict(width=256, height=128, dpi=200, bpp=1, enc_class=1, subtype=2,
                    tile_w=twb2, tile_h=128, cols=cols2, rows=rows2, tiles=tiles2)
    # --- JPEG page 400x300, tiles 176 ---
    img3 = Image.new("RGB", (400, 300), (30, 90, 180)); d3 = ImageDraw.Draw(img3)
    d3.ellipse([50, 40, 350, 260], fill=(220, 180, 40))
    d3.rectangle([0, 260, 400, 300], fill=(40, 160, 60))
    tiles3, cols3, rows3 = tiles_for_jpeg(img3, 176, 176)
    page_jpg = dict(width=400, height=300, dpi=200, bpp=24, enc_class=3, subtype=4,
                    tile_w=176, tile_h=176, cols=cols3, rows=rows3, tiles=tiles3)
    # expected JPEG page = assemble same tile JPEGs
    exp3 = Image.new("RGB", (400, 300), (255,255,255))
    ti = 0
    for r in range(rows3):
        for c in range(cols3):
            timg = Image.open(io.BytesIO(tiles3[ti][1])); exp3.paste(timg, (c*176, r*176)); ti += 1
    # --- planes page 200x150, tiles 100x100, bpp24 ---
    img4 = Image.new("RGB", (200, 150), (10, 120, 200)); d4 = ImageDraw.Draw(img4)
    d4.rectangle([20, 20, 180, 130], fill=(200, 60, 90))
    tiles4, cols4, rows4 = tiles_for_planes(img4, 100, 100)
    page_pl = dict(width=200, height=150, dpi=150, bpp=24, enc_class=3, subtype=4,
                   tile_w=100, tile_h=100, cols=cols4, rows=rows4, tiles=tiles4)
    test_roundtrip("synthetic_bilevel", [page_bw], [imgL])
    test_roundtrip("synthetic_bilevel_stored", [page_bw2], [img2])
    test_roundtrip("synthetic_jpeg", [page_jpg], [exp3])
    test_roundtrip("synthetic_planes", [page_pl], [img4])
    test_roundtrip("synthetic_multi", [page_bw, page_jpg], [imgL, exp3])
    print("ALL SYNTHETIC ROUND-TRIP TESTS PASSED")

if __name__ == "__main__":
    main()
