# Case study: rescuing projects from a dead sequencer

[The quickstart tutorial](QUICKSTART-TUTORIAL.md) shows what vizbin can see when
you already know what is there. This document is the other half: one realistic
job, done start to finish, where we don't know the answer.

## The situation

For years you made music in **Orrery**, a small sequencer. Its vendor was bought
out, Orrery was retired, and the last version that opened your projects no
longer runs on anything you own. What you have left is a folder of `.orp`
project files.

The goal is concrete: **write a reader that gets your tracks, notes, tempo and
audio back out**, so you can bring the songs into something that still exists.

Orrery and its format are fictional. The files come from a generator, and the
point of a contrived case is that we can check every conclusion at the end.
Until then, every step has to be earned from what vizbin shows, not from what
we know. (The generator is the answer key. Don't open it yet.)

```sh
python examples/case-study/make_corpus.py
cd examples/case-study/corpus
```

```text
     224  examples/case-study/corpus/untitled.orp
   51768  examples/case-study/corpus/night_drive.orp
   73988  examples/case-study/corpus/night_drive_v2.orp
   14280  examples/case-study/corpus/glass_harbor.orp
```

Four files: an almost-empty project, two songs, and a later save of one of
them. That is a typical rescue folder, and the spread matters: a small file, a
big file and two closely related files each answer different questions.

## 1. Fingerprint everything

Start with the cheapest question: what kind of thing is this? `profile` gives a
fingerprint of each file; its first two lines are the headline:

```sh
vizbin profile untitled.orp night_drive.orp glass_harbor.orp | grep -A1 'bytes$'
```

```text
untitled.orp:  224 bytes
  entropy 3.10 bits/byte   printable 28%   distinct 46/256   head 4f52525903000000
--
night_drive.orp:  51768 bytes
  entropy 7.47 bits/byte   printable 28%   distinct 256/256   head 4f52525903000300
--
glass_harbor.orp:  14280 bytes
  entropy 4.28 bits/byte   printable 27%   distinct 250/256   head 4f52525903000200
```

Three things show up immediately:

- **All files start with the same bytes**: `4f 52 52 59` is `ORRY`, then
  `03 00`. That is a magic number and very probably a format version (3, as a
  little-endian 16-bit number).
- **Byte 6 differs** (`00`, `03`, `02`) while its neighbours stay the same. A
  byte that changes between projects while its neighbours don't is often a
  set of flags. Keep it in mind.
- **The entropy varies a lot**: 3.1 bits/byte for the empty project, 7.5 for
  `night_drive`. Something in that song is dense: compressed, encrypted, or
  media. `glass_harbor` sits in between.

## 2. Read the small file first

The empty project is the most useful file in the folder. It is the format with
almost no content, so whatever is in it is structure.

```sh
vizbin render untitled.orp -w 32 -m text -o untitled.svg
```

![untitled.orp in text mode](images/case-study-untitled-text.png)

Now the same view of the start of the big song:

```sh
vizbin render night_drive.orp -w 32 -m text --length 512 -o head.svg
```

![The first 512 bytes of night_drive.orp in text mode](images/case-study-head-text.png)

This one picture carries most of the early hypotheses:

- `ORRY` at offset 0, then mostly binary to the end of the first row: a
  **32-byte header**.
- Four-letter uppercase words appear in a row: `META`, `TMAP`, `TRKS`, `EVNT`.
  Every one is followed by a few non-text bytes and then content. That is the
  shape of a **chunked format** (tag, probably a length, then the payload), like
  RIFF, IFF or PNG.
- In `META`, the text is spaced out: `N i g h t   D r i v e`. Text with a zero
  byte between characters is almost always **UTF-16LE**. The title, `J. K.` and
  `rough mix, fix the hats` look like title, artist and comment.
- Under `TRKS`, the names `Drums`, `Bass`, `Keys`, `Lead` and `Vox take 3`
  start exactly **two rows apart**. At 32 bytes per row, that is a
  **64-byte track record**. Between the names, the same small blocks of bytes
  repeat in the same columns: per-track settings.

## 3. Find the event table

`EVNT` is the obvious candidate for the notes. Let vizbin find it:

```sh
vizbin find night_drive.orp EVNT
```

```text
'EVNT'  x2   0x1e4 0xca10
```

Two matches: the one we saw at `0x1e4`, and another at `0xca10`, near the very
end of a `0xca38`-byte file. Park that second one; it comes back later.

How far does it go? In a plain overview of the whole file, the top of the
image is a band of fine vertical stripes, which is what a table of short fixed
records looks like. At width 256 that band ends around row 28, about 7 KB in.
So take from the tag to just short of there (`0x1a00` bytes) and ask `infer`
what repeats:

```sh
vizbin render night_drive.orp -w 256 -m gray -o overview.svg
vizbin infer night_drive.orp --offset 0x1e4 --length 0x1a00
```

```text
night_drive.orp: 51768 bytes -> 256x203 [gray] -> overview.svg
night_drive.orp:
stride 12 bytes (period @ 12 (autocorr 0.70, 42% constant columns)); 554 complete records

   offset  size  kind      conf  evidence
  -------  ----  --------- ----  --------------------------------------------
  0x0000     4  bytes     0.40  low-entropy varying (~2.6 bits/byte)
  0x0004     1  bytes     0.60  small values in the printable range, not text-like
  0x0005     1  bytes     0.60  small values in the printable range, not text-like
  0x0006     2  counter   1.00  monotonic 16-bit int (little-endian), e.g. 0..3
  0x0008     2  bytes     0.40  low-entropy varying (~2.2 bits/byte)
  0x000a     2  reserved  1.00  constant zero (padding/reserved)

  6 fields covering 12/12 bytes
```

A 12-byte record (`suggest` ranked width 12 first for the whole file, too).
Read the fields as a musician would rather than literally:

- A 16-bit "counter" that only goes `0..3` is too small to be a count. The
  song has five track names, and one of them, `Vox take 3`, sounds like a
  recording rather than notes. Four note tracks would give exactly `0..3`, so
  this is probably a **track index**, with the events grouped by track.
- Bytes 4 and 5 are two separate one-byte values that stay in the printable
  range (32-127) without looking like text. That range is also exactly the
  range of **MIDI pitch and velocity**.
- The first four bytes are "low-entropy varying". In a note list, the usual
  suspect is a **time position**. Entropy alone can't confirm that; we'll
  need the actual values, record by record.
- Bytes 8-9 vary and 10-11 are always zero. Either a 16-bit field plus padding,
  or a 32-bit field whose values stay small. A **duration** fits either.

`infer` doesn't claim these meanings; it gives you the boundaries and the
statistics, and the domain knowledge does the rest. That is the right split.

## 4. Walk the chunks

If the four bytes after each tag are a length, they should point at the next
tag. Read them as numbers instead of bytes:

```sh
vizbin inspect night_drive.orp --offset 0x24 --as u32,u16
```

```text
offset 0x24 (36)
  bytes  59 00 00 00 03 00 01 16  |Y.......|
  u32    le 89                    be 1493172224
  u16    le 89                    be 22784
```

Little-endian 89 is plausible as a length; big-endian 1.5 billion is not, in a
51 KB file. Now find where the tags actually are:

```sh
vizbin find night_drive.orp META TMAP TRKS EVNT
```

```text
'META'  x2   0x20 0xc9ec
'TMAP'  x2   0x84 0xc9f8
'TRKS'  x2   0x98 0xca04
'EVNT'  x2   0x1e4 0xca10
```

Every tag appears twice, and all the second copies sit together, 12 bytes
apart, near the end of the file. Something down there lists the chunks. We'll
get to it; first, check the arithmetic on the first copies.

`META` at `0x20`, plus 4 bytes of tag and 4 of length, puts its content at
`0x28`. Add 89 and you land at `0x81`. But `TMAP` is at `0x84`: **three bytes
short**. Look at what's in between:

```sh
vizbin inspect night_drive.orp --offset 0x81 --as u8
```

```text
offset 0x81 (129)
  bytes  00 00 00 54 4d 41 50 0a  |...TMAP.|
  u8     0
```

Three zero bytes, then the tag. `0x84` is the next multiple of 4 after `0x81`,
so the hypothesis becomes: *tag, little-endian u32 length, payload, then zero
padding to a 4-byte boundary.* That makes predictions, so test them. The
lengths after `TMAP` and `TRKS` (at `0x88` and `0x9c`) read as 10 and 324:

- `TMAP`: `0x8c` + 10 = `0x96`, rounded up to 4 is `0x98`, which is `TRKS`.
- `TRKS`: `0xa0` + 324 = `0x1e4`, already aligned, which is `EVNT`.

Both predictions land exactly. `EVNT`'s length is 6856, which predicts the next
chunk at `0x1ec` + 6856 = `0x1cb4`, a tag we haven't seen yet:

```sh
vizbin inspect night_drive.orp --offset 0x1cb4 --as u32 --endian le
```

```text
offset 0x1cb4 (7348)
  bytes  41 55 44 49 4e ac 00 00  |AUDIN...|
  u32    le 1229215041
```

`AUDI`, right where the rule said it would be, followed by its own length.
The chunk structure is confirmed.

Walking the rest by hand would work, but `chunks` does it in one step. It tries
the common chunk layouts (tag or length first, 16- or 32-bit lengths in either
byte order, padding, a trailing checksum) and keeps the one that explains the
longest chain:

```sh
vizbin chunks night_drive.orp --offset 0x20
```

```text
0x20: 7 chunks (tag, then u32le length; padded to 4)
  #  offset  tag     length  payload  next
  -  ------  ------  ------  -------  ------
  0  0x20    'META'      89  0x28     0x84
  1  0x84    'TMAP'      10  0x8c     0x98
  2  0x98    'TRKS'     324  0xa0     0x1e4
  3  0x1e4   'EVNT'    6856  0x1ec    0x1cb4
  4  0x1cb4  'AUDI'   44110  0x1cbc   0xc90c
  5  0xc90c  'PLUG'     216  0xc914   0xc9ec
  6  0xc9ec  'META'      32  0xc9f4   0xca14
  chain ends: no tag at 0xca14 (bytes e4 01 00 00)
```

It settles on the same rule we worked out, and finds the last chunk, `PLUG`.
The seventh "chunk" is a different thing. It sits where the second copies of
the tags begin, its "length" of 32 is the offset of the first `META` (`0x20`),
and the walk dies right after it. A chain walker can't tell a table that starts
with a tag from a chunk, so where a chain ends is as informative as the chain
itself: the real chunks end at `0xc9ec`, and something else starts there.

## 5. Decode the header

Back to the 32-byte header. Read it as fields this time: after the 4-byte magic,
the version (`03 00`) looked like a u16, so try two u16s and then u32s to the
end of the header:

```sh
vizbin inspect night_drive.orp --offset 4 --as u16,u16,u32,u32,u32,u32,u32,u32 --endian le --record --count 1
```

```text
offset 0x4 (4), stride 28, up to 1 records
  #  offset  +0 u16le  +2 u16le  +4 u32le  +8 u32le  +12 u32le  +16 u32le  +20 u32le   +24 u32le
  -  ------  --------  --------  --------  --------  ---------  ---------  ----------  ---------
  0  0x4            3         3         6     51692      44100        960  1334500000          0
```

Run the same command on each file and line the rows up:

| file | +0 | +2 | +4 | +8 | +12 | +16 | +20 | +24 |
|---|---|---|---|---|---|---|---|---|
| `untitled.orp` | 3 | 0 | 4 | 172 | 44100 | 960 | 1301000000 | 0 |
| `night_drive.orp` | 3 | 3 | 6 | 51692 | 44100 | 960 | 1334500000 | 0 |
| `night_drive_v2.orp` | 3 | 3 | 6 | 73912 | 44100 | 960 | 1334900000 | 0 |
| `glass_harbor.orp` | 3 | 2 | 5 | 14216 | 48000 | 960 | 1351200000 | 0 |

Most of these are recognizable on sight:

- **+0 is the version**, 3 everywhere.
- **+12 is the sample rate**: 44100 and 48000 are the two standard audio rates.
- **+16 is 960 in every file.** In a sequencer, the usual constant beside the
  sample rate is the timing resolution: **960 ticks per quarter note**.
- **+20 is a Unix timestamp.** `date -u -r 1334500000` gives 15 April 2012,
  and the later save of `night_drive` is about four and a half days newer.
- **+24 is zero everywhere**: reserved.
- **+4 counts chunks.** `night_drive` has `META`, `TMAP`, `TRKS`, `EVNT`,
  `AUDI` and one more (6); the empty project has 4.
- **+2 behaves like flags.** It is 0 in the empty project and 3 in the song
  with a recorded vocal. We'll pin down the bits when we know what the other
  chunks are (step 8).
- **+8 is an offset.** 51692 is `0xc9ec`, which is exactly where `find`
  reported the second `META`. The header points at the cluster of tags near
  the end of the file.

Read that cluster as 12-byte records: a 4-character tag and two u32s.

```sh
vizbin inspect night_drive.orp --offset 0xc9ec --as a4,u32,u32 --endian le --record --count 8
```

```text
offset 0xc9ec (51692), stride 12, up to 8 records
  #  offset  +0 a4   +4 u32le  +8 u32le
  -  ------  ------  --------  --------
  0  0xc9ec  "META"        32        89
  1  0xc9f8  "TMAP"       132        10
  2  0xca04  "TRKS"       152       324
  3  0xca10  "EVNT"       484      6856
  4  0xca1c  "AUDI"      7348     44110
  5  0xca28  "PLUG"     51468       216
```

A **chunk directory**: each entry is a tag, the offset of that chunk, and its
payload length. It agrees with every number we worked out by hand in step 4,
and it names the sixth chunk, `PLUG`, which we hadn't reached yet. Six entries,
matching the count in the header. We asked for 8 and got 6 because only 4 bytes
remain after the directory, too few for another entry:

```sh
vizbin inspect night_drive.orp --offset 0xca34 --as u32 --endian le
```

```text
offset 0xca34 (51764)
  bytes  b8 24 96 c8  |.$..|
  u32    le 3365283000
```

Four bytes at the very end of the file that look random. A checksum is the usual
suspect; we'll come back to it.

## 6. Read the tracks

The text view showed track names 64 bytes apart, starting right after the
`TRKS` header. Start reading at the payload (`0xa0`) with a 32-byte name and
the small fields after it:

```sh
vizbin inspect night_drive.orp --offset 0xa0 --as a32,u8,u8,u8,u8,f32,i16 --endian le --record --stride 64 --count 5
```

```text
offset 0xa0 (160), stride 64, up to 5 records
  #  offset  +0 a32                        +32 u8  +33 u8  +34 u8  +35 u8  +36 f32le   +40 i16le
  -  ------  ----------------------------  ------  ------  ------  ------  ----------  ---------
  0  0xa0    "\x05\x00@\x00Drums"               0       0       0       0  1.0762e-42          0
  1  0xe0    "\x00\x00\x00\x00Bass"             0       0       0       0  1.7937e-42          0
  2  0x120   "\x00\x00\x00\x00Keys"             0       0       0       0  3.2286e-42          0
  3  0x160   "\x00\x00\x00\x00Lead"             0       0       0       0  4.3048e-42          0
  4  0x1a0   "\x00\x00\x00\x00Vox take 3"       0       0       0       0  5.0237e-42          0
```

Every name has four bytes in front of it, so we started four bytes too early.
The same thing happened with `EVNT`: the payload begins with a small header of
its own. Read those four bytes:

```sh
vizbin inspect night_drive.orp --offset 0x9c --as u32,u16,u16 --endian le --record --count 1
```

```text
offset 0x9c (156), stride 8, up to 1 records
  #  offset  +0 u32le  +4 u16le  +6 u16le
  -  ------  --------  --------  --------
  0  0x9c         324         5        64
```

The chunk length (324), then **5 tracks of 64 bytes each**: 4 + 5 × 64 = 324.
Start at `0xa4`, and read the whole record this time:

```sh
vizbin inspect night_drive.orp --offset 0xa4 --as a32,u8,u8,u8,u8,f32,i16,u16,u32,u32,u32 --endian le --record --stride 64 --count 5
```

```text
offset 0xa4 (164), stride 64, up to 5 records
  #  offset  +0 a32        +32 u8  +33 u8  +34 u8  +35 u8  +36 f32le  +40 i16le  +42 u16le  +44 u32le  +48 u32le  +52 u32le
  -  ------  ------------  ------  ------  ------  ------  ---------  ---------  ---------  ---------  ---------  ----------
  0  0xa4    "Drums"            0       3       0       0       -2.5          0          0          0        224  4294967295
  1  0xe4    "Bass"             0       5       0       0         -4       -120          0        224        128  4294967295
  2  0x124   "Keys"             0       9       0       0         -8        250          0        352         96  4294967295
  3  0x164   "Lead"             0      12       0       0         -6       -300          0        448        123  4294967295
  4  0x1a4   "Vox take 3"       1      14       0       0         -3          0          0          0          0           0
```

Everything now lines up, and most of it reads like a mixer:

- **+36 is the fader**, a float in decibels: -2.5, -4, -8.
- **+40 is the pan**: negative left, positive right, zero centre.
- **+32 is the track kind**: 0 for the four instrument tracks, 1 for the vocal.
  The note tracks are exactly the ones the `EVNT` track index counts (`0..3`).
- **+44 and +48 are where each track's notes are**: a first index into `EVNT`
  and a count. 0 + 224 = 224, 224 + 128 = 352, 352 + 96 = 448, and
  448 + 123 = 571, which turns out to be the number of note records (step 7). The
  notes are stored track by track.
- **+52 is 4294967295 (`0xffffffff`, "none") for note tracks and 0 for the
  vocal**: an index into something else, probably the audio in `AUDI`.
- **+33** is a small different number per track: probably a colour, but nothing
  in the files can confirm that.

The later save of the same song is the best test for the rest. Same command on
`night_drive_v2.orp`, with a sixth record:

```text
  0  0xa4    "Drums"            0       3       0       0       -2.5          0          0          0        224  4294967295
  1  0xe4    "Bass"             0       5       0       0         -4       -120          0        224        128  4294967295
  2  0x124   "Pads"             0       9       0       0         -8        250          0        352         96  4294967295
  3  0x164   "Lead"             0      12       1       0         -6       -300          0        448        123  4294967295
  4  0x1a4   "Vox take 3"       1      14       0       0         -3          0          0          0          0           0
  5  0x1e4   "Riser"            1       2       0       0        -10          0          0          0          0           1
```

`Keys` was renamed `Pads`. A second audio track, `Riser`, has appeared, and its
+52 is 1, the second audio item, which supports the clip-index reading. And
`Lead` has a 1 at **+34**: an on/off switch that was flipped between saves. On a
mixer channel, that's mute or solo; with +35 sitting beside it, probably one
each. The last 8 bytes of every record (`--offset 0xdc --as u64 --stride 64`)
read 0: reserved.

## 7. Read the notes

`EVNT`'s payload starts at `0x1ec`. The obvious first try is to read the first
field of each 12-byte record from there:

```sh
vizbin inspect night_drive.orp --offset 0x1ec --as u32 --endian le --stride 12 --count 6
```

```text
offset 0x1ec (492), stride 12, up to 6 records
  #  offset  u32le
  -  ------  -----
  0  0x1ec     571
  1  0x1f8     120
  2  0x204      60
  3  0x210      60
  4  0x21c     120
  5  0x228     120
```

That doesn't look like a time position: it never increases. But the first
value is different from the rest, and 571 is suspicious. The payload is 6856
bytes, and 4 + 571 × 12 = 6856 exactly. Like `TRKS`, the payload starts with a
count: **571 records**, starting four bytes later, at `0x1f0`. (The values
above were the last field of each record, read out of step.)

Shift by four, and read the record with the field boundaries `infer` found:

```sh
vizbin inspect night_drive.orp --offset 0x1f0 --as u32,u8,u8,u16,u32 --endian le --record --count 10
```

```text
offset 0x1f0 (496), stride 12, up to 10 records
  #  offset  +0 u32le  +4 u8  +5 u8  +6 u16le  +8 u32le
  -  ------  --------  -----  -----  --------  --------
  0  0x1f0          0     36    101         0       120
  1  0x1fc          0     42     52         0        60
  2  0x208        480     42     52         0        60
  3  0x214        960     36    111         0       120
  4  0x220        960     38     95         0       120
  5  0x22c        960     42     73         0        60
  6  0x238       1440     42     75         0        60
  7  0x244       1920     36    109         0       120
  8  0x250       1920     42     58         0        60
  9  0x25c       2400     42     69         0        60
```

Now it reads like music:

- **+0 is a time position in ticks.** It never decreases, several notes share a
  tick (they sound together), and every value is a multiple of 480. At the
  header's 960 ticks per quarter note, that is a grid of **eighth notes**.
- **+4 is the MIDI pitch.** 36, 38 and 42 are the General MIDI drum-kit notes
  for kick, snare and closed hi-hat, on track 0, which is `Drums`.
- **+5 is velocity.** The kicks are loud (101, 111, 109), the hi-hats soft
  (52 to 75), the snare in between (95).
- **+6 is the track index**, as `infer` suggested.
- **+8 is a duration** in ticks: short, as drum hits are. 120 ticks for the
  kick and snare, 60 for the hats: an eighth and a sixteenth of a beat. `infer` saw its top two bytes as always zero,
  so this is either a u32 or a u16 plus padding; reading it as a u32 gives the
  same values either way.

The note record:

| offset | size | field |
|---|---|---|
| 0 | 4 | tick (u32) |
| 4 | 1 | pitch |
| 5 | 1 | velocity |
| 6 | 2 | track index (u16) |
| 8 | 4 | duration in ticks (u32, or u16 + padding) |

## 8. Find the audio

The directory says `AUDI` starts at `0x1cb4` and is 44110 bytes long, most of the
file. The track table already hinted at what it is: `Vox take 3` is the one
track with no notes, and it points at item 0 of something. Start the way that
worked for `TRKS` and `EVNT`, with the first few bytes of the payload:

```sh
vizbin inspect night_drive.orp --offset 0x1cbc --as u16,u32,u8,u8,u16 --endian le --record --count 1
```

```text
offset 0x1cbc (7356), stride 10, up to 1 records
  #  offset  +0 u16le  +2 u32le  +6 u8  +7 u8  +8 u16le
  -  ------  --------  --------  -----  -----  --------
  0  0x1cbc         1     22050      1     16         0
```

A count of 1 (one clip, for the one audio track). Then **22050**, exactly half
the header's sample rate of 44100. Then **1** and **16**: one channel, 16 bits
per sample. If 22050 is the number of samples, they take 22050 × 2 bytes, and
2 + 8 + 44100 = 44110, the chunk's length to the byte.

That's a strong arithmetic case for 22050 being a count. What it doesn't settle
is the clip's duration. 22050 is also a standard sample rate, so it could just
as well be the clip's *own* rate, with the clip holding one second at that
rate; the byte count would be identical. Played at the project's 44.1 kHz it's
half a second; at its own rate, a full second, an octave lower. Keep both
readings in mind. Now look at the samples themselves, which
start at `0x1cc6`, through the usual byte-oriented eyes:

```sh
vizbin contact night_drive.orp --offset 0x1cc6 --length 44100 --modes gray,s16le -w 256 -o audio.png
```

![The same 44100 bytes as gray bytes (left) and as 16-bit samples (right)](images/case-study-audio.png)

On the left, one byte per pixel: static, indistinguishable from compressed data.
On the right, the same bytes in `s16le` mode, one signed 16-bit little-endian
sample per pixel (silence is mid-gray, positive is lighter, negative darker):
smooth, flowing bands. That is what a continuous signal looks like. Each
sample's high byte moves slowly; only its low byte looks random, and byte by
byte, the randomness wins.

`profile` makes the same distinction across the whole file:

```sh
vizbin profile night_drive.orp
```

```text
night_drive.orp:  51768 bytes
  entropy 7.47 bits/byte   printable 28%   distinct 256/256   head 4f52525903000300
  byte-classes: nul 8%  whitespace 5%  ascii 25%  control 18%  high 43%
  record stride: 4  (try: vizbin infer night_drive.orp)
  regions (3):
    0x00000000      8192  binary     entropy 3.77
    0x00002000     43008  pcm16le    entropy 7.32
    0x0000c800       568  code       entropy 6.95
```

The regions are the interesting part. The middle one is high entropy, but
smooth when read as 16-bit little-endian samples: `pcm16le`. (Regions are
measured in 1 KB windows, so the boundaries are approximate; the directory has
the exact ones. The whole-file "record stride: 4" is a guess over a file that
mixes several kinds of data; step 3 already found the note records' real size
by measuring just their table.)

The values agree. The first samples ramp up from silence, the start of a
fade-in:

```sh
vizbin inspect night_drive.orp --offset 0x1cc6 --as i16 --endian le --stride 2 --count 12
```

```text
offset 0x1cc6 (7366), stride 2, up to 12 records
  #   offset  i16le
  --  ------  -----
   0  0x1cc6      0
   1  0x1cc8      0
   2  0x1cca      0
   3  0x1ccc      1
   4  0x1cce      2
   5  0x1cd0      3
   6  0x1cd2      4
   7  0x1cd4      5
   8  0x1cd6      6
   9  0x1cd8      8
  10  0x1cda     10
  11  0x1cdc     11
```

So `AUDI` holds `Vox take 3`: 22050 mono 16-bit samples, with a small header
in front: sample count, channels, bits, and two reserved bytes. Played at the
project's rate, that's half a second.

That also settles the header's flags. `find` shows which files have which
chunks:

```sh
for f in untitled.orp glass_harbor.orp night_drive.orp; do echo "== $f"; vizbin find $f AUDI PLUG; done
```

```text
== untitled.orp
'AUDI'  x0   -
'PLUG'  x0   -
== glass_harbor.orp
'AUDI'  x0   -
'PLUG'  x2   0x36f8 0x37b8
== night_drive.orp
'AUDI'  x2   0x1cb4 0xca1c
'PLUG'  x2   0xc90c 0xca28
```

The flags were 0, 2 and 3. **Bit 0 means the file has audio; bit 1 means it
has a `PLUG` chunk.**

## 9. Read the song's name and tempo

The text view back in step 2 showed the song's title in `META` spaced out, a
zero after every letter. The directory says the chunk's content is 89 bytes
starting at `0x28`; a plain hex dump of the whole chunk, tag and length
included, shows it best:

```sh
vizbin dump night_drive.orp --offset 0x20 --length 100
```

```text
00000020  4d 45 54 41 59 00 00 00  03 00 01 16 00 4e 00 69  |METAY........N.i|
00000030  00 67 00 68 00 74 00 20  00 44 00 72 00 69 00 76  |.g.h.t. .D.r.i.v|
00000040  00 65 00 02 0a 00 4a 00  2e 00 20 00 4b 00 2e 00  |.e....J... .K...|
00000050  03 2e 00 72 00 6f 00 75  00 67 00 68 00 20 00 6d  |...r.o.u.g.h. .m|
00000060  00 69 00 78 00 2c 00 20  00 66 00 69 00 78 00 20  |.i.x.,. .f.i.x. |
00000070  00 74 00 68 00 65 00 20  00 68 00 61 00 74 00 73  |.t.h.e. .h.a.t.s|
00000080  00 00 00 00                                       |....|
```

A letter, then a zero, for every character: UTF-16, little-endian, the usual
text encoding on Windows. Three strings: a title, a name, and what reads like a
note to self. And there's a pattern in front of the text that matches the
chunks we already know: a small count, then something per entry. Read the first
five bytes after the length as fields:

```sh
vizbin inspect night_drive.orp --offset 0x28 --as u16,u8,u16 --endian le --record --count 1
```

```text
offset 0x28 (40), stride 5, up to 1 records
  #  offset  +0 u16le  +2 u8  +3 u16le
  -  ------  --------  -----  --------
  0  0x28           3      1        22
```

Three entries. The first has a 1 and then 22, and "Night Drive" is 11
characters, 22 bytes in UTF-16. So each entry is a one-byte key, a two-byte
length in bytes, then the text. `wN` reads N bytes as UTF-16:

```sh
vizbin inspect night_drive.orp --offset 0x2d --as w22 --endian le
```

```text
offset 0x2d (45)
  bytes  4e 00 69 00 67 00 68 00 74 00 20 00 44 00 72 00 69 00 76 00 65 00  |N.i.g.h.t. .D.r.i.v.e.|
  w22    le "Night Drive"
```

The next entry starts right after, at `0x2d` + 22 = `0x43`, and the one after
that at `0x43` + 3 + 10 = `0x50`:

```sh
vizbin inspect night_drive.orp --offset 0x43 --as u8,u16,w10 --endian le --record --count 1
vizbin inspect night_drive.orp --offset 0x50 --as u8,u16,w46 --endian le --record --count 1
```

```text
offset 0x43 (67), stride 13, up to 1 records
  #  offset  +0 u8  +1 u16le  +3 w10le
  -  ------  -----  --------  --------
  0  0x43        2        10  "J. K."
offset 0x50 (80), stride 49, up to 1 records
  #  offset  +0 u8  +1 u16le  +3 w46le
  -  ------  -----  --------  -------------------------
  0  0x50        3        46  "rough mix, fix the hats"
```

That entry ends at `0x50` + 3 + 46 = `0x81`, exactly where step 4 found the
chunk's 89 bytes ending. **Key 1 is the title, key 2 the artist, key 3 a
note.** The empty project has two entries, and the artist is there with a
length of 0, so a key is written even when its field is empty:

```sh
vizbin inspect untitled.orp --offset 0x28 --as u16,u8,u16,w16,u8,u16 --endian le --record --count 1
```

```text
offset 0x28 (40), stride 24, up to 1 records
  #  offset  +0 u16le  +2 u8  +3 u16le  +5 w16le    +21 u8  +22 u16le
  -  ------  --------  -----  --------  ----------  ------  ---------
  0  0x28           2      1        16  "Untitled"       2          0
```

`TMAP` is shorter. In `night_drive.orp` it's 10 bytes, and the count-first
pattern fits it too:

```sh
vizbin inspect night_drive.orp --offset 0x8c --as u16,u32,u32 --endian le --record --count 1
```

```text
offset 0x8c (140), stride 10, up to 1 records
  #  offset  +0 u16le  +2 u32le  +6 u32le
  -  ------  --------  --------  --------
  0  0x8c           1         0    104000
```

One entry: 0 and 104000. In `glass_harbor.orp` the chunk is 26 bytes, enough
for three:

```sh
vizbin inspect glass_harbor.orp --offset 0x88 --as a4,u32,u16 --endian le --record --count 1
vizbin inspect glass_harbor.orp --offset 0x92 --as u32,u32 --endian le --record --count 3
```

```text
offset 0x88 (136), stride 10, up to 1 records
  #  offset  +0 a4   +4 u32le  +8 u16le
  -  ------  ------  --------  --------
  0  0x88    "TMAP"        26         3
offset 0x92 (146), stride 8, up to 3 records
  #  offset  +0 u32le  +4 u32le
  -  ------  --------  --------
  0  0x92           0     92000
  1  0x9a       61440     96000
  2  0xa2       92160     88000
```

The second column is a tempo in thousandths of a beat per minute: 92, 96 and 88
BPM, all plausible, and stored that way so a tempo like 92.5 survives. The first
column is when each tempo starts, in ticks. At 960 ticks per beat, 61440 is beat
64 and 92160 is beat 96: if the song is in 4/4, bars 17 and 25. Tempo changes on
8-bar boundaries are what a song looks like. **`TMAP` is a list of (tick, BPM × 1000).**
`night_drive` runs at 104 BPM from the start.

## 10. Open the plugin chunk

The directory puts `PLUG` at 51468 (`0xc90c`), so its content starts at
`0xc914`. The pattern from the other chunks, a count first, holds:

```sh
vizbin inspect night_drive.orp --offset 0xc914 --as u16,a4,u32 --endian le --record --count 1
```

```text
offset 0xc914 (51476), stride 10, up to 1 records
  #  offset  +0 u16le  +2 a4   +6 u32le
  -  ------  --------  ------  --------
  0  0xc914         2  "1BVR"       123
```

Two plugins. Then four letters, `1BVR`, and a length. The next bytes give the
rest away to anyone who has seen them before:

```sh
vizbin inspect night_drive.orp --offset 0xc91e --as u8
```

```text
offset 0xc91e (51486)
  bytes  78 da 01 70 00 8f ff 70  |x..p...p|
  u8     120
```

`78 da` is how a zlib stream usually begins. `inflate` tests that:

```sh
vizbin inflate night_drive.orp --offset 0xc91e -o rvb1.bin
```

```text
0xc91e  zlib stream, 123 bytes (ends at 0xc999)
  inflates to 112 bytes; adler-32 checks out
  first block is stored: the data inside was not actually compressed
  out    70 72 65 73 65 74 2d 35 32 35 36 34 32 33 31 00 79 8c 59 3f 22 b5 04 3f af 4c 8a 3d 4f e6 65 3f  |preset-52564231.y.Y?"..?.L.=O.e?|
  wrote 112 bytes to rvb1.bin
```

It's a real zlib stream, it ends exactly 123 bytes later as the length said,
and its checksum agrees. It's also not compressed: zlib gave up and stored the
bytes as they were, which happens when data doesn't compress. That's also why
the end of the file read as "code" to `profile` rather than "compressed".

Inside is a name, `preset-52564231`, a zero, and 96 more bytes in which every
fourth byte is `3d` to `3f`: the top byte of a small positive float. As 32-bit
floats:

```sh
vizbin inspect rvb1.bin --offset 16 --as f32 --endian le --stride 4 --count 6
```

```text
offset 0x10 (16), stride 4, up to 6 records
  #  offset  f32le
  -  ------  ---------
  0  0x10       0.8498
  1  0x14     0.518389
  2  0x18    0.0675291
  3  0x1c     0.898045
  4  0x20     0.667767
  5  0x24    0.0337005
```

With `--count 24`, all 24 land between 0 and 1: knob positions, normalised,
the way plugin hosts usually store parameters. What do they mean? Only the plugin knew, and it's gone
with the sequencer. What we *can* recover is which plugin it was. Read the four
letters as a number, in hex:

```sh
vizbin inspect night_drive.orp --offset 0xc916 --as u32,u32 --endian le --hex --record --count 1
```

```text
offset 0xc916 (51478), stride 8, up to 1 records
  #  offset  +0 u32le    +4 u32le
  -  ------  ----------  --------
  0  0xc916  0x52564231      0x7b
```

`52564231` is the number in the preset's name, and as ASCII it spells `RVB1`.
The ID is a four-letter code stored as a little-endian number, which is why it
reads backwards as text. The second plugin starts where the first stream ends:

```sh
vizbin inspect night_drive.orp --offset 0xc999 --as a4,u32 --endian le --record --count 1
vizbin inflate night_drive.orp --offset 0xc9a1
```

```text
offset 0xc999 (51609), stride 8, up to 1 records
  #  offset  +0 a4   +4 u32le
  -  ------  ------  --------
  0  0xc999  "PMOC"        75
0xc9a1  zlib stream, 75 bytes (ends at 0xc9ec)
  inflates to 64 bytes; adler-32 checks out
  first block is stored: the data inside was not actually compressed
  out    70 72 65 73 65 74 2d 34 33 34 66 34 64 35 30 00 26 06 c4 3e fe d8 1c 3f f5 7a 1d 3f 5c b0 14 3f  |preset-434f4d50.&..>...?.z.?\..?|
```

`PMOC` is `COMP` backwards, its preset name carries its ID, and 64 − 16 leaves
48 bytes, 12 floats. The stream ends at `0xc9ec`, exactly where the directory
begins. **`PLUG` is a count, then for each plugin a four-letter ID, a
length, and a zlib stream holding a preset name and its parameters.** A reverb
and a compressor, by the look of the names.

## 11. The last four bytes

Step 5 left four bytes at the end of the file that look random. Random-looking
values at the end of a file are usually a checksum. `checksum` tests the common
ones over the ranges such a field usually covers:

```sh
for f in untitled glass_harbor night_drive night_drive_v2; do echo "== $f.orp"; vizbin checksum $f.orp --at -4; done
```

```text
== untitled.orp
value at 0xdc: f1 27 8e 11
  crc32  of 0x0..0xdc  everything before the field (le)
  xor8   of 0x0..0xdc  everything before the field, inverted  [weak: 8-bit, 1 in 256 by chance]
  (2 matches among 29 combinations)
== glass_harbor.orp
value at 0x37c4: f4 b7 6f 58
  crc32  of 0x0..0x37c4  everything before the field (le)
  (1 match among 29 combinations)
== night_drive.orp
value at 0xca34: b8 24 96 c8
  crc32  of 0x0..0xca34  everything before the field (le)
  (1 match among 29 combinations)
== night_drive_v2.orp
value at 0x12100: aa f6 85 de
  crc32  of 0x0..0x12100  everything before the field (le)
  (1 match among 29 combinations)
```

CRC-32 of everything before it, in all four files. The `xor8` hit in
`untitled.orp` is the kind of coincidence a one-byte check produces about once
in 256 tries, and it doesn't repeat in the other files. **The last four bytes
are a CRC-32 of the rest of the file.** A reader can use it to tell a damaged
project from a misread one. A writer would have to update it, or Orrery would
probably refuse the file.

## 12. Compare the two saves

`night_drive_v2.orp` is a later save of the same song, 22220 bytes bigger. Step
6 already caught a renamed track and a flipped switch by reading both. `diff`
shows everything that changed, with offsets in both files:

```sh
vizbin diff night_drive.orp night_drive_v2.orp
```

```text
night_drive.orp (51768 bytes) vs night_drive_v2.orp (73988 bytes)
  69.8% identical (block 18); 9 changed region(s)
    replace  A:0x0000000c-0x0000001b  B:0x0000000c-0x0000001b  (15 bytes)
    replace  A:0x00000092-0x000000a1  B:0x00000092-0x000000a1  (15 bytes)
    replace  A:0x00000124-0x00000127  B:0x00000124-0x00000127  (3 bytes)
    replace  A:0x00000186-0x00000187  B:0x00000186-0x00000187  (1 bytes)
    insert   A:                  —  B:0x000001d9-0x00000219  (+64 bytes)
    replace  A:0x00001cb8-0x00001cbd  B:0x00001cf8-0x00001cfd  (5 bytes)
    replace  A:0x0000c90a-0x0000c915  B:0x0000c94a-0x00011f7d  (22067 bytes)
    insert   A:                  —  B:0x00012054-0x000120b8  (+100 bytes)
    replace  A:0x0000ca0c-0x0000ca38  B:0x000120d8-0x00012104  (44 bytes)
```

With the map built so far, every line can be named:

- **`0xc`–`0x1b`**: header fields: the directory offset at `0xc` (the
  directory moved) and the save time at `0x18` (step 5's +8 and +20). The bytes
  between them didn't change, but they're too short for `diff` to anchor on, so
  it reports one region.
- **`0x92`–`0xa1`**: the tempo (104000 → 106000 thousandths, 104 → 106 BPM),
  the `TRKS` length and its track count.
- **`0x124`**: three letters of track 2's name, `Keys` → `Pads`.
- **`0x186`**: track 3's byte at +34, `Lead`'s switch.
- **64 bytes inserted** into the track table: one more track record. `diff`
  puts it at `0x1d9`, but the end of one record looks like the end of the next,
  so any position in that stretch would explain the change equally well. On
  the record grid (`0xa4` + 5 × 64) it's `0x1e4`: a sixth track, `Riser`.
- **`0x1cf8`** in the new file: `AUDI`'s length and clip count. Everything from
  here on sits 64 bytes later, and `diff` lines it up anyway.
- **22067 bytes** where the old file's audio ended and `PLUG` began: a second
  clip, plus `PLUG`'s new length and count.
- **100 bytes inserted** before the directory: a third plugin.
- **The directory and the CRC**, which change whenever anything does.

The new clip and the new plugin read with the same commands as before:

```sh
vizbin inspect night_drive_v2.orp --offset 0x1cf4 --as a4,u32,u16 --endian le --record --count 1
vizbin inspect night_drive_v2.orp --offset 0xc94a --as u32,u8,u8,u16 --endian le --record --count 1
vizbin inspect night_drive_v2.orp --offset 0x12054 --as u32,u32 --endian le --hex --record --count 1
```

```text
offset 0x1cf4 (7412), stride 10, up to 1 records
  #  offset  +0 a4   +4 u32le  +8 u16le
  -  ------  ------  --------  --------
  0  0x1cf4  "AUDI"     66168         2
offset 0xc94a (51530), stride 8, up to 1 records
  #  offset  +0 u32le  +4 u8  +5 u8  +6 u16le
  -  ------  --------  -----  -----  --------
  0  0xc94a     11025      1     16         0
offset 0x12054 (73812), stride 8, up to 1 records
  #  offset   +0 u32le    +4 u32le
  -  -------  ----------  --------
  0  0x12054  0x44454c59      0x5b
```

Two clips now; the second is 11025 samples (a quarter of a second at the
project's rate, and again a standard sample rate in its own right), right after
the first clip's samples (`0xc90a` in the old file, plus the 64-byte shift),
with the same 8-byte header. That confirms the clip layout: clips follow each
other, each with its own header, and `Riser`'s +52 of 1 points at the second.
The new plugin is `DELY` (presumably a delay) with a 91-byte stream.

One thing the diff did *not* show: any change in `EVNT`. Nothing is reported
between the track table and `AUDI`, so the notes are unchanged, just 64 bytes
later. A byte-for-byte comparison would have called all of them changed.

## 13. Write the reader

Every chunk is now accounted for, and so is every byte between them. The reader
is a translation of the steps above into Python, standard library only:
[`examples/case-study/orrery.py`](../examples/case-study/orrery.py). It reads
the header, checks the CRC, finds the chunks through the directory (and checks
that each entry points at a chunk with the same tag and length), then decodes
each chunk the way the steps did. Anything it couldn't pin down keeps a neutral
name: the two per-track switches are `switch_34` and `switch_35`, and the
colour number stays a number. Track names were plain ASCII in every file, so
it decodes them as UTF-8, which reads ASCII the same and handles accents if a
project has them.

The point of the exercise was getting the songs out, so it also exports them:
a Standard MIDI File with the tempo map, track names and notes; a WAV file per
audio clip; and a JSON file with everything else, including the mixer settings
and plugin parameters for re-creating the mix by hand.

```sh
python ../orrery.py night_drive_v2.orp -o v2out
```

```text
night_drive_v2.orp: 'Night Drive' by J. K.
  saved 1334900000  44100 Hz  960 ppq  crc ok
  notes: rough mix, fix the hats
  tempo: 106 BPM @ 0
  track 'Drums'        224 notes  -2.5 dB  pan +0
  track 'Bass'         128 notes  -4.0 dB  pan -120
  track 'Pads'         96 notes   -8.0 dB  pan +250
  track 'Lead'         123 notes  -6.0 dB  pan -300  switch A
  track 'Vox take 3'   clip 0     -3.0 dB  pan +0
  track 'Riser'        clip 1     -10.0 dB  pan +0
  clip 0: 22050 samples (0.500 s), 1 ch, 16-bit
  clip 1: 11025 samples (0.250 s), 1 ch, 16-bit
  plugin RVB1 preset 'preset-52564231', 24 params
  plugin COMP preset 'preset-434f4d50', 12 params
  plugin DELY preset 'preset-44454c59', 16 params
  wrote v2out/song.mid
  wrote v2out/clip0_Vox_take_3.wav
  wrote v2out/clip1_Riser.wav
  wrote v2out/project.json
```

All four files read without complaint and all four CRCs check out, which is
the strongest evidence available without the original program: a misread
length or offset anywhere would have broken the chunk walk, the directory
check or the note ranges. The MIDI file is a standard type-1 file at 960
ticks per beat, which sequencers import directly. Each note track goes to its
own MIDI channel in track order, so the drums land on channel 1,
not the General MIDI drum channel 10; that's the reader's choice, not
something the format says, and easy to change on import.

## 14. Check the answers

Now open the answer key, [`make_corpus.py`](../examples/case-study/make_corpus.py).
Its docstring describes the format, and its last lines list what went into
each file. Here's how the investigation did:

| finding | the key says | verdict |
|---|---|---|
| header fields, chunk layout, 4-byte padding, directory | as found | right |
| last four bytes: CRC-32 of everything before | as found | right |
| `META`: key, byte length, UTF-16LE text; 1 title, 2 artist, 3 note | 3 is "comment" | right |
| `TMAP`: (tick, BPM × 1000) | as found | right |
| track +33 "probably a colour" | palette index | right guess |
| track +34 and +35 "mute or solo, probably one each" | +34 mute, +35 solo | right guess; which was which couldn't be told, since only +34 is ever set |
| track pan "negative left, positive right" | signed, −1000 to 1000 | consistent; the key doesn't say which side is negative, and the scale was unknowable, since no file pans hard |
| track names | UTF-8 | not determinable: every name is ASCII |
| note duration "u32, or u16 + padding" | u32 | right to leave open |
| clip header and samples | as found | right |
| clip's first number: a sample count at the project's rate, or the clip's own rate | sample count; clips play at the project's rate | right reading, but the files couldn't rule out the other: both clips' lengths are standard rates |
| `PLUG`: ID, length, zlib stream of name + floats | state compressed at the maximum level | right; zlib stored it because random-looking floats don't compress |

Nothing was wrong; five things were unknowable from these four files, and the
investigation said so instead of guessing. That's the honest limit of reverse
engineering from samples: you learn what the files exercise. A project with a
soloed track, a hard-panned track, an accented track name, a very long note or
a clip of an odd length would have settled the rest, which is the usual next
move when you can still make more files. When
you can't, say what you don't know, the way the reader's neutral field names
do.

## What it took

Looking back, each kind of question had its tool:

- **What is this?** `profile` for entropy, byte classes and regions;
  `render -m text` and contact sheets to see text and structure at a glance.
- **Where is it?** `find` for every occurrence of a tag; the directory, once
  found, for exact boundaries.
- **What are these bytes?** `inspect --as` to read them as integers, floats or
  text (`aN`, `wN` for UTF-16, `--hex` for codes), down a column with
  `--stride` or as whole records with `--record`.
- **How big is a record?** `infer`, which also drafted the note fields.
- **Is this audio?** `-m s16le` to see samples, `profile` to label them.
- **Is this compressed?** `inflate`, which says where a stream ends and whether
  it really decompresses.
- **Is this a checksum?** `checksum`, which tries the usual algorithms over the
  usual ranges.
- **What changed?** `diff` between two saves, which lines files up even when
  everything after an edit has moved.

None of the steps needed a disassembler or the original program. They needed a
few files, a way to look at them, and the discipline to believe only what the
tools showed.
