# Case study: security footage only one player can open

[The first case study](CASE-STUDY.md) recovers projects from an invented music program. This one takes on a
real format: the `.ave` files that Avigilon security-camera systems export.

## The situation

Someone sends you camera footage as a single `.ave` file. It is meant for the vendor's own player, which runs on
Windows, and you have a Mac. What is in it, and can the video come out untouched?

Real footage shows real people and places, so the file here is synthetic: a test pattern and a hum, in the
layout of a real export. The layout was worked out from one export, not from vendor documentation, so other
camera models may differ. (The generator is the answer key. Don't open it yet.)

```sh
python examples/camera-export/make_export.py
cd examples/camera-export
```

That writes `export.ave`, 36,624,759 bytes.

## 1. Ask what it is

```text
$ vizbin filetype export.ave
export.ave: 36624759 bytes
  chunk chain  structure  21 chunks, 72 nested, to the last byte

  inside          count  matched  type         how        evidence (first match)
  expc/root       1      1 of 1   protobuf     structure  12 fields, to the last byte
  datp            6      6 of 6   H.265 video  structure  VPS, SPS and PPS in order from byte 0xa0
  rcfc/sdat       6      6 of 6   protobuf     structure  after 4 zero bytes, 1 field, to the last byte
  rcfc/tkfc/sdat  12     8 of 8   protobuf     structure  after 4 zero bytes, 8 fields, to the last byte
  recc/recd       2      2 of 2   protobuf     structure  after 4 zero bytes, 10 fields, to the last byte
  arcc/dvid       3      3 of 3   text         structure  all printable ASCII
  arcc/arcd       4      4 of 4   protobuf     structure  after 4 zero bytes, 8 fields, to the last byte
```

That is a good deal of the answer. The file is a chain of tagged chunks that accounts for every byte. The `datp`
chunks hold H.265 video, a published standard, so the pictures should be recoverable. The small chunks beside
them hold protobuf, a common way to pack structured data. The system's `file` command, asked about the
same file, just says `data`.

Now see how the chunks are arranged:

```text
$ vizbin chunks export.ave
0x0: 21 chunks, 72 more nested inside (length, then tag; u32be length (counts the header); no padding)
  #       offset     tag         length   payload    next
  0       0x0        'avfs'           16  0x8        0x18
  1       0x18       'ftyp'           16  0x20       0x30
  2       0x30       'expc'         2791  0x38       0xb1f
  ...
  2.2     0xaa3        'arco'        116  0xaab      0xb1f
  3       0xb1f      'datp'      4947988  0xb27      0x4b8b3b
  4       0x4b8b3b   'rcfc'        95472  0x4b8b43   0x4d0033
  ...
  4.2     0x4b8b9a     'tkfc'      70764  0x4b8ba2   0x4ca00e
  4.2.0   0x4b8ba2       'tkfh'       22  0x4b8baa   0x4b8bc0
  4.2.1   0x4b8bc0       'sdat'    70726  0x4b8bc8   0x4ca00e
  4.3     0x4ca00e     'tkfc'      24605  0x4ca016   0x4d0033
  4.3.0   0x4ca016       'tkfh'       22  0x4ca01e   0x4ca034
  4.3.1   0x4ca034       'sdat'    24567  0x4ca03c   0x4d0033
  5       0x4d0033   'datp'      8352285  0x4d003b   0xcc7258
  6       0xcc7258   'rcfc'       145088  0xcc7260   0xcea920
  ...
  chain ends: reached the end of the data exactly
```

The layout is MP4's, with different tags, and it repeats: a large `datp`, then a small `rcfc` holding two `tkfc`. A
reasonable first guess is **data, then an index for it, with two tracks**.

## 2. Test the reading on a directory

One small chunk, `arco`, looks like a table. After four zero bytes, read it as records of an id, a size and
an offset:

```text
$ vizbin inspect export.ave --offset 0xaaf --as u32,u32,u64 --endian be --record --stride 16 --count 7 --hex
  #  offset  +0 u32be  +4 u32be  +8 u64be
  0  0xaaf        0x1       0x0        0x0
  1  0xabf        0x2    0x1fc8  0x22eb145
  2  0xacf        0x3     0x107  0x22eb03e
  3  0xadf        0x4     0x59c  0x22ed10d
  4  0xaef        0x5       0x0        0x0
  5  0xaff        0x6     0x2ce  0x22ed6a9
  6  0xb0f       0x23       0x0        0x0
```

The entries lie end to end: 3 stops where 2 starts, 2 where 4 starts, 4 where 6 starts. Entry 6 ends at
`0x22ed6a9 + 0x2ce` = 36,624,759, exactly the size of the file. The reading is right.

## 3. Which track is which?

Each track's header, `tkfh`, ends with a number:

```text
$ vizbin inspect export.ave --offset 0x4b8bb8 --as u64 --endian be
  u64    be 2703019
$ vizbin inspect export.ave --offset 0x4ca02c --as u64 --endian be
  u64    be 240273
```

As durations, both make sense with familiar clocks. The first is 30.03 seconds at 90,000 ticks a second, the usual
video clock. The second is 30.03 seconds at 8,000 a second, telephone-quality audio. Two unrelated numbers that
give the same answer are good evidence: **video, then audio, in 30-second segments**.

## 4. Look at the index

The indexes must say where each frame is. Before reading 70,726 bytes of anything, look at them. `byteclass`
colours each byte by kind, and a width of 256 makes each row easy to turn into an offset:

```text
$ vizbin render export.ave --offset 0x4b8bc8 --length 70726 -w 256 -m byteclass -o index.png
```

<img src="images/camera-index.png" width="512" alt="The first video index: a thin striped band, a deep woven block crossed by dark lines, a flat dark block, and a row of vertical bars">

It has layers, and each one says something:

- **A thin striped band at the top.** Several short lists, one after another.
- **A deep block with an even weave.** One long list of small packed numbers. The dark lines across it come at
  even intervals, so something bigger happens regularly.
- **A flat dark block.** Zeros, more than 28,000 of them: a long list whose values are all zero.
- **A row of vertical bars.** Only a fixed record size lines up like that. This is a table.

The bars are the easiest way in. They repeat every few bytes, so zoom in with a narrow width that is a
multiple of 8:

```text
$ vizbin render export.ave --offset 0x4c9000 --length 4110 -w 64 -m gray -o table.png
```

<img src="images/camera-table.png" width="512" alt="The table at width 64: eight columns of static, four bytes wide, separated by four black bytes">

Eight identical columns across 64 bytes, so each record is **8 bytes: four of static, then four of zero**. The
table starts at the first bright column, 4 across and 6 down. Ask what byte that pixel is:

```text
$ vizbin inspect export.ave -w 64 -m gray --x 4 --y 6 --base 0x4c9000
pixel x=4, y=6 [gray, w=64]
  -> byte offset 5017988 (0x4c9184), range [5017988, 5017989) = 1 byte(s)
```

The eye proposes; `strides` checks, with no hint about where to look:

```text
$ vizbin strides export.ave --offset 0x4b8bc8 --length 70726
      offset      size  stride  records  layout
  ...
    0x4c9184      3720       8      465  B: 4 of 8 columns fixed
```

The same offset, the same record size, and a count: 465. In a 30-second segment that could well be the number of
video frames, and four bytes of pure static per frame is what a checksum looks like. Hold that thought.

## 5. Name the layers

Now read the index as protobuf, skipping the 4 zero bytes `filetype` mentioned. The bulk is in field 7:

```text
$ vizbin protobuf export.ave --offset 0x4b8bcc --length 70722 --field 7
0x4b8bcc: 70722 bytes of protobuf, 8 top-level fields
  field   type          count     bytes  first at    values
  7       message           1     70693  0x4b8be7
  ...
  7.2     message          15        81  0x4b8bf6
  7.2.1   int              15        18  0x4b8bf7    1, 2, 1, 1, 11, 138, 1, 1, ...
  7.2.2   int              15        33  0x4b8bf9    0, 180000, 180010, 179990, 180000, 6000, 6010, 5990, ...
  7.3     packed ints       1       465  0x4b8c66    465 values: 0, 2, 2, 2, 2, 2, 2, 2, ...
  7.4     packed ints       1       876  0x4b8e3a    465 values: 434002, 426587, 244, 626, 953, 834, 926, 457, ...
  7.5     packed ints       1      1677  0x4b91a9    465 values: 0, 217001, 220708, 224537, 228679, 272344, 276426, 280971, ...
  ...
  7.7.1   int              16        16  0x4b9840    1, 59, 1, 59, 1, 59, 1, 59, ...
  7.7.2   int              16        24  0x4b9842    225, 57, 415, 57, 225, 57, 415, 57, ...
  7.8     packed ints       1     35084  0x4b98a9    28609 values: 98, 70, 161, 42, 42, 77, 46, 2822, ...
  7.9     packed ints       1     28609  0x4c21b9    28609 values: 0, 0, 0, 0, 0, 0, 0, 0, ...
  ...
  7.11    bytes             1      3720  0x4c9184    465 x 8 or 930 x 4
```

It reads cleanly to the last byte, and every layer in the picture now has a name. The striped band is fields 2 to 7.
The weave is field 8, the dark block field 9, and the bars field 11, at the offset the pixel gave.

And 465 is everywhere: fields 3, 4 and 5 have that many values too. One value per frame, in columns.

Field 5 only ever grows, so it looks like **offsets**. Then field 4 should be **sizes**, but the first is 434,002 and
the second frame starts at 217,001. That is exactly half, which suggests zigzag, a way of storing signed
numbers. Ask for the other readings:

```text
$ vizbin protobuf export.ave --offset 0x4b8bcc --length 70722 --field 7.4 --max 6
  as stored              434002, 426587, 244, 626, 953, 834, ...
  running total          434002, 860589, 860833, 861459, 862412, 863246, ...
  zigzag                 217001, -213294, 122, 313, -477, 417, ...
  zigzag, running total  217001, 3707, 3829, 4142, 3665, 4082, ...
```

Test the last row against the offsets: 217,001 + 3,707 = 220,708, the third offset. Add 3,829 and you get 224,537, the
fourth. **Sizes are stored as changes from the frame before.** Field 3's zero marks the one huge frame, so it
flags the full pictures; the small frames between them hold only what changed.

The sixth offset doesn't fit: 228,679 + 3,665 is 232,344, but field 5 says 272,344. Something else sits between, so
look at the other track:

```text
$ vizbin protobuf export.ave --offset 0x4ca040 --length 24563 --field 7.5 --max 5
  7.5    packed ints       1      4991  0x4cac41    1497 values: 232344, 232504, 232664, 232824, 232984, ...
```

There it is. **Audio and video share the data chunk, in turns**, and the audio comes in 160-byte packets: 20
milliseconds each at 8,000 a second.

Fields 2 and 7 hold pairs, a count and a value, so equal values are stored once. Field 7 says how many pieces each
frame has, and field 8 lists the pieces' sizes. The first frame has 225 pieces and the next 59 have 57 each, which
is what drew the dark lines. Zigzag gives the times too: 6,000 becomes 3,000 ticks of the 90,000-a-second
clock, or 30 frames a second.

## 6. Open a frame

Offsets count from 24 bytes into `datp`, so the first frame starts at `0xb3f`:

```text
$ vizbin dump export.ave --offset 0xb3f --length 32
00000b3f  30 0a 0c 0c 00 01 02 04  05 06 07 08 09 0a 0b 12  |0...............|
00000b4f  20 54 90 bb 01 ea 09 b0  05 9a c2 01 b1 ab 01 b8  | T..............|
```

The first piece is 49 bytes long (field 8's 98, un-zigzagged), and `30` is 48, the length of the rest. Everything small
in this file has been protobuf, so try that:

```text
$ vizbin protobuf export.ave --offset 0xb40 --length 48 --max 0
0xb40: 48 bytes of protobuf, 2 top-level fields
  field  type          count     bytes  first at    values
  1      packed ints       1        12  0xb42       12 values: 12, 0, 1, 2, 4, 5, 6, 7, 8, 9, 10, 11
  2      packed ints       1        32  0xb50       12 values: 84, 23952, 1258, 688, 24858, 21937, 17592, 24931, 26410, 23737, 24994, 26511
```

Twelve ids and twelve sizes. Add this 49-byte header and they come to 217,001: the whole frame. So one "frame" is
really **twelve streams**. The first is 84 bytes, too small for a picture. The next begins at `0xbc4`, and
its headers start three bytes later at `0xbc7`, where `filetype` found the H.265 video: byte 0xa0 of `datp`.

Pieces longer than 1,440 bytes don't occur. Larger H.265 units are cut up, and each part starts with `62 01`. That is
how the standard for sending H.265 over a network ([RFC 7798](https://www.rfc-editor.org/rfc/rfc7798)) splits
them: the recorder saved the packets much as they came.

## 7. Check the checksum

Back to the table from step 4. The first audio packet is a quick test: it is 160 bytes, at `0xb3f` + 232,344 =
`0x396d7`, and its record is the first in its own index's field 11, at `0x4cd169`. Cut out the first segment and ask:

```text
$ vizbin dump export.ave --offset 0 --length 0x4d0033 -o head.bin
$ vizbin checksum head.bin --at 0x4cd169 --range 0x396d7:0x39777 --algo crc32,crc32c,crc32c-zero
value at 0x4cd169: 5d 3c ea 61
  crc32c-zero  of 0x396d7..0x39777  given range (le)
  (1 match among 15 combinations)
```

It is CRC-32C, starting from zero and without the usual final flip. That matters beyond curiosity: a reader can
show that every frame it copies is undamaged. It can't show that nobody edited the file, because anyone can
recompute a CRC.

## 8. Write the reader

Nothing is left to guess, so write it down as code.
[`read_export.py`](../examples/camera-export/read_export.py) follows the steps above: walk the chunks, read each
index, check each frame, split it into streams, and rejoin the pieces.

```text
$ python read_export.py export.ave -o streams
6 segments, 3428 video frames (60 full pictures), 11 streams, 179.6 s of sound
checksums: all match
wrote 11 streams and sound.wav to streams
```

ffmpeg decodes all eleven without complaint, and their sizes explain why there are so many. Nine are tiles, in
columns 848, 848 and 864 wide and rows 480 high: one 2560x1440 picture. The other two are small copies of
the whole scene. Put the tiles side by side and there it is:

![The nine tiles reassembled: a speckled wall with two moving test patterns](images/camera-picture.jpg)

The video was copied, not converted, so this is exactly what the camera recorded.

`read_export.py` is a worked example. If you have a real export to watch, use
[ave2mp4](https://github.com/derp-project/ave2mp4), a finished converter for the same format: it makes ordinary MP4
files and reports missing pictures, gaps in the sound and failed checksums.

## 9. Check the answers

Now open the generator. The docstring of
[`make_export.py`](../examples/camera-export/make_export.py) describes the layout, and it can also damage a file on
request: `--damage checksum`, `packets` or `cut`. The second is the one to try:

```text
$ python make_export.py lost.ave --damage packets
$ python read_export.py lost.ave
6 segments, 3428 video frames (60 full pictures), 11 streams, 179.6 s of sound
checksums: all match
pictures with parts missing: 1
```

Every checksum matches, and part of a picture is still missing. The packets were lost before the checksums were
written. With footage that matters to someone, say both things.

## What it took

- **What is it, and what is inside?** `filetype`, before anything else.
- **How is it arranged?** `chunks`.
- **What are these numbers?** `inspect --as`, then arithmetic: ends that meet, durations that agree.
- **What shape is it?** `render` showed the layers and the table, `inspect` turned a pixel into an offset, and
  `strides` confirmed both.
- **What is in the packed part?** `protobuf`, with `--field` to see how a list was stored.
- **Is this a checksum?** `checksum` named the variant.

No step needed the vendor's player. The one thing to look up was how H.265 is split to cross a network, and that is a
published standard.
