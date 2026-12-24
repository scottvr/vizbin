"""The synthetic camera export, and the reader the case study ends with."""

import hashlib
import importlib.util
import os

import pytest

from vizbin import chunks, filetype, protobuf

HERE = os.path.join(os.path.dirname(__file__), "..", "examples", "camera-export")


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


make, reader = load("make_export"), load("read_export")


@pytest.fixture(scope="module")
def export():
    return make.build(segments=2)


def test_the_bytes_never_change(export):
    assert hashlib.sha256(export).hexdigest() == "5f6397f700b4c2526b3b2369af1028399a8c7d1fc34bca6d6ef32a0ae16b6dc4"


def test_vizbin_sees_the_structure(export):
    rep = filetype.identify(export, use_file=False)
    inside = {g.path: [f.name for f, n in g.findings if n == g.tested] for g in rep.groups}
    assert inside["datp"] == ["H.265 video"]
    assert inside["rcfc/tkfc/sdat"] == ["protobuf"]
    _, got, why = chunks.best(export, 0)
    assert why.startswith("reached the end")
    index = next(c for c in got if c.tag == "rcfc").children[2].children[1]
    rows = protobuf.read(export[index.payload + 4:index.payload + index.length]).rows
    frames = next(r for r in rows if r.path == "2").ints[0]
    assert next(r for r in rows if r.path == "7.11").note.startswith(f"{frames} x 8")


def test_the_reader_gets_the_scene_back(export):
    scene = make.scene()
    seen = 0
    for tracks in reader.read(export):
        for i, fr in enumerate(tracks[0].frames):
            if i % 97 == 0:
                want = {sid: pictures[i % 120] for sid, pictures in scene.items()}
                assert reader.streams(fr) == want
                assert reader.crc32c(fr.data) == fr.crc
                seen += 1
        assert len(tracks[1].frames) == 1497
    assert seen > 10


def test_damage(tmp_path, monkeypatch, capsys):
    path = tmp_path / "x.ave"
    for damage, says in (("checksum", "checksums: 1 wrong"), ("packets", "parts missing: 1")):
        path.write_bytes(make.build(damage, segments=2))
        monkeypatch.setattr("sys.argv", ["read_export", str(path)])
        assert reader.main() == 1
        assert says in capsys.readouterr().out
    assert len(list(reader.read(make.build("cut", segments=2)))) == 1


def test_mentions_no_real_device(export):
    assert b"02005e10c0de" in export and b"synthetic" in export
