"""Say what a file is, and what the chunks inside it hold (`vizbin filetype`).

The first question to ask of an unknown file. Two kinds of answer, kept apart:

* **structure**: vizbin read the bytes as that format and they held together, such as
  a chunk chain or a protobuf message that ends on the last byte. Formats without a
  signature can only be recognised this way.
* **signature**: the system's ``file`` command knows the opening bytes. It is asked
  only if it is installed, and a short signature can match by chance.

When the file is a chain of chunks, a sample of each kind of chunk gets the same tests.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field

from vizbin import chunks, protobuf, streams

SAMPLES = 8                    # chunks tested per tag
_FILE_BYTES = 1 << 18          # how much of a chunk `file` is shown
_MIN_FILE = 64                 # it misnames tiny chunks more often than it knows them
_VIDEO_BYTES = 1 << 22         # how far to look for video headers
_MIN_PROTOBUF = 32            # shorter random blocks parse by chance too often
_MAX_PROTOBUF = 1 << 24
# `file` answers that say nothing, or that vizbin tests for itself.
_EMPTY = ("data", "empty", "very short file", "ISO-8859 text", "Non-ISO extended-ASCII",
          "ASCII text", "Unicode text", "UTF-8 Unicode text", "cannot open")


@dataclass
class Finding:
    name: str
    how: str           # "structure" / "signature"
    evidence: str


@dataclass
class Group:
    """The chunks that share a tag path, and what a sample of them turned out to be."""
    path: str
    count: int
    tested: int
    findings: list[tuple[Finding, int]] = field(default_factory=list)  # and how many agreed


@dataclass
class Report:
    size: int
    findings: list[Finding]
    groups: list[Group]
    asked_file: bool


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' * (n != 1)}"


def _text(data: bytes) -> Finding | None:
    head = data[:1 << 16]
    if len(head) < 4:
        return None
    for cut in range(4):       # the window may end inside a character
        try:
            s = head[:len(head) - cut].decode("utf-8")
            break
        except UnicodeDecodeError:
            continue
    else:
        return None
    if not all(c.isprintable() or c in "\t\r\n\f" for c in s):
        return None
    what = "all" if len(data) <= len(head) else "the first 64 KB"
    kind = "ASCII" if s.isascii() else "UTF-8"
    return Finding("text", "structure", f"{what} printable {kind}")


def _stream(data: bytes) -> Finding | None:
    kind = streams.detect(data)
    if kind == "raw":          # no header or checksum: a lead for `inflate`, not a type
        return None
    res = streams.inflate(data, kind)
    if not res.ok:
        return None
    rest = len(data) - res.consumed
    tail = "to the last byte" if rest == 0 else f"then {_plural(rest, 'more byte')}"
    return Finding(f"{kind} stream", "structure", f"inflates, checksum agrees, {tail}")


def _protobuf(data: bytes) -> Finding | None:
    if not _MIN_PROTOBUF <= len(data) <= _MAX_PROTOBUF:
        return None
    zeros = len(data) - len(data.lstrip(b"\0"))
    starts = [(0, "")]
    if 0 < zeros <= 8:         # zero can't start a field: a version or flags word before it
        starts = [(zeros, f"after {_plural(zeros, 'zero byte')}, ")]
        if zeros < 4:          # the word may end in a byte that isn't zero
            starts.append((4, "after 4 bytes, "))
    for at, lead in starts:
        items, _, why = protobuf.parse(data, at, len(data))
        if why or len(data) - at < _MIN_PROTOBUF:
            continue
        kinds = {(it.number, it.wire) for it in items}
        if len(kinds) == 1:    # a lone wrapper field: judge what it wraps
            inner, _, why = protobuf.parse(data, items[0].start, items[0].end)
            kinds = set() if why else {(it.number, it.wire) for it in inner}
        if len(kinds) >= 2:
            return Finding("protobuf", "structure",
                           f"{lead}{_plural(len(items), 'field')}, to the last byte")
    return None


def _length_or_start_code(data: bytes, at: int, end: int) -> bool:
    """Is a video unit at ``at`` introduced the usual ways: a start code, or its length?"""
    if data[at - 3:at] == b"\0\0\1":
        return True
    return at >= 4 and int.from_bytes(data[at - 4:at], "big") == end - at


def _video(data: bytes) -> Finding | None:
    """H.265 or H.264 parameter sets, which every stream needs before its first picture."""
    head = data[:_VIDEO_BYTES]
    at = -1
    while (at := head.find(b"\x40\x01\x0c\x01", at + 1)) >= 0:
        sps = head.find(b"\x42\x01\x01", at + 4, at + 160)
        if sps > 0 and head.find(b"\x44\x01", sps + 3, sps + 260) > 0:
            return Finding("H.265 video", "structure",
                           f"VPS, SPS and PPS in order from byte 0x{at:x}")
    at = 0
    while (at := head.find(b"\x67", at + 1)) >= 0:
        if head[at + 1:at + 2] not in (b"\x42", b"\x4d", b"\x58", b"\x64", b"\x6e", b"\x7a",
                                       b"\xf4"):
            continue
        pps = head.find(b"\x68", at + 6, at + 160)
        while pps > 0:
            gap = 3 + (head[pps - 4:pps] == b"\0\0\0\1")
            by_code = head[pps - 3:pps] == b"\0\0\1"
            if by_code and _length_or_start_code(head, at, pps - gap):
                return Finding("H.264 video", "structure",
                               f"SPS and PPS in order from byte 0x{at:x}")
            if not by_code and _length_or_start_code(head, at, pps - 4) and \
                    0 < int.from_bytes(head[pps - 4:pps], "big") < 256:
                return Finding("H.264 video", "structure",
                               f"SPS and PPS in order from byte 0x{at:x}")
            pps = head.find(b"\x68", pps + 1, at + 160)
    return None


def _ask_file(data: bytes | None, path: str | None = None) -> Finding | None:
    """The system's `file` command, on a path or on some bytes."""
    try:
        done = subprocess.run(["file", "-b", "--", path] if path else ["file", "-b", "-"],
                              input=None if path else data, capture_output=True, timeout=20,
                              env={**os.environ, "LC_ALL": "C"}, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    said = done.stdout.decode("utf-8", "replace").strip().split("\n")[0].strip()
    if done.returncode or not said or said.startswith(_EMPTY):
        return None
    said = "".join(c if c.isascii() and c.isprintable() else " " for c in said).strip()
    name, _, more = said.partition(", ")
    if len(name) > 48:
        name, more = name[:45] + "...", said
    return Finding(name, "signature", "`file`" + (f": {more[:90]}" if more else ""))


def test(data: bytes, use_file: bool = True, path: str | None = None) -> list[Finding]:
    """Everything these bytes are found to be, structure first."""
    text = _text(data)
    found = [text] if text else [f for f in (_stream(data), _protobuf(data), _video(data)) if f]
    if use_file and (said := _ask_file(data[:_FILE_BYTES], path)):
        found.append(said)
    return found


def _chain(data: bytes) -> tuple[Finding, list[chunks.Chunk]] | None:
    best = chunks.best(data, 0)
    if best is None:
        return None
    lay, got, why = best
    whole = why.startswith("reached the end")
    total = chunks.count(got)
    # One or two can chain by chance, and letters make plausible 16-bit lengths.
    if total < 2 or not whole and (total < 4 or lay.width < 4 or _text(data)):
        return None
    end = "to the last byte" if whole else f"up to 0x{got[-1].end:x}"
    nested = f", {total - len(got)} nested" if total > len(got) else ""
    return Finding("chunk chain", "structure",
                   f"{_plural(len(got), 'chunk')}{nested}, {end}"), got


def _leaves(got: list[chunks.Chunk], prefix: str = "") -> list[tuple[str, chunks.Chunk]]:
    out = []
    for c in got:
        path = prefix + c.tag.strip()
        out += _leaves(c.children, path + "/") if c.children else [(path, c)]
    return out


def _spread(items: list[chunks.Chunk], most: int) -> list[chunks.Chunk]:
    if len(items) <= most:
        return items
    return [items[i * (len(items) - 1) // (most - 1)] for i in range(most)]


def _group(data: bytes, path: str, same: list[chunks.Chunk], use_file: bool) -> Group:
    sample = _spread([c for c in same if c.length], SAMPLES)
    group = Group(path, len(same), len(sample))
    seen: dict[str, tuple[Finding, int]] = {}
    for c in sample:
        for f in test(data[c.payload:c.payload + c.length], use_file and c.length >= _MIN_FILE):
            first, n = seen.get(f.name, (f, 0))
            seen[f.name] = (first, n + 1)
    group.findings = sorted(seen.values(), key=lambda x: (x[0].how != "structure", -x[1]))
    return group


def identify(data: bytes, use_file: bool = True, path: str | None = None) -> Report:
    use_file = use_file and shutil.which("file") is not None
    chain = _chain(data)
    found = test(data, use_file, path)
    groups: list[Group] = []
    if chain:
        found = [chain[0], *(f for f in found if f.name not in ("protobuf", "H.265 video",
                                                               "H.264 video"))]
        by_path: dict[str, list[chunks.Chunk]] = {}
        for p, c in _leaves(chain[1]):
            by_path.setdefault(p, []).append(c)
        groups = [_group(data, p, same, use_file) for p, same in by_path.items()]
    return Report(len(data), found, groups, use_file)


def _short(path: str) -> str:
    """GUID tags cut to their readable prefix, or their first eight digits."""
    parts = []
    for tag in path.split("/"):
        guid = tag.split(" ")[-1]
        if len(guid) == 36 and guid.count("-") == 4:
            tag = tag[:-37].strip() or guid[:8]
        parts.append(tag)
    return "/".join(parts)


def describe(rep: Report, name: str, base: int = 0) -> list[str]:
    where = f" from 0x{base:x}" if base else ""
    lines = [f"{name}: {rep.size} bytes{where}"]
    pad = max([len(f.name) for f in rep.findings], default=0)
    lines += [f"  {f.name:<{pad}}  {f.how:<9}  {f.evidence}" for f in rep.findings]
    if not rep.findings:
        lines.append("  no type recognised (try `profile` for its statistics)")
    known = [g for g in rep.groups if g.findings]
    if known:
        rows = [(_short(g.path), str(g.count), f"{n} of {g.tested}", f.name, f.how, f.evidence
                 + ("  (may be chance)" if f.how == "signature" and (n < 3 or 2 * n <= g.tested) else ""))
                for g in known for f, n in g.findings]
        head = ("inside", "count", "matched", "type", "how", "evidence (first match)")
        widths = [max(len(r[i]) for r in [head, *rows]) for i in range(5)]
        lines.append("")
        for r in [head, *rows]:
            lines.append("  " + "  ".join(f"{v:<{w}}" for v, w in zip(r, widths, strict=False))
                         + "  " + r[5])
    blank = [g.path for g in rep.groups if not g.findings]
    if blank:
        lines.append("  no type recognised in: " + ", ".join(_short(p) for p in blank))
    if not rep.asked_file:
        lines.append("  (`file` was not asked, so signatures were not checked)")
    return lines


def to_json(rep: Report, name: str, base: int = 0) -> dict:
    def one(f: Finding) -> dict:
        return {"type": f.name, "how": f.how, "evidence": f.evidence}
    return {"file": name, "offset": base, "bytes": rep.size, "asked_file": rep.asked_file,
            "types": [one(f) for f in rep.findings],
            "inside": [{"path": g.path, "count": g.count, "tested": g.tested,
                        "types": [{**one(f), "matched": n} for f, n in g.findings]}
                       for g in rep.groups]}
