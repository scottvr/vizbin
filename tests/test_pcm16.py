"""16-bit sample modes (s16le/s16be) and profile's sampled-signal detection."""

import math
import random
import struct

from vizbin import profile, projections
from vizbin.cli import main
from vizbin.commands import _mode_readout


def _tone(n=8192, period=60.0, amp=12000, endian="<"):
    return b"".join(struct.pack(endian + "h", round(amp * math.sin(2 * math.pi * i / period)))
                    for i in range(n))


def test_s16_modes_one_pixel_per_sample():
    data = struct.pack("<3h", -32768, 0, 32767) + b"\x01"   # trailing odd byte
    r = projections.render("s16le", data, 3)
    assert (r.width, r.height) == (3, 1)
    assert [r.rgb[i * 3] for i in range(3)] == [0, 128, 255]   # black, mid-gray, white
    be = projections.render("s16be", struct.pack(">3h", -32768, 0, 32767), 3)
    assert [be.rgb[i * 3] for i in range(3)] == [0, 128, 255]
    assert projections.bytes_per_pixel("s16le") == 2
    assert projections.pixel_count("s16le", 7) == 3
    assert projections.resolve("pcm16") == "s16le"


def test_s16_readout(tmp_path):
    p = tmp_path / "s.bin"
    p.write_bytes(b"\xff" + struct.pack("<2h", -11477, 300))
    # region starts at base=1; offset 4 is the second byte of sample 1
    assert _mode_readout("s16le", str(p), 4, 1, {}) == "sample 1 @3 = 300 -> gray 129"
    assert _mode_readout("s16le", str(p), 1, 1, {}) == "sample 0 @1 = -11477 -> gray 83"
    p.write_bytes(struct.pack(">h", -2))
    assert _mode_readout("s16be", str(p), 1, 0, {}) == "sample 0 @0 = -2 -> gray 127"


def test_render_and_inspect_cli(tmp_path, capsys):
    p = tmp_path / "tone.raw"
    p.write_bytes(_tone(n=512))
    out = tmp_path / "tone.bmp"
    assert main(["render", str(p), "-m", "s16le", "-w", "64", "-o", str(out)]) == 0
    assert "64x8 [s16le]" in capsys.readouterr().out
    assert main(["inspect", str(p), "-m", "s16le", "-w", "64", "--offset", "130"]) == 0
    assert "pixel 65 at x=1, y=1" in capsys.readouterr().out


def test_pcm16_score_separates_signals_from_noise():
    rng = random.Random(7)
    noise = bytes(rng.randrange(256) for _ in range(8192))
    assert profile._pcm16_score(noise)[0] > 0.8
    for period in (225.0, 22.0):        # a low tone and a high one
        score, endian = profile._pcm16_score(_tone(period=period))
        assert score < profile._PCM_SMOOTH and endian == "le"
    score, endian = profile._pcm16_score(_tone(endian=">"))
    assert score < profile._PCM_SMOOTH and endian == "be"
    assert profile._pcm16_score(bytes(8192))[0] == math.inf     # silence: no verdict


def test_profile_labels_audio_between_records_and_noise():
    rng = random.Random(3)
    recs = b"".join(struct.pack("<IHH", i, i % 4, 0) for i in range(1024))
    blob = recs + _tone(n=16384, period=100.0) + bytes(rng.randrange(256) for _ in range(8192))
    kinds = [r.kind for r in profile.build_profile(blob, "x", detect_stride=False).regions]
    assert "pcm16le" in kinds
    assert kinds[-1] != "pcm16le"
