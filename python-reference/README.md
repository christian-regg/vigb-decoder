# Python reference decoder

`vigb_max2pdf.py` — pure-Python decoder for PaperPort 2 (`.max`)
image scans. Sibling implementation to the Rust crate in this repo;
same algorithm, same canonical bit-perfect output.

## When to use this vs the Rust binary

| | Rust (`cargo install vigb-decoder`) | Python (`python vigb_max2pdf.py`) |
|---|---|---|
| Install | needs Rust toolchain (or pre-built binary) | needs Python 3 only |
| Speed | ~38 ms/page on 2464×3508 scans | ~150 ms/page (4× slower) |
| Distribution | crates.io + GitHub releases | this single file |
| Library use | `cargo add vigb-decoder` | `import vigb_max2pdf; pages = vigb_max2pdf.parse_max(...)` |

For most users the Rust binary is the path of least resistance. Use
the Python script if you can't install Rust, want to script the
decoder from existing Python code, or want to read the algorithm in a
high-level language.

## Usage

```
python vigb_max2pdf.py scan.max scan2.max -o out/
```

See `python vigb_max2pdf.py --help` for the full flag list. The CLI
flags match the Rust binary's `vigb-max2pdf`, except for two
Rust-only flags (`--stats` and `--max-pages` — see
[`docs/cli.md`](../docs/cli.md)).

## License + provenance

MIT OR Apache-2.0 (matches the Rust crate). The CCITT-T.6 lookup
tables embedded in this script were copied from `../src/ccitt.rs`,
which transcribed them clean-room from CCITT-T.6 (1988) + TIFF 6.0
(Aldus 1992) PDFs. No code or table values from `paperman`
(GPL-2-or-later) is used. See `../docs/provenance.md` for the full
clean-room separation notes.

## PaperPort 8–12 (ViGFk) decoder

`vigfk_max2png.py` — pure-Python decoder for PaperPort 8–12 (`.max` /
`ViGFk`, also reads `ViGEm` JPEG-tile files) image scans. Unlike
`vigb_max2pdf.py` (PaperPort 2 / `ViGBe`, `DL` chunks), ViGFk files are
`VZ`-chunk containers with tiled picture chunks (JPEG tiles, bilevel
tiles, or colour planes); see [`docs/format-vigfk.md`](../docs/format-vigfk.md).

```
python vigfk_max2png.py scan.max scan2.max -o out/
```

Bilevel pages are written as PNG and JPEG pages as JPEG (both with the
descriptor DPI embedded). Requires Pillow (for JPEG tile decoding).
`test_vigfk_synthetic.py` generates synthetic ViGFk fixtures (bilevel
coded/stored, JPEG, planes, multi-page) and round-trips them through
the decoder — run it to verify an installation:
`python test_vigfk_synthetic.py`.

Licensed MIT OR Apache-2.0 (matches the Rust crate).

## Excluded from `cargo publish`

`python-reference/` is listed in `Cargo.toml`'s `exclude` so this
script is visible in the GitHub repo but not part of the crate
uploaded to crates.io. Crate consumers don't pay the bytes cost.
