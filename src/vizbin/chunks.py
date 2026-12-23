"""Test whether bytes form a chain of tagged chunks, and walk it.

Many formats are a sequence of chunks: a tag, a length, the payload, and maybe
padding or a checksum. IFF/RIFF/AIFF put a four-letter tag first; PNG puts the
length first and a CRC after; Sony's Wave64 and its relatives use a 16-byte GUID
as the tag and a 64-bit length that counts the header. Chunks often nest: a
container's payload (after an optional form ID such as RIFF's ``WAVE``) is
itself a chain.

Given a starting offset, this tries the common layouts and reports the one that
explains the most chunks, nested ones included, then lists them. A hypothesis
tester like the others: it says how far the chain holds and why it stops.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

_TAG_BYTES = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 _-")
MAX_DEPTH = 4


@dataclass(frozen=True)
class Layout:
    order: str        # "tag-len" or "len-tag"
    width: int        # length field size: 2, 4 or 8
    endian: str       # "le" or "be"
    align: int        # payload padded to a multiple of this (1, 2, 4, 8)
    trailer: int      # bytes after the payload (e.g. 4 for PNG's CRC)
    inclusive: bool   # length counts the chunk header too
    tag_len: int = 4  # 4 (four-letter code) or 16 (GUID)

    @property
    def head(self) -> int:
        return self.tag_len + self.width

    def describe(self) -> str:
        tag = "16-byte GUID tag" if self.tag_len == 16 else "tag"
        first = f"{tag}, then" if self.order == "tag-len" else f"length, then {tag};"
        parts = [f"{first} u{self.width * 8}{self.endian} length"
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
    form: str = ""     # form ID skipped before the children, if any
    children: list[Chunk] = field(default_factory=list)


def is_tag(raw: bytes) -> bool:
    return len(raw) == 4 and all(b in _TAG_BYTES for b in raw) and raw.strip() != b""


def is_guid(raw: bytes) -> bool:
    """A plausible GUID: 16 bytes, not blank, not one repeated byte."""
    return len(raw) == 16 and len(set(raw)) > 2


def tag_name(raw: bytes) -> str:
    """Four-letter tags as text; GUIDs in standard form, with a readable prefix if any."""
    if len(raw) == 4:
        return raw.decode("ascii")
    text = str(uuid.UUID(bytes_le=raw))
    return f"{raw[:4].decode('ascii')} {text}" if is_tag(raw[:4]) else text


def layouts() -> list[Layout]:
    out = []
    for order in ("tag-len", "len-tag"):
        for width in (4, 2):
            for endian in ("le", "be"):
                for align in (1, 2, 4):
                    for trailer in (0, 4):
                        for inclusive in (False, True):
                            out.append(Layout(order, width, endian, align, trailer, inclusive))
    for endian in ("le", "be"):                  # GUID-tagged, 64-bit lengths
        for align in (1, 8):
            for inclusive in (True, False):
                out.append(Layout("tag-len", 8, endian, align, 0, inclusive, 16))
    return out


def walk(data: bytes, start: int, lay: Layout, limit: int = 100000,
         stop: int | None = None) -> tuple[list[Chunk], str]:
    """Follow the chain from ``start`` (up to ``stop``); return the chunks and why it stopped."""
    stop = len(data) if stop is None else stop
    head = lay.head
    chunks: list[Chunk] = []
    pos = start
    while len(chunks) < limit:
        if pos == stop:
            return chunks, "reached the end of the data exactly"
        if pos + head > stop:
            return chunks, f"{stop - pos} bytes left at 0x{pos:x}, too few for a chunk header"
        if lay.order == "tag-len":
            tag_raw = data[pos:pos + lay.tag_len]
            len_raw = data[pos + lay.tag_len:pos + head]
        else:
            len_raw = data[pos:pos + lay.width]
            tag_raw = data[pos + lay.width:pos + head]
        if not (is_guid(tag_raw) if lay.tag_len == 16 else is_tag(tag_raw)):
            return chunks, f"no tag at 0x{pos:x} (bytes {tag_raw[:8].hex(' ')})"
        n = int.from_bytes(len_raw, "little" if lay.endian == "le" else "big")
        if lay.inclusive:
            if n < head:
                return chunks, f"length {n} at 0x{pos:x} is shorter than its own header"
            n -= head
        payload = pos + head
        end = payload + n
        end += -end % lay.align
        end += lay.trailer
        if payload + n > stop or end > max(stop, len(data)):
            return chunks, (f"chunk {tag_name(tag_raw)!r} at 0x{pos:x} claims "
                            f"{n} bytes, past the end of the data")
        chunks.append(Chunk(pos, tag_name(tag_raw), n, payload, end))
        pos = end
        if pos > stop:            # padding ran past a container's end: that's its last child
            return chunks, "reached the end of the data exactly"
    return chunks, f"stopped after {limit} chunks"


def _nest(data: bytes, chunks: list[Chunk], lay: Layout, depth: int) -> int:
    """Find chains inside each chunk's payload; return how many chunks were found in all."""
    total = 0
    for c in chunks:
        total += 1
        if c.length == lay.tag_len and _tagish(data[c.payload:c.payload + c.length]):
            c.form = tag_name(data[c.payload:c.payload + c.length])   # an empty list
            continue
        if depth <= 0 or c.length < lay.head:
            continue
        stop = c.payload + c.length
        for skip in (0, lay.tag_len):            # children may follow a form ID
            if skip and not _tagish(data[c.payload:c.payload + skip]):
                continue
            kids, why = walk(data, c.payload + skip, lay, stop=stop)
            if kids and why.startswith("reached the end"):
                if skip:
                    c.form = tag_name(data[c.payload:c.payload + skip])
                c.children = kids
                total += _nest(data, kids, lay, depth - 1)
                break
    return total


