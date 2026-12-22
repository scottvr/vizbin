"""Typed value readout: read bytes as integers, floats and short text.

The hex-editor "data inspector" view. A run of bytes means nothing until you
read it as something: four bytes after a chunk tag might be a length, the first
field of a record might be a timestamp. This module reads fixed-size types at an
offset, in either byte order; down a column of fixed-size records, so one
field's values can be seen together; or as whole records, one field after
another.

Types: u8..u64 and i8..i64 (integers), f32/f64 (floats), aN (N bytes shown
as text: printable ASCII kept, trailing NULs dropped, anything else as \\xNN),
and wN (N bytes of UTF-16 text, in the chosen byte order).
"""

from __future__ import annotations

import math
import re
import struct

# name -> (struct code, size in bytes)
NUMERIC: dict[str, tuple[str, int]] = {
    "u8": ("B", 1), "i8": ("b", 1),
    "u16": ("H", 2), "i16": ("h", 2),
    "u32": ("I", 4), "i32": ("i", 4),
    "u64": ("Q", 8), "i64": ("q", 8),
    "f32": ("f", 4), "f64": ("d", 8),
}
ALL = list(NUMERIC)
ENDIANS = ("le", "be")
MAX_TEXT = 256
_TEXT = re.compile(r"[aw](\d+)$")

Value = int | float | str | None


def _text_size(name: str) -> int | None:
    m = _TEXT.match(name)
    return int(m.group(1)) if m else None


def size_of(name: str) -> int:
    n = _text_size(name)
    return n if n is not None else NUMERIC[name][1]


def has_byte_order(name: str) -> bool:
    """Multi-byte numbers and UTF-16 text have a byte order; aN and 1-byte types don't."""
    return (name in NUMERIC and NUMERIC[name][1] > 1) or name.startswith("w")


def parse_types(spec: str | None) -> list[str]:
    """Parse a comma list such as ``u32,f32,a4``. ``None``/``all`` means every number type."""
    if spec is None or spec.strip().lower() == "all":
        return list(ALL)
    names = [s.strip().lower() for s in spec.split(",") if s.strip()]
    bad = [n for n in names
           if n not in NUMERIC and not (_text_size(n) and 1 <= (_text_size(n) or 0) <= MAX_TEXT)]
    if bad:
        raise ValueError(f"unknown type(s): {', '.join(bad)} "
                         f"(choose from {', '.join(ALL)}, a1..a{MAX_TEXT}, w2..w{MAX_TEXT}, or all)")
    return names


def parse_endian(spec: str) -> list[str]:
    return list(ENDIANS) if spec == "both" else [spec]


def text(raw: bytes) -> str:
    raw = raw.rstrip(b"\x00")
    return "".join(chr(b) if 0x20 <= b < 0x7F and b != 0x5C else
                   "\\\\" if b == 0x5C else f"\\x{b:02x}" for b in raw)


