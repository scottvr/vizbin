"""Chunk-chain hypothesis tester (`vizbin chunks`)."""

import struct
import zlib

from vizbin import chunks
from vizbin.cli import main


def _iff(parts, align=4, endian="<"):
    out = b""
    for tag, payload in parts:
        out += tag + struct.pack(endian + "I", len(payload)) + payload
        out += bytes(-len(out) % align)
    return out


def _png_like(parts):
    out = b""
    for tag, payload in parts:
        out += struct.pack(">I", len(payload)) + tag + payload
        out += struct.pack(">I", zlib.crc32(tag + payload))
    return out


PARTS = [(b"HEAD", b"x" * 9), (b"BODY", b"y" * 30), (b"TAIL", b"z" * 3)]


def test_iff_with_padding():
    data = _iff(PARTS)
    lay, got, why = chunks.best(data, 0)
    assert [c.tag for c in got] == ["HEAD", "BODY", "TAIL"]
    assert (lay.order, lay.width, lay.endian, lay.align) == ("tag-len", 4, "le", 4)
    assert [c.length for c in got] == [9, 30, 3]
    assert "end of the data exactly" in why


def test_png_style_and_big_endian():
    lay, got, _ = chunks.best(_png_like(PARTS), 0)
    assert (lay.order, lay.endian, lay.trailer) == ("len-tag", "be", 4)
    assert [c.tag for c in got] == ["HEAD", "BODY", "TAIL"]
    lay, got, _ = chunks.best(_iff(PARTS, align=1, endian=">"), 0)
    assert (lay.endian, lay.align) == ("be", 1) and len(got) == 3


def test_chain_stops_with_a_reason():
    data = _iff(PARTS) + b"\x01\x02\x03\x04\x05\x06\x07\x08"
    _, got, why = chunks.best(data, 0)
    assert len(got) == 3 and "no tag at 0x" in why
    bad = b"LONG" + struct.pack("<I", 999) + b"short"
    got, why = chunks.walk(bad, 0, chunks.Layout("tag-len", 4, "le", 1, 0, False))
    assert got == [] and "past the end" in why


def test_tags_must_look_like_tags():
    assert chunks.is_tag(b"fmt ") and chunks.is_tag(b"IHDR")
    assert not chunks.is_tag(b"\x00\x01AB") and not chunks.is_tag(b"    ")
    assert chunks.best(bytes(range(256)), 0) is None


def test_cli(tmp_path, capsys):
    path = tmp_path / "f.bin"
    path.write_bytes(b"MAGIC123" + _iff(PARTS))
    assert main(["chunks", str(path), "--offset", "8"]) == 0
    out = capsys.readouterr().out
    assert "0x8: 3 chunks (tag, then u32le length; padded to 4)" in out
    assert "'BODY'" in out and "chain ends: reached the end of the data exactly" in out
    assert main(["chunks", str(path), "--offset", "8", "--len", "u16be"]) == 1
    assert main(["chunks", str(path), "--offset", "0x999"]) == 1
    one = tmp_path / "one.bin"
    one.write_bytes(_iff(PARTS[:1]))
    assert main(["chunks", str(one)]) == 0
    assert "single chunk proves little" in capsys.readouterr().out
