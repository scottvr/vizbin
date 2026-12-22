"""Test whether bytes at an offset are a deflate stream (zlib, gzip or raw).

This is a hypothesis tester, not a carver: you point it at an offset you
suspect, and it says whether a stream really starts there, where it ends,
what it inflates to, and whether its checksum agrees.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass

FORMATS = ("auto", "zlib", "gzip", "raw")
_WBITS = {"zlib": 15, "gzip": 31, "raw": -15}
_BLOCK_KIND = {0: "stored", 1: "fixed Huffman", 2: "dynamic Huffman", 3: "invalid"}


@dataclass
class Result:
    kind: str                 # zlib / gzip / raw
    ok: bool                  # decoded to the end of the stream
    consumed: int = 0         # input bytes the stream occupies
    output: bytes = b""
    error: str = ""
    first_block: str = ""     # stored / fixed Huffman / dynamic Huffman
    truncated_output: bool = False


def zlib_header_ok(data: bytes) -> bool:
    """True if the first two bytes are a valid zlib header (deflate, check bits)."""
    if len(data) < 2:
        return False
    cmf, flg = data[0], data[1]
    return cmf & 0x0F == 8 and cmf >> 4 <= 7 and (cmf << 8 | flg) % 31 == 0


def detect(data: bytes) -> str:
    """Best guess at the wrapper: gzip magic, a valid zlib header, else raw."""
    if data[:3] == b"\x1f\x8b\x08":
        return "gzip"
    if zlib_header_ok(data):
        return "zlib"
    return "raw"


def _deflate_start(data: bytes, kind: str) -> int | None:
    """Offset of the first deflate block inside the wrapper, or None."""
    if kind == "raw":
        return 0
    if kind == "zlib":
        return 6 if len(data) > 1 and data[1] & 0x20 else 2
    # gzip: fixed 10-byte header plus optional fields
    if len(data) < 10:
        return None
    flags, pos = data[3], 10
    if flags & 0x04:                                   # FEXTRA
        if len(data) < pos + 2:
            return None
        pos += 2 + int.from_bytes(data[pos:pos + 2], "little")
    for bit in (0x08, 0x10):                           # FNAME, FCOMMENT
        if flags & bit:
            end = data.find(b"\x00", pos)
            if end < 0:
                return None
            pos = end + 1
    if flags & 0x02:                                   # FHCRC
        pos += 2
    return pos if pos < len(data) else None


def first_block(data: bytes, kind: str) -> str:
    start = _deflate_start(data, kind)
    if start is None or start >= len(data):
        return ""
    return _BLOCK_KIND[(data[start] >> 1) & 3]


def inflate(data: bytes, kind: str = "auto", max_out: int = 64 << 20) -> Result:
    """Try to inflate a stream that starts at ``data[0]``."""
    if kind == "auto":
        kind = detect(data)
    d = zlib.decompressobj(_WBITS[kind])
    try:
        out = d.decompress(data, max_out)
    except zlib.error as exc:
        return Result(kind, False, error=str(exc).replace("Error -3 while decompressing data: ", ""))
    res = Result(kind, d.eof, output=out, first_block=first_block(data, kind))
    if d.eof:
        res.consumed = len(data) - len(d.unused_data)
    elif d.unconsumed_tail:
        res.truncated_output = True
        res.error = f"output passed {max_out} bytes; stopped"
    else:
        res.error = "ran out of input before the stream ended (truncated, or not deflate)"
    return res


def describe(offset: int, res: Result) -> list[str]:
    """Human-readable report lines for one inflate attempt."""
    if not res.ok and not res.truncated_output:
        lines = [f"0x{offset:x}  not a {res.kind} stream: {res.error}"]
        if res.output:
            lines.append(f"  (got {len(res.output)} bytes out before failing)")
        return lines
    if res.truncated_output:
        return [f"0x{offset:x}  {res.kind} stream: {res.error}"]
    end = offset + res.consumed
    check = {"zlib": "adler-32 checks out", "gzip": "crc-32 and length check out",
             "raw": "raw deflate has no checksum, so this is weaker evidence"}[res.kind]
    n_in, n_out = res.consumed, len(res.output)
    lines = [f"0x{offset:x}  {res.kind} stream, {n_in} bytes (ends at 0x{end:x})",
             f"  inflates to {n_out} bytes; {check}"]
    if res.first_block == "stored":
        lines.append("  first block is stored: the data inside was not actually compressed")
    elif res.first_block:
        lines.append(f"  first block: {res.first_block}")
    return lines