def wide_text(raw: bytes, endian: str = "le") -> str:
    """UTF-16 text; trailing NULs dropped, unprintable code units as \\uXXXX."""
    raw = raw[:len(raw) // 2 * 2]
    units = [int.from_bytes(raw[i:i + 2], "little" if endian == "le" else "big")
             for i in range(0, len(raw), 2)]
    while units and units[-1] == 0:
        units.pop()
    return "".join(chr(u) if chr(u).isprintable() and u != 0x5C and not 0xD800 <= u < 0xE000
                   else "\\\\" if u == 0x5C else f"\\u{u:04x}" for u in units)


def read(data: bytes, offset: int, name: str, endian: str = "le") -> Value:
    """Value of type ``name`` at ``offset`` in ``data``, or None if it runs off the end."""
    size = size_of(name)
    if offset < 0 or offset + size > len(data):
        return None
    if name.startswith("w"):
        return wide_text(data[offset:offset + size], endian)
    if name not in NUMERIC:
        return text(data[offset:offset + size])
    code = NUMERIC[name][0]
    return struct.unpack_from(("<" if endian == "le" else ">") + code, data, offset)[0]


def fmt(value: Value, name: str, hex_ints: bool = False) -> str:
    if value is None:
        return "-"
    if isinstance(value, str):
        return f'"{value}"'
    if name.startswith("f"):
        assert isinstance(value, float)
        if math.isnan(value) or math.isinf(value):
            return str(value)
        if value == 0 or 1e-4 <= abs(value) < 1e9:
            return f"{value:.6g}"
        return f"{value:.4e}"
    if hex_ints and isinstance(value, int):
        return f"-0x{-value:x}" if value < 0 else f"0x{value:x}"
    return str(value)


def columns(names: list[str], endians: list[str]) -> list[tuple[str, str]]:
    """(type, endian) pairs to show; types without a byte order appear once."""
    out = []
    for n in names:
        for e in (endians if has_byte_order(n) else ["le"]):
            out.append((n, e))
    return out


def label(name: str, endian: str) -> str:
    return f"{name}{endian}" if has_byte_order(name) else name


def inspect_at(data: bytes, offset: int, names: list[str], endians: list[str],
               hex_ints: bool = False) -> list[str]:
    """Data-inspector lines for one offset: the raw bytes, then one line per type."""
    widest = max(size_of(n) for n in names)
    raw = data[offset:offset + max(8, min(widest, 32))]
    gloss = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in raw)
    lines = ["  bytes  " + " ".join(f"{b:02x}" for b in raw) + f"  |{gloss}|"]
    pad = max(5, max(len(n) for n in names))
    for n in names:
        if not has_byte_order(n):
            lines.append(f"  {n:<{pad}}  {fmt(read(data, offset, n), n, hex_ints)}")
        else:
            cells = [f"{e} {fmt(read(data, offset, n, e), n, hex_ints):<22}" for e in endians]
            lines.append(f"  {n:<{pad}}  " + "".join(cells).rstrip())
    return lines


def _table(heads: list[str], rows: list[list[str]], left: set[int]) -> list[str]:
    table = [heads] + rows
    widths = [max(len(r[c]) for r in table) for c in range(len(heads))]
    out = []
    for j, r in enumerate(table):
        out.append("  " + "  ".join(
            cell.ljust(w) if (j == 0 or c in left) else cell.rjust(w)
            for c, (cell, w) in enumerate(zip(r, widths, strict=True))).rstrip())
        if j == 0:
            out.append("  " + "  ".join("-" * w for w in widths))
    return out


def column_table(data: bytes, offset: int, stride: int, count: int,
                 names: list[str], endians: list[str], base: int = 0,
                 hex_ints: bool = False) -> list[str]:
    """One row per record (``offset + i*stride``); every type read at that same offset.

    ``base`` is added to displayed offsets when ``data`` is a region of a file.
    Stops at the first record that no longer fits.
    """
    cols = columns(names, endians)
    rows = []
    for i in range(count):
        off = offset + i * stride
        vals = [read(data, off, n, e) for n, e in cols]
        if all(v is None for v in vals):
            break
        rows.append([str(i), f"0x{base + off:x}"]
                    + [fmt(v, n, hex_ints) for v, (n, _) in zip(vals, cols, strict=True)])
    text_cols = {2 + k for k, (n, _) in enumerate(cols) if n not in NUMERIC}
    return _table(["#", "offset"] + [label(n, e) for n, e in cols], rows, {1} | text_cols)


def record_size(names: list[str]) -> int:
    return sum(size_of(n) for n in names)


def record_table(data: bytes, offset: int, stride: int, count: int,
                 names: list[str], endians: list[str], base: int = 0,
                 hex_ints: bool = False) -> list[str]:
    """One row per record; the types are consecutive fields within each record.

    Column headings carry each field's position in the record (``+4 u8``).
    Stops at the first record that doesn't fit completely.
    """
    fields = []                       # (relative offset, name)
    rel = 0
    for n in names:
        fields.append((rel, n))
        rel += size_of(n)
    cols = [(r, n, e) for r, n in fields
            for e in (endians if has_byte_order(n) else ["le"])]
    rows = []
    for i in range(count):
        off = offset + i * stride
        if off < 0 or off + rel > len(data):
            break
        rows.append([str(i), f"0x{base + off:x}"]
                    + [fmt(read(data, off + r, n, e), n, hex_ints) for r, n, e in cols])
    heads = ["#", "offset"] + [f"+{r} {label(n, e)}" for r, n, e in cols]
    text_cols = {2 + k for k, (_, n, _) in enumerate(cols) if n not in NUMERIC}
    return _table(heads, rows, {1} | text_cols)
