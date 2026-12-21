#!/usr/bin/env python3
"""Generate the case-study corpus: project files from a fictional, retired DAW.

    python examples/case-study/make_corpus.py

Writes deterministic files into examples/case-study/corpus/. Pure stdlib.

!!! SPOILER WARNING !!!
This file IS the answer key for docs/CASE-STUDY.md. The case study pretends we
do not have it. If you want to work the case study honestly, stop reading here.

----------------------------------------------------------------------------
The story: "Orrery" was a (fictional) music sequencer. Its vendor was bought
out, the product was retired, and the last version that could open these .orp
project files no longer runs. We have some old project files and nothing else.

The truth (format version 3, all integers little-endian):

  Header, 32 bytes
    0   4  magic          b"ORRY"
    4   2  u16 version    3
    6   2  u16 flags      bit0 = has audio, bit1 = has plugins
    8   4  u32 chunk_count
    12  4  u32 dir_offset absolute offset of the chunk directory (near EOF)
    16  4  u32 sample_rate
    20  4  u32 ppq        ticks per quarter note (960)
    24  4  u32 saved_at   unix time the project was saved
    28  4  reserved       zero

  Chunks, back to back from offset 32, each 4-byte aligned:
    0   4  tag            ASCII four-character code
    4   4  u32 length     payload length (excluding this 8-byte chunk header)
    8   .. payload, then zero padding up to a multiple of 4

    META  u16 count, then per entry: u8 key, u16 byte_len, UTF-16LE text
          keys: 1 title, 2 artist, 3 comment
    TMAP  u16 count, then 8-byte records: u32 tick, u32 bpm * 1000
    TRKS  u16 count, u16 record_size (64), then 64-byte records:
            0  32  name, UTF-8, NUL padded
            32  1  u8 kind        0 = MIDI, 1 = audio
            33  1  u8 colour      palette index
            34  1  u8 mute
            35  1  u8 solo
            36  4  f32 volume_db
            40  2  i16 pan        -1000 .. 1000
            42  2  reserved       zero
            44  4  u32 first_event index into EVNT (0 for audio tracks)
            48  4  u32 event_count
            52  4  u32 clip       index into AUDI, 0xFFFFFFFF for MIDI tracks
            56  8  reserved       zero
    EVNT  u32 count, then 12-byte note records, grouped by track, tick-sorted:
            0  4  u32 tick       absolute
            4  1  u8 pitch
            5  1  u8 velocity
            6  2  u16 track
            8  4  u32 duration   ticks
    AUDI  u16 count, then per clip: u32 sample_count, u8 channels (1),
          u8 bits (16), u16 reserved, then sample_count signed 16-bit samples
    PLUG  u16 count, then per plugin: u32 plugin_id, u32 state_len,
          state_len bytes of zlib-compressed state

  Chunk directory at dir_offset: chunk_count 12-byte entries
          u32 tag, u32 chunk offset (of the chunk header), u32 payload length
  Trailer: u32 CRC-32 (zlib.crc32) of every byte before it.
----------------------------------------------------------------------------
"""

from __future__ import annotations

import math
import os
import random
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "corpus")

PPQ = 960
MIDI, AUDIO = 0, 1
NO_CLIP = 0xFFFF_FFFF


# --- payload builders --------------------------------------------------------

def _meta(entries: list[tuple[int, str]]) -> bytes:
    out = bytearray(struct.pack("<H", len(entries)))
    for key, text in entries:
        raw = text.encode("utf-16-le")
        out += struct.pack("<BH", key, len(raw)) + raw
    return bytes(out)


def _tmap(changes: list[tuple[int, float]]) -> bytes:
    out = bytearray(struct.pack("<H", len(changes)))
    for tick, bpm in changes:
        out += struct.pack("<II", tick, round(bpm * 1000))
    return bytes(out)


