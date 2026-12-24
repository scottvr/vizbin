"""Chunk-by-chunk diff (`vizbin diff --chunks`)."""

import json
import random
import struct
import uuid

from vizbin import chunkdiff
from vizbin.cli import main


def _c(tag, payload):
    return tag + struct.pack("<I", len(payload)) + payload + bytes(-len(payload) % 4)


def _list(form, *kids):
    return _c(b"LIST", form + b"".join(kids))


def _track(rng, name, n=64):
    return _list(b"trak", _c(b"name", name), _c(b"data", rng.randbytes(n)))


def _file(*tracks):
    return _c(b"HEAD", bytes(range(32))) + _list(b"trks", *tracks) + _c(b"TAIL", b"the end!")


def _kinds(res):
    return [(n.kind, n.a_idx, n.b_idx) for n in chunkdiff.differences(res)]


def test_identical_files():
    r = random.Random(1)
    f = _file(_track(r, b"one!"), _track(r, b"two!"))
    res = chunkdiff.diff(f, f)
    assert _kinds(res) == [] and chunkdiff.tally(res)["same"] == res.a_count == 9


def test_an_inserted_branch_is_one_addition():
    r = random.Random(2)
    t = [_track(r, b"trk%d" % i) for i in range(4)]
    res = chunkdiff.diff(_file(*t[:1], *t[2:]), _file(*t))
    assert _kinds(res) == [("added", "", "1.1")]
    assert chunkdiff.tally(res) == {"same": 12, "changed": 0, "added": 3, "removed": 0}
    back = chunkdiff.diff(_file(*t), _file(*t[:1], *t[2:]))
    assert _kinds(back) == [("removed", "1.1", "")]


def _flip(data, *where):
    out = bytearray(data)
    for i in where:
        out[i] ^= 0xFF
    return bytes(out)


def _tracks(datas):
    return _file(*(_list(b"trak", _c(b"name", b"trk%d" % i), _c(b"data", d))
                   for i, d in enumerate(datas)))


def test_change_is_located_within_the_payload():
    d = [random.Random(i).randbytes(64) for i in range(3)]
    res = chunkdiff.diff(_tracks(d), _tracks([d[0], _flip(d[1], 20, 21, 50), d[2]]))
    (n,) = chunkdiff.differences(res)
    assert (n.kind, n.a_idx, n.b_idx) == ("changed", "1.1.1", "1.1.1")
    assert [(c.a_off, len(c.old)) for c in n.changes] == [(20, 2), (50, 1)]
    assert n.changes[1].new == bytes([d[1][50] ^ 0xFF])


def test_change_and_insertion_together():
    d = [random.Random(i).randbytes(64) for i in range(4)]
    a = _file(*(_list(b"trak", _c(b"data", x)) for x in d))
    b = _file(_list(b"trak", _c(b"data", bytes(64))),
              *(_list(b"trak", _c(b"data", x)) for x in (d[0], _flip(d[1], 7), d[2], d[3])))
    assert _kinds(chunkdiff.diff(a, b)) == [("added", "", "1.0"), ("changed", "1.1.0", "1.2.0")]


def test_payload_that_grew():
    d = random.Random(5).randbytes(200)
    (n,) = chunkdiff.differences(chunkdiff.diff(_tracks([d]), _tracks([d[:96] + b"\xEE" * 8 + d[96:]])))
    assert sum(len(c.new) - len(c.old) for c in n.changes) == 8


def test_repeated_field_change_is_summarised_once():
    d = [random.Random(i).randbytes(64) for i in range(5)]
    res = chunkdiff.diff(_tracks(d), _tracks([_flip(x, 12, 13) for x in d]))
    assert chunkdiff.patterns(res) == [("data", 5, [(12, 2, 5)])]
    same = chunkdiff.diff(_tracks([bytes(range(64))] * 3),
                          _tracks([_flip(bytes(range(64)), 9)] * 3))
    text = chunkdiff.format_report(same, "a", "b")
    assert text.count("+0x9  ") == 1 and "same edit in 2 more chunks" in text


def test_guid_tagged_files():
    def chunk(tag, payload):
        return uuid.UUID(tag).bytes_le + struct.pack("<Q", 24 + len(payload)) + payload

    t = [str(uuid.UUID(int=random.Random(i).getrandbits(128))) for i in range(3)]
    a = b"".join(chunk(x, bytes(range(40))) for x in t)
    b = chunk(t[0], bytes(range(40))) + chunk(t[2], _flip(bytes(range(40)), 3))
    assert _kinds(chunkdiff.diff(a, b)) == [("removed", "1", ""), ("changed", "2", "1")]


def test_not_chunked():
    assert chunkdiff.diff(bytes(500), bytes(500)) is None


def test_cli(tmp_path, capsys):
    d = [random.Random(i).randbytes(64) for i in range(2)]
    a, b, z = (str(tmp_path / x) for x in ("a.bin", "b.bin", "z.bin"))
    for path, data in ((a, _tracks(d)), (b, _tracks([d[0], _flip(d[1], 5)])), (z, bytes(99))):
        with open(path, "wb") as fh:
            fh.write(data)
    assert main(["diff", "--chunks", a, b]) == 0
    out = capsys.readouterr().out
    assert "1 changed, 0 added, 0 removed" in out and "+0x5  " in out
    assert main(["diff", "--chunks", "--json", a, b]) == 0
    got = json.loads(capsys.readouterr().out)
    assert [(x["kind"], x["changes"][0]["a"]) for x in got["differences"]] == [("changed", 5)]
    assert main(["diff", "--chunks", a, z]) == 1
    assert main(["diff", "--chunks", "--term", a, b]) == 2
