#!/usr/bin/env python3
"""Write a synthetic Avigilon .ave security-camera export, for the video case study.

    python examples/camera-export/make_export.py [OUT.ave] [--damage checksum|packets|cut]

Nothing in it is real: the picture is a test pattern, the sound is generated, and the names,
serial numbers and times are made up. The layout follows a real export (format "ave2"),
as worked out by reading one. It is not based on vendor documentation, and fields whose
meaning is unknown hold placeholders. Pure stdlib, and the same bytes every time.

!!! SPOILER WARNING !!!
This is the answer key for the case study. To work it honestly, stop reading here.

----------------------------------------------------------------------------
The file is a chain of boxes: u32be length (counting itself), four-letter tag, payload.

  avfs, ftyp      file id, "ave2"
  expc            exph, root (protobuf: site and camera), arco (directory of the arcc boxes)
  datp            24-byte header, then about 30 s of video frames and audio packets
  rcfc            index of the datp before it: rcfh, sdat, and per track a tkfc
    tkfc          tkfh (track, start in ns, duration in ticks), sdat (4 zeros, protobuf)
  recc            after each recording: rech, recd (protobuf: tracks and picture layout), recr
  arcc            event archives: dvid, arch, arci, arcd

Index protobuf (sdat): 1 track, 2 frames, 4 start (ns), 6 duration, 7 columns:
  7.2 run-length (count, zigzag ticks)     7.7  run-length (count, pieces in the frame)
  7.3 per frame: 0 = key, 2 = not          7.8  piece sizes, zigzag deltas, restarting per frame
  7.4 frame sizes, zigzag deltas           7.9  a zero per piece
  7.5 frame offsets, from datp payload+24  7.11 u64le per frame: CRC-32C, zero start, no final flip

A video frame: varint header length, protobuf {1: stream ids, 2: sizes}, then the streams.
Stream 12 is metadata. The others are H.265 units, cut into RTP-style fragments over 1440 bytes.
"""

from __future__ import annotations

import argparse
import base64
import os
import re
import struct
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
START = 1_552_024_800 * 10**9            # 2019-03-08 06:00:00 UTC
VIDEO, AUDIO = 101, 301
VIDEO_HZ, AUDIO_HZ = 90_000, 8_000
SEGMENT = 30                             # seconds
IDLE = [15, 4, 22, 0, 9, 18]             # per segment: seconds at one frame a second, then 30
PER_RECORDING = 3
PIECE = 1440
DEVICE = "1.02005e10c0de"                # a locally administered address: nobody's camera
UUID = bytes.fromhex("5a11ce0fca5e4b0d9e57f11e0fda7a00")
METADATA = 12
WALL = {1: (2560, 1440), 2: (2560, 1440)}


def tile(sid: int) -> tuple[int, int, int, int]:
    if sid in WALL:
        return (16, 252, *WALL[sid])
    n = sid - 3 if sid else 0
    return 16 + 848 * (n % 3), 252 + 480 * (n // 3), 864 if n % 3 == 2 else 848, 480


# --- encodings -------------------------------------------------------------

def vi(v: int) -> bytes:
    out = b""
    while v > 127:
        out += bytes([v & 127 | 128])
        v >>= 7
    return out + bytes([v])


def zz(v: int) -> int:
    return v * 2 if v >= 0 else -v * 2 - 1


def f(n: int, v: int | bytes | str) -> bytes:
    if isinstance(v, int):
        return vi(n << 3) + vi(v)
    v = v.encode() if isinstance(v, str) else v
    return vi(n << 3 | 2) + vi(len(v)) + v


def f64(n: int, v: int) -> bytes:
    return vi(n << 3 | 1) + struct.pack("<Q", v)


def deltas(values: list[int]) -> bytes:
    return b"".join(vi(zz(b - a)) for a, b in zip([0, *values], values))  # noqa: B905


def runs(n: int, values: list[int]) -> bytes:
    """Repeated field ``n``: {1: count, 2: value} for each run of equal values."""
    out, i = b"", 0
    while i < len(values):
        j = i
        while j < len(values) and values[j] == values[i]:
            j += 1
        out += f(n, f(1, j - i) + f(2, values[i]))
        i = j
    return out


def box(tag: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body) + 8) + tag + body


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


# --- picture and sound -----------------------------------------------------

