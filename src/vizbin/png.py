"""Minimal PNG writer (8-bit RGB), standard library only.

PNG is the format every image viewer, browser, Markdown renderer and
image-reading tool understands, and it compresses vizbin's flat-coloured
renders far better than BMP. Each scanline uses filter 0 (none); zlib still
finds the long runs and repeats that structured renders are made of.
"""

from __future__ import annotations

import struct
import zlib

SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(kind: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload)))


def encode_rgb(rgb: bytes, width: int, height: int, level: int = 6) -> bytes:
    """PNG bytes for a ``width`` x ``height`` image of R,G,B-interleaved pixels."""
    if width <= 0 or height <= 0:
        raise ValueError("PNG needs a positive width and height")
    stride = width * 3
    if len(rgb) < stride * height:
        raise ValueError(f"need {stride * height} bytes of RGB, got {len(rgb)}")
    raw = bytearray()
    for y in range(height):
        raw += b"\x00"                                   # filter type 0
        raw += rgb[y * stride:(y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)   # 8-bit truecolour
    return (SIGNATURE + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(bytes(raw), level)) + _chunk(b"IEND", b""))


def write_rgb_png(path: str, rgb: bytes, width: int, height: int) -> None:
    with open(path, "wb") as fh:
        fh.write(encode_rgb(rgb, width, height))