def _tagish(raw: bytes) -> bool:
    return is_guid(raw) if len(raw) == 16 else is_tag(raw)


def inside(data: bytes, c: Chunk, lay: Layout) -> tuple[list[Chunk], str, str]:
    """Best partial chain inside a chunk that didn't nest cleanly: (chunks, why, form)."""
    stop = c.payload + c.length
    found: tuple[list[Chunk], str, str] = ([], "", "")
    for skip in (0, lay.tag_len):
        raw = data[c.payload:c.payload + skip]
        if skip and not _tagish(raw):
            continue
        kids, why = walk(data, c.payload + skip, lay, stop=stop)
        if len(kids) > len(found[0]):
            found = (kids, why, tag_name(raw) if skip else "")
    return found


def count(chunks: list[Chunk]) -> int:
    return sum(1 + count(c.children) for c in chunks)


def best(data: bytes, start: int, candidates: list[Layout] | None = None,
         depth: int = MAX_DEPTH) -> tuple[Layout, list[Chunk], str] | None:
    """The layout explaining the most chunks from ``start`` (ties: simplest layout)."""
    found = None
    for lay in candidates if candidates is not None else layouts():
        chunks, why = walk(data, start, lay)
        if not chunks:
            continue
        total = _nest(data, chunks, lay, depth)
        exact = why.startswith("reached the end")
        # prefer more chunks (nested ones count), then a chain that accounts for
        # every byte; on a tie the simpler layout (no trailer, exclusive length,
        # less padding, short tags), so a fancier layout can't win by eating junk
        key = (total, exact, -lay.trailer, -int(lay.inclusive), -lay.align, -lay.tag_len)
        if found is None or key > found[0]:
            found = (key, lay, chunks, why)
    if found is None:
        return None
    return found[1], found[2], found[3]


def flatten(chunks: list[Chunk], prefix: str = "") -> list[tuple[str, int, Chunk]]:
    """(index like "0.2.1", depth, chunk) for every chunk, parents before children."""
    out = []
    for i, c in enumerate(chunks):
        idx = f"{prefix}{i}"
        out.append((idx, idx.count("."), c))
        out.extend(flatten(c.children, idx + "."))
    return out
