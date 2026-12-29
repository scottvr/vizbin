"""Write a walked chunk tree as a Kaitai Struct (.ksy) skeleton.

The container is described in full: header, padding, trailer, nesting. Each kind
of chunk gets its own type. A container's type holds more chunks; every other
type is one block of raw bytes, to be filled in as its fields are worked out.

A tag counts as a container only if every chunk carrying it reads as one. When
they disagree it stays raw bytes, and its ``doc`` says how many did.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from vizbin.chunks import Chunk, Layout, is_tag
from vizbin.infer import _sanitize_id


@dataclass
class Kind:
    """Every chunk seen with one tag."""
    raw: bytes
    tag: str
    depth: int                      # shallowest place it appears
    chunks: list[Chunk] = field(default_factory=list)

    @property
    def parents(self) -> list[Chunk]:
        return [c for c in self.chunks if c.children]

    def holds(self) -> str:
        """"plain" or "form" (children after a form ID) for containers, else "bytes"."""
        shapes = {"form" if c.form else "plain" for c in self.parents}
        if len(shapes) != 1:
            return "bytes"
        shape = shapes.pop()
        for c in self.chunks:
            if c.children:
                continue
            # an empty container is just its form ID, or nothing at all
            if not (c.form if shape == "form" else c.length == 0):
                return "bytes"
        return shape


def _collect(data: bytes, chunks: list[Chunk], lay: Layout, raw: set[bytes]) -> list[Kind]:
    """Kinds in order of first appearance, not looking inside the tags in ``raw``."""
    kinds: dict[bytes, Kind] = {}

    def visit(level: list[Chunk], depth: int) -> None:
        for c in level:
            at = c.offset + (lay.width if lay.order == "len-tag" else 0)
            tag = data[at:at + lay.tag_len]
            k = kinds.setdefault(tag, Kind(tag, c.tag, depth))
            k.depth = min(k.depth, depth)
            k.chunks.append(c)
            if tag not in raw:
                visit(c.children, depth + 1)

    visit(chunks, 0)
    return list(kinds.values())


def kinds(data: bytes, chunks: list[Chunk], lay: Layout) -> list[Kind]:
    """Every kind of chunk the skeleton describes."""
    raw: set[bytes] = set()
    while True:
        found = _collect(data, chunks, lay, raw)
        mixed = [k for k in found if k.parents and k.raw not in raw and k.holds() == "bytes"]
        if not mixed:
            return found
        # Outermost first: closing it may settle a disagreement further in.
        raw.add(min(mixed, key=lambda k: k.depth).raw)


def _type_names(found: list[Kind]) -> dict[bytes, str]:
    names: dict[bytes, str] = {}
    used: set[str] = set()
    for k in found:
        text = k.raw[:4].decode("ascii") if is_tag(k.raw[:4]) else ""
        text = "".join(c if c.isalnum() else "_" for c in text.lower()).strip("_")
        if not text:
            text = f"guid_{k.tag[:8]}" if len(k.raw) == 16 else "tag"
        elif not text[0].isalpha():
            text = f"tag_{text}"
        base = name = f"{text}_body"
        n = 1
        while name in used:
            n += 1
            name = f"{base}{n}"
        used.add(name)
        names[k.raw] = name
    return names


def _bytes(raw: bytes) -> str:
    return "[" + ", ".join(f"0x{b:02x}" for b in raw) + "]"


def _doc(k: Kind) -> str:
    sizes = sorted({c.length for c in k.chunks})
    n = len(k.chunks)
    text = f"{n} chunk{'s' if n != 1 else ''}, first at 0x{k.chunks[0].offset:x}; "
    text += (f"{sizes[0]} byte{'s' if sizes[0] != 1 else ''}" + (" each" if n > 1 else "")
             if len(sizes) == 1 else f"{sizes[0]} to {sizes[-1]} bytes")
    if k.holds() == "bytes" and k.parents:
        text += ("; some with a form ID and some without" if len(k.parents) == n
                 else f"; only {len(k.parents)} read as containers") + ", so left as bytes"
    return text


def _padding_phase(found: list[Kind], lay: Layout) -> int:
    """Payload offset modulo the alignment, which has to be the same for every chunk."""
    phases = {c.payload % lay.align for k in found for c in k.chunks}
    if len(phases) > 1:
        raise ValueError("the chunks don't all start at the same alignment, so their padding "
                         "can't be written as one rule; try --align 1, or a different --offset")
    return phases.pop() if phases else 0


def unseen_padding(chunks: list[Chunk], lay: Layout) -> int:
    """If nothing here needed padding but some may exist, the largest that would fit, else 0."""
    if lay.align > 1:
        return 0

    def lengths(level: list[Chunk]) -> list[int]:
        return [n for c in level for n in [c.length, *lengths(c.children)]]

    found = lengths(chunks)
    return next((a for a in ((8,) if lay.tag_len == 16 else (4, 2))
                 if all(n % a == 0 for n in found)), 0)


def to_kaitai(data: bytes, start: int, lay: Layout, chunks: list[Chunk],
              meta_id: str = "chunks") -> str:
    """The .ksy text. Raises ValueError if the padding can't be expressed."""
    found = kinds(data, chunks, lay)
    names = _type_names(found)
    phase = _padding_phase(found, lay)
    whole = chunks[-1].end >= len(data)
    guid = lay.tag_len == 16

    out = [f"# Skeleton from `vizbin chunks`: {lay.describe()}.",
           "# Each *_body type with only `data` in it is still to be worked out."]
    if not whole:
        out.append(f"# The chain stops at 0x{chunks[-1].end:x}, so the count of chunks "
                   "is this file's, not a rule.")
    maybe = unseen_padding(chunks, lay)
    if maybe:
        out += [f"# Every length here is a multiple of {maybe}, so this file can't show whether chunks "
                "are padded.", f"# Try one with odd lengths, or say so with --align {maybe}."]
    out += ["meta:", f"  id: {_sanitize_id(meta_id)}", f"  endian: {lay.endian}", "seq:"]
    if start:
        out += ["  - id: before_chunks", f"    size: 0x{start:x}"]
    out += ["  - id: chunks", "    type: chunk"]
    if whole:
        out.append("    repeat: eos")
    else:
        out += ["    repeat: expr", f"    repeat-expr: {len(chunks)}",
                "  - id: after_chunks", "    size-eos: true"]

    tag = (["      - id: tag", "        size: 16"] if guid else
           ["      - id: tag", "        type: str", "        size: 4", "        encoding: ASCII"])
    length = ["      - id: len_chunk" if lay.inclusive else "      - id: len_body",
              f"        type: u{lay.width}"]
    if lay.inclusive:
        length.append(f"        doc: counts the {lay.head}-byte header too")
    out += ["types:", "  chunk:", "    seq:"]
    out += tag + length if lay.order == "tag-len" else length + tag
    out += ["      - id: body",
            f"        size: {f'len_chunk - {lay.head}' if lay.inclusive else 'len_body'}",
            "        type:", "          switch-on: tag", "          cases:"]
    for k in found:
        case = _bytes(k.raw) if guid else f'"{k.raw.decode("ascii")}"'
        out.append(f"            '{case}': {names[k.raw]}")
    if lay.align > 1:
        out += ["      - id: padding",
                "        size: '_io.size - _io.pos < len_padding ? _io.size - _io.pos : len_padding'",
                "        doc: a container's last chunk may leave it out"]
    if lay.trailer:
        out += ["      - id: trailer", f"        size: {lay.trailer}"]
    if lay.align > 1:
        n = f"len_chunk - {lay.head}" if lay.inclusive else "len_body"
        if phase:
            n += f" + {phase}"
        if " " in n:
            n = f"({n})"
        out += ["    instances:", "      len_padding:",
                f"        value: ({lay.align} - {n} % {lay.align}) % {lay.align}"]

    for k in found:
        out += [f"  {names[k.raw]}:", f"    doc: '{k.tag}: {_doc(k)}'", "    seq:"]
        shape = k.holds()
        if shape == "bytes":
            out += ["      - id: data", "        size-eos: true"]
            continue
        if shape == "form":
            forms = sorted({c.form for c in k.chunks})
            shown = ", ".join(forms[:4]) + (f" and {len(forms) - 4} more" if len(forms) > 4 else "")
            out += ["      - id: form", f"        size: {lay.tag_len}"]
            if not guid:
                out += ["        type: str", "        encoding: ASCII"]
            out.append(f"        doc: '{shown}'")
        out += ["      - id: chunks", "        type: chunk", "        repeat: eos"]
    return "\n".join(out) + "\n"
