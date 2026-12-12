# PaperPort `.max` (ViGFk) file format

Reverse-engineered specification for the PaperPort 8–12 generation
(magic `ViGFk`), including the earlier `ViGEm` (PaperPort 5–7) JPEG-tile
files, which use the same picture-chunk layout. Companion to
[`format.md`](format.md), which specifies the PaperPort 2 (`ViGBe`)
generation. Reference decoder: `../python-reference/vigfk_max2png.py`.

All integers are little-endian unless stated otherwise.

## 1. Container: VZ chunk chain

- Magic: `ViGFk\x1a` at offset 0.
- The body is a chain of `VZ` chunks. The first chunk is found by scanning
  the first 4096 bytes for `VZ` with a plausible length; each chunk header
  is `'VZ' + u32 total_length` at +2, and the next chunk begins at
  `chunk_start + length`.
- Non-picture chunks (file metadata, page-name strings such as
  `Scan10714, April 26, 2008`, and a 32-byte `VZ` trailer at EOF) are
  interleaved and carry no page image.
- One picture chunk per page, in document order. A file may mix encodings
  page-by-page (e.g. colour JPEG pages with an interleaved bilevel page).

## 2. Picture chunk descriptor (at chunk+32, call it `base`)

| Offset (chunk-rel) | Type | Field |
|---:|---|---|
| +0 | char[2] | `VZ` |
| +2 | u32 | total chunk length |
| +32 | u16[2] | `136, 136` |
| +36 | u16 | 1 |
| +38 | u16 | encoding class: 1 = bilevel, 3 = JPEG/colour |
| +40 | u16 | sub-type: 2 (bilevel) / 4 (colour) |
| +42 | u16 | page width (px) |
| +44 | u16 | page height (px) |
| +46 | u16 | DPI x |
| +48 | u16 | DPI y |
| +52 | u16 | bits per pixel: 1, 8 or 24 |
| +56 | u16[2] | preview width, preview height |
| +66 | u16 | block count (typically 5) |
| +68 | [u32,u32]×n | block directory: `[offset_from_base, size]` per block |

A chunk is a picture chunk iff width/height > 0, bpp ∈ {1,2,4,8,16,24,32},
1 ≤ nblocks ≤ 64, and the directory fits inside the chunk.

## 3. Blocks

Directory offsets are relative to `base`. Typical layout (5 blocks):

| Block | Contents |
|---|---|
| 0 | Grey palette / metadata (1052 bytes in samples) — skipped |
| 1 | Preview thumbnail data — skipped |
| 2 | Small metadata block (102 bytes) — skipped |
| 3 | **Tile directory** (below) |
| 4 | **Tile data** (below) |

## 4. Tile directory block

First u16 must be `14`. Then:

| Offset | Type | Field |
|---:|---|---|
| +0 | u16 | 14 |
| +2 | u16 | 0x9845 (tag) |
| +4 | u16 | tile width (px; **bytes** for bilevel) |
| +6 | u16 | tile height (px / lines) |
| +8 | u16 | tiles per row |
| +10 | u16 | tiles per column |
| +12 | u16 | tiles per block (= cols × rows) |
| +14 | records | 10-byte tile records: `[u16 header_len, u32 total_len, u16, u16]` |

Tile data starts at the next block's start. Tile *t* (0-based, directory
order) is at grid position `(t % cols, t / cols)`.

## 5. Tile records and payloads

Each tile record is `[u16 index][u8 type][u8 0][payload]`, total length
from its directory record; records are back-to-back in the tile-data block.
Type `'C'` (0x43) = coded/zlib, `'D'` (0x44) = stored.

- **JPEG tiles** (bpp 24/8): payload is a complete baseline JFIF JPEG
  starting at `record_start + header_len` (usually +4). Grey tiles are
  1-component, colour tiles 3-component. Edge tiles are cropped JPEGs
  (smaller width/height), not padded.
- **Planes** (bpp 24/8, non-JPEG): 3 planes × tiles (24bpp) or 1 plane
  (8bpp), plane-major order. `'C'` payloads are zlib streams; `'D'`
  payloads are stored raw `tile_w × tile_h` byte planes.
- **Bilevel** (bpp 1): `'C'` = coded (below), `'D'` = stored raw bitmap
  (`tile_w_bytes × tile_h`). Tile width in pixels is `8 × tile_w_bytes`.
  Edge tiles are encoded at their *clipped* size (visible width padded
  up to a byte multiple, visible height) — decode with those dimensions.

## 6. Bilevel coded tile codec (`'C'`)

Bitstream, MSB-first, one record per line, tile_height lines:

| 2-bit mode | Meaning |
|---:|---|
| 3 | Blank run: read 6-bit count *n* (1–63, 0 invalid); skip *n* white lines; reset reference to all-white |
| 0 | Stored line: align to byte boundary; copy `tile_w_bytes` raw bytes |
| 1 | Change-list line: align; read big-endian u16 transition positions until a value ≥ width; fill black runs between position pairs (0–1, 2–3, …) |
| 2 | CCITT T.6 (Group 4) compressed line: standard codes V0=`1`, VR1=`011`, VL1=`010`, VR2=`000011`, VL2=`000010`, VR3=`0000011`, VL3=`0000010`, H=`001` followed by T.4 white/black runs, Pass=`0001` |

T.6 reference handling: initial reference is all-white
(`[width, width, width]`, count 0); `a0` starts at −1; the reference
pointer advances consume-style (one entry per V code, plus the
b2-skip for VR1/VR2/VR3, +2 for Pass, walk-forward for H); after each
line the new change list becomes the reference (with three trailing
`width` sentinels); a blank run resets the reference to all-white.
Pixels are packed MSB-first, 1 = black, lines top-to-bottom.
Note the blank-run count is the literal 6-bit count here — unlike
ViGBe's byte marker, where it is count−1.

## 7. Validation

- 333 pages from 79 real ViGFk files (154 JPEG + 179 bilevel): every tile
  decodes, 0 failed tiles; page geometry/DPI from the descriptor matches
  the assembled rasters exactly.
- A random 60-file sample from a second 380-file ViGFk archive parses to
  1,235 pages (1,207 bilevel + 28 JPEG) with no failures.
- `ViGEm` (PaperPort 5–7) JPEG-tile files (4 samples) parse with the same
  picture-chunk layout and render correctly.
- Synthetic round-trip fixtures (stored/change-list/H-mode bilevel, stored
  bilevel, JPEG, colour planes, multi-page mixed) decode pixel-perfect;
  see `../python-reference/test_vigfk_synthetic.py`.

## 8. Known unknowns / not rendered

- Palette, preview-thumbnail and annotation blocks inside picture chunks
  are skipped (the preview is not needed for page fidelity).
- Files with `bits_per_pixel` other than 1/8/24, or tile encodings other
  than the above, are reported undecoded by the reference decoder's
  equivalent logic in other implementations; no such pages were observed
  in the validation corpora.
