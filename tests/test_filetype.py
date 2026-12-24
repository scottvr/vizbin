"""`filetype`: what a file is, and what its chunks hold."""

import json
import os
import struct
import subprocess
import zlib

import pytest
from test_protobuf import f as field

from vizbin import filetype as ft
from vizbin.cli import main

MESSAGE = field(1, 101) + field(2, "a camera by the back door") + field(4, field(1, 7) + field(2, 9))
VPS = bytes.fromhex("40010c01ffff016000000300800000030000030078ac09")
SPS = bytes.fromhex("420101016000000300800000030000030078a006a201e1c4")
PPS = bytes.fromhex("4401c172b09c244e244e")


def names(data):
    return [x.name for x in ft.test(data, use_file=False)]


def box(tag, body):
    return struct.pack(">I", len(body) + 8) + tag + body


def test_structures_are_recognised():
    assert names(MESSAGE) == ["protobuf"]
    assert names(b"\0\0\0\0" + MESSAGE) == ["protobuf"]
    assert names(field(3, MESSAGE)) == ["protobuf"]           # a lone wrapper field
    assert names(zlib.compress(b"hello " * 50)) == ["zlib stream"]
    assert names("naïve text\n".encode()) == ["text"]
    assert names(bytes(range(256))) == []


def test_damage_is_not_recognised():
    assert names(MESSAGE[:-3]) == []
    assert names(zlib.compress(b"hello " * 50)[:-1] + b"\xff") == []


def test_h265_with_and_without_start_codes():
    assert names(b"\x46\x01\x10" + VPS + SPS + PPS + os.urandom(50)) == ["H.265 video"]
    coded = b"".join(b"\0\0\0\1" + n for n in (VPS, SPS, PPS))
    assert names(coded + b"\0\0\1\x26\x01" + os.urandom(50)) == ["H.265 video"]


@pytest.mark.parametrize("coded", [True, False])
def test_h264(coded):
    units = bytes.fromhex("6764001facd940500 5bb0110".replace(" ", "")), bytes.fromhex("68ebe3cb")
    lead = (lambda n: b"\0\0\0\1") if coded else (lambda n: struct.pack(">I", len(n)))
    assert names(b"".join(lead(n) + n for n in units) + b"\0\0\0\1\x65" + bytes(40)) == \
        ["H.264 video"]


def test_random_data_is_rarely_named():
    import random
    rng = random.Random(8)
    assert sum(bool(names(rng.randbytes(rng.randint(8, 600)))) for _ in range(3000)) <= 3


def test_chunks_are_grouped_and_sampled(tmp_path, capsys):
    index = box(b"sdat", b"\0\0\0\0" + MESSAGE)
    blob = b"".join(box(b"data", os.urandom(300)) + box(b"indx", index + box(b"note", b"hello"))
                    for _ in range(12))
    p = tmp_path / "x.bin"
    p.write_bytes(blob)
    rep = ft.identify(blob, use_file=False)
    assert rep.findings[0].name == "chunk chain"
    got = {g.path: (g.count, g.tested, [(x.name, n) for x, n in g.findings]) for g in rep.groups}
    assert got["indx/sdat"] == (12, 8, [("protobuf", 8)])
    assert got["indx/note"] == (12, 8, [("text", 8)])
    assert main(["filetype", str(p), "--no-file"]) == 0
    out = capsys.readouterr().out
    assert "8 of 8" in out and "`file` was not asked" in out
    assert main(["filetype", str(p), "--no-file", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["types"][0]["type"] == "chunk chain"


def test_prose_is_not_a_chunk_chain():
    text = b"".join(b"%c%cWord " % (0, 0) for _ in range(9)).replace(b"\0", b" ") * 400
    assert ft._chain(text) is None


def test_file_command_answers_are_labelled(monkeypatch):
    said = {"out": b"PNG image data, 8 x 8\n"}
    monkeypatch.setattr(ft.subprocess, "run", lambda *a, **k:
                        subprocess.CompletedProcess(a, 0, said["out"], b""))
    found = ft.test(bytes(range(200)))
    assert [(x.name, x.how) for x in found] == [("PNG image data", "signature")]
    said["out"] = b"data\n"
    assert ft.test(bytes(range(200))) == []


def test_missing_file_command(monkeypatch):
    monkeypatch.setattr(ft.shutil, "which", lambda name: None)
    assert ft.identify(MESSAGE).asked_file is False


def test_short_paths():
    guid = "7473696c-912f-11cf-a5d6-28db04c10000"
    assert ft._short(f"list {guid}/{guid}") == "list/7473696c"
