#!/usr/bin/env python3
"""Read an Avigilon .ave export: the reader the video case study ends with. Pure stdlib.

    python examples/camera-export/read_export.py FILE.ave              check and describe it
    python examples/camera-export/read_export.py FILE.ave -o OUTDIR    also save its streams

Saves each picture stream as raw H.265 and the sound as a mu-law WAV, exactly as recorded.
Everything here was learned from the bytes, not from vendor documentation, and it has only
been tried on one layout. It is a worked example, not a finished converter.
"""

from __future__ import annotations

import argparse
import itertools
import os
import struct
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field

METADATA = 12                                # the one stream in a frame that isn't picture


class Unreadable(Exception):
    pass


@dataclass
class Frame:
    offset: int
    data: bytes
    pieces: list[int]
    key: bool
    crc: int


@dataclass
class Track:
    number: int
    start: int                               # ns since 1970, UTC
    duration: int                            # ticks of the track's clock
    ticks: list[int]
    frames: list[Frame] = field(default_factory=list)


def varint(b: bytes, i: int) -> tuple[int, int]:
    v = shift = 0
    while True:
        c = b[i]
        i += 1
        v |= (c & 127) << shift
        shift += 7
        if c < 128:
            return v, i


def varints(b: bytes) -> list[int]:
    out, i = [], 0
    while i < len(b):
        v, i = varint(b, i)
        out.append(v)
    return out


def message(b: bytes) -> dict[int, list]:
    out: dict[int, list] = {}
    i = 0
    while i < len(b):
        key, i = varint(b, i)
        kind = key & 7
        if kind == 0:
            v, i = varint(b, i)
        elif kind == 2:
            n, i = varint(b, i)
            v, i = b[i:i + n], i + n
        elif kind in (1, 5):
            n = 8 if kind == 1 else 4
            v, i = int.from_bytes(b[i:i + n], "little"), i + n
        else:
            raise Unreadable(f"protobuf wire type {kind}")
        out.setdefault(key >> 3, []).append(v)
    return out


def zigzag(v: int) -> int:
    return v >> 1 ^ -(v & 1)


def totals(values: list[int]) -> list[int]:
    return list(itertools.accumulate(map(zigzag, values)))


def runs(items: list[bytes]) -> list[int]:
    out: list[int] = []
    for m in map(message, items):
        out += m[2] * m[1][0]
    return out


