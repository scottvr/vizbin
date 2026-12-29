# vizbin

**Take a blob. Pretend it is an image. Vary the lie until the truth starts to show.**

`vizbin` is a small, format-agnostic tool that renders arbitrary byte streams as
images so that hidden structure in unknown data becomes visible. It's useful for
poking at executables, firmware, memory dumps, database files, packet captures,
compressed/encrypted payloads, and any other blob you don't have a parser for
yet.

Two ideas drive it:

- **Width is a probe.** Choosing an image width is really a *hypothesis* about
  stride, record length, page size, or row width. The right width makes repeated
  records, tables, and section boundaries snap into alignment.
- **Projection is a probe.** The same bytes viewed as grayscale, RGB, entropy,
  byte-class, deltas, or bitplanes reveal different classes of structure.

Vary both and let human vision do the first pass of reconnaissance.

**See it in action:** the [gallery](https://github.com/scottvr/vizbin/blob/main/docs/GALLERY.md) shows real renders — the
projections, channel composition, contact sheets, text mode, and the binary diff.

**Watch the whole tour** — every command, run end to end (structure discovery,
image + SVG output, the colour terminal renders, `inspect`, and `diff`):

![vizbin — a guided tour of every feature, recorded from scripts/demo.sh](https://github.com/scottvr/vizbin/raw/main/docs/images/demo.sh.gif)

Run it yourself — clone the repo and step through with a keypress between commands:

```sh
git clone https://github.com/scottvr/vizbin && cd vizbin
bash scripts/demo.sh
```

It grew out of a shell one-liner that `cat`'d a file's bytes into a hand-built
BMP header. That trick survives here as the reversible `bmp` mode, where payload
byte *n* lands at file offset `54 + n` — so an interesting region in the picture
maps straight back to a source offset.

## Design goals & dependencies

**Zero runtime dependencies.** The whole tool is pure Python standard library:
BMP is written by hand, and the animated GIF encoder (LZW and all) is
implemented from scratch. `ffmpeg` is used *only* if you ask for `--format mp4`,
and is entirely optional.

## Install

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e .            # console script: vizbin
# or run without installing:
python -m vizbin --help
```

Requires Python 3.11+.

## Commands

```
vizbin
|-- render     one image at a chosen width/mode
|-- sweep      many widths, one file each
|-- contact    a labelled grid of widths / modes / phases
|-- animate    a width sweep as an animated GIF (or mp4 via ffmpeg)
|-- suggest    candidate widths, ranked by row coherence
|-- inspect    map offsets <-> pixels; read bytes as typed values
|-- filetype   say what a file is, and what the chunks inside it hold
|-- find       list every offset where a pattern occurs
|-- dump       hex dump a byte range, or save it to a file
|-- chunks     test whether bytes form a chain of tagged chunks
|-- inflate    find zlib/gzip/deflate streams, or test one offset
|-- protobuf   read protobuf at an offset without its schema
|-- checksum   test whether a stored value is a checksum of part of the file
|-- infer      draft a record/field layout from repeating structure
|-- strides    find where the record stride starts, shifts or changes
|-- profile    structural fingerprint (entropy, byte classes, regions)
|-- diff       structural/visual diff of two binaries
|-- bmp        reversible "payload as pixels" BMP
`-- unbmp      recover the payload from a bmp
```

### render

```sh
vizbin render foo.bin                          # grayscale, square-ish width
vizbin render foo.bin -w 256 -m gray
vizbin render foo.bin -w 320 -m raw-rgb --phase 1
vizbin render foo.bin -w 128 -m byteclass
vizbin render foo.bin -w 128 -m entropy --window 512
```

New to it? Start with the [exploration guide](https://github.com/scottvr/vizbin/blob/main/docs/QUICKSTART-TUTORIAL.md) — a
guided tour of small experiments that show what vizbin can see, and how changing
one assumption changes the picture. Then read the
[case study](https://github.com/scottvr/vizbin/blob/main/docs/CASE-STUDY.md): one
realistic job done start to finish, reverse-engineering a (fictional) retired
sequencer's project files into a working reader that exports MIDI and WAV. A
[second one](https://github.com/scottvr/vizbin/blob/main/docs/CASE-STUDY-VIDEO.md)
takes the video and sound out of an Avigilon `.ave` security-camera export.

> None of the steps needed a disassembler or the original program. They needed
> a few files, a way to look at them, and the discipline to believe only what
> the tools showed.

Stay in the terminal — `--term` renders straight into the console with 24-bit
ANSI colour and Unicode half-blocks (two pixels per character cell), no file and
no image viewer. Perfect over SSH or on a headless box:

```sh
vizbin render firmware.bin -m entropy --term
vizbin render firmware.bin --rgb entropy,delta,xor --term
```

Window a region without extracting it first (great for reversing):

```sh
vizbin render mystery.bin --offset 0x12000 --length 65536 -w 256
```

Output **SVG** for a crisp, scalable image (`--format svg`, or just name the
output `.svg`) — vector rectangles that stay razor-sharp at any zoom, no
upscaling blur, and render natively in a browser or a Markdown page:

```sh
vizbin render firmware.bin -m byteclass -o fw.svg
```

SVG is sized by colour transitions, not pixels, so it's compact and sharp for
*structured* renders (region maps, byte classes) — but a wall of high-entropy
noise turns into one rect per pixel, so use PNG or BMP for those.

Output **PNG** by naming the output `.png` (or `--format png`): the format every
viewer, browser, Markdown page and image-reading tool opens, and much smaller
than BMP. Any command that writes an image (`render`, `sweep`, `contact`,
`diff`) picks PNG, SVG or BMP from the output's extension; BMP stays the default
name.

```sh
vizbin render firmware.bin -w 256 -o fw.png
```

Don't know the offset? **Find it.** `--find` (or `--find-hex`) locates a pattern
and windows the render around it (the match sits at the centre of the byte
window) — so you can jump straight to an interesting string without hunting for
its address:

```sh
vizbin render firmware.bin -m text --find "https://" --length 4096
vizbin render firmware.bin --find-hex deadbeef -w 256
```

#### Composing: two axes

A projection is a **transform** (`-t`/`--transform`: *what to measure* — bytes→bytes)
plus a **colorizer** (`--paint`: *how to paint* — bytes→pixels). The named modes
are just **presets** for common pairings (`gray` = `identity`+`gray`, `byteclass`
= `class`+`palette`, `entropy` = `entropy`+`magma`, …) — they don't limit what's
expressible. Mix the axes freely:

```sh
vizbin render f.bin -t xor --paint magma            # xor stream, magma-painted
vizbin render f.bin -t xor,entropy --paint palette   # chain transforms, repaint
vizbin render f.bin -t class                          # bare transform (default gray)
vizbin render f.bin -m byteclass --paint gray         # a preset, repainted
```

- **`-t/--transform`** takes a transform or mode name, or a comma-**chain** run in
  order (output feeds the next), so `xor,entropy` is "the entropy of the xor
  stream." **Order matters** (`entropy,xor` differs). `--pipe` is an alias.
- Transforms: `identity, xor, delta, bitplane, class, entropy`. Colorizers:
  `gray, magma, palette, nibble`.
- Without `--paint`, a chain paints with its **last stage's** colour (so
  `xor,entropy` stays magma), and a bare transform defaults to gray.
- **No combination is disallowed** — `palette` on non-class data just paints the
  out-of-range values black, `magma` on raw bytes is the ramp over byte values.
  We decline to police taste; the only limit is structural: `raw-rgb`/`text`
  aren't equal-length byte streams, so they can't be transforms.

Where `-t` chains transforms in *depth*, **`--rgb`** composes them in *breadth* —
up to three transforms driving R, G, B in parallel:

```sh
vizbin render f.bin --rgb entropy,delta,xor -w 256   # R=entropy, G=delta, B=xor
```

One image answering *"where is it high-entropy **and** fast-changing **and**
periodic?"* — your eye finds where the channels light up together. `inspect --rgb`
reports the three channel values at an offset, matching the rendered pixel:

```sh
vizbin inspect f.bin -w 256 --rgb entropy,delta,xor --offset 260
#   -> R(entropy)=0x19 (25)  G(delta)=0x13 (19)  B(xor)=0x12 (18)
```

### sweep

```sh
vizbin sweep foo.bin --widths 64,80,128,256,512
vizbin sweep foo.bin --widths powers2 -m gray --outdir out/
vizbin sweep foo.bin --widths records -m byteclass
```

### contact sheet

Compare many widths, or many modes, or many phases, side by side:

```sh
vizbin contact foo.bin --widths 64,128,256,512 -m gray
vizbin contact foo.bin --modes gray,byteclass,entropy,delta -w 256
vizbin contact foo.bin --phases 0,1,2 -w 320
```

### animate

Watch structure emerge as width changes:

```sh
vizbin animate foo.bin --from 64 --to 1024 --step 4 -m gray
vizbin animate foo.bin --widths 180,184,188,192 -m gray
vizbin animate foo.bin --from 64 --to 512 --format mp4     # needs ffmpeg
```

### suggest

Rank candidate widths by adjacent-row coherence (a cheap structural score):

```sh
vizbin suggest foo.bin
vizbin suggest foo.bin -v --top 20
```

```
Width  Family     Score   Why
-----  ---------  ------  ----------------------------------------
188    records    0.95    likely fixed-record size; strong adjacent-row coherence
256    powers2    0.81    machine-ish power of two; strong adjacent-row coherence
512    storage    0.78    common page/block size; strong adjacent-row coherence
```

When the input is substantially printable, `suggest` adds an advisory line
pointing at the `text` mode (it never switches mode for you — you pick the
hypothesis):

```
hint: ~100% of bytes are printable/whitespace -- this looks like text; try  -m text
```

### inspect (offset <-> pixel mapping)

```sh
vizbin inspect -w 256 -m gray --offset 0x12340
vizbin inspect -w 256 -m gray --x 12 --y 40
vizbin inspect -w 256 -m raw-rgb --phase 1 --offset 100
```

If you rendered a windowed region, pass `--base <offset>` so the math accounts
for where the render started.

For `text` mode each byte is an `8*scale`-pixel cell rather than a single pixel,
so pass the same `--scale` you rendered with. `inspect` then reports the cell's
pixel box (offset -> cell) and resolves any pixel inside a cell back to its byte:

```sh
vizbin inspect -w 64 -m text --scale 3 --offset 260   # -> cell col=4, row=4 (pixels x=[96,120) y=[96,120))
vizbin inspect -w 64 -m text --scale 3 --x 110 --y 110 # -> 1 byte at offset 260
```

#### Mode-specific readouts

Pass the **source file** and `inspect` also reports what the coordinate *means*
in the chosen mode — the character in `text`, the RGB source bytes in `raw-rgb`,
the XOR operands and result in `xor`, the selected bit in `bitplane`, the local
entropy window in `entropy`, the delta in `delta`, and so on. Without a file it
stays pure geometry.

The examples below read a tar file made from a clone of this repository, so your entropy
value may differ slightly:

```sh
git archive -o archive.tar HEAD src
vizbin inspect archive.tar -w 64 -m text    --offset 260   # -> byte 0x61 (97) = 'a'
vizbin inspect archive.tar -w 64 -m entropy --offset 260   # -> entropy 1.64 bits over 256-byte window [5-260]
vizbin inspect archive.tar -w 64 -m xor     --offset 260 --k 4  # -> byte 0x61 (97) XOR @256 0x00 (0) = 0x61 (97)
vizbin inspect archive.tar -w 64 -m raw-rgb --offset 260   # -> pixel 86 -> R@258=0x73 G@259=0x74 B@260=0x61 -> "sta"
```

`raw-rgb` readouts add an inline ASCII gloss (`-> "sta"`) when the pixel's three
bytes are all printable — colour channels are often hex for a string.

When you inspect a non-`text` mode and the bytes around the offset look like text,
`inspect` whispers what they spell (and `render` nudges you toward `-m text` when
the whole region is printable). It's advisory only, and `--no-hints` silences it:

```
  psst: bytes [84-116] look like text: " __future__ import annotations..i"
```

The hint fires on either a mostly-printable window **or** a printable run of at
least `-n`/`--min-run` glyphs (default 6, like `strings -n`) — so it also catches
a magic string or filename embedded in binary/padding, rendering the `.` structure
around it:

```
vizbin inspect archive.tar -w 64 -m raw-rgb --offset 260
#   -> pixel 86 -> R@258=0x73 G@259=0x74 B@260=0x61 -> "sta"
#   psst: bytes [244-276] look like text: ".............ustar.00root........"
vizbin inspect archive.tar -w 64 -m raw-rgb --offset 260 -n 20   # raise the bar; now silent
```

The readout is computed to match exactly what that projection rendered
(predecessors, windows, and phase are taken **region-relative to `--base`**), and
it reads only a bounded window around the offset, so it stays a cheap point query.
Pass the mode's parameter when it has one: `--k` (xor), `--window` (entropy),
`--plane` (bitplane), `--phase` (raw-rgb).

Stack several modes for one coordinate with `--modes` — each projection is an
independent view of the same offset, so the readouts are additive:

```sh
vizbin inspect archive.tar -w 64 --modes raw-rgb,text,gray --offset 260
#   offset 0x104 (260) [w=64]
#     [raw-rgb] pixel 86 -> R@258=0x73 G@259=0x74 B@260=0x61 -> "sta"
#     [text   ] byte 0x61 (97) = 'a'
#     [gray   ] byte 0x61 (97) -> gray 97
```

#### Typed values (`--as`)

Bytes become meaningful once you read them *as* something. `--as` is a data
inspector: it reads the bytes at `--offset` as integers and floats, in both byte
orders (narrow with `--endian le|be`). No `-w` needed:

```sh
vizbin inspect song.orp --offset 0x24 --as u32,u16
#   offset 0x24 (36)
#     bytes  59 00 00 00 03 00 01 16  |Y.......|
#     u32    le 89                    be 1493172224
#     u16    le 89                    be 22784
```

Types are `u8,i8,u16,i16,u32,i32,u64,i64,f32,f64`, plus `aN` for N bytes of
text (`a4` for a tag, `a32` for a fixed-width name) and `wN` for N bytes of
UTF-16 text in the chosen byte order (`w22` for an 11-character name). A bare
`--as` shows every number type. `--hex` shows integers in hex, handy for offsets,
flags and four-letter codes stored as numbers.

Add `--stride N` to read the same offset down successive N-byte records, a
column at a time (`--count`, default 16). With `--record`, the types are instead
consecutive **fields** of one record, and the stride defaults to their total
size, so a guessed layout (say, from `infer`) can be read back as a table:

```sh
vizbin inspect song.orp --offset 0x1f0 --as u32,u8,u8,u16,u32 --endian le --record --count 4
#   offset 0x1f0 (496), stride 12, up to 4 records
#     #  offset  +0 u32le  +4 u8  +5 u8  +6 u16le  +8 u32le
#     -  ------  --------  -----  -----  --------  --------
#     0  0x1f0          0     36    101         0       120
#     1  0x1fc          0     42     52         0        60
#     ...
```

### find (every offset of a pattern)

`render --find` windows a render around the first match. To list **every**
match, use `find`; several patterns at once give a quick map of where things
recur:

```sh
vizbin find song.orp META TMAP TRKS
#   'META'  x2   0x20 0xc9ec
#   'TMAP'  x2   0x84 0xc9f8
#   'TRKS'  x2   0x98 0xca04
vizbin find blob.bin --hex 89504e47     # patterns as hex bytes
```

### dump (plain hex dump)

Sometimes you just want the bytes. `dump` prints a classic hex dump (offset,
16 bytes per row in two groups of 8, printable-ASCII gloss), 256 bytes unless
you give `--length`; `-w` changes the row width:

```sh
vizbin dump song.orp --offset 0x20 --length 48
#   00000020  4d 45 54 41 59 00 00 00  03 00 01 16 00 4e 00 69  |METAY........N.i|
#   00000030  00 67 00 68 00 74 00 20  00 44 00 72 00 69 00 76  |.g.h.t. .D.r.i.v|
#   00000040  00 65 00 02 0a 00 4a 00  2e 00 20 00 4b 00 2e 00  |.e....J... .K...|
```

With `-o`, the bytes are saved instead of printed (to the end of the file
unless `--length` says otherwise), so a region can be studied on its own:
`vizbin dump song.orp --offset 0x1cc6 --length 44100 -o vox.raw`.

### filetype (what is this, and what is inside it?)

The first thing to ask of an unknown file:

```sh
vizbin filetype journal.dat
```

```text
journal.dat: 772 bytes
  chunk chain  structure  7 chunks, 18 nested, to the last byte

  inside     count  matched  type                                              how        evidence (first match)
  jrnl       1      1 of 1   text                                              structure  all printable ASCII
  part/indx  6      6 of 6   protobuf                                          structure  4 fields, to the last byte
  part/indx  6      1 of 6   PDP-11 pure executable not stripped - version 34  signature  `file`  (may be chance)
  part/body  6      6 of 6   zlib stream                                       structure  inflates, checksum agrees, to the last byte
  part/body  6      6 of 6   zlib compressed data                              signature  `file`
  no type recognised in: part/head
```

If the file is a chain of tagged chunks, a sample of each kind of chunk is tested
too, up to eight per kind. `matched` says how many of the sample agreed. The answers
come from two places, and `how` keeps them apart:

- **structure**: vizbin read the bytes as that format and they held together. It
  tests for chunk chains, protobuf, zlib and gzip streams, H.264 and H.265 video,
  and text. Protobuf has no signature, so this is the only way to know it.
- **signature**: the system's `file` command recognised the opening bytes. It knows
  far more formats, but short signatures can match by chance, and those are marked.
  `file` is optional: vizbin uses it if it is installed, and `--no-file` skips it.

Use `--offset` and `--length` to ask about part of a file, and `--json` in scripts.
Then `chunks`, `protobuf` and `inflate` show what was found in detail.

### chunks (is this a chain of tagged chunks?)

Many formats are a run of chunks: a four-letter tag, a length, the payload,
maybe padding or a checksum (RIFF/WAV, AIFF and IFF put the tag first; PNG puts
the length first and a CRC after). Point `chunks` at where you think the first
one starts. It tries the common layouts, keeps the one that explains the
longest chain, lists the chunks, and says why the chain stops:

```sh
vizbin chunks image.png --offset 8
#   0x8: 3 chunks (length, then tag; u32be length; no padding; 4-byte trailer per chunk)
#     #  offset   tag     length  payload  next
#     -  -------  ------  ------  -------  -------
#     0  0x8      'IHDR'      13  0x10     0x21
#     1  0x21     'IDAT'   77157  0x29     0x12d92
#     2  0x12d92  'IEND'       0  0x12d9a  0x12d9e
#     chain ends: reached the end of the data exactly
```

It also knows Wave64-style chunks, which use a 16-byte GUID as the tag and a
64-bit length, and it looks inside each chunk for a chain of its own (after a
form ID such as RIFF's `WAVE`), so a container format comes out as a tree with
indices like `0.1.3`. GUIDs print in standard form, with their four-letter
prefix when they have one.

`--tag`, `--order`, `--len`, `--align` and `--trailer` pin down any part of the
layout you already know, and `--depth` limits the nesting. A chain that ends
early is information too: something other than a chunk starts there. When a
lone container's insides don't parse all the way, `chunks` says how many of
its children it found and why they stopped.

`--format kaitai` writes the walk as a [Kaitai Struct](https://kaitai.io)
skeleton, so you can start naming fields instead of describing the container:

```sh
vizbin chunks Ping.aiff --format kaitai > aiff.ksy
#   ...
#   form_body:
#     doc: 'FORM: 1 chunk, first at 0x0; 432484 bytes'
#     seq:
#       - id: form
#         size: 4
#         type: str
#         encoding: ASCII
#         doc: 'AIFF'
#       - id: chunks
#         type: chunk
#         repeat: eos
#   comm_body:
#     doc: 'COMM: 1 chunk, first at 0xc; 18 bytes'
#     seq:
#       - id: data
#         size-eos: true
#   ...
```

The header, padding, trailer and nesting are written out in full. Each tag gets
its own type, which is raw bytes until you replace `data` with real fields. A tag
that holds chunks in one place and something else in another is left as bytes, and
its `doc` says so. Start from the busiest file you have: the skeleton only names
tags it has seen, and a comment says when a file can't show whether chunks are
padded.

### inflate (where are the compressed streams?)

Given only a file, `inflate` searches all of it for deflate streams, with or
without a header, and says where each one ends and what it opens to:

```sh
vizbin inflate mystery.bin
# 2 streams
#       offset         end  kind         in        out  starts with
#        0x2bc      0x1042  zlib       3462      19690  |channel=0 gain=0.24;chan|
#       0x1164      0x17a0  raw       1596       9000  |channel=0 gain=0.24;chan|
# raw streams carry no checksum: treat those as leads, not proof
# next: vizbin inflate mystery.bin --offset 0x2bc -o out.bin
```

zlib and gzip streams are listed only when their checksum agrees. Raw deflate has
no checksum, so those are leads: `inflate` leaves out the ones that are tiny, save
no space, or begin as plain text, since chance bytes often decode that way. A
small raw stream may be missed, or shown starting a few bytes early. The search
takes a few seconds per megabyte; `--format zlib` or `--format gzip` is much
faster. Other compressors (LZMA, bzip2, LZ4, ...) are not tried.

With `--offset`, it tests a single guess instead.

Two bytes like `78 9c` or `78 da` often start a zlib stream, and `1f 8b` a gzip
one. `inflate` tests the guess at an offset: it says whether a stream really
starts there, exactly where it ends, what it inflates to, and whether its
checksum agrees. `-o` saves the inflated bytes, so every other command can work
on them:

```sh
vizbin inflate song.orp --offset 0xc91e -o state.bin
#   0xc91e  zlib stream, 123 bytes (ends at 0xc999)
#     inflates to 112 bytes; adler-32 checks out
#     first block is stored: the data inside was not actually compressed
#     out    70 72 65 73 65 74 2d 35 ...  |preset-5...|
#     wrote 112 bytes to state.bin
```

`--format zlib|gzip|raw` overrides the guess from the first bytes. A raw
deflate stream has no checksum, so a raw "success" is weaker evidence.

### protobuf (what is in this message?)

Many newer formats keep their details in protobuf: small numbered fields, with
integers packed seven bits to a byte, that a hex dump can't show. `protobuf` reads
a message without its schema and groups the fields by path:

```sh
vizbin protobuf weather.log --offset 8
```

```text
0x8: 51 bytes of protobuf, 4 top-level fields
  field  type          count     bytes  first at    values
  1      int               1         1  0x9         3
  2      text              1        11  0xc         'roof sensor'
  4      message           1        25  0x19
  4.1    int               1         2  0x1a        600
  4.2    message           2        18  0x1e
  4.2.1  text              2        10  0x20        'north', 'south'
  4.2.2  int               2         2  0x26        41, 38
  5      packed ints       1         7  0x34        6 values: 2400, 6, 8, 3, 7, 9
```

`4.2.1` is field 1 inside field 2 inside field 4. The format records no names, and
doesn't say whether a run of bytes is text, a nested message, a packed list or
plain data. Those types are guesses, made to fit every occurrence of a field; a very
short one can still be wrong. `first at` is a file offset, ready for other commands.

Lists of integers are often stored as differences, or in "zigzag" form (0, -1, 1, -2,
2, ...) so negative numbers stay small. `--field` narrows the report to one path and
reads a list each way:

```sh
vizbin protobuf weather.log --offset 8 --field 5
```

```text
0x8: 51 bytes of protobuf, 4 top-level fields
  field  type          count     bytes  first at    values
  5      packed ints       1         7  0x34        6 values: 2400, 6, 8, 3, 7, 9

  as stored              2400, 6, 8, 3, 7, 9
  running total          2400, 2406, 2414, 2417, 2424, 2433
  zigzag                 1200, 3, 4, -2, -4, -5
  zigzag, running total  1200, 1203, 1207, 1205, 1201, 1196
```

Give `--length` when you know the message's size, so that nothing after it is read as
more fields. `--max 0` shows every value, and `--json` is for scripts.

### checksum (is this value a checksum?)

Four bytes at the end of a file, or a slot in a header, that change whenever
anything else does are probably a checksum. `checksum` tests that: it computes
common checksums (CRC-32, CRC-32C, Adler-32, CRC-16, Fletcher-16, byte and word sums,
XOR) over the ranges such a field usually covers (everything before it,
everything after it, the whole file with the field zeroed or skipped) and lists
the ones equal to the stored value, in either byte order, plain or inverted:

```sh
vizbin checksum song.orp --at -4          # negative offsets count from the end
#   value at 0xca34: b8 24 96 c8
#     crc32  of 0x0..0xca34  everything before the field (le)
#     (1 match among 29 combinations)
```

`--range START:END` adds a range of your own (repeatable), `--algo crc32,sum16`
narrows the search, and `--list` shows the algorithms. Matches on checksums
shorter than 32 bits are flagged as weak, since they happen by chance.

### infer (draft a record layout)

Where `suggest` finds the *stride* and the picture shows you records line up,
`infer` takes the next step — it **guesses the fields**. It detects the record
period by byte-autocorrelation, reshapes the file into a record grid, profiles
each byte column, and reports a draft layout with per-field evidence and
confidence (it's a starting point you verify, not ground truth):

```sh
vizbin infer firmware.bin              # auto-detect the record stride
vizbin infer logs.bin --stride 22      # or force it
```
```
logs.bin:
stride 22 bytes (period @ 22 (autocorr 0.82, 64% constant columns)); 1000 complete records

   offset  size  kind      conf  evidence
  -------  ----  --------- ----  -----------------------------------------
  0x0000     4  magic     1.00  constant "LOG1"
  0x0004     4  counter   1.00  monotonic 32-bit int (little-endian), e.g. 0..999
  0x0008     2  bytes     0.40  low-entropy varying (~2.0 bits/byte)
  0x000a     8  string    1.00  printable ASCII across records
  0x0012     4  blob      0.71  high entropy ~7.4 bits/byte (hash/compressed?)
```

It recognizes constant **magic**/reserved fields, monotonic **counters** (with
endianness), printable **strings**, and high-entropy **blobs**. It reports
honestly when there's no strong record structure (e.g. random or non-record
data), and small multi-byte counters are shown at their *observed* width (a
counter that never exceeds 65535 reads as `u16`). Adjacent constant fields can
merge — the evidence (hex/ASCII) is shown so you can split them by eye.

Stride detection has two engines: byte-autocorrelation for records with several
fixed fields, plus a **sparse-marker** scan for records whose *only* fixed byte
is a periodic sync/marker in otherwise-opaque payload (e.g. an MPEG-TS `0x47`
sync every 188 bytes) — a case where the autocorrelation stays flat.

**Export the guess into a real parser** with `--format` (or `--json`) — this is
the point: go from a picture of an unknown format to something you can compile.

```sh
vizbin infer logs.bin --json              # structured, for pipelines/tooling
vizbin infer logs.bin --format kaitai     # a Kaitai Struct .ksy stub
vizbin infer logs.bin --format struct     # a Python struct format + field names
```
```yaml
# --format kaitai
meta:
  id: logs
seq:
  - id: magic
    contents: [0x4c, 0x4f, 0x47, 0x31]
  - id: count
    type: u4le
  - id: text
    type: str
    size: 8
    encoding: ASCII
```
```python
# --format struct
format = "<4sI2x8s4s"
fields = ['magic', 'count', 'text', 'data']
```

The `struct` format always accounts for every byte (`struct.calcsize(format) ==
stride`), so it round-trips; `kaitai` gives per-field endianness and fixed-magic
`contents`.

### strides (find where the stride breaks)

One width rarely fits a whole file. Rows line up through a table, then a
variable-length string or an embedded blob comes along and everything after it
shears. `strides` finds each stretch of fixed-size records and where it breaks:

```sh
vizbin strides dump.bin
```

```text
dump.bin: 3 stretches of fixed-size records, 94% of 23951 bytes

      offset      size  stride  records  layout
  ----------  --------  ------  -------  --------------------------------------
         0x0      7200      24      300  A: 18 of 24 columns fixed
      0x1c20        50       -        -  no fixed stride
      0x1c52      7200      24      300  A again, shifted 2 bytes
      0x3872      1501       -        -  no fixed stride
      0x3e4f      8000      40      200  B: 34 of 40 columns fixed

  try: vizbin infer dump.bin --offset 0x3e4f --length 8000 --stride 40
```

Here a 50-byte string pushed the second half of table A out of step, and after a
blob the records are a different size. "A again, shifted 2 bytes" means the same
fixed bytes in the same columns, so both halves can be read with one layout.

It works by following the bytes that stay the same in every record, so a break is
placed where those stop lining up. If a table's first or last bytes vary, or it
sits next to similar padding, the edges can be a little off. Records with no
fixed bytes at all (plain arrays of floats, say) aren't listed. `--json` emits the
map for scripts.

### profile (structural fingerprint)

`profile` distills a file into a compact fingerprint — overall entropy, byte-class
mix, a coarse **region** map (adjacent windows merged by entropy class), the
`head` magic bytes, and a detected record stride. It reads **one or more** files,
so you can fingerprint a whole corpus at once:

```sh
vizbin profile firmware.bin                     # human summary
vizbin profile *.bin --json --no-stride         # JSONL, one object per file
```

The region map turns vizbin into a *sensor*, not just a lens — it makes
**heterogeneous** blobs (a file with several differently-structured parts) fall
right out:

```
mystery.bin:  13120 bytes
  entropy 5.86 bits/byte   printable 54%   distinct 256/256   head 6465662068656c6c
  byte-classes: nul 23%  whitespace 5%  ascii 49%  control 4%  high 19%
  regions (6):
    0x00000000      2048  text       entropy 3.85
    0x00000800      2048  sparse     entropy 0.00
    0x00001000      1024  binary     entropy 2.07
    0x00001400      4096  compressed entropy 7.81
    0x00002400      1024  code       entropy 6.74
    0x00002800      2880  text       entropy 2.00
```

Region kinds are `text`, `sparse`, `binary`, `code`, `compressed`, arrays of
floats (below), and `pcm16le`/`pcm16be`: high byte-entropy that is nonetheless **smooth read as
16-bit samples** (one byte of each pair changes slowly, the other looks random),
which is how raw audio and other sampled waveforms look. Without that check they
pass for code or compressed data; render them with `-m s16le` to see the signal.

Arrays of IEEE-754 floats also look dense byte by byte, but not evenly so: the
byte with the sign and exponent takes few values while the mantissa bytes look
random. `profile` compares entropy by byte position, checks that the values make
sense, and names the type and byte order (`float32le`, `float64be`, ...) and where
the first whole value sits:

```
capture.bin:  96083 bytes
  entropy 7.52 bits/byte   printable 51%   distinct 256/256   head 626173656c696e65
  byte-classes: whitespace 4%  ascii 48%  control 7%  high 41%
  regions (5):
    0x00000000     16384  text       entropy 3.92
    0x00004000     16384  float32le  entropy 6.97   first value at 0x4000
    0x00008000     16384  float64le  entropy 7.37   first value at 0x8000
    0x0000c000     30720  compressed entropy 7.79
    0x00013800     16211  binary     entropy 5.09
```

Read them with `inspect FILE --offset 0x8000 --as f64 --stride 8 --count 20`.
Floats that hold only whole or rounded numbers, or that are mostly zeros, have
quiet mantissa bytes too and may still show as `binary`. `compressed` means "looks
random": encrypted and random data land there as well. `inflate FILE` finds the
parts that really are deflate streams.

`--json` emits one object per line (JSONL) with a fixed-length `entropy_profile`
vector plus the `byte_classes` fractions — a ready-made feature vector for
clustering / triage / anomaly-detection across thousands of files in the
terminal, something interactive visualizers can't do:

```sh
# which files stand out? cluster by their region composition
vizbin profile corpus/*.bin --json | \
  jq -r '[(.regions|map(.kind)|unique|join("+")), .source] | @tsv'
```

### diff (structural / visual binary diff)

`diff` aligns two binaries on the content they share, so it survives
insertions and deletions the way `cmp` can't — a few bytes added near the top of
`firmware_v2` won't paint the whole rest of the file as "changed", whatever their
length:

```sh
vizbin diff firmware_v1.bin firmware_v2.bin
```
```
firmware_v1.bin (8192 bytes) vs firmware_v2.bin (8208 bytes)
  99.0% identical (block 8); 2 changed region(s)
    replace  A:0x00000400-0x00000440  B:0x00000400-0x00000440  (64 bytes)
    insert   A:                  —  B:0x00001000-0x00001010  (+16 bytes)
```

It reports `replace` (changed in place), `insert` (added in v2), and `delete`
(removed from v1) with offsets in **both** files. Add `-o diff.bmp` or `--term`
for a **diff image** over the new file — identical bytes dimmed, changes lit
(red = replaced, green = inserted) — so the changed regions jump out at a glance:

```sh
vizbin diff firmware_v1.bin firmware_v2.bin --term        # or -o diff.bmp
vizbin diff a.bin b.bin --json                            # machine-readable
```

Matching anchors on short runs that occur once in the first file, extends each
hit to the full stretch both files share, and diffs the gaps between those
stretches again, so several shifts of any size are each re-synced and every
region's edges are exact to the byte. `--block` sets the anchor length (8 to
64; by default it scales with file size): shorter finds smaller shared runs
between changes, longer is faster on big files.

**Chunk by chunk.** If both files are chains of tagged chunks (see
`chunks`, above), `--chunks` says which chunks changed rather
than which bytes, however deeply they nest:

```sh
vizbin diff --chunks take1.wav take2.wav
```
```
take1.wav vs take2.wav, chunk by chunk
  tag, then u32le length; no padding
  3 chunks vs 6: 1 the same, 2 changed, 3 added, 0 removed
  ~ 0.0  'fmt '  16 bytes
      +0x4  44 ac 00 00 88 58  ->  80 bb 00 00 00 77
  + 0.1  'LIST' form 'INFO'  38 bytes, 2 chunks inside
  ~ 0.1 -> 0.2  'data'  8000 bytes
      +0x258  10 21 89 1f  ->  00 00 00 00
```

An added branch is one addition, no matter how much it moves what follows.
Offsets such as `+0x4` count from the start of that chunk's payload, so they mean
the same thing in every file. When one edit repeats in many chunks it is
listed once, and a field that changes in most chunks of a type is called out at the end.
This makes controlled experiments easy to read: save a file, change one thing in
the program that wrote it, save again, and diff the two. `--max 0` lists every
change, and `--json` works here too.

### bmp / unbmp (reversible payload mode)

```sh
vizbin bmp foo.bin foo.bmp        # payload byte n is at file offset 54 + n
vizbin unbmp foo.bmp -o foo.bin   # byte-for-byte recovery
vizbin unbmp foo.bmp > foo.bin
```

The original length is stashed in the BMP header's reserved field, so recovery is
exact even when the payload ends in `NUL` bytes. Width must be divisible by 4 in
this mode (so BMP's row padding never breaks the contiguous-payload property);
the default width is chosen automatically.

The self-referential experiment from the design notes works too:

```sh
vizbin render IMG_0001.BMP -m raw-rgb --width <w>            # header "scar" + echo of the image
vizbin render IMG_0001.BMP -m raw-rgb --width <w> --offset 54   # skip the 54-byte header
```

## Projections

| mode        | bytes/pixel | what it shows |
|-------------|-------------|---------------|
| `gray`      | 1 | raw byte periodicity, text, padding |
| `raw-rgb`   | 3 | broad texture, section boundaries (phase-sensitive) |
| `byteclass` | 1 | nul / 0xff / whitespace / ascii / control / high-bit |
| `entropy`   | 1 | padding vs text vs code vs compressed/encrypted |
| `delta`     | 1 | slowly varying runs, transitions |
| `xor`       | 1 | periodicity / repeated records (`--k` lag) |
| `bitplane`  | 1 | a single bit across all bytes (`--plane 0..7`) |
| `nibble`    | 1 | high nibble -> red, low nibble -> green |
| `text`      | 1 cell | printable ASCII as glyphs, non-text bytes as class tiles |
| `s16le` / `s16be` | 2 | signed 16-bit samples (audio, waveforms): -32768 black, 0 gray, 32767 white |

### text mode

`text` (aliases `ascii`, `txt`) is a *grid* renderer rather than a
one-byte-one-pixel projection: each byte becomes an 8x8 cell. Printable ASCII is
drawn as its glyph so text regions are literally readable, while everything else
(NUL, controls, tab/newline, high-bit, `0xFF`) is painted as a solid tile in its
`byteclass` colour — so the binary structure wrapped around the text still pops.
Think of it as a visual `strings` that keeps the surrounding scaffolding visible.

```bash
vizbin render archive.tar -m text -w 64            # 64 bytes per row
vizbin render archive.tar -m text -w 64 --scale 3  # 3x magnified glyphs
vizbin render firmware.bin -m text --mono-text     # non-printables left blank
```

Good on tar members, PEM/cert blobs, embedded scripts, and the
`.rodata`/`.rdata` string tables of executables (not `.text` — that is machine
code and renders as a wall of colour, which is itself a useful tell). `--width`
is bytes-per-row just like the 1-byte modes, so `contact --modes gray,text -w 64`
lines the two up byte-for-byte. The glyphs come from a vendored public-domain
8x8 font (`font8x8.py`), so vizbin stays pure-stdlib.

## Width families

`square`, `common`, and the named families `powers2`, `storage`, `textish`,
`screenish`, `records`. Use them anywhere a `--widths` argument is accepted, or
give an explicit comma list (values may be hex, e.g. `0x200`).

## Output naming

Outputs encode their parameters so casual CLI use stays tidy:

```
foo.w256.gray.bmp
foo.w320.rawrgb.phase1.bmp
foo.contact.gray.widths.bmp
foo.anim.gray.64-1024.gif
```

## Development

```sh
pip install -e '.[dev]'
pytest
```

## ACKNOWLEDGEMENTS
the 8x8 bitmap font used for text rendering is from https://github.com/dhepper/font8x8
which itself borrowed from some old IBM assembly code:
```
Credits
=======
These header files are directly derived from an assembler file fetched from:
http://dimensionalrift.homelinux.net/combuster/mos3/?p=viewsource&file=/modules/gfx/font8_8.asm

Original header:

; Summary: font8_8.asm
; 8x8 monochrome bitmap fonts for rendering
;
; Author:
;     Marcel Sondaar
;     International Business Machines (public domain VGA fonts)
;
; License:
;     Public Domain
;
```

It's pixels all the way down.