def scene() -> dict[int, list[list[bytes]]]:
    """Stream id -> pictures -> H.265 units, with one small metadata unit per picture."""
    out = {}
    with zipfile.ZipFile(os.path.join(HERE, "scene.zip")) as z:
        for name in z.namelist():
            pictures: list[list[bytes]] = []
            for unit in re.split(b"\0\0\0?\1", z.read(name))[1:]:
                if unit[0] >> 1 == 35:
                    pictures.append([])
                pictures[-1].append(unit)
            out[int(name.split(".")[0])] = pictures
    for sid, pictures in out.items():
        for n, units in enumerate(pictures):
            stamp = bytes([0x40 | sid, *(0x40 | n >> s & 15 for s in (8, 4, 0)), *b"ave!"])
            sei = b"\x4e\x01\x05\x18" + UUID[:-1] + b"\x7a" + stamp + b"\x80"
            at = next(i for i, u in enumerate(units) if u[0] >> 1 < 32)
            units.insert(at, sei)
    return dict(sorted(out.items()))


def pieces(unit: bytes) -> list[bytes]:
    if len(unit) <= PIECE:
        return [unit]
    kind, body, step = unit[0] >> 1 & 63, unit[2:], PIECE - 3
    parts = [body[i:i + step] for i in range(0, len(body), step)]
    last = len(parts) - 1
    return [bytes([49 << 1, unit[1], kind | (i == 0) << 7 | (i == last) << 6]) + p
            for i, p in enumerate(parts)]


def video_frame(pictures: dict[int, list[bytes]], number: int, lose: bool = False) -> list[bytes]:
    level = 0x3F800000 + number % 97 * 0x1000
    note = (f(1, 2) + f(100, f(1, 515) + f(2, number) + vi(3 << 3 | 5) + struct.pack("<I", level)
            + f(4, f(1, 160) + f(2, 90)) + f(9, "synthetic, not a recording".ljust(60, "."))))
    ids, sizes, body = [METADATA], [len(note)], [note]
    for sid, units in pictures.items():
        parts = [p for u in units for p in pieces(u)]
        if lose and sid == 5:
            parts = parts[:-2]                      # as if two packets never arrived
        ids.append(sid)
        sizes.append(sum(map(len, parts)))
        body += parts
    head = f(1, bytes(ids)) + f(2, b"".join(map(vi, sizes)))
    return [vi(len(head)) + head, *body]


def audio_packet(n: int, state: list[int]) -> bytes:
    """20 ms of mu-law: a quiet hum with a little hiss, in integers only."""
    out = bytearray()
    for i in range(160):
        t = (n * 160 + i) % 133
        hum = abs(t * 2 - 133) - 66                 # a 60 Hz triangle
        state[0] = state[0] * 1103515245 + 12345 & 0x7FFFFFFF
        level = hum * 6 + (state[0] >> 16) % 61 - 30
        sign, mag = (0x80, -level) if level < 0 else (0, level)
        mag += 132
        exp = mag.bit_length() - 8
        out.append(~(sign | exp << 4 | mag >> exp + 3 & 15) & 0xFF)
    return bytes(out)


# --- the file --------------------------------------------------------------