def boxes(b: bytes, i: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """(tag, payload start, payload end) for each box; stops quietly where a file is cut."""
    while i + 8 <= end:
        n = int.from_bytes(b[i:i + 4], "big")
        if n < 8 or i + n > end:
            return
        yield b[i + 4:i + 8], i + 8, i + n
        i += n


TABLE = []
for _c in range(256):
    for _ in range(8):
        _c = _c >> 1 ^ (0x82F63B78 if _c & 1 else 0)
    TABLE.append(_c)


def crc32c(data: bytes) -> int:
    c, table = 0, TABLE
    for b in data:
        c = table[(c ^ b) & 255] ^ c >> 8
    return c


def read_index(b: bytes, start: int, end: int, base: int) -> Track:
    for tag, s, e in boxes(b, start, end):
        if tag == b"sdat":
            m = message(b[s + 4:e])
            break
    else:
        raise Unreadable(f"no index data at 0x{start:x}")
    col = message(m[7][0])
    offsets, sizes = varints(col[5][0]), totals(varints(col[4][0]))
    counts, lengths = runs(col[7]), varints(col[8][0])
    crcs = struct.unpack(f"<{m[2][0]}Q", col[11][0])
    if not len(offsets) == len(sizes) == len(counts) == len(crcs) == sum(1 for _ in col[3][0]):
        raise Unreadable(f"index columns disagree at 0x{start:x}")
    track = Track(m[1][0], m[4][0], m[6][0], totals(runs(col[2])))
    at = 0
    for i, off in enumerate(offsets):
        pieces = totals(lengths[at:at + counts[i]])
        at += counts[i]
        if sum(pieces) != sizes[i]:
            raise Unreadable(f"frame {i} at 0x{base + off:x}: its pieces don't add up")
        track.frames.append(Frame(base + off, b[base + off:base + off + sizes[i]], pieces,
                                  col[3][0][i] == 0, crcs[i]))
    return track


def read(b: bytes) -> Iterator[list[Track]]:
    """The tracks of each segment, in file order."""
    if b[4:8] != b"avfs" or b[28:36] != b"ftypave2":
        raise Unreadable("not an .ave export of the known kind")
    data = None
    for tag, s, e in boxes(b, 0, len(b)):
        if tag == b"datp":
            data = s + 24
        elif tag == b"rcfc" and data is not None:
            yield [read_index(b, ts, te, data) for t, ts, te in boxes(b, s, e) if t == b"tkfc"]


def streams(frame: Frame) -> dict[int, list[bytes]]:
    """Stream id -> its H.265 units, with the network-sized pieces rejoined."""
    n, i = varint(frame.data, 0)
    head = message(frame.data[i:i + n])
    pos, k, out = i + n, 1, {}
    for sid, size in zip(head[1][0], varints(head[2][0]), strict=True):
        end, units, part = pos + size, [], None
        while pos < end:
            p = frame.data[pos:pos + frame.pieces[k]]
            pos, k = pos + len(p), k + 1
            if sid == METADATA:
                continue
            if p[0] >> 1 & 63 != 49:         # a whole unit
                units.append(p)
                continue
            if p[2] & 0x80:                  # first piece: rebuild the unit's own header
                part = bytes([p[0] & 0x81 | (p[2] & 63) << 1, p[1]])
            if part is not None:
                part += p[3:]
                if p[2] & 0x40:              # last piece
                    units.append(part)
                    part = None
        if sid != METADATA:
            out[sid] = units
    return out


def wav_header(size: int) -> bytes:
    fmt = struct.pack("<HHIIHHH", 7, 1, 8000, 8000, 1, 8, 0)
    return (b"RIFF" + struct.pack("<I", 38 + size) + b"WAVEfmt " + struct.pack("<I", 18) + fmt
            + b"data" + struct.pack("<I", size))


def main() -> int:
    ap = argparse.ArgumentParser(description="Check an .ave export, and save its streams.")
    ap.add_argument("input")
    ap.add_argument("-o", "--outdir")
    args = ap.parse_args()
    with open(args.input, "rb") as fh:
        b = fh.read()
    frames = keys = bad = short = segments = 0
    sound = bytearray()
    video: dict[int, bytearray] = {}
    slices: dict[int, int] = {}
    for tracks in read(b):
        segments += 1
        for track in tracks:
            for fr in track.frames:
                bad += crc32c(fr.data) != fr.crc
                if track.number == 301:
                    sound += fr.data
                    continue
                frames, keys = frames + 1, keys + fr.key
                for sid, units in streams(fr).items():
                    n = sum(u[0] >> 1 < 32 for u in units)
                    slices[sid] = max(slices.get(sid, 0), n)
                    short += n < slices[sid]
                    video.setdefault(sid, bytearray()).extend(
                        b"".join(b"\0\0\0\1" + u for u in units))
    print(f"{segments} segments, {frames} video frames ({keys} full pictures), "
          f"{len(video)} streams, {len(sound) / 8000:.1f} s of sound")
    print(f"checksums: {bad} wrong" if bad else "checksums: all match")
    if short:
        print(f"pictures with parts missing: {short}")
    if args.outdir:
        os.makedirs(args.outdir, exist_ok=True)
        for sid, data in video.items():
            with open(os.path.join(args.outdir, f"stream-{sid:02d}.h265"), "wb") as fh:
                fh.write(data)
        with open(os.path.join(args.outdir, "sound.wav"), "wb") as fh:
            fh.write(wav_header(len(sound)) + sound)
        print(f"wrote {len(video)} streams and sound.wav to {args.outdir}")
    return 1 if bad or short else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Unreadable, IndexError, KeyError, struct.error) as exc:
        sys.exit(f"cannot read this file: {exc}")
