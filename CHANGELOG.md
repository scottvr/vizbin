# Changelog

All notable changes to vizbin are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.9.2] - 2026-12-29

### Added
- **`chunks --format kaitai`** -- writes the walked chunk tree as a Kaitai Struct `.ksy`
  skeleton: the container described in full, and one type per tag, ready to be filled in.
  It looks inside chunks at any depth unless `--depth` says otherwise.

## [0.9.1] - 2026-12-29

No code changes.

### Fixed
- **`LICENSE`** -- the MIT license the package has always declared is now included, in the
  repository and in the package.
- **README examples** -- show how to make the `archive.tar` they read.

### Added
- **Video case study** -- links to [ave2mp4](https://github.com/derp-project/ave2mp4), a finished
  converter for the same format.

### Removed
- **`archive.tar`** -- a sample file left in the repository.

## [0.9.0] - 2026-12-24

### Added
- **`diff --chunks`** -- compares two files made of tagged chunks chunk by chunk,
  nested ones included: which were added, removed or changed, and where in the payload.
  An inserted chunk is one addition, an edit repeated across chunks is listed once,
  and fields that change in chunk after chunk are summarised. `--json` for tooling.
- **Video case study** -- `docs/CASE-STUDY-VIDEO.md` works out Avigilon's `.ave` camera exports,
  with a synthetic export generator and a small reader in `examples/camera-export/`.
- **`filetype`** -- `vizbin filetype FILE` says what a file is, and what each kind of chunk
  inside it holds. It tests structure itself (chunk chains, protobuf, zlib/gzip, H.264/H.265,
  text) and, if installed, asks the system's `file` command about signatures.
- **`protobuf`** -- `vizbin protobuf FILE --offset X` reads a protobuf message without its
  schema: fields grouped by path, each with a guessed type, its count, values and offset.
  `--field PATH` also reads a list of integers as zigzag and as running totals. `--json`.
- **CRC-32C in `checksum`** -- the Castagnoli CRC, in its standard form (`crc32c`) and
  the plain zero-start form some formats store (`crc32c-zero`).

## [0.8.1] - 2026-12-24

### Added
- **`inflate` searches whole files** -- without `--offset`, `vizbin inflate FILE`
  lists every zlib, gzip and raw deflate stream it can defend: where each starts
  and ends, its size before and after, and its first bytes. `--format zlib` or
  `gzip` narrows the search and speeds it up.

## [0.8.0] - 2026-12-23

### Added
- **`strides`** -- maps where in a file the record stride starts, shifts or
  changes. A variable-length string or embedded blob knocks later records out of
  step; `vizbin strides FILE` finds each stretch of fixed-size records, says when
  one is an earlier layout again (and by how much it slipped), and prints the
  `infer` command to read it. `--json` for tooling.
- **Float arrays in `profile`** -- regions of IEEE-754 floats are named by type and
  byte order (`float32le`, `float32be`, `float64le`, `float64be`) instead of
  passing for code or compressed data, with the offset of the first whole value
  (`first_value` in the JSON).

### Fixed
- **`infer` stride on zero-heavy records** -- lags are now scored against what
  chance alone predicts, so mostly-zero records no longer settle on a nearby
  wrong stride (38 for 40-byte records, say). The record stride in `profile`
  benefits too.

## [0.7.1] - 2026-12-23

### Added
- **GUID-tagged and nested chunks** -- `vizbin chunks` now also tries Wave64-style
  layouts (16-byte GUID tags, 64-bit lengths that count the header, 8-byte
  alignment) and walks chains inside chunks, after an optional form ID, so
  container formats list as a tree (`0`, `0.1`, `0.1.3`, ...). New options:
  `--tag 4|16`, `--depth N`; `--len` gains `u64le`/`u64be` and `--align` gains
  `8`. A lone container whose children break off reports how far they got, and
  an empty container shows its form ID.

### Fixed
- **`infer` could hang** -- a lone record column of printable but non-text values
  (common in arrays of floats) sent it into an endless loop that also used more
  and more memory.

## [0.7.0] - 2026-12-22

### Added
- **Typed value readout** -- `inspect FILE --offset X --as u32,f32` reads the
  bytes at an offset as integers and floats (u8 to u64, i8 to i64, f32, f64) in
  both byte orders, like a hex editor's data inspector; bare `--as` shows every
  type and `--endian le|be` narrows it. With `--stride N [--count K]` it reads
  the same field down successive records as a table, and with `--record` the
  types are read as consecutive fields of each record. `aN` reads N bytes as
  text (tags, fixed-width names). `-w` is no longer required when using `--as`.
- **`find`** -- `vizbin find FILE PATTERN...` lists every offset where each
  pattern occurs (`--hex` for byte patterns, `--max` to cap the list).
- **16-bit sample modes** -- `-m s16le` / `-m s16be` render one signed 16-bit
  sample per pixel (-32768 black, 0 mid-gray, 32767 white), so raw audio and other
  sampled waveforms show up as smooth signal instead of byte noise. `inspect`
  reads out the sample value.
- **`profile` spots sampled signals** -- high-entropy regions whose two byte
  lanes behave like 16-bit samples (one smooth, one noisy) are labelled
  `pcm16le` / `pcm16be` instead of `code` or `compressed`.
- **`inflate`** -- `vizbin inflate FILE --offset X` tests whether a zlib, gzip
  or raw deflate stream starts at an offset: where it ends, what it inflates to,
  whether its checksum agrees, and whether its data was actually compressed.
  `-o` writes the inflated bytes for further study.
- **`checksum`** -- `vizbin checksum FILE --at X` tests whether the value at an
  offset is a CRC-32, Adler-32, CRC-16, Fletcher-16, sum or XOR of the ranges
  such a field usually covers (plus `--range START:END`), in either byte order,
  plain or inverted.
- **UTF-16 text in `--as`** -- `wN` reads N bytes as UTF-16 text in the chosen
  byte order, alongside `aN` for single-byte text. `--hex` shows the integers in hex.
- **`dump`** -- `vizbin dump FILE --offset X --length N` prints a classic hex
  dump (offset, bytes, ASCII gloss); `-o` saves the byte range to a file instead.
- **PNG output** -- name an output `.png` (or `render --format png`) in `render`,
  `sweep`, `contact` or `diff` for a standard, compact PNG, written with the
  standard library's zlib.
- **Worked case study** -- `docs/CASE-STUDY.md` reverse-engineers a fictional
  retired sequencer's project format from start to finish with vizbin, with the
  file generator (`examples/case-study/make_corpus.py`) as the answer key and a
  finished reader (`examples/case-study/orrery.py`) that exports MIDI and WAV.

- **`chunks`** -- `vizbin chunks FILE --offset X` tests whether a chain of
  tagged chunks starts at an offset: it tries tag-first and length-first
  layouts, 16- and 32-bit lengths in either byte order, padding and per-chunk
  trailers, then lists the longest chain it finds and why it ends. Works on
  RIFF/WAV, AIFF/IFF, PNG and home-grown formats alike.

### Changed
- **`infer` no longer calls small numbers "strings".** Narrow runs of printable
  bytes (under 4 columns) count as text only when letters, digits and spaces
  dominate; values that merely land in the printable range (MIDI pitch and
  velocity, small counts) are reported as separate one-byte fields, and no
  longer get swallowed into a neighbouring counter.
- **`diff` re-syncs after shifts of any size.** It used to cut both files into
  blocks at fixed offsets, so an insertion that wasn't a multiple of the block
  size marked everything after it as changed. It now anchors on runs unique to
  the first file, extends them to the full shared stretch and diffs the gaps
  again, so every shift is re-synced and region edges are exact to the byte.
  `--block` now sets the anchor length (8 to 64). After 8 MiB in a row with
  nothing in common, the search stops and reports the rest as one change, which
  keeps unrelated files fast.

### Removed
- **Python 3.9 and 3.10 support** (end of life since October 2025 and October
  2026). `requires-python` is now `>=3.11`, and CI tests 3.11 through 3.14;
  GitHub's Ubuntu 26.04 runners no longer provide 3.9. Users on 3.9 or 3.10 can
  stay on vizbin 0.6.0.

## [0.6.0] - 2026-08-24

### Added
- **SVG image output** — name an output `-o *.svg` (or pass `render --format svg`)
  to emit a crisp, scalable SVG of run-length-encoded colour rectangles instead of
  a BMP. Vector + `shape-rendering="crispEdges"` means razor-sharp pixels at any
  zoom (no upscaling blur), and it renders natively in browsers / Markdown. Sized
  by colour transitions rather than pixel count: compact for structured renders,
  larger for high-entropy noise (keep BMP for those). Supported by `render` (all
  paths: `-m`, `-t`/`--pipe`, `--rgb`), `contact`, and `diff`. New `canvas.to_svg`.

### Fixed
- `render --term` / `diff --term` now fall back to the **256-colour** palette on
  terminals without 24-bit colour (macOS Terminal.app; kitty and others when
  `$COLORTERM` isn't exported). The old code always emitted 24-bit `38;2;r;g;b`,
  which those terminals misparse — the background never sets (only the top half
  of each cell shows) and colour bytes leak in as text attributes (a byte of
  value 5 turns on blink). Depth is auto-detected from `$COLORTERM` and
  overridable with `--color {auto,truecolor,256}`. New `canvas.rgb_to_256`.
- `animate` GIFs now pad every frame to a uniform canvas size. A width sweep
  produces frames of differing sizes, and many viewers (kitty, some image apps)
  refuse to *animate* a GIF whose frames vary in size — they show the first frame
  and stop. Uniform frames animate everywhere. (The loop flag was already correct.)

### Docs
- Regenerated the gallery images crisp — rendered to SVG, then rasterized to small
  PNGs (via the new SVG output), so they're sharp instead of upscale-blurry.
- Refreshed `scripts/demo.sh` to tour every feature (SVG output, a colourful
  `--term` showcase, `diff --term`). It echoes each command as you'd type it and
  pauses for a keypress between steps — reads like a real session, good to record
  as a terminal demo (`NOPAUSE=1` to skip; pauses auto-skip when not a terminal).

## [0.5.2] - 2026-08-24

### Fixed
- `infer`: when the byte-autocorrelation stride has no constant columns (a
  spurious peak — arithmetic payloads can autocorrelate strongly at a wrong lag),
  fall back to the sparse-marker detector instead of reporting "variable-length
  text". Records whose only fixed byte is a periodic sync/marker are now found
  even when a bogus autocorrelation peak shadows the true stride.

## [0.5.1] - 2026-08-24

### Fixed
- README links to the gallery and quickstart now use absolute GitHub URLs, so
  they work on the PyPI project page (which mirrors the README but does not
  rewrite relative links).

## [0.5.0] - 2026-08-23

### Added
- **`render --find` / `--find-hex`** — locate a byte pattern (string or hex) and
  centre the render window on it, so you can jump to an interesting section
  without knowing its offset (window size = `--length`, default 8192).
- **`diff`** — structural/visual diff of two binaries. Block-level matching (via
  `difflib`) survives insertions/deletions — a mid-file insertion doesn't smear
  the whole tail as "changed" the way `cmp` would. Reports `replace`/`insert`/
  `delete` regions with offsets in both files and a similarity score; `-o`/`--term`
  render a **diff image** (identical bytes dimmed, replaced red, inserted green);
  `--json` for machine output.
- **`profile`** — structural fingerprint of a blob: overall entropy, byte-class
  mix, `head` magic bytes, a coarse entropy-band **region** map (which surfaces
  *heterogeneous* blobs), a fixed-length `entropy_profile` vector, and an optional
  detected record stride. Reads one or more files; `--json` emits JSONL (one
  object per file) as a ready-made feature vector for clustering / triage /
  anomaly-detection across a whole corpus in the terminal.
- **`render --term`** — render directly into the terminal with 24-bit ANSI colour
  and Unicode half-block glyphs (two pixels per character cell), instead of
  writing a file. Works with every mode plus `-t`/`--pipe`/`--rgb`; auto-fits the
  terminal size. No image viewer, no file — ideal over SSH / on headless boxes.
- **`infer`** — structure inference: draft a record/field layout from repeating
  binary structure. Detects the record stride by byte-autocorrelation (any size,
  or `--stride N`), profiles each byte column across records, and reports fields
  with evidence + confidence: constant **magic**/reserved, monotonic **counters**
  (with endianness), printable **strings**, and high-entropy **blobs**. Reports
  honestly when there's no strong record structure. Closes the loop from "I can
  *see* records" to "here's a machine-readable guess at their layout."
- **`infer` sparse-marker stride detection** — a second stride engine that finds
  records whose *only* fixed byte is a periodic sync/marker in otherwise-opaque
  payload (e.g. an MPEG-TS `0x47` sync every 188 bytes), where byte-autocorrelation
  stays flat. Runs only as a fallback when autocorrelation finds nothing, and its
  residue-histogram score refuses to false-positive on random data.
- **`infer` accuracy tuning** — constant runs now split at the zero↔nonzero
  boundary (reserved padding no longer merges with a string's fixed prefix);
  counters recover a fixed non-zero high byte (e.g. a big-endian `0x01xxxxxx`);
  and a periodic stride with *no* constant columns is rejected as
  variable-length text rather than reported as fake records.
- **`infer` export formats** — `--json` (structured, for pipelines), `--format
  kaitai` (a Kaitai Struct `.ksy` stub with per-field endianness and fixed-magic
  `contents`), and `--format struct` (a Python `struct` format + field names that
  accounts for every byte, so `struct.calcsize(format) == stride`). Turns the
  draft layout into an actual parser you can compile.

## [0.4.0] - 2026-08-21

### Added
- **Exposed the two projection axes.** A mode is a *transform* (`-t`/`--transform`,
  also `--pipe`) plus a *colorizer* (`--paint`); the named modes are now just
  presets for common pairings and no longer limit what's expressible. `-t` accepts
  transform names (`identity, xor, delta, bitplane, class, entropy`) as well as
  mode names, and `--paint` (`gray, magma, palette, nibble`) overrides the colour
  of any mode or pipeline. Any transform pairs with any colorizer — no combination
  is disallowed (the only limit is structural: `raw-rgb`/`text` aren't transforms).
  A chain's default colour is still its last stage's (so `xor,entropy` stays
  magma — no change from 0.3.0).
- **`render --rgb t1,t2,t3` channel composition**: up to three transforms drive
  R, G, B in parallel (`entropy,delta,xor`) — the *breadth* partner to `-t`'s
  *depth*. `inspect --rgb ...` reports the three channel values at an offset,
  matching the rendered pixel exactly. New API: `projections.compose_channels` /
  `render_channels`.

### Docs
- New guided-tour tutorial (`docs/QUICKSTART-TUTORIAL.md`), replacing the old
  exploration field guide; README's intro link now points to it.

## [0.3.0] - 2026-08-21

### Added
- `render --pipe m1,m2,...` **pipelines**: chain modes' transforms in order and
  paint with the last mode's colorizer (e.g. `xor,entropy` = "entropy of the xor
  stream"). Order-significant; a single-mode pipe equals the mode, and
  `delta,gray` == `delta`. Only 1:1 modes compose (`raw-rgb`/`text` are rejected).
  New API: `projections.compose_pipeline` / `render_pipeline`.
- `inspect` now reports **mode-specific readouts** when given the source file: the
  character in `text`, RGB source bytes in `raw-rgb`, XOR operands + result in
  `xor`, the selected bit in `bitplane`, the local entropy window in `entropy`,
  and the delta in `delta` (plus byte value/class/nibbles for the simple modes).
  Predecessors, windows, and phase are computed region-relative to `--base` so the
  readout matches exactly what the projection rendered; it reads only a bounded
  window around the offset. New `inspect` options `--k`, `--window`, `--plane`.
  Without a source file, `inspect` stays pure offset↔pixel geometry.
- `inspect --modes a,b,c` stacks a readout per mode for one coordinate (each
  projection is an independent view of the same offset).
- `raw-rgb` readouts add an inline ASCII gloss (`-> "sta"`) when the pixel's three
  source bytes are all printable.
- Cross-mode **ASCII advisory** (default on, `--no-hints` to silence): when you
  view a non-`text` mode but the bytes look like text, `inspect` whispers what the
  surrounding bytes spell and `render` nudges toward `-m text`. Advisory only —
  vizbin never switches mode for you. `--no-hints` is a **global flag**: it parses
  anywhere on the command line, appears once in the top-level `--help`, and also
  silences the `suggest` hint. The `inspect` hint also fires on a printable **run**
  of at least `-n`/`--min-run` glyphs (default 6, like `strings -n`), so it catches
  a magic string / filename embedded in binary or padding, not just wholly-text
  regions.

### Internal
- Refactored the projection engine into composable **transforms** (bytes→bytes)
  and **colorizers** (bytes→pixels): each 1:1 mode is now a `(transform,
  colorizer)` pair (e.g. `xor` = xor-transform + gray-colorizer, `byteclass` =
  class-index + palette). Output is byte-identical (golden-hash guarded). This is
  the groundwork the `--pipe` pipelines build on.

## [0.2.0] - 2026-08-19

### Added
- `text` render mode (aliases `ascii`, `txt`): a glyph-per-byte grid renderer.
  Printable ASCII is drawn as its glyph so text regions are readable, while
  non-text bytes (NUL, controls, tab/LF/CR, high-bit, `0xFF`) are painted as
  solid `byteclass`-coloured tiles — a visual `strings` that keeps the
  surrounding binary structure visible. Options: `--scale`, `--mono-text`.
  Composes with the pixel modes in `contact --modes ...`.
- Vendored public-domain 8×8 font (`font8x8_basic`, CC0) as `vizbin.font8x8`,
  keeping the project pure-stdlib.
- `suggest` now prints an advisory hint to try `-m text` when the input is
  substantially printable (never switches mode for you).
- `inspect` is text-mode aware: `OffsetMap` gained a `cell` field so
  offset↔pixel mapping accounts for `8*scale`-pixel glyph cells. New
  `inspect --scale`.

### Changed
- Version is now single-sourced from `vizbin.__version__` and read by the build
  backend; the CLI `--version` and packaging metadata stay in lock-step.

### Project
- Added CI (lint + type-check + test matrix on Python 3.9–3.14), a hardened
  Trusted-Publishing release workflow with version-consistency gates, an
  action-SHA-pinning policy check, Dependabot, and lightweight pre-commit hooks.

## [0.1.0]

### Added
- Initial release: `render`, `sweep`, `contact`, `animate`, `suggest`,
  `inspect`, and reversible `bmp`/`unbmp` payload modes. Projections: `gray`,
  `raw-rgb`, `byteclass`, `entropy`, `delta`, `xor`, `bitplane`, `nibble`.
  Pure-stdlib BMP writer and animated-GIF encoder.

[Unreleased]: https://github.com/scottvr/vizbin/compare/v0.9.2...HEAD
[0.9.2]: https://github.com/scottvr/vizbin/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/scottvr/vizbin/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/scottvr/vizbin/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/scottvr/vizbin/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/scottvr/vizbin/compare/v0.7.1...v0.8.0
[0.7.1]: https://github.com/scottvr/vizbin/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/scottvr/vizbin/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/scottvr/vizbin/compare/v0.5.2...v0.6.0
[0.5.2]: https://github.com/scottvr/vizbin/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/scottvr/vizbin/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/scottvr/vizbin/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/scottvr/vizbin/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/scottvr/vizbin/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/scottvr/vizbin/releases/tag/v0.2.0
[0.1.0]: https://github.com/scottvr/vizbin/releases/tag/v0.1.0
