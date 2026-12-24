"""Schema-less protobuf reading."""

import json
import random
import struct

import pytest

from vizbin import protobuf as pb
from vizbin.cli import main


def vi(v):
    out = b""
    while v > 127:
        out += bytes([v & 127 | 128])
        v >>= 7
    return out + bytes([v])


def f(n, v):
    """Encode one field: int, or bytes/str as length-delimited."""
    if isinstance(v, int):
        return vi(n << 3) + vi(v & (1 << 64) - 1)
    v = v.encode() if isinstance(v, str) else v
    return vi(n << 3 | 2) + vi(len(v)) + v


def zz(v):
    return v * 2 if v >= 0 else -v * 2 - 1


def rows(blob):
    res = pb.read(blob)
    assert res.why == "" and res.end == len(blob)
    return {r.path: r for r in res.rows}


def test_kinds_and_offsets():
    blob = (f(1, 101) + f(2, "camera one") + f(3, f(1, 7) + f(2, 300))
            + f(4, b"".join(vi(v) for v in (5, 0, 137306)))
            + vi(5 << 3 | 1) + struct.pack("<Q", 99) + vi(6 << 3 | 5) + struct.pack("<f", 1.5)
            + f(7, b"") + f(8, b"\x80\x00" * 8))
    r = rows(blob)
    assert {p: x.kind for p, x in r.items()} == {
        "1": "int", "2": "text", "3": "message", "3.1": "int", "3.2": "int",
        "4": "packed ints", "5": "fixed64", "6": "fixed32", "7": "empty", "8": "bytes"}
    assert r["2"].texts == ["camera one"] and blob[r["2"].offset:][:6] == b"camera"
    assert r["3.2"].ints == [300]
    assert r["4"].ints == [5, 0, 137306]
    assert r["8"].note == "2 x 8 or 4 x 4"
    assert "1.5 (0x3fc00000)" in "\n".join(pb.describe(pb.read(blob), 0, "6"))


def test_a_kind_must_fit_every_occurrence():
    # On its own, 08 01 reads as a message; next to ff ff 03 it can only be a list.
    assert rows(f(1, b"\x08\x01"))["1"].kind == "message"
    r = rows(f(1, b"\x08\x01") + f(1, b"\xff\xff\x03"))
    assert r["1"].kind == "packed ints" and r["1"].ints == [8, 1, 65535]


def test_message_whose_first_field_is_text():
    r = rows(f(1, f(1, "a" * 32)))   # printable from end to end, newline included
    assert r["1"].kind == "message" and r["1.1"].texts == ["a" * 32]


def test_negative_int_and_readings():
    assert rows(f(1, -5))["1"].ints == [-5]
    sizes = [68653, 7802, 5165]
    deltas = [zz(b - a) for a, b in zip([0, *sizes], sizes, strict=False)]
    ways = dict(pb.readings(deltas))
    assert ways["zigzag, running total"] == sizes
    assert ways["as stored"] == deltas


def test_stops_where_it_stops_making_sense():
    good = f(1, 5) + f(2, "hello")
    res = pb.read(good + b"\x00\x00\x00")
    assert (res.fields, res.end) == (2, len(good)) and "field number 0" in res.why


@pytest.mark.parametrize("blob", [b"\x0a\x7fshort", b"\x08", b"\x0b", b"\xff" * 12, b"\x00"])
def test_malformed_input_is_refused(blob):
    assert pb.read(blob).fields == 0


def test_random_messages_round_trip():
    rng = random.Random(5)
    for _ in range(200):
        want = {}
        blob = b""
        for n in sorted(rng.sample(range(1, 400), 6)):
            if rng.random() < 0.5:
                want[str(n)] = [rng.getrandbits(rng.randint(1, 62)) for _ in range(3)]
                blob += b"".join(f(n, v) for v in want[str(n)])
            else:
                a, b = rng.getrandbits(20), rng.getrandbits(30)
                want[f"{n}.1"], want[f"{n}.2"] = [a, a], [b, b]
                blob += f(n, f(1, a) + f(2, b)) * 2
        got = rows(blob)
        assert {p: got[p].ints for p in want} == want


def test_cli(tmp_path, capsys):
    blob = b"HEAD" + f(1, 9) + f(7, f(4, b"".join(vi(v) for v in (10, 3, 3))))
    p = tmp_path / "x.bin"
    p.write_bytes(blob)
    base = ["protobuf", str(p), "--offset", "4"]
    assert main([*base, "--length", str(len(blob) - 4), "--field", "7.4"]) == 0
    out = capsys.readouterr().out
    assert "7.4" in out and "zigzag, running total  5, 3, 1" in out
    assert main([*base, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["fields"][-1]["values"] == [10, 3, 3]
    assert main([*base, "--field", "8"]) == 1
    assert main(["protobuf", str(p), "--offset", "9999"]) == 1
