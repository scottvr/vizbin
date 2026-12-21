"""Typed value readout (`inspect --as`)."""

import struct

import pytest

from vizbin import typed
from vizbin.cli import main


def test_parse_types():
    assert typed.parse_types(None) == typed.ALL
    assert typed.parse_types("all") == typed.ALL
    assert typed.parse_types(" U32, f32 ") == ["u32", "f32"]
    with pytest.raises(ValueError, match="u24"):
        typed.parse_types("u32,u24")


def test_read_both_byte_orders():
    data = bytes.fromhex("59000000")
    assert typed.read(data, 0, "u32", "le") == 89
    assert typed.read(data, 0, "u32", "be") == 0x59000000
    assert typed.read(data, 0, "u16", "be") == 0x5900
    assert typed.read(bytes.fromhex("ff"), 0, "i8") == -1
    assert typed.read(bytes.fromhex("feff"), 0, "i16", "le") == -2
    assert typed.read(struct.pack("<f", 1.5), 0, "f32", "le") == 1.5
    assert typed.read(struct.pack(">d", -2.25), 0, "f64", "be") == -2.25


def test_read_past_end_is_none():
    assert typed.read(b"\x01\x02\x03", 0, "u32") is None
    assert typed.read(b"\x01\x02\x03", 2, "u16") is None
    assert typed.read(b"\x01\x02\x03", 2, "u8") == 3


def test_fmt():
    assert typed.fmt(None, "u32") == "-"
    assert typed.fmt(89, "u32") == "89"
    assert typed.fmt(1.5, "f32") == "1.5"
    assert typed.fmt(0.0, "f32") == "0"
    assert typed.fmt(1e-43, "f32") == "1.0000e-43"


def test_columns_skip_byte_order_for_single_bytes():
    assert typed.columns(["u8", "u16"], ["le", "be"]) == [
        ("u8", "le"), ("u16", "le"), ("u16", "be")]


def test_column_table_reads_a_field_down_records():
    # three 6-byte records: u32 tick, u16 track
    data = b"".join(struct.pack("<IH", t, k) for t, k in [(0, 1), (480, 1), (960, 2)])
    lines = typed.column_table(data, 0, 6, 10, ["u32"], ["le"])
    assert lines[0].split() == ["#", "offset", "u32le"]
    assert [ln.split() for ln in lines[2:]] == [
        ["0", "0x0", "0"], ["1", "0x6", "480"], ["2", "0xc", "960"]]
    lines = typed.column_table(data, 4, 6, 10, ["u16"], ["le"], base=0x100)
    assert [ln.split()[1:] for ln in lines[2:]] == [["0x104", "1"], ["0x10a", "1"], ["0x110", "2"]]


def _file(tmp_path, data):
    p = tmp_path / "blob.bin"
    p.write_bytes(data)
    return str(p)


def test_cli_single_offset(tmp_path, capsys):
    path = _file(tmp_path, b"META" + struct.pack("<I", 89) + bytes(8))
    assert main(["inspect", path, "--offset", "4", "--as", "u32,u8"]) == 0
    out = capsys.readouterr().out
    assert "bytes  59 00 00 00" in out
    assert "|Y.......|" in out
    assert "u32    le 89" in out and "be 1493172224" in out
    assert "u8     89" in out


def test_cli_bare_as_shows_every_type(tmp_path, capsys):
    path = _file(tmp_path, bytes(16))
    assert main(["inspect", path, "--offset", "0", "--as"]) == 0
    out = capsys.readouterr().out
    for name in typed.ALL:
        assert f"  {name} " in out


def test_cli_stride_table(tmp_path, capsys):
    data = b"".join(struct.pack("<IH", t, 0) for t in (10, 20, 30))
    path = _file(tmp_path, data)
    assert main(["inspect", path, "--offset", "0", "--as", "u32", "--endian", "le",
                 "--stride", "6", "--count", "5"]) == 0
    out = capsys.readouterr().out
    assert "stride 6, up to 5 records" in out
    assert [ln.split()[2] for ln in out.splitlines()[3:]] == ["10", "20", "30"]


@pytest.mark.parametrize("argv, msg", [
    (["--as", "u32"], "needs --offset"),
    (["--offset", "0", "--as", "u24"], "unknown type"),
    (["--offset", "99", "--as", "u8"], "past the end"),
    (["--offset", "0", "--as", "u8", "-w", "8"], "on its own"),
    (["--offset", "0", "--as", "u8", "--stride", "0"], "must be positive"),
    (["--offset", "0"], "needs -w"),
])
def test_cli_errors(tmp_path, capsys, argv, msg):
    path = _file(tmp_path, bytes(8))
    assert main(["inspect", path] + argv) == 1
    assert msg in capsys.readouterr().err


def test_existing_pixel_inspect_still_needs_no_as(tmp_path, capsys):
    path = _file(tmp_path, bytes(64))
    assert main(["inspect", path, "-w", "8", "--offset", "9"]) == 0
    assert "x=1, y=1" in capsys.readouterr().out