def index(track: int, t0: int, ticks: list[int], items: list[tuple[int, list[bytes]]],
          keys: list[int], duration: int, damage: bool = False) -> bytes:
    n = len(items)
    counts = [len(p) for _, p in items]
    crcs = [crc32c(b"".join(p)) for _, p in items]
    if damage:
        crcs[n // 2] ^= 0x5A5A
    columns = (runs(1, [0] + [2] * (n - 1)) + runs(2, [zz(t) for t in ticks]) + f(3, bytes(keys))
               + f(4, deltas([sum(map(len, p)) for _, p in items]))
               + f(5, b"".join(vi(o) for o, _ in items)) + runs(6, [1] * n) + runs(7, counts)
               + f(8, b"".join(deltas([len(x) for x in p]) for _, p in items))
               + f(9, bytes(sum(counts))) + runs(10, [0] * n)
               + f(11, b"".join(struct.pack("<Q", c) for c in crcs)))
    body = (f(1, track) + f(2, n) + f(3, 0) + f64(4, t0) + f(5, 0) + f(6, duration)
            + f(7, columns) + f(8, 1))
    head = struct.pack(">IHQQ", 0, track, t0, duration)
    return box(b"tkfc", box(b"tkfh", head) + box(b"sdat", bytes(4) + body))


def segment(k: int, pictures: dict[int, list[list[bytes]]], number: int, state: list[int],
            damage: str | None) -> tuple[bytes, bytes, int]:
    """One datp and its rcfc, and how many frames were written."""
    t0 = START + k * SEGMENT * 10**9
    hit = k == 1                                     # damage goes in the second segment
    times = [i * VIDEO_HZ for i in range(IDLE[k])]
    times += range(IDLE[k] * VIDEO_HZ, SEGMENT * VIDEO_HZ, VIDEO_HZ // 30)
    times = [t + 5 * (i % 151 == 3) for i, t in enumerate(times)]
    beats = [i * 160 + (504 if i > 887 else 0) for i in range(1497)]      # one 63 ms gap

    data, pos = [], 0
    video: list[tuple[int, list[bytes]]] = []
    audio: list[tuple[int, list[bytes]]] = []
    keys = []

    def flush(until: float) -> None:                 # the recorder saves sound in 5 s blocks
        nonlocal pos
        while len(audio) < len(beats) and beats[len(audio)] / AUDIO_HZ < until:
            p = audio_packet(k * 1500 + len(audio), state)
            audio.append((pos, [p]))
            data.append(p)
            pos += len(p)

    block = 5
    for i, t in enumerate(times):
        if t / VIDEO_HZ >= block:
            flush(block)
            block += 5
        n = i % len(pictures[0])
        lose = damage == "packets" and hit and i == 60
        parts = video_frame({sid: p[n] for sid, p in pictures.items()}, number + i, lose)
        video.append((pos, parts))
        keys.append(0 if n % 60 == 0 else 2)
        data += parts
        pos += sum(map(len, parts))
    flush(SEGMENT)

    recording = 5001 + k // PER_RECORDING
    datp = box(b"datp", struct.pack(">IIIIQ", 0, 1, 0, recording, 0) + b"".join(data))
    ident = f(1, struct.pack("<B", 9) + UUID[:8] + b"\x11" + UUID[8:])
    about = f(2, f(1, ident + f(2, ident[2:])) + f(2, f(1, 1) + f(2, len(datp)) + f(3, k)
                                                  + f(6, 0) + f(7, 0) + f(8, 0)))
    step = [b - a for a, b in zip([0, *times], times)]  # noqa: B905
    beat = [b - a for a, b in zip([0, *beats], beats)]  # noqa: B905
    rcfc = box(b"rcfc", box(b"rcfh", bytes([0, 0, 0, 0, 0, 1])) + box(b"sdat", bytes(4) + about)
               + index(VIDEO, t0, step, video, keys, SEGMENT * VIDEO_HZ + 3019,
                       damage == "checksum" and hit)
               + index(AUDIO, t0, beat, audio, [0] * len(audio), SEGMENT * AUDIO_HZ + 273))
    return datp, rcfc, len(video)


def description(r: int, pictures: dict[int, list[list[bytes]]]) -> bytes:
    streams = b""
    for sid, shown in pictures.items():
        x, y, w, h = tile(sid)
        sets = [next(u for u in shown[0] if u[0] >> 1 == t) for t in (32, 33, 34)]
        coded = b"".join(f(i, base64.b64encode(s)) for i, s in enumerate(sets, 1))
        streams += f(1, f(1, sid) + f(2, f(2, 516) + f(5, x) + f(6, y) + f(16, w) + f(17, h)
                                     + f(109, coded)))
    begin = START + r * PER_RECORDING * SEGMENT * 10**9
    end = begin + PER_RECORDING * SEGMENT * 10**9
    look = f(1, 2) + f(100, f(1, 1) + f(2, 515) + f(3, 2560) + f(4, 1440)
                       + f(108, streams + f(2, METADATA)))
    sound = f(1, 3) + f(101, f(1, 2) + f(2, 769) + f(3, 8000) + f(5, 1) + f(6, 8)
                        + f(101, f(1, 64000)))
    tracks = b""
    for track, name, rate, body in ((VIDEO, "cam00", VIDEO_HZ, look),
                                    (AUDIO, "mic00", AUDIO_HZ, sound)):
        tracks += f(11, f(1, track) + f(2, f"{DEVICE}.{name}") + f64(3, begin) + f64(4, end)
                    + f(6, rate) + f(9, body))
    recd = (f(1, 5001 + r) + f(2, f"{DEVICE}.cam00") + f64(3, begin) + f64(4, end) + f(7, 1)
            + f(8, 1) + tracks + f(15, 1) + f(17, 1))
    recr = f(1, 5001 + r) + f(2, PER_RECORDING) + f64(3, begin) + f64(4, end) + f(5, 1)
    rech = struct.pack(">IIQQIQ", 0, 5001 + r, begin, end, 0, 0)
    return box(b"recc", box(b"rech", rech) + box(b"recd", bytes(4) + recd)
               + box(b"recr", bytes(4) + recr))


def settings() -> bytes:
    def option(name: str, kind: str, value: str) -> bytes:
        return f(2, f(1, name) + f(2, f"xsd:{kind}") + f(5, value))
    rules = b""
    for name in ("CameraTampering", "MotionDetector", "ObjectAppears", "ObjectStops"):
        rules += f(21, f(1, f"example:{name}") + option("Enabled", "boolean", "1")
                   + option("Sensitivity", "int", "8") + option("Threshold", "float", "0.5")
                   + option("Mask", "hexBinary", "00" * 240))
    return (f(1, DEVICE) + f(2, 1) + f(3, 1) + f(4, 1) + f(5, f(2, 0) + f(26, "0.0.0 (synthetic)"))
            + f(7, f(1, "Example Camera") + f(2, "000000000000") + f(3, "vizbin examples"))
            + f(8, "Test pattern, made by make_export.py. Not a recording.") + rules + f(30, 1))


def archive(kind: int, events: int, device: bool) -> bytes:
    begin, end = START, START + len(IDLE) * SEGMENT * 10**9
    when = [begin + i * (end - begin) // max(1, events) for i in range(events)]
    rows = b"".join(f(1, f(1, i + 1) + f64(2, t) + f(3, kind)) for i, t in enumerate(when))
    body = box(b"dvid", f"{DEVICE}.cam00".encode()) if device else b""
    body += box(b"arch", struct.pack(">IQQI", 0, begin, end, kind))
    body += box(b"arci", bytes(4) + struct.pack(">BBH", 1, 0, events) + bytes([8, 4, 2, 0])
                + b"".join(struct.pack("<Q", t) for t in when))
    return box(b"arcc", body + box(b"arcd", bytes(4) + rows + f(2, events)))


def build(damage: str | None = None, segments: int = len(IDLE)) -> bytes:
    pictures = scene()
    exph = struct.pack(">IQQQ", 0, START, START + len(IDLE) * SEGMENT * 10**9,
                       START + 86_400 * 10**9)
    archives = {3: archive(3, 7, True), 2: archive(2, 340, True), 4: archive(4, 58, True),
                6: archive(6, 28, False)}
    out = [box(b"avfs", UUID), box(b"ftyp", b"ave2" + struct.pack(">IIII", 0, 7, 0x4C24, 0x2140)[:12])]
    root = box(b"root", settings())
    size = sum(map(len, out)) + 8 + 8 + len(exph) + len(root) + 8 + 4 + 7 * 16

    media, state, number = [], [20190308], 0
    for k in range(segments):
        datp, rcfc, n = segment(k, pictures, number, state, damage)
        number += n
        media += [datp, rcfc]
        if k % PER_RECORDING == PER_RECORDING - 1 or k == segments - 1:
            media.append(description(k // PER_RECORDING, pictures))
    at = size + sum(map(len, media))
    where = {}
    for kind, blob in archives.items():
        where[kind] = (len(blob), at)
        at += len(blob)
    table = b"".join(struct.pack(">IIQ", kind, *where.get(kind, (0, 0)))
                     for kind in (1, 2, 3, 4, 5, 6, 35))
    out.append(box(b"expc", box(b"exph", exph) + root + box(b"arco", bytes(4) + table)))
    assert sum(map(len, out)) == size
    data = b"".join([*out, *media, *archives.values()])
    return data[:len(data) * 3 // 5] if damage == "cut" else data


def main() -> None:
    ap = argparse.ArgumentParser(description="Write a synthetic .ave export.")
    ap.add_argument("output", nargs="?", default=os.path.join(HERE, "export.ave"))
    ap.add_argument("--damage", choices=("checksum", "packets", "cut"),
                    help="a wrong stored checksum, packets missing from a frame, or a file cut short")
    args = ap.parse_args()
    data = build(args.damage)
    with open(args.output, "wb") as fh:
        fh.write(data)
    print(f"{len(data):>10}  {args.output}")


if __name__ == "__main__":
    main()
