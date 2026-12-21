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
     224  untitled.orp
   51768  night_drive.orp
   73988  night_drive_v2.orp
   14280  glass_harbor.orp
```

Four files: an almost-empty project, two songs, and a later save of one of
them. That is a typical rescue folder, and the spread matters: a small file, a
big file and two closely related files each answer different questions.

## 1. Fingerprint everything

Start with the cheapest question: what kind of thing is this?

```sh
vizbin profile *.orp
```

```text
untitled.orp:  224 bytes
  entropy 3.10 bits/byte   printable 28%   distinct 46/256   head 4f52525903000000
night_drive.orp:  51768 bytes
  entropy 7.47 bits/byte   printable 28%   distinct 256/256   head 4f52525903000300
glass_harbor.orp:  14280 bytes
  entropy 4.28 bits/byte   printable 27%   distinct 249/256   head 4f52525903000200
...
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
  byte between characters is almost always **UTF-16LE**. The title, `S. V.` and
  `rough mix, fix the hats` look like title, artist and comment.
- Under `TRKS`, the names `Drums`, `Bass`, `Keys`, `Lead` and `Vox take 3`
  start exactly **two rows apart**. At 32 bytes per row, that is a
  **64-byte track record**. Between the names, the same small blocks of bytes
  repeat in the same columns: per-track settings.

## 3. Find the event table

`EVNT` is the obvious candidate for the notes. Let vizbin find it:

```sh
vizbin render night_drive.orp --find EVNT -w 12 -m text -o /dev/null
```

```text
night_drive.orp: found 'EVNT' at 0x1e4 (484); window [0x0, +8192]
```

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
stride 12 bytes (period @ 12 (autocorr 0.70, 42% constant columns)); 554 complete records

   offset  size  kind      conf  evidence
  -------  ----  --------- ----  --------------------------------------------
  0x0000     4  bytes     0.40  low-entropy varying (~2.6 bits/byte)
  0x0004     2  string    1.00  printable ASCII across records
  0x0006     2  counter   1.00  monotonic 16-bit int (little-endian), e.g. 0..3
  0x0008     2  bytes     0.40  low-entropy varying (~2.2 bits/byte)
  0x000a     2  reserved  1.00  constant zero (padding/reserved)
```

A 12-byte record (`suggest` ranked width 12 first for the whole file, too).
Read the fields as a musician would rather than literally:

- A 16-bit "counter" that only goes `0..3` is too small to be a count. The
  song has five track names, and one of them, `Vox take 3`, sounds like a
  recording rather than notes. Four note tracks would give exactly `0..3`, so
  this is probably a **track index**, with the events grouped by track.
- The 2-byte "string" is two bytes that happen to be printable. Bytes in the
  ASCII range 32-127 are also exactly the range of **MIDI pitch and velocity**.
  Two one-byte fields, not a string.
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
for t in META TMAP TRKS EVNT; do vizbin render night_drive.orp --find $t -o /dev/null; done
```

```text
night_drive.orp: found 'META' at 0x20 (32); ...
night_drive.orp: found 'TMAP' at 0x84 (132); ...
night_drive.orp: found 'TRKS' at 0x98 (152); ...
night_drive.orp: found 'EVNT' at 0x1e4 (484); ...
```

Check the arithmetic. `META` at `0x20`, plus 4 bytes of tag and 4 of length,
puts its content at `0x28`. Add 89 and you land at `0x81`. But `TMAP` is at
`0x84`: **three bytes short**. Look at what's in between:

```sh
vizbin inspect night_drive.orp --offset 0x81 --as u8
```

```text
  bytes  00 00 00 54 4d 41 50 0a  |...TMAP.|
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

## 5. Read the notes

`EVNT`'s payload starts at `0x1ec`. The obvious first try is to read the first
field of each 12-byte record from there:

```sh
vizbin inspect night_drive.orp --offset 0x1ec --as u32 --endian le --stride 12 --count 6
```

```text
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
bytes, and 4 + 571 × 12 = 6856 exactly. The first u32 is a **record count**,
and the records start four bytes later, at `0x1f0`. (The values above were the
last field of each record, read out of step.)

Shift by four and read each field down the records:

```sh
vizbin inspect night_drive.orp --offset 0x1f0 --as u32 --endian le --stride 12 --count 10
vizbin inspect night_drive.orp --offset 0x1f4 --as u8 --stride 12 --count 6
vizbin inspect night_drive.orp --offset 0x1f8 --as u32 --endian le --stride 12 --count 6
```

```text
  #  offset  u32le        #  offset  u8      #  offset  u32le
  -  ------  -----        -  ------  --      -  ------  -----
  0  0x1f0       0        0  0x1f4   36      0  0x1f8     120
  1  0x1fc       0        1  0x200   42      1  0x204      60
  2  0x208     480        2  0x20c   42      2  0x210      60
  3  0x214     960        3  0x218   36      3  0x21c     120
  4  0x220     960        4  0x224   38      4  0x228     120
  5  0x22c     960        5  0x230   42      5  0x234      60
  6  0x238    1440
  7  0x244    1920
  8  0x250    1920
  9  0x25c    2400
```

Now it reads like music:

- **Field 0 is a time position in ticks.** It never decreases, several notes
  share a tick (they sound together), and every value is a multiple of 480. A
  grid of 480 suggests a resolution of 960 ticks per quarter note, with these
  notes on eighth-note steps.
- **Byte 4 is the MIDI pitch.** 36, 38 and 42 are the General MIDI drum-kit
  notes for kick, snare and closed hi-hat. Track 0 is `Drums`.
- **Field 8 is a duration** in the same ticks: short, as drum hits are.
  `infer` saw its top two bytes as always zero, but a duration can be long;
  read it as one u32 with small values.
- **Byte 5** reads `101 52 52 111 95 73` for the same notes
  (`--offset 0x1f5 --as u8`). The kicks are loud, the hi-hats soft, the snare
  in between: that is **velocity**, the other byte MIDI stores per note.

With `infer`'s field boundaries, that gives the record:

| offset | size | field |
|---|---|---|
| 0 | 4 | tick (u32) |
| 4 | 1 | pitch |
| 5 | 1 | velocity |
| 6 | 2 | track index (u16) |
| 8 | 4 | duration in ticks (u32) |
