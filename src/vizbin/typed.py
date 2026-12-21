"""Typed value readout: read bytes as integers and floats.

The hex-editor "data inspector" view. A run of bytes means nothing until you
read it as something: four bytes after a chunk tag might be a length, the first
field of a record might be a timestamp. This module reads fixed-size numeric
types at an offset, in either byte order, and down a column of fixed-size
records so a field's values can be seen together.
"""

from __future__ import annotations

import math
import struct

# name -> (struct code, size in bytes)
TYPES: dict[str, tuple[str, int]] = {
    "u8": ("B", 1), "i8": ("b", 1),
    "u16": ("H", 2), "i16": ("h", 2),
    "u32": ("I", 4), "i32": ("i", 4),
    "u64": ("Q", 8), "i64": ("q", 8),
    "f32": ("f", 4), "f64": ("d", 8),
}
ALL = list(TYPES)
ENDIANS = ("le", "be")


def parse_types(spec: str | None) -> list[str]:
    """Parse a comma list such as ``u32,f32``. ``None``/``all`` means every type."""
    if spec is None or spec.strip().lower() == "all":
        return list(ALL)
    names = [s.strip().lower() for s in spec.split(",") if s.strip()]
    bad = [n for n in names if n not in TYPES]
    if bad:
        raise ValueError(f"unknown type(s): {', '.join(bad)} "
                         f"(choose from {', '.join(ALL)}, or all)")
    return names


def parse_endian(spec: str) -> list[str]:
    return list(ENDIANS) if spec == "both" else [spec]


def read(data: bytes, offset: int, name: str, endian: str = "le") -> int | float | None:
    """Value of type ``name`` at ``offset`` in ``data``, or None if it runs off the end."""
    code, size = TYPES[name]
    if offset < 0 or offset + size > len(data):
        return None
    return struct.unpack_from(("<" if endian == "le" else ">") + code, data, offset)[0]


def fmt(value: int | float | None, name: str) -> str:
    if value is None:
        return "-"
    if name.startswith("f"):
        assert isinstance(value, float)
        if math.isnan(value) or math.isinf(value):
            return str(value)
        if value == 0 or 1e-4 <= abs(value) < 1e9:
            return f"{value:.6g}"
        return f"{value:.4e}"
    return str(value)


def columns(names: list[str], endians: list[str]) -> list[tuple[str, str]]:
    """(type, endian) pairs to show. Byte order is meaningless for 1-byte types."""
    out = []
    for n in names:
        for e in (["le"] if TYPES[n][1] == 1 else endians):
            out.append((n, e))
    return out


def label(name: str, endian: str) -> str:
    return name if TYPES[name][1] == 1 else f"{name}{endian}"


def inspect_at(data: bytes, offset: int, names: list[str], endians: list[str]) -> list[str]:
    """Data-inspector lines for one offset: the raw bytes, then one line per type."""
    widest = max(TYPES[n][1] for n in names)
    raw = data[offset:offset + max(8, widest)]
    gloss = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in raw)
    lines = ["  bytes  " + " ".join(f"{b:02x}" for b in raw) + f"  |{gloss}|"]
    for n in names:
        if TYPES[n][1] == 1:
            lines.append(f"  {n:<5}  {fmt(read(data, offset, n), n)}")
        else:
            cells = [f"{e} {fmt(read(data, offset, n, e), n):<22}" for e in endians]
            lines.append(f"  {n:<5}  " + "".join(cells).rstrip())
    return lines


def column_table(data: bytes, offset: int, stride: int, count: int,
                 names: list[str], endians: list[str], base: int = 0) -> list[str]:
    """One row per record (``offset + i*stride``), one column per type/byte order.

    ``base`` is added to displayed offsets when ``data`` is a region of a file.
    Stops at the first record that no longer fits.
    """
    cols = columns(names, endians)
    heads = [label(n, e) for n, e in cols]
    rows = []
    for i in range(count):
        off = offset + i * stride
        vals = [read(data, off, n, e) for n, e in cols]
        if all(v is None for v in vals):
            break
        rows.append([str(i), f"0x{base + off:x}"] + [fmt(v, n) for v, (n, _) in zip(vals, cols,
                                                                                     strict=True)])
    table = [["#", "offset"] + heads] + rows
    widths = [max(len(r[c]) for r in table) for c in range(len(table[0]))]
    out = []
    for j, r in enumerate(table):
        out.append("  " + "  ".join(cell.rjust(w) if j and c != 1 else cell.ljust(w)
                                    for c, (cell, w) in enumerate(zip(r, widths, strict=True))
                                    ).rstrip())
        if j == 0:
            out.append("  " + "  ".join("-" * w for w in widths))
    return out
