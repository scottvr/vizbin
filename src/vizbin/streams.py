"""Test whether bytes at an offset are a deflate stream (zlib, gzip or raw).

`inflate` tests one offset you suspect: whether a stream really starts there,
where it ends, what it inflates to, and whether its checksum agrees. `search`
asks the same question at every offset, and lists the streams it can defend.
"""

from __future__ import annotations

import re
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


# -- searching a whole file --------------------------------------------------

_HEADER = re.compile(rb"\x1f\x8b\x08|[\x08\x18\x28\x38\x48\x58\x68\x78]")
# Raw deflate has no header or checksum, and bytes that mean nothing do decode
# now and then: a fixed-Huffman block needs no tables, so text and noise often
# pass for one. Those are short, or come out no bigger than they went in, which
# a real compressor would have stored instead. Nor does it write plain text, so
# an opening that is all printable is text, not a stream.
_MIN_RAW = {"stored": 64, "fixed Huffman": 128, "dynamic Huffman": 32}
_TEXT = re.compile(rb"[\t\n\r\x20-\x7e]{24,}")


@dataclass
class Found:
    offset: int
    kind: str                 # zlib / gzip / raw
    consumed: int
    out_size: int
    first_block: str
    head: bytes               # the first inflated bytes

    @property
    def end(self) -> int:
        return self.offset + self.consumed


def _probe(data: bytes, pos: int, limit: int, kind: str) -> Found | None:
    """Decode the stream at ``pos`` in small bites, so a wrong guess costs little."""
    d = zlib.decompressobj(_WBITS[kind])
    at, bite, size, head = pos, 256, 0, b""
    must_shrink = kind == "raw" and (data[pos] >> 1) & 3 == 1
    try:
        while at < limit and not d.eof:
            chunk = data[at:min(at + bite, limit)]
            at += len(chunk)
            while chunk and not d.eof:
                out = d.decompress(chunk, 1 << 20)
                head = head or out[:32]
                size += len(out)
                chunk = d.unconsumed_tail
            if must_shrink and size <= at - pos - len(d.unused_data):
                return None
            bite = min(bite * 2, 1 << 16)
    except zlib.error:
        return None
    if not d.eof:
        return None
    used = at - len(d.unused_data) - pos
    return Found(pos, kind, used, size, first_block(data[pos:pos + 4096], kind), head)


def _raw_start_ok(b0: int, b1: int, data: bytes, pos: int) -> bool:
    """Cheap test of the first deflate block's header, before building a decoder."""
    kind = (b0 >> 1) & 3
    if kind == 0:                       # LEN must equal ~NLEN; padding bits are zero
        return b0 < 8 and pos + 5 <= len(data) and (
            data[pos + 1] ^ data[pos + 3] == 0xFF and data[pos + 2] ^ data[pos + 4] == 0xFF)
    if kind == 2:                       # at most 286 literal and 30 distance codes
        return b0 >> 3 <= 29 and b1 & 31 <= 29
    return kind == 1


def _raw_credible(hit: Found) -> bool:
    if hit.first_block == "stored":     # a chance stored block hides any bytes
        return hit.consumed >= _MIN_RAW["stored"] and hit.out_size * 16 >= hit.consumed * 17
    return hit.out_size > hit.consumed >= _MIN_RAW[hit.first_block]


def search(data: bytes, raw: bool = True) -> list[Found]:
    """Every deflate stream in ``data``, in file order, without overlaps.

    Streams with a checksum (zlib, gzip) are settled first; raw deflate is then
    looked for only in the gaps between them. A raw stream that saves nothing
    is not listed: what it holds is already there to see.
    """
    sure: list[Found] = []
    pos = 0
    while m := _HEADER.search(data, pos):
        at = m.start()
        pos = at + 1
        kind = detect(data[at:at + 3])
        hit = _probe(data, at, len(data), kind) if kind != "raw" else None
        if hit and hit.out_size:
            sure.append(hit)
            pos = hit.end
    if not raw:
        return sure
    found: list[Found] = []
    start = 0
    for limit, nxt in [(f.offset, f) for f in sure] + [(len(data), None)]:
        at = start
        while at + 2 <= limit:
            if text := _TEXT.match(data, at, limit):
                at = text.end() - 23
                continue
            hit = None
            if _raw_start_ok(data[at], data[at + 1], data, at):
                hit = _probe(data, at, limit, "raw")
            if hit and _raw_credible(hit):
                found.append(hit)
                at = hit.end
            else:
                at += 1
        if nxt:
            found.append(nxt)
            start = nxt.end
    return found
