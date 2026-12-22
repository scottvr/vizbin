"""Deflate stream hypothesis tester (`vizbin inflate`)."""

import gzip
import os
import zlib

from vizbin import streams
from vizbin.cli import main

TEXT = b"the quick brown fox " * 40


def test_zlib_stream_found_with_exact_end():
    z = zlib.compress(TEXT, 9)
    res = streams.inflate(z + b"trailing junk")
    assert res.ok and res.kind == "zlib"
    assert res.consumed == len(z) and res.output == TEXT
    assert res.first_block in ("fixed Huffman", "dynamic Huffman")


def test_stored_block_is_reported():
    noise = os.urandom(200)
    res = streams.inflate(zlib.compress(noise, 9))
    assert res.ok and res.first_block == "stored" and res.output == noise
    assert any("not actually compressed" in line for line in streams.describe(0, res))


def test_gzip_and_raw():
    g = gzip.compress(TEXT)
    res = streams.inflate(g)
    assert res.ok and res.kind == "gzip" and res.consumed == len(g)
    raw = zlib.compressobj(9, zlib.DEFLATED, -15)
    r = raw.compress(TEXT) + raw.flush()
    res = streams.inflate(r, "raw")
    assert res.ok and res.output == TEXT


def test_not_a_stream():
    res = streams.inflate(b"ORRY\x03\x00\x03\x00" * 4)
    assert not res.ok and res.kind == "raw"
    assert "not a raw stream" in streams.describe(0x10, res)[0]


def test_truncated_stream():
    z = zlib.compress(TEXT, 9)
    res = streams.inflate(z[:-6])
    assert not res.ok and "ran out of input" in res.error


def test_bad_checksum_is_caught():
    z = bytearray(zlib.compress(TEXT, 9))
    z[-1] ^= 0xFF
    assert not streams.inflate(bytes(z)).ok


def test_zlib_header_check():
    assert streams.zlib_header_ok(b"\x78\xda") and streams.zlib_header_ok(b"\x78\x9c")
    assert not streams.zlib_header_ok(b"\x78\xdb") and not streams.zlib_header_ok(b"\x79\xda")


def test_cli_reports_and_writes(tmp_path, capsys):
    z = zlib.compress(TEXT, 9)
    path, out = str(tmp_path / "f.bin"), str(tmp_path / "out.bin")
    with open(path, "wb") as fh:
        fh.write(b"HEAD" + z + b"tail")
    assert main(["inflate", path, "--offset", "4", "-o", out]) == 0
    text = capsys.readouterr().out
    assert f"zlib stream, {len(z)} bytes (ends at 0x{4 + len(z):x})" in text
    assert "adler-32 checks out" in text and "|the quick brown fox" in text
    with open(out, "rb") as fh:
        assert fh.read() == TEXT
    assert main(["inflate", path, "--offset", "0"]) == 1
    assert main(["inflate", path, "--offset", "0x9999"]) == 1
