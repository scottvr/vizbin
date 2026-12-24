"""Read protobuf without its schema (`vizbin protobuf`).

The wire format stores field numbers and a coarse type, not names. A length-prefixed
field may be text, a nested message, a packed list of integers or plain bytes, so its
kind is a guess: one that has to fit every occurrence of the field, not just the first.
Fields are grouped by path, which makes the result read like a draft schema.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from itertools import accumulate

_MAX_FIELD = (1 << 29) - 1
_MAX_DEPTH = 24

INT, I64, BLOB, I32 = 0, 1, 2, 5


class Malformed(ValueError):
    """Not protobuf at this position."""


@dataclass
class Item:
    number: int
    wire: int
    start: int        # where the value starts (after any length prefix)
    end: int
    value: int        # the integer, for the numeric wire types


@dataclass
class Row:
    path: str
    kind: str                 # int / fixed32 / fixed64 / text / message / packed ints / bytes / empty
    count: int
    offset: int               # of the first occurrence's value, relative to the data
    size: int                 # bytes of value, over all occurrences
    ints: list[int] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    note: str = ""


def varint(b: bytes, i: int, end: int) -> tuple[int, int]:
    """The integer at ``i`` and the position after it. Rejects padded encodings."""
    value = shift = 0
    start = i
    while True:
        if i >= end:
            raise Malformed("runs past the end")
        c = b[i]
        i += 1
        value |= (c & 0x7F) << shift
        shift += 7
        if c < 0x80:
            if c == 0 and i - start > 1:
                raise Malformed("padded integer")
            if value >> 64:
                raise Malformed("integer over 64 bits")
            return value, i
        if shift >= 70:
            raise Malformed("integer over 64 bits")


def zigzag(v: int) -> int:
    return (v >> 1) ^ -(v & 1)


def _signed(v: int) -> int:
    return v - (1 << 64) if v >> 63 else v


def _item(b: bytes, i: int, end: int) -> Item:
    key, i = varint(b, i, end)
    number, wire = key >> 3, key & 7
    if not 1 <= number <= _MAX_FIELD:
        raise Malformed(f"field number {number}")
    if wire == INT:
        value, stop = varint(b, i, end)
        return Item(number, wire, i, stop, _signed(value))
    if wire in (I64, I32):
        stop = i + (8 if wire == I64 else 4)
        if stop > end:
            raise Malformed(f"field {number} runs past the end")
        return Item(number, wire, i, stop, int.from_bytes(b[i:stop], "little"))
    if wire == BLOB:
        size, i = varint(b, i, end)
        if i + size > end:
            raise Malformed(f"field {number} claims {size} bytes, {end - i} left")
        return Item(number, wire, i, i + size, 0)
    raise Malformed(f"field {number} has wire type {wire}")


def parse(b: bytes, start: int, end: int) -> tuple[list[Item], int, str]:
    """The fields from ``start``, where reading stopped, and why ("" at the end)."""
    items: list[Item] = []
    i = start
    while i < end:
        try:
            item = _item(b, i, end)
        except Malformed as exc:
            return items, i, str(exc)
        items.append(item)
        i = item.end
    return items, i, ""


def _packed(b: bytes, start: int, end: int) -> list[int] | None:
    out = []
    i = start
    try:
        while i < end:
            v, i = varint(b, i, end)
            out.append(_signed(v))
    except Malformed:
        return None
    return out


def _text(raw: bytes) -> str | None:
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return s if all(c.isprintable() or c in "\t\r\n" for c in s) else None


def _blob_rows(b: bytes, path: str, items: list[Item], depth: int) -> list[Row]:
    size = sum(it.end - it.start for it in items)
    row = Row(path, "empty", len(items), items[0].start, size)
    full = [it for it in items if it.end > it.start]
    if not full:
        return [row]

    nested: list[Item] | None = []
    if depth < _MAX_DEPTH:
        for it in full:
            inner, _, why = parse(b, it.start, it.end)
            if why:
                nested = None
                break
            nested.extend(inner)  # type: ignore[union-attr]
    else:
        nested = None

    texts = [_text(b[it.start:it.end]) for it in full]
    if all(t is not None for t in texts) and max(it.end - it.start for it in full) >= 3:
        # A message whose first field is a string can look like text after a newline.
        if not (nested and all(b[it.start] == 0x0A for it in full)):
            row.kind, row.texts = "text", [t for t in texts if t is not None]
            return [row]
    if nested:
        row.kind = "message"
        return [row, *_rows(b, path + ".", nested, depth + 1)]

    ints: list[int] | None = []
    for it in full:
        part = _packed(b, it.start, it.end)
        if part is None:
            ints = None
            break
        ints.extend(part)  # type: ignore[union-attr]
    if ints is not None:
        row.kind, row.ints = "packed ints", ints
        return [row]

    row.kind = "bytes"
    lengths = {it.end - it.start for it in full}
    if len(lengths) == 1:
        n = lengths.pop()
        fits = [f"{n // w} x {w}" for w in (8, 4) if n % w == 0 and n > w]
        row.note = " or ".join(fits)
    return [row]


def _rows(b: bytes, prefix: str, items: list[Item], depth: int) -> list[Row]:
    groups: dict[tuple[int, int], list[Item]] = {}
    for it in items:
        groups.setdefault((it.number, it.wire), []).append(it)
    out: list[Row] = []
    for (number, wire), same in sorted(groups.items()):
        path = f"{prefix}{number}"
        if wire == BLOB:
            out += _blob_rows(b, path, same, depth)
            continue
        kind = {INT: "int", I64: "fixed64", I32: "fixed32"}[wire]
        out.append(Row(path, kind, len(same), same[0].start,
                       sum(it.end - it.start for it in same), [it.value for it in same]))
    return out


@dataclass
class Result:
    rows: list[Row]
    fields: int       # top-level fields read
    end: int          # where reading stopped
    why: str          # "" when it reached the end


def read(b: bytes) -> Result:
    items, end, why = parse(b, 0, len(b))
    return Result(_rows(b, "", items, 0), len(items), end, why)


def select(rows: list[Row], path: str) -> list[Row]:
    return [r for r in rows if r.path == path or r.path.startswith(path + ".")]


def readings(ints: list[int]) -> list[tuple[str, list[int]]]:
    """The common ways a list of integers is stored in protobuf."""
    zz = [zigzag(v & (1 << 64) - 1) for v in ints]
    return [("as stored", ints),
            ("running total", list(accumulate(ints))),
            ("zigzag", zz),
            ("zigzag, running total", list(accumulate(zz)))]


def _float(kind: str, v: int) -> str:
    raw, fmt = (v.to_bytes(4, "little"), "<f") if kind == "fixed32" else (
        v.to_bytes(8, "little"), "<d")
    x = struct.unpack(fmt, raw)[0]
    if math.isfinite(x) and 1e-6 <= abs(x) <= 1e12:
        return f"{x:.7g}"
    return ""


def _shown(values: list[str], most: int) -> str:
    if most and len(values) > most:
        return ", ".join(values[:most]) + ", ..."
    return ", ".join(values)


def _cell(row: Row, most: int) -> str:
    if row.kind == "text":
        clip = [ascii(t) if len(t) <= 40 else ascii(t[:37]) + "..." for t in row.texts]
        return _shown(clip, most)
    if row.kind in ("fixed32", "fixed64"):
        return _shown([f"{f} (0x{v:x})" if (f := _float(row.kind, v)) else str(v)
                       for v in row.ints], most)
    if row.kind == "packed ints":
        return f"{len(row.ints)} values: " + _shown([str(v) for v in row.ints], most)
    if row.ints:
        return _shown([str(v) for v in row.ints], most)
    return row.note


def describe(res: Result, base: int, path: str | None, most: int = 8) -> list[str]:
    rows = select(res.rows, path) if path else res.rows
    n = res.fields
    lines = [f"0x{base:x}: {res.end} bytes of protobuf, {n} top-level field{'s' * (n != 1)}"]
    if rows:
        pad = max(5, *(len(r.path) for r in rows))
        lines.append(f"  {'field':<{pad}}  {'type':<11}  {'count':>6}  {'bytes':>8}  "
                     f"{'first at':<10}  values")
        for r in rows:
            lines.append(f"  {r.path:<{pad}}  {r.kind:<11}  {r.count:>6}  {r.size:>8}  "
                         f"0x{base + r.offset:<8x}  {_cell(r, most)}".rstrip())
    if path and rows and rows[0].path == path and rows[0].kind in ("int", "packed ints"):
        ways = readings(rows[0].ints)
        pad = max(len(name) for name, _ in ways)
        lines.append("")
        for name, vals in ways:
            lines.append(f"  {name:<{pad}}  {_shown([str(v) for v in vals], most)}")
    if res.why:
        lines.append(f"  stopped at 0x{base + res.end:x}: {res.why}")
    return lines


def to_json(res: Result, base: int, path: str | None) -> dict:
    rows = select(res.rows, path) if path else res.rows
    return {"offset": base, "bytes": res.end, "stopped": res.why or None,
            "fields": [{"path": r.path, "type": r.kind, "count": r.count, "bytes": r.size,
                        "offset": base + r.offset, "values": r.texts or r.ints}
                       for r in rows]}
