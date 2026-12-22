"""PNG output and the hex dump command."""

import struct
import zlib

import pytest

from vizbin import png
from vizbin.cli import main
from vizbin.commands import hex_rows


def _decode(blob):
    """Tiny PNG reader for filter-0 RGB images: (width, height, rgb)."""
    assert blob[:8] == png.SIGNATURE
    pos, idat, ihdr = 8, b"", None
    while pos < len(blob):
        (n,) = struct.unpack(">I", blob[pos:pos + 4])
        kind, payload = blob[pos + 4:pos + 8], blob[pos + 8:pos + 8 + n]
        (crc,) = struct.unpack(">I", blob[pos + 8 + n:pos + 12 + n])
        assert crc == zlib.crc32(kind + payload)
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", payload)
        elif kind == b"IDAT":
            idat += payload
        pos += 12 + n
    w, h, depth, colour, *_ = ihdr
    assert (depth, colour) == (8, 2)
    raw = zlib.decompress(idat)
    rows = [raw[y * (w * 3 + 1):(y + 1) * (w * 3 + 1)] for y in range(h)]
    assert all(r[0] == 0 for r in rows)
    return w, h, b"".join(r[1:] for r in rows)


def test_png_round_trip():
    rgb = bytes(range(256)) * 3 * 2          # 2 rows of 128 px... as 16 x 32
    w, h, back = _decode(png.encode_rgb(rgb, 16, 32))
    assert (w, h, back) == (16, 32, rgb)


def test_png_rejects_bad_sizes():
    with pytest.raises(ValueError):
        png.encode_rgb(b"", 0, 1)
    with pytest.raises(ValueError):
        png.encode_rgb(b"\x00" * 5, 2, 1)


def test_render_and_sweep_write_png(tmp_path, capsys):
    src = tmp_path / "blob.bin"
    src.write_bytes(bytes(range(256)) * 16)
    out = tmp_path / "r.png"
    assert main(["render", str(src), "-w", "64", "-m", "gray", "-o", str(out)]) == 0
    w, h, rgb = _decode(out.read_bytes())
    assert (w, h) == (64, 64) and rgb[:6] == b"\x00\x00\x00\x01\x01\x01"
    fmt_out = tmp_path / "f.bmp"
    assert main(["render", str(src), "-w", "64", "--format", "png", "-o", str(fmt_out)]) == 0
    assert (tmp_path / "f.png").read_bytes()[:8] == png.SIGNATURE
    sw = tmp_path / "s.png"
    assert main(["sweep", str(src), "--widths", "32", "-o", str(sw)]) == 0
    assert sw.read_bytes()[:8] == png.SIGNATURE


def test_hex_rows_layout():
    rows = hex_rows(b"METAY\x00\x00\x00\x03\x00\x01\x16\x00N\x00i" + b"AB", base=0x20)
    assert rows[0] == ("00000020  4d 45 54 41 59 00 00 00  03 00 01 16 00 4e 00 69"
                       "  |METAY........N.i|")
    assert rows[1].startswith("00000030  41 42 ") and rows[1].endswith("  |AB|")
    assert len(rows[1]) == len(rows[0]) - 14     # bytes column padded, gloss shorter
    assert hex_rows(b"abcd", width=2) == ["00000000  61 62  |ab|", "00000002  63 64  |cd|"]


def test_dump_cli(tmp_path, capsys):
    src = tmp_path / "f.bin"
    src.write_bytes(bytes(range(256)) * 4)
    assert main(["dump", str(src), "--offset", "0x10", "--length", "16"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("00000010  10 11 12") and "more bytes" not in out
    assert main(["dump", str(src)]) == 0
    assert "768 more bytes" in capsys.readouterr().out
    raw = tmp_path / "piece.bin"
    assert main(["dump", str(src), "--offset", "1000", "-o", str(raw)]) == 0
    assert raw.read_bytes() == (bytes(range(256)) * 4)[1000:]
    assert "wrote 24 bytes (0x3e8..0x400)" in capsys.readouterr().out
    assert main(["dump", str(src), "--offset", "5000"]) == 1
    assert main(["dump", str(src), "-w", "0"]) == 1
