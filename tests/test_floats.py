"""profile: telling arrays of floats from code and compressed data."""

import json
import math
import random
import struct
import zlib

import pytest

from vizbin import profile

SHAPES = {
    "noisy wave": lambda rng, i: 100 * math.sin(i / 9) + rng.gauss(0, 3),
    "gaussian": lambda rng, i: rng.gauss(0, 1),
    "uniform": lambda rng, i: rng.random(),
    "smooth": lambda rng, i: math.sin(i / 50),
}


def _regions(data):
    return profile.build_profile(data, "x", detect_stride=False).regions


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("code,kind", [("<f", "float32le"), (">f", "float32be"),
                                       ("<d", "float64le"), (">d", "float64be")])
def test_float_arrays_are_named_with_order_and_alignment(shape, code, kind):
    rng = random.Random(4)
    data = b"abc" + b"".join(struct.pack(code, SHAPES[shape](rng, i)) for i in range(4096))
    first = _regions(data)[0]
    assert first.kind == kind
    assert (first.first_value - 3) % struct.calcsize(code) == 0
    assert first.size > 0.9 * len(data)


def test_dense_data_that_is_not_floats():
    rng = random.Random(5)
    words = " ".join(str(rng.randrange(10**6)) for _ in range(20000)).encode()
    rgba = b"".join(rng.randbytes(3) + b"\xff" for _ in range(4096))
    # fixed-width instructions: one quiet byte in four, but nonsense as numbers
    ops = [0x91, 0xF9, 0xAA, 0x54, 0x94, 0x17, 0xB9, 0x35]
    code = b"".join(rng.randbytes(3) + bytes([rng.choice(ops)]) for _ in range(4096))
    ints = b"".join(struct.pack("<I", rng.randrange(1 << 24)) for _ in range(4096))
    for data in (rng.randbytes(16384), zlib.compress(words, 9), rgba, code, ints):
        assert not any(r.kind.startswith("float") for r in _regions(data))


def test_a_slip_in_alignment_starts_a_new_region():
    rng = random.Random(6)
    part = [b"".join(struct.pack("<f", rng.gauss(0, 1)) for _ in range(4096)) for _ in range(2)]
    got = [r for r in _regions(part[0] + b"!" + part[1]) if r.kind == "float32le"]
    assert {r.first_value % 4 for r in got} == {0, 1}


def test_first_value_in_report_and_json():
    rng = random.Random(7)
    data = b"ab" + b"".join(struct.pack("<d", rng.gauss(0, 1)) for _ in range(2048))
    p = profile.build_profile(data, "x", detect_stride=False)
    assert "first value at 0x2" in profile.format_report(p)
    assert json.loads(profile.to_json(p))["regions"][0]["first_value"] == 2
    noise = profile.build_profile(rng.randbytes(4096), "x", detect_stride=False)
    assert "first value" not in profile.format_report(noise)
