"""Test whether bytes form a chain of tagged chunks, and walk it.

Many formats are a sequence of chunks: a four-letter tag, a length, the payload,
and maybe padding or a checksum (IFF/RIFF/AIFF: tag then length; PNG: length,
tag, payload, CRC). Given a starting offset, this tries the common layouts and
reports the one that explains the longest run of plausible chunks, then lists
them. A hypothesis tester like the others: it says how far the chain holds and
why it stops.
"""

from __future__ import annotations

from dataclasses import dataclass

_TAG_BYTES = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 _-")


@dataclass(frozen=True)
class Layout:
    order: str        # "tag-len" or "len-tag"
    width: int        # length field size: 2 or 4
    endian: str       # "le" or "be"
    align: int        # payload padded to a multiple of this (1, 2, 4)
    trailer: int      # bytes after the payload (e.g. 4 for PNG's CRC)
    inclusive: bool   # length counts the chunk header too

    def describe(self) -> str:
        parts = [f"{'tag, then' if self.order == 'tag-len' else 'length, then tag;'} "
                 f"u{self.width * 8}{self.endian} length"
                 + (" (counts the header)" if self.inclusive else ""),
                 f"padded to {self.align}" if self.align > 1 else "no padding"]
        if self.trailer:
            parts.append(f"{self.trailer}-byte trailer per chunk")
        return "; ".join(parts)


@dataclass
class Chunk:
    offset: int
    tag: str
    length: int        # payload length
    payload: int       # payload offset
    end: int           # where the next chunk starts


def is_tag(raw: bytes) -> bool:
    return len(raw) == 4 and all(b in _TAG_BYTES for b in raw) and raw.strip() != b""


def layouts() -> list[Layout]:
    out = []
    for order in ("tag-len", "len-tag"):
        for width in (4, 2):
            for endian in ("le", "be"):
                for align in (1, 2, 4):
                    for trailer in (0, 4):
                        for inclusive in (False, True):
                            out.append(Layout(order, width, endian, align, trailer, inclusive))
    return out


def walk(data: bytes, start: int, lay: Layout, limit: int = 100000) -> tuple[list[Chunk], str]:
    """Follow the chain from ``start``; return the chunks and why it stopped."""
    head = 4 + lay.width
    chunks: list[Chunk] = []
    pos = start
    while len(chunks) < limit:
        if pos == len(data):
            return chunks, "reached the end of the data exactly"
        if pos + head > len(data):
            return chunks, f"{len(data) - pos} bytes left at 0x{pos:x}, too few for a chunk header"
        if lay.order == "tag-len":
            tag_raw = data[pos:pos + 4]
            len_raw = data[pos + 4:pos + head]
        else:
            len_raw = data[pos:pos + lay.width]
            tag_raw = data[pos + lay.width:pos + head]
        if not is_tag(tag_raw):
            return chunks, f"no tag at 0x{pos:x} (bytes {tag_raw.hex(' ')})"
        n = int.from_bytes(len_raw, "little" if lay.endian == "le" else "big")
        if lay.inclusive:
            if n < head:
                return chunks, f"length {n} at 0x{pos:x} is shorter than its own header"
            n -= head
        payload = pos + head
        end = payload + n
        end += -end % lay.align
        end += lay.trailer
        if end > len(data):
            return chunks, (f"chunk {tag_raw.decode('ascii')!r} at 0x{pos:x} claims "
                            f"{n} bytes, past the end of the data")
        chunks.append(Chunk(pos, tag_raw.decode("ascii"), n, payload, end))
        pos = end
    return chunks, f"stopped after {limit} chunks"


def best(data: bytes, start: int,
         candidates: list[Layout] | None = None) -> tuple[Layout, list[Chunk], str] | None:
    """The layout with the longest chain from ``start`` (ties: simplest layout)."""
    found = None
    for lay in candidates if candidates is not None else layouts():
        chunks, why = walk(data, start, lay)
        if not chunks:
            continue
        # prefer more chunks; on a tie the simpler layout (no trailer, exclusive
        # length, less padding), so a fancier layout can't win by eating junk
        key = (len(chunks), -lay.trailer, -int(lay.inclusive), -lay.align)
        if found is None or key > found[0]:
            found = (key, lay, chunks, why)
    if found is None:
        return None
    return found[1], found[2], found[3]
