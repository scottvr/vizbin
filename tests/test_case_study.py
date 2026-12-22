"""The case study's corpus is reproducible, and its reader matches the answer key."""

import importlib.util
import os
import struct

import pytest

HERE = os.path.join(os.path.dirname(__file__), "..", "examples", "case-study")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


make_corpus = _load("make_corpus")
orrery = _load("orrery")


@pytest.mark.parametrize("name", sorted(make_corpus.SONGS))
def test_corpus_regenerates_byte_for_byte(name):
    with open(os.path.join(make_corpus.OUT, name), "rb") as fh:
        assert make_corpus.build(make_corpus.SONGS[name]) == fh.read()


@pytest.mark.parametrize("name", sorted(make_corpus.SONGS))
def test_reader_matches_answer_key(name):
    song = make_corpus.SONGS[name]
    p = orrery.read(os.path.join(make_corpus.OUT, name))
    h = p["header"]
    assert h["crc_ok"] and h["version"] == 3 and h["ppq"] == make_corpus.PPQ
    assert h["sample_rate"] == song.get("rate", 44100)
    assert h["saved_at"] == song["saved_at"]
    assert h["has_audio"] == bool(song.get("clips"))
    assert h["has_plugins"] == bool(song.get("plugins"))
    keys = {1: "title", 2: "artist", 3: "notes"}
    assert p["meta"] == {keys[k]: v for k, v in song["meta"]}
    assert [(t["tick"], t["bpm"]) for t in p["tempo"]] == song["tempo"]
    muted = set(song.get("muted", ()))
    for i, (t, (tname, kind, style, colour, vol, pan)) in enumerate(
            zip(p["tracks"], song["tracks"], strict=True)):
        assert t["name"] == tname
        assert t["kind"] == ("audio" if kind == make_corpus.AUDIO else "notes")
        assert (t["colour"], t["volume_db"], t["pan"]) == (colour, vol, pan)
        assert t["switch_34"] == (i in muted)        # +34 turned out to be mute
        if kind == make_corpus.AUDIO:
            assert t["clip"] == style
    assert [c["samples"] for c in p["clips"]] == [n for _, n in song.get("clips", [])]
    want = [(pid.to_bytes(4, "big").decode(), n) for pid, n in song.get("plugins", [])]
    assert [(g["id"], len(g["params"])) for g in p["plugins"]] == want
    assert p["unknown_chunks"] == []


def test_midi_export_structure(tmp_path):
    p = orrery.read(os.path.join(make_corpus.OUT, "night_drive.orp"))
    written = orrery.export(p, str(tmp_path))
    assert sorted(os.path.basename(w) for w in written) == [
        "clip0_Vox_take_3.wav", "project.json", "song.mid"]
    with open(tmp_path / "song.mid", "rb") as fh:
        midi = fh.read()
    fmt, ntracks, division = struct.unpack(">HHH", midi[8:14])
    assert (fmt, ntracks, division) == (1, 5, 960)      # tempo track + 4 note tracks
    pos, notes_on = 14, 0
    for _ in range(ntracks):
        assert midi[pos:pos + 4] == b"MTrk"
        (n,) = struct.unpack(">I", midi[pos + 4:pos + 8])
        body = midi[pos + 8:pos + 8 + n]
        assert body.endswith(b"\xff\x2f\x00")
        pos += 8 + n
        notes_on += sum(1 for i in range(len(body) - 2)
                        if body[i] & 0xF0 == 0x90 and body[i + 2] > 0)
    assert pos == len(midi)
    assert notes_on >= sum(t["event_count"] for t in p["tracks"]) * 0.9  # rough count


def test_reader_rejects_a_damaged_file(tmp_path):
    with open(os.path.join(make_corpus.OUT, "untitled.orp"), "rb") as fh:
        data = bytearray(fh.read())
    data[0x30] ^= 0xFF
    path = tmp_path / "bad.orp"
    path.write_bytes(bytes(data))
    assert orrery.read(str(path))["header"]["crc_ok"] is False
    path.write_bytes(b"NOPE" + bytes(data[4:]))
    with pytest.raises(orrery.OrpError):
        orrery.read(str(path))
