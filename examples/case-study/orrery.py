"""Read Orrery (.orp) project files and export what's in them.

Written from the findings in docs/CASE-STUDY.md, not from the generator:

    python orrery.py night_drive.orp            # print a summary
    python orrery.py night_drive.orp -o out/    # also write song.mid, WAVs, project.json

Standard library only. Field names that the investigation could not pin down
(two per-track switches, a per-track colour number) keep neutral names.
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import wave
import zlib

META_KEYS = {1: "title", 2: "artist", 3: "notes"}
NO_CLIP = 0xFFFFFFFF


class OrpError(ValueError):
    pass


# --- reading -----------------------------------------------------------------

def _header(data: bytes) -> dict:
    if data[:4] != b"ORRY":
        raise OrpError("not an Orrery project (no ORRY magic)")
    version, flags, nchunks, dir_off, rate, ppq, saved_at, reserved = \
        struct.unpack_from("<HHIIIIII", data, 4)
    stored_crc = struct.unpack_from("<I", data, len(data) - 4)[0]
    return {"version": version, "flags": flags, "has_audio": bool(flags & 1),
            "has_plugins": bool(flags & 2), "chunk_count": nchunks,
            "directory": dir_off, "sample_rate": rate, "ppq": ppq,
            "saved_at": saved_at, "reserved": reserved,
            "crc_ok": zlib.crc32(data[:-4]) == stored_crc}


def _chunks(data: bytes, head: dict) -> dict[str, bytes]:
    """Payloads by tag, located through the directory near the end of the file."""
    out = {}
    for i in range(head["chunk_count"]):
        tag, off, length = struct.unpack_from("<4sII", data, head["directory"] + 12 * i)
        if data[off:off + 4] != tag:
            raise OrpError(f"directory entry {i} ({tag!r}) doesn't point at its chunk")
        (stored_len,) = struct.unpack_from("<I", data, off + 4)
        if stored_len != length:
            raise OrpError(f"{tag!r}: directory says {length} bytes, chunk says {stored_len}")
        out[tag.decode("ascii")] = data[off + 8:off + 8 + length]
    return out


def _meta(p: bytes) -> dict:
    (count,), pos, out = struct.unpack_from("<H", p), 2, {}
    for _ in range(count):
        key, n = struct.unpack_from("<BH", p, pos)
        text = p[pos + 3:pos + 3 + n].decode("utf-16-le")
        out[META_KEYS.get(key, f"key{key}")] = text
        pos += 3 + n
    return out


def _tempo(p: bytes) -> list[dict]:
    (count,) = struct.unpack_from("<H", p)
    return [{"tick": t, "bpm": b / 1000}
            for t, b in struct.iter_unpack("<II", p[2:2 + 8 * count])]


def _tracks(p: bytes) -> list[dict]:
    count, size = struct.unpack_from("<HH", p)
    out = []
    for i in range(count):
        r = p[4 + i * size:4 + (i + 1) * size]
        name = r[:32].rstrip(b"\x00").decode("utf-8", "replace")   # ASCII-safe
        kind, colour, sw_a, sw_b, vol, pan, _, first, n, clip = \
            struct.unpack_from("<BBBBfhHIII", r, 32)
        out.append({"name": name, "kind": "audio" if kind == 1 else "notes",
                    "colour": colour, "switch_34": sw_a, "switch_35": sw_b,
                    "volume_db": round(vol, 4), "pan": pan,
                    "first_event": first, "event_count": n,
                    "clip": None if clip == NO_CLIP else clip})
    return out


def _events(p: bytes) -> list[dict]:
    (count,) = struct.unpack_from("<I", p)
    return [{"tick": t, "pitch": k, "velocity": v, "track": trk, "duration": d}
            for t, k, v, trk, d in struct.iter_unpack("<IBBHI", p[4:4 + 12 * count])]


def _clips(p: bytes) -> list[dict]:
    (count,), pos, out = struct.unpack_from("<H", p), 2, []
    for _ in range(count):
        n, ch, bits, _ = struct.unpack_from("<IBBH", p, pos)
        size = n * ch * bits // 8
        out.append({"samples": n, "channels": ch, "bits": bits,
                    "pcm": p[pos + 8:pos + 8 + size]})
        pos += 8 + size
    return out


def _plugins(p: bytes) -> list[dict]:
    (count,), pos, out = struct.unpack_from("<H", p), 2, []
    for _ in range(count):
        ident, n = struct.unpack_from("<II", p, pos)
        state = zlib.decompress(p[pos + 8:pos + 8 + n])
        name, _, params = state.partition(b"\x00")
        out.append({"id": ident.to_bytes(4, "big").decode("latin-1"),
                    "preset": name.decode("latin-1"),
                    "params": [round(x, 6) for (x,) in struct.iter_unpack("<f", params)]})
        pos += 8 + n
    return out


def read(path: str) -> dict:
    with open(path, "rb") as fh:
        data = fh.read()
    head = _header(data)
    chunks = _chunks(data, head)
    project = {"file": os.path.basename(path), "header": head,
               "meta": _meta(chunks["META"]) if "META" in chunks else {},
               "tempo": _tempo(chunks["TMAP"]) if "TMAP" in chunks else [],
               "tracks": _tracks(chunks["TRKS"]) if "TRKS" in chunks else [],
               "events": _events(chunks["EVNT"]) if "EVNT" in chunks else [],
               "clips": _clips(chunks["AUDI"]) if "AUDI" in chunks else [],
               "plugins": _plugins(chunks["PLUG"]) if "PLUG" in chunks else [],
               "unknown_chunks": sorted(set(chunks) - {"META", "TMAP", "TRKS", "EVNT",
                                                       "AUDI", "PLUG"})}
    for t in project["tracks"]:
        notes = project["events"][t["first_event"]:t["first_event"] + t["event_count"]]
        if any(e["track"] != project["tracks"].index(t) for e in notes):
            raise OrpError(f"track {t['name']!r}: its note range holds other tracks' notes")
    return project


# --- export ------------------------------------------------------------------

def _vlq(n: int) -> bytes:
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append(0x80 | (n & 0x7F))
        n >>= 7
    return bytes(reversed(out))


def _mtrk(events: list[tuple[int, bytes]]) -> bytes:
    body, now = bytearray(), 0
    for tick, msg in sorted(events, key=lambda e: e[0]):
        body += _vlq(tick - now) + msg
        now = tick
    body += b"\x00\xff\x2f\x00"
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def _text_event(kind: int, text: str) -> bytes:
    raw = text.encode("utf-8")
    return bytes([0xFF, kind]) + _vlq(len(raw)) + raw


def to_midi(project: dict) -> bytes:
    """Type-1 Standard MIDI File: a tempo track, then one track per note track."""
    conductor = [(0, _text_event(0x03, project["meta"].get("title", "")))]
    for t in project["tempo"]:
        usec = round(60_000_000 / t["bpm"])
        conductor.append((t["tick"], b"\xff\x51\x03" + usec.to_bytes(3, "big")))
    tracks = [_mtrk(conductor)]
    for idx, t in enumerate(project["tracks"]):
        if t["kind"] != "notes":
            continue
        ch = idx % 16
        evs = [(0, _text_event(0x03, t["name"]))]
        for e in project["events"][t["first_event"]:t["first_event"] + t["event_count"]]:
            # note-offs sort before note-ons at the same tick (stable sort, offs added first)
            evs.append((e["tick"] + e["duration"], bytes([0x80 | ch, e["pitch"], 0])))
        for e in project["events"][t["first_event"]:t["first_event"] + t["event_count"]]:
            evs.append((e["tick"], bytes([0x90 | ch, e["pitch"], e["velocity"]])))
        tracks.append(_mtrk(evs))
    head = b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), project["header"]["ppq"])
    return head + b"".join(tracks)


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name).strip("_") or "clip"


def export(project: dict, outdir: str) -> list[str]:
    os.makedirs(outdir, exist_ok=True)
    written = []
    if any(t["kind"] == "notes" for t in project["tracks"]):
        path = os.path.join(outdir, "song.mid")
        with open(path, "wb") as fh:
            fh.write(to_midi(project))
        written.append(path)
    users = {t["clip"]: t["name"] for t in project["tracks"] if t["clip"] is not None}
    for i, c in enumerate(project["clips"]):
        path = os.path.join(outdir, f"clip{i}_{_safe(users.get(i, 'unused'))}.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(c["channels"])
            w.setsampwidth(c["bits"] // 8)
            w.setframerate(project["header"]["sample_rate"])
            w.writeframes(c["pcm"])
        written.append(path)
    summary = {k: v for k, v in project.items() if k != "clips"}
    summary["clips"] = [{k: v for k, v in c.items() if k != "pcm"} for c in project["clips"]]
    path = os.path.join(outdir, "project.json")
    with open(path, "w") as fh:
        json.dump(summary, fh, indent=2)
    written.append(path)
    return written


def summarize(p: dict) -> list[str]:
    h, m = p["header"], p["meta"]
    lines = [f"{p['file']}: {m.get('title', '(untitled)')!r} by {m.get('artist') or '(no artist)'}",
             f"  saved {h['saved_at']}  {h['sample_rate']} Hz  {h['ppq']} ppq  "
             f"crc {'ok' if h['crc_ok'] else 'MISMATCH'}"]
    if m.get("notes"):
        lines.append(f"  notes: {m['notes']}")
    lines.append("  tempo: " + ", ".join(f"{t['bpm']:g} BPM @ {t['tick']}" for t in p["tempo"]))
    for t in p["tracks"]:
        what = (f"{t['event_count']} notes" if t["kind"] == "notes"
                else f"clip {t['clip']}")
        flags = "".join(s for s, on in (("A", t["switch_34"]), ("B", t["switch_35"])) if on)
        lines.append(f"  track {t['name']!r:14} {what:10} {t['volume_db']:+.1f} dB  "
                     f"pan {t['pan']:+d}" + (f"  switch {flags}" if flags else ""))
    for i, c in enumerate(p["clips"]):
        secs = c["samples"] / h["sample_rate"]
        lines.append(f"  clip {i}: {c['samples']} samples ({secs:.3f} s), "
                     f"{c['channels']} ch, {c['bits']}-bit")
    for g in p["plugins"]:
        lines.append(f"  plugin {g['id']} preset {g['preset']!r}, {len(g['params'])} params")
    if p["unknown_chunks"]:
        lines.append(f"  unknown chunks kept as-is: {', '.join(p['unknown_chunks'])}")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--outdir", help="write song.mid, clip WAVs and project.json here "
                                           "(one subfolder per file when given several)")
    args = ap.parse_args(argv)
    status = 0
    for f in args.files:
        try:
            project = read(f)
        except (OrpError, struct.error, zlib.error, KeyError) as exc:
            print(f"{f}: {exc}", file=sys.stderr)
            status = 1
            continue
        print("\n".join(summarize(project)))
        if args.outdir:
            out = args.outdir if len(args.files) == 1 else \
                os.path.join(args.outdir, os.path.splitext(os.path.basename(f))[0])
            for path in export(project, out):
                print(f"  wrote {path}")
    return status


if __name__ == "__main__":
    sys.exit(main())
