"""Stride map: finding where a record stride starts, shifts or changes."""

import json
import math
import random
import struct

from vizbin import infer, strides
from vizbin.cli import main


def _table(rng, width, count):
    return b"".join(struct.pack("<IHHf", i, rng.randrange(50), 7, rng.random() * 9)
                    + bytes(width - 12) for i in range(count))


def _mixed():
    rng = random.Random(7)
    return [_table(rng, 24, 300), b"Instrument: model 3400 / operator notes, run 17.\0",
            _table(rng, 24, 300), rng.randbytes(1501), _table(rng, 40, 200)]


def test_finds_shift_and_change_exactly():
    parts = _mixed()
    got = strides.find_stretches(b"".join(parts))
    assert [(s.stride, s.records) for s in got] == [(24, 300), (24, 300), (40, 200)]
    ends = [sum(map(len, parts[:i])) for i in range(6)]
    assert [s.offset for s in got] == [ends[0], ends[2], ends[4]]


def test_same_layout_is_recognised_after_an_insertion():
    a, b, c = strides.find_stretches(b"".join(_mixed()))
    assert a.layout == b.layout != c.layout
    assert (b.offset - a.offset) % a.stride != 0     # out of step, but re-anchored


def test_long_records_need_a_longer_window():
    rng = random.Random(3)
    fixed = rng.randbytes(300)
    table = b"".join(fixed + rng.randbytes(400) for _ in range(40))
    got = strides.find_stretches(rng.randbytes(2000) + table + rng.randbytes(2000))
    assert [s.stride for s in got] == [700]
    assert got[0].records == 40


def test_nothing_in_unstructured_data():
    rng = random.Random(1)
    wave = b"".join(struct.pack("<d", 100 * math.sin(i / 9) + rng.gauss(0, 3)) for i in range(1500))
    prose = " ".join(rng.choice(["peak", "area", "height", "base", "time"])
                     for _ in range(4000)).encode()
    for data in (b"", b"abc", bytes(9000), rng.randbytes(40000), prose, wave):
        assert strides.find_stretches(data) == []


def test_random_tables_are_found_at_the_right_stride():
    rng = random.Random(11)
    for _ in range(12):
        width = rng.randrange(12, 180)
        cols = [rng.choice([(0,), (rng.randrange(1, 256),), range(9), range(256)])
                for _ in range(width)]
        cols[0], cols[-1] = (0x5A,), (0xA5,)          # fixed edges make the ends exact
        table = b"".join(bytes(rng.choice(c) for c in cols) for _ in range(100))
        lead = rng.randbytes(rng.randrange(1, 3000)) + b"\x01"
        got = strides.find_stretches(lead + table + b"\x01" + rng.randbytes(900))
        assert [(s.offset, s.stride, s.records) for s in got] == [(len(lead), width, 100)]


def test_infer_picks_true_stride_in_zero_heavy_records():
    stride, _ = infer.select_stride(_table(random.Random(7), 40, 200))
    assert stride == 40


def test_cli_offsets_are_file_offsets(tmp_path, capsys):
    path = tmp_path / "d.bin"
    parts = _mixed()
    path.write_bytes(b"".join(parts))
    second = len(parts[0]) + len(parts[1])
    assert main(["strides", str(path), "--offset", str(second), "--json"]) == 0
    first = json.loads(capsys.readouterr().out)["stretches"][0]
    assert (first["offset"], first["stride"], first["records"]) == (second, 24, 300)
    assert main(["strides", str(path)]) == 0
    out = capsys.readouterr().out
    assert f"A again, shifted {second % 24} bytes" in out and "vizbin infer" in out


def test_cli_reports_when_nothing_found(tmp_path, capsys):
    path = tmp_path / "r.bin"
    path.write_bytes(random.Random(2).randbytes(5000))
    assert main(["strides", str(path)]) == 1
    assert "no stretch" in capsys.readouterr().err