def _notes(rng: random.Random, track: int, style: str, bars: int) -> list[tuple]:
    """Return (tick, pitch, velocity, track, duration) for one MIDI track."""
    notes = []
    bar = 4 * PPQ
    for b in range(bars):
        base = b * bar
        if style == "drums":
            for step in range(16):
                t = base + step * PPQ // 4
                if step % 4 == 0:
                    notes.append((t, 36, rng.randint(100, 120), track, PPQ // 8))   # kick
                if step % 8 == 4:
                    notes.append((t, 38, rng.randint(90, 115), track, PPQ // 8))    # snare
                if step % 2 == 0:
                    notes.append((t, 42, rng.randint(50, 80), track, PPQ // 16))    # hat
        elif style == "bass":
            root = [40, 40, 45, 43][b % 4]
            for step in range(8):
                t = base + step * PPQ // 2
                pitch = root + (12 if step % 4 == 3 else 0)
                notes.append((t, pitch, rng.randint(85, 105), track, PPQ // 2 - 40))
        elif style == "keys":
            chord = [[52, 55, 59], [52, 55, 59], [57, 60, 64], [55, 59, 62]][b % 4]
            for beat in (0, 2):
                t = base + beat * PPQ
                for p in chord:
                    notes.append((t, p, rng.randint(60, 80), track, 2 * PPQ - 60))
        elif style == "lead":
            scale = [64, 67, 69, 71, 74, 76]
            t = base
            while t < base + bar:
                dur = rng.choice([PPQ // 2, PPQ // 2, PPQ, PPQ // 4])
                notes.append((t, rng.choice(scale), rng.randint(70, 110), track, dur - 20))
                t += dur
    return notes


def _audio_clip(kind: str, n: int, rate: int) -> bytes:
    out = bytearray(struct.pack("<IBBH", n, 1, 16, 0))
    for i in range(n):
        t = i / rate
        if kind == "vox":      # a sung-ish vowel: harmonics with vibrato and swell
            f = 196.0 * (1 + 0.01 * math.sin(2 * math.pi * 5.5 * t))
            env = min(1.0, t * 8) * (0.6 + 0.4 * math.sin(math.pi * i / n))
            s = sum(math.sin(2 * math.pi * f * h * t) / h for h in (1, 2, 3, 5))
            v = 9000 * env * s
        else:                  # a riser: rising sine sweep, fading in
            f = 200 + 1800 * (i / n) ** 2
            v = 14000 * (i / n) * math.sin(2 * math.pi * f * t)
        out += struct.pack("<h", max(-32768, min(32767, round(v))))
    return bytes(out)


def _plugin_state(rng: random.Random, plugin_id: int, nparams: int) -> bytes:
    params = struct.pack(f"<{nparams}f", *(rng.random() for _ in range(nparams)))
    name = f"preset-{plugin_id:08x}".encode()
    state = zlib.compress(name + b"\x00" + params, 9)
    return struct.pack("<II", plugin_id, len(state)) + state


# --- file assembly -----------------------------------------------------------

def build(song: dict) -> bytes:
    rng = random.Random(song["seed"])
    rate = song.get("rate", 44100)

    tracks = []          # (name, kind, colour, mute, solo, vol, pan, clip)
    events = []
    for name, kind, style, colour, vol, pan in song["tracks"]:
        idx = len(tracks)
        if kind == MIDI:
            ev = _notes(rng, idx, style, song["bars"])
            tracks.append([name, kind, colour, 0, 0, vol, pan, len(events), len(ev), NO_CLIP])
            events.extend(ev)
        else:
            tracks.append([name, kind, colour, 0, 0, vol, pan, 0, 0, style])
    for idx in song.get("muted", ()):
        tracks[idx][3] = 1

    trks = bytearray(struct.pack("<HH", len(tracks), 64))
    for name, kind, colour, mute, solo, vol, pan, first, count, clip in tracks:
        trks += (name.encode().ljust(32, b"\x00")
                 + struct.pack("<BBBBfhHIII", kind, colour, mute, solo, vol, pan, 0,
                               first, count, clip)
                 + bytes(8))

    evnt = bytearray(struct.pack("<I", len(events)))
    for tick, pitch, vel, trk, dur in events:
        evnt += struct.pack("<IBBHI", tick, pitch, vel, trk, dur)

    chunks = [
        (b"META", _meta(song["meta"])),
        (b"TMAP", _tmap(song["tempo"])),
        (b"TRKS", bytes(trks)),
        (b"EVNT", bytes(evnt)),
    ]
    flags = 0
    if song.get("clips"):
        flags |= 1
        audi = bytearray(struct.pack("<H", len(song["clips"])))
        for kind, n in song["clips"]:
            audi += _audio_clip(kind, n, rate)
        chunks.append((b"AUDI", bytes(audi)))
    if song.get("plugins"):
        flags |= 2
        plug = bytearray(struct.pack("<H", len(song["plugins"])))
        for pid, nparams in song["plugins"]:
            plug += _plugin_state(rng, pid, nparams)
        chunks.append((b"PLUG", bytes(plug)))

    body = bytearray(bytes(32))      # header placeholder
    directory = []
    for tag, payload in chunks:
        directory.append((tag, len(body), len(payload)))
        body += tag + struct.pack("<I", len(payload)) + payload
        body += bytes(-len(body) % 4)
    dir_offset = len(body)
    for tag, off, length in directory:
        body += tag + struct.pack("<II", off, length)

    body[0:32] = (b"ORRY" + struct.pack("<HHIIIII", 3, flags, len(chunks), dir_offset,
                                        rate, PPQ, song["saved_at"]) + bytes(4))
    body += struct.pack("<I", zlib.crc32(body))
    return bytes(body)


SONGS = {
    # A fresh project from the "New" template: almost nothing in it.
    "untitled.orp": dict(
        seed=1, bars=0, saved_at=1_301_000_000,
        meta=[(1, "Untitled"), (2, "")],
        tempo=[(0, 120.0)],
        tracks=[("Track 1", MIDI, "keys", 0, 0.0, 0)],
    ),
    "night_drive.orp": dict(
        seed=2, bars=16, saved_at=1_334_500_000,
        meta=[(1, "Night Drive"), (2, "J. K."), (3, "rough mix, fix the hats")],
        tempo=[(0, 104.0)],
        tracks=[("Drums", MIDI, "drums", 3, -2.5, 0),
                ("Bass", MIDI, "bass", 5, -4.0, -120),
                ("Keys", MIDI, "keys", 9, -8.0, 250),
                ("Lead", MIDI, "lead", 12, -6.0, -300),
                ("Vox take 3", AUDIO, 0, 14, -3.0, 0)],
        clips=[("vox", 22050)],
        plugins=[(0x52564231, 24), (0x434F4D50, 12)],
    ),
    # The same song, saved again later after a few edits: one track renamed,
    # tempo nudged, one track muted, the riser clip and a third plugin added.
    "night_drive_v2.orp": dict(
        seed=2, bars=16, saved_at=1_334_900_000,
        meta=[(1, "Night Drive"), (2, "J. K."), (3, "rough mix, fix the hats")],
        tempo=[(0, 106.0)],
        tracks=[("Drums", MIDI, "drums", 3, -2.5, 0),
                ("Bass", MIDI, "bass", 5, -4.0, -120),
                ("Pads", MIDI, "keys", 9, -8.0, 250),
                ("Lead", MIDI, "lead", 12, -6.0, -300),
                ("Vox take 3", AUDIO, 0, 14, -3.0, 0),
                ("Riser", AUDIO, 1, 2, -10.0, 0)],
        muted=[3],
        clips=[("vox", 22050), ("riser", 11025)],
        plugins=[(0x52564231, 24), (0x434F4D50, 12), (0x44454C59, 16)],
    ),
    "glass_harbor.orp": dict(
        seed=3, bars=32, saved_at=1_351_200_000, rate=48000,
        meta=[(1, "Glass Harbor"), (2, "J. K."), (3, "tempo ramp in the bridge")],
        tempo=[(0, 92.0), (16 * 4 * PPQ, 96.0), (24 * 4 * PPQ, 88.0)],
        tracks=[("Kit", MIDI, "drums", 1, -3.0, 0),
                ("Sub", MIDI, "bass", 4, -5.5, 0),
                ("Rhodes", MIDI, "keys", 8, -7.0, -200),
                ("Arp", MIDI, "lead", 11, -9.0, 400)],
        plugins=[(0x52564231, 24)],
    ),
}


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    for name, song in SONGS.items():
        data = build(song)
        with open(os.path.join(OUT, name), "wb") as fh:
            fh.write(data)
        print(f"{len(data):8d}  {os.path.join('examples', 'case-study', 'corpus', name)}")


if __name__ == "__main__":
    main()
