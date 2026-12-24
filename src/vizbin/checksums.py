"""Test whether a stored value is a checksum of some range of the file.

Point it at a field you suspect (often the last few bytes, or a header slot).
It computes common checksums over the ranges such a field usually covers and
reports which, if any, equal the stored value in either byte order.
"""

from __future__ import annotations

import binascii
import zlib
from collections.abc import Callable
from dataclasses import dataclass

Algo = Callable[[bytes], int]


def _sum(width: int) -> Algo:
    mask = (1 << (8 * width)) - 1
    return lambda b: sum(b) & mask


def _xor8(b: bytes) -> int:
    x = 0
    for v in b:
        x ^= v
    return x


def _words32(b: bytes, order: str) -> list[int]:
    n = len(b) // 4 * 4
    return [int.from_bytes(b[i:i + 4], order) for i in range(0, n, 4)]  # type: ignore[arg-type]


def _wordsum32(order: str) -> Algo:
    return lambda b: sum(_words32(b, order)) & 0xFFFFFFFF


def _fletcher16(b: bytes) -> int:
    s1 = s2 = 0
    for v in b:
        s1 = (s1 + v) % 255
        s2 = (s2 + s1) % 255
    return s2 << 8 | s1


def _crc32c_table() -> tuple[int, ...]:
    out = []
    for c in range(256):
        for _ in range(8):
            c = c >> 1 ^ (0x82F63B78 if c & 1 else 0)
        out.append(c)
    return tuple(out)


_CRC32C = _crc32c_table()


def _crc32c(init: int, xorout: int) -> Algo:
    """CRC-32C (Castagnoli), as used by iSCSI and ext4."""
    def run(b: bytes) -> int:
        c, table = init, _CRC32C
        for v in b:
            c = table[(c ^ v) & 0xFF] ^ c >> 8
        return c ^ xorout
    return run


# name -> (size in bytes, function)
ALGOS: dict[str, tuple[int, Algo]] = {
    "crc32": (4, zlib.crc32),
    "crc32c": (4, _crc32c(0xFFFFFFFF, 0xFFFFFFFF)),
    "crc32c-zero": (4, _crc32c(0, 0)),   # zero start, no final flip
    "adler32": (4, zlib.adler32),
    "sum32": (4, _sum(4)),
    "wordsum32le": (4, _wordsum32("little")),
    "wordsum32be": (4, _wordsum32("big")),
    "crc16-xmodem": (2, lambda b: binascii.crc_hqx(b, 0)),
    "crc16-ccitt": (2, lambda b: binascii.crc_hqx(b, 0xFFFF)),
    "fletcher16": (2, _fletcher16),
    "sum16": (2, _sum(2)),
    "sum8": (1, _sum(1)),
    "xor8": (1, _xor8),
}


@dataclass
class Match:
    algo: str
    start: int
    end: int
    note: str          # how the range was formed
    endian: str        # le / be / "" for one-byte values
    inverted: bool     # value is the bitwise NOT of the checksum


def candidate_ranges(size: int, at: int, width: int) -> list[tuple[int, int, str]]:
    """The ranges a field at ``at`` most often covers."""
    after = at + width
    out = [(0, at, "everything before the field")]
    if after < size:
        out.append((after, size, "everything after the field"))
        out.append((0, size, "whole file, field zeroed"))
        out.append((0, size, "whole file, field skipped"))
    return out


def _range_bytes(blob: bytes, start: int, end: int, note: str, at: int, width: int) -> bytes:
    if note == "whole file, field zeroed":
        return blob[:at] + bytes(width) + blob[at + width:]
    if note == "whole file, field skipped":
        return blob[:at] + blob[at + width:]
    return blob[start:end]


def test(blob: bytes, at: int, algos: list[str] | None = None,
         extra: list[tuple[int, int]] | None = None) -> tuple[list[Match], int]:
    """Matches for the value stored at ``at``, and how many hypotheses were tried."""
    names = algos or list(ALGOS)
    tried = 0
    hits: list[Match] = []
    for name in names:
        width, fn = ALGOS[name]
        if at + width > len(blob):
            continue
        raw = blob[at:at + width]
        stored = {"le": int.from_bytes(raw, "little"), "be": int.from_bytes(raw, "big")}
        if width == 1:
            stored = {"": raw[0]}
        mask = (1 << (8 * width)) - 1
        ranges = candidate_ranges(len(blob), at, width)
        ranges += [(s, e, "given range") for s, e in extra or []]
        for start, end, note in ranges:
            if not 0 <= start < end <= len(blob):
                continue
            tried += 1
            value = fn(_range_bytes(blob, start, end, note, at, width)) & mask
            for endian, v in stored.items():
                for inverted in (False, True):
                    if (value ^ mask if inverted else value) == v:
                        hits.append(Match(name, start, end, note, endian, inverted))
    return hits, tried


def describe(blob: bytes, at: int, hits: list[Match], tried: int) -> list[str]:
    raw = blob[at:at + 4]
    lines = [f"value at 0x{at:x}: " + " ".join(f"{b:02x}" for b in raw)]
    if not hits:
        lines.append(f"  no match among {tried} checksum/range combinations")
        lines.append("  (try --range START:END if the field covers a specific part)")
        return lines
    pad = max(len(h.algo) for h in hits)
    for h in hits:
        order = f" ({h.endian})" if h.endian else ""
        inv = ", inverted" if h.inverted else ""
        bits = ALGOS[h.algo][0] * 8
        weak = f"  [weak: {bits}-bit, 1 in {1 << bits} by chance]" if bits < 32 else ""
        lines.append(f"  {h.algo:<{pad}}  of 0x{h.start:x}..0x{h.end:x}  "
                     f"{h.note}{order}{inv}{weak}")
    lines.append(f"  ({len(hits)} match{'es' if len(hits) != 1 else ''} "
                 f"among {tried} combinations)")
    return lines
