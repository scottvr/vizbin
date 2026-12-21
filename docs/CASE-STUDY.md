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
