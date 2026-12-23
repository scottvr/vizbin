"""Chunk-chain hypothesis tester (`vizbin chunks`)."""

import struct
import uuid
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


# --- GUID tags (Wave64-style) and nesting ---------------------------------


RIFF64 = uuid.UUID("66666972-912e-11cf-a5d6-28db04c10000").bytes_le
WAVE64 = uuid.UUID("65766177-acf3-11d3-8cd1-00c04f8edb8a").bytes_le
FMT64 = uuid.UUID("20746d66-acf3-11d3-8cd1-00c04f8edb8a").bytes_le
DATA64 = uuid.UUID("61746164-acf3-11d3-8cd1-00c04f8edb8a").bytes_le


def _w64(guid, payload):
    """Wave64 chunk: GUID, u64le length counting the 24-byte header, pad to 8."""
    body = guid + struct.pack("<Q", 24 + len(payload)) + payload
    return body + bytes(-len(body) % 8)


def _wave64():
    inner = WAVE64 + _w64(FMT64, bytes(16)) + _w64(DATA64, b"\x01\x02" * 51)
    return _w64(RIFF64, inner)


def test_guid_chain_nests_through_a_form_id():
    lay, got, why = chunks.best(_wave64(), 0)
    assert (lay.tag_len, lay.width, lay.inclusive) == (16, 8, True)
    assert "end of the data exactly" in why
    top = got[0]
    assert top.tag.startswith("riff 66666972-912e-11cf")
    assert top.form.startswith("wave 65766177")
    assert [c.tag[:4] for c in top.children] == ["fmt ", "data"]
    assert top.children[1].length == 102
    assert chunks.count(got) == 3
    assert [i for i, _, _ in chunks.flatten(got)] == ["0", "0.0", "0.1"]


def test_wav_nests_through_WAVE():
    fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", 6) + bytes(6)
    wav = b"RIFF" + struct.pack("<I", len(body)) + body
    lay, got, why = chunks.best(wav, 0)
    assert got[0].tag == "RIFF" and got[0].form == "WAVE"
    assert [c.tag for c in got[0].children] == ["fmt ", "data"]
    assert chunks.best(wav, 0, depth=0)[1][0].children == []


def test_form_id_must_look_like_a_tag():
    # 4 non-ASCII bytes, then a valid chain: must not be taken as a form ID (or crash)
    inner = b"\xff\xfe\x80\x81" + _iff([(b"KIDS", b"ab")], align=1)
    data = _iff([(b"WRAP", inner)], align=1)
    _, got, _ = chunks.best(data, 0)
    assert got[0].tag == "WRAP" and got[0].form == "" and got[0].children == []


def test_cli_nested_and_partial(tmp_path, capsys):
    path = tmp_path / "f.w64"
    path.write_bytes(_wave64())
    assert main(["chunks", str(path)]) == 0
    out = capsys.readouterr().out
    assert "1 chunk, 2 more nested inside (16-byte GUID tag, then u64le length" in out
    assert "0.1" in out and "form 'wave 65766177" in out
    assert main(["chunks", str(path), "--tag", "4"]) == 1
    # a container whose children break off partway: say how far they got
    inner = _iff([(b"KIDS", b"abcd"), (b"MORE", b"efgh")], align=1) + b"\x00\x01\x02\x03junkjunk"
    broken = tmp_path / "broken.bin"
    broken.write_bytes(_iff([(b"WRAP", inner)], align=1))
    assert main(["chunks", str(broken), "--len", "u32le", "--align", "1", "--trailer", "0",
                 "--order", "tag-len"]) == 0
    out = capsys.readouterr().out
    assert "inside it: 2 chunks, then no tag at 0x" in out


def test_empty_container_shows_its_form():
    data = _w64(RIFF64, WAVE64 + _w64(RIFF64, WAVE64) + _w64(FMT64, bytes(8)))
    _, got, _ = chunks.best(data, 0)
    assert got[0].children[0].form.startswith("wave ")
    assert got[0].children[0].children == []


def test_guid_container_beats_a_bogus_four_letter_reading(tmp_path, capsys):
    # 'riff' + the GUID's next two bytes also read as a four-letter tag with a
    # u16le length of 37166; on a file that big both readings find one chunk,
    # and the one that accounts for every byte must win
    kids = _w64(FMT64, bytes(16)) + _w64(DATA64, bytes(40000))
    inner = WAVE64 + kids + b"\x00" * 24 + b"junk" * 6     # children break off
    data = _w64(RIFF64, inner)
    assert len(data) > 37166 + 6
    lay, got, why = chunks.best(data, 0)
    assert lay.tag_len == 16 and "end of the data exactly" in why
    path = tmp_path / "f.w64"
    path.write_bytes(data)
    assert main(["chunks", str(path)]) == 0
    out = capsys.readouterr().out
    assert "inside it (after form 'wave 65766177" in out
    assert "2 chunks, then no tag at 0x" in out
