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


# --- text type, record tables, find -------------------------------------------

def test_text_type():
    assert typed.parse_types("a4,u8") == ["a4", "u8"]
    for bad in ("a0", "a999", "ax"):
        with pytest.raises(ValueError):
            typed.parse_types(bad)
    data = b"Drums\x00\x00\x00" + b"\x05\x00@\\"
    assert typed.read(data, 0, "a8") == "Drums"           # trailing NULs dropped
    assert typed.read(data, 8, "a4") == "\\x05\\x00@\\\\"   # escaped, unambiguous
    assert typed.read(data, 10, "a4") is None
    assert not typed.has_byte_order("a4") and not typed.has_byte_order("u8")
    assert typed.has_byte_order("u16")


def test_record_table_reads_consecutive_fields():
    recs = b"".join(struct.pack("<4sHB", t, n, k) for t, n, k in
                    [(b"META", 89, 1), (b"TMAP", 10, 2)])
    names = ["a4", "u16", "u8"]
    assert typed.record_size(names) == 7
    lines = typed.record_table(recs, 0, 7, 10, names, ["le"], base=0x20)
    assert lines[0].split() == ["#", "offset", "+0", "a4", "+4", "u16le", "+6", "u8"]
    assert [ln.split() for ln in lines[2:]] == [
        ["0", "0x20", '"META"', "89", "1"], ["1", "0x27", '"TMAP"', "10", "2"]]
    # both byte orders: one column each for the u16, none extra for text/u8
    lines = typed.record_table(recs, 0, 7, 1, names, ["le", "be"])
    assert lines[0].split()[2:] == ["+0", "a4", "+4", "u16le", "+4", "u16be", "+6", "u8"]
    # a record that doesn't fit completely is not shown
    assert len(typed.record_table(recs[:-1], 0, 7, 10, names, ["le"])) == 3


def test_cli_record_defaults_stride_to_record_size(tmp_path, capsys):
    data = b"".join(struct.pack("<IBBHI", t, p, v, 0, d)
                    for t, p, v, d in [(0, 36, 101, 120), (480, 42, 52, 60)])
    path = _file(tmp_path, data)
    assert main(["inspect", path, "--offset", "0", "--as", "u32,u8,u8,u16,u32",
                 "--endian", "le", "--record"]) == 0
    out = capsys.readouterr().out
    assert "stride 12, up to 16 records" in out
    assert [ln.split()[2:] for ln in out.splitlines()[3:]] == [
        ["0", "36", "101", "0", "120"], ["480", "42", "52", "0", "60"]]


def test_cli_reads_only_a_bounded_window(tmp_path, capsys):
    # values far past the readout must not matter, and the offset is absolute
    data = bytes(100) + struct.pack("<I", 7) + bytes(5000)
    path = _file(tmp_path, data)
    assert main(["inspect", path, "--offset", "100", "--as", "u32", "--endian", "le"]) == 0
    assert "u32    le 7" in capsys.readouterr().out
    assert main(["inspect", path, "--offset", "96", "--as", "u32", "--endian", "le",
                 "--stride", "4", "--count", "2"]) == 0
    rows = [ln.split() for ln in capsys.readouterr().out.splitlines()[3:]]
    assert rows == [["0", "0x60", "0"], ["1", "0x64", "7"]]


def test_cli_hint_when_as_swallows_the_file(tmp_path, capsys, monkeypatch):
    path = _file(tmp_path, bytes(8))
    assert main(["inspect", "--offset", "0", "--as", path]) == 1
    assert "put the file before --as" in capsys.readouterr().err


def test_find_lists_every_match(tmp_path, capsys):
    path = _file(tmp_path, b"META....TMAP....META..aaa")
    assert main(["find", path, "META", "TMAP", "aa"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == ["'META'", "x2", "0x0", "0x10"]
    assert out[1].split() == ["'TMAP'", "x1", "0x8"]
    assert out[2].split() == ["'aa'", "x2", "0x16", "0x17"]     # overlapping


def test_find_hex_max_and_misses(tmp_path, capsys):
    path = _file(tmp_path, b"\xde\xad" * 5)
    assert main(["find", path, "--hex", "dead", "--max", "2"]) == 0
    assert capsys.readouterr().out.split() == ["hex", "dead", "x5", "0x0", "0x2",
                                               "...", "(+3", "more)"]
    assert main(["find", path, "nope"]) == 1
    assert "x0" in capsys.readouterr().out
    assert main(["find", path, "--hex", "zz"]) == 1
    assert "not valid hex" in capsys.readouterr().err


def test_wide_text_both_byte_orders():
    le = "Night".encode("utf-16-le") + b"\x00\x00"
    assert typed.read(le, 0, "w12", "le") == "Night"
    assert typed.read("Hi".encode("utf-16-be"), 0, "w4", "be") == "Hi"
    assert typed.has_byte_order("w4") and not typed.has_byte_order("a4")
    assert typed.read("a\\b".encode("utf-16-le"), 0, "w6", "le") == "a\\\\b"
    assert typed.read(b"\x01\x00A\x00", 0, "w4", "le") == "\\u0001A"
    assert typed.parse_types("u8,w22") == ["u8", "w22"]


def test_cli_wide_text_in_a_record(tmp_path, capsys):
    path = str(tmp_path / "m.bin")
    with open(path, "wb") as fh:
        fh.write(b"\x01" + struct.pack("<H", 10) + "J. K.".encode("utf-16-le"))
    assert main(["inspect", path, "--offset", "0", "--as", "u8,u16,w10",
                 "--endian", "le", "--record", "--count", "1"]) == 0
    out = capsys.readouterr().out
    assert '"J. K."' in out and "w10le" in out


def test_hex_integers():
    assert typed.fmt(255, "u8", hex_ints=True) == "0xff"
    assert typed.fmt(-2, "i16", hex_ints=True) == "-0x2"
    assert typed.fmt(1.5, "f32", hex_ints=True) == "1.5"
    assert typed.fmt("RVB1", "a4", hex_ints=True) == '"RVB1"'


def test_cli_hex(tmp_path, capsys):
    path = str(tmp_path / "h.bin")
    with open(path, "wb") as fh:
        fh.write(struct.pack("<II", 0x52564231, 123))
    assert main(["inspect", path, "--offset", "0", "--as", "u32,u32", "--endian", "le",
                 "--hex", "--record", "--count", "1"]) == 0
    out = capsys.readouterr().out
    assert "0x52564231" in out and "0x7b" in out
