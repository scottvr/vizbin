"""Checksum hypothesis tester (`vizbin checksum`)."""

import struct
import zlib

from vizbin import checksums
from vizbin.cli import main

BODY = bytes(range(256)) * 8


def _algos(hits):
    return {(h.algo, h.note, h.endian, h.inverted) for h in hits}


def test_crc32_trailer():
    blob = BODY + struct.pack("<I", zlib.crc32(BODY))
    hits, tried = checksums.test(blob, len(BODY))
    assert ("crc32", "everything before the field", "le", False) in _algos(hits)
    assert tried > 10


def test_big_endian_and_inverted():
    blob = BODY + struct.pack(">I", zlib.adler32(BODY) ^ 0xFFFFFFFF)
    hits, _ = checksums.test(blob, len(BODY), ["adler32"])
    assert _algos(hits) == {("adler32", "everything before the field", "be", True)}


def test_header_field_over_the_rest():
    rest = b"payload" * 50
    blob = b"MAGC" + struct.pack("<I", zlib.crc32(rest)) + rest
    hits, _ = checksums.test(blob, 4, ["crc32"])
    assert ("crc32", "everything after the field", "le", False) in _algos(hits)


def test_field_zeroed_and_given_range():
    blob = bytearray(b"HDR!" + bytes(4) + BODY)
    blob[4:8] = struct.pack("<I", zlib.crc32(bytes(blob)))
    hits, _ = checksums.test(bytes(blob), 4, ["crc32"])
    assert ("crc32", "whole file, field zeroed", "le", False) in _algos(hits)
    blob2 = BODY + struct.pack("<H", sum(BODY[16:64]) & 0xFFFF)
    hits, _ = checksums.test(blob2, len(BODY), ["sum16"], [(16, 64)])
    assert ("sum16", "given range", "le", False) in _algos(hits)


def test_no_match_and_weak_label():
    blob = BODY + b"\x12\x34\x56\x78"
    hits, tried = checksums.test(blob, len(BODY), ["crc32", "adler32"])
    assert hits == [] and tried == 2
    assert "no match" in "\n".join(checksums.describe(blob, len(BODY), hits, tried))
    weak = [checksums.Match("xor8", 0, 4, "everything before the field", "", False)]
    assert "1 in 256 by chance" in "\n".join(checksums.describe(blob, 0, weak, 1))


def test_cli(tmp_path, capsys):
    path = str(tmp_path / "f.bin")
    with open(path, "wb") as fh:
        fh.write(BODY + struct.pack("<I", zlib.crc32(BODY)))
    assert main(["checksum", path, "--at", "-4", "--algo", "crc32"]) == 0
    assert "crc32  of 0x0..0x800  everything before the field (le)" in capsys.readouterr().out
    assert main(["checksum", path, "--at", "0", "--algo", "crc32"]) == 1
    assert main(["checksum", path, "--at", "-4", "--algo", "md5"]) == 1
    assert main(["checksum", path, "--at", "-4", "--range", "nope"]) == 1
    assert main(["checksum", "--list"]) == 0                 # needs no file
    assert "crc32" in capsys.readouterr().out
    assert main(["checksum", path]) == 1                     # --at missing
    assert main(["checksum", "--at", "0"]) == 1              # file missing


def test_crc32c_known_answers():
    # The standard check value, and the RFC 3720 (iSCSI) test vector for 32 zero bytes.
    crc = checksums.ALGOS["crc32c"][1]
    assert crc(b"123456789") == 0xE3069283
    assert crc(bytes(32)) == 0x8A9136AA


def test_crc32c_zero_start_is_found_in_a_field():
    body = bytes(range(1, 200))
    stored = checksums.ALGOS["crc32c-zero"][1](body)
    assert stored != checksums.ALGOS["crc32c"][1](body)
    hits, _ = checksums.test(body + stored.to_bytes(4, "little"), len(body))
    assert [(h.algo, h.endian, h.inverted) for h in hits] == [("crc32c-zero", "le", False)]
