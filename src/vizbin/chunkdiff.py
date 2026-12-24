"""Compare two chunked files chunk by chunk (`vizbin diff --chunks`).

A byte diff of two container files says where bytes differ; this says which
chunks do. Both files are walked with the same layout, siblings are paired by
tag and content, and each pair is compared by offset within the payload, so an
inserted chunk is one addition however much it moves everything after it.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from vizbin import bindiff, chunks
from vizbin.chunks import Chunk, Layout

_DEPTH = 12            # follow nesting this far, deeper than a listing needs to
_JOIN = 3              # equal bytes shorter than this don't split a change
_MAX_CELLS = 250_000   # largest sibling table to align by similarity


@dataclass
class Change:
    """One changed stretch; offsets are within the chunk's payload."""
    a_off: int
    b_off: int
    old: bytes
    new: bytes


@dataclass
class Node:
    kind: str                      # same / changed / added / removed
    a: Chunk | None
    b: Chunk | None
    a_idx: str
    b_idx: str
    changes: list[Change] = field(default_factory=list)
    children: list[Node] = field(default_factory=list)

    @property
    def chunk(self) -> Chunk:
        c = self.b or self.a
        assert c is not None
        return c


@dataclass
class Result:
    layout: Layout
    nodes: list[Node]
    a_count: int
    b_count: int
    a_end: str
    b_end: str


class _Side:
    """One file, with content digests and a cheap similarity sketch per chunk."""

    def __init__(self, data: bytes):
        self.data = data
        self._digest: dict[int, bytes] = {}
        self._sketch: dict[int, Counter] = {}

    def payload(self, c: Chunk) -> bytes:
        return self.data[c.payload:c.payload + c.length]

    def digest(self, c: Chunk) -> bytes:
        if c.offset not in self._digest:
            h = hashlib.sha1(c.tag.encode() + b"\0")
            h.update(self.payload(c))
            self._digest[c.offset] = h.digest()
        return self._digest[c.offset]

    def sketch(self, c: Chunk) -> Counter:
        if c.offset not in self._sketch:
            if c.children:
                got = Counter(self.digest(x) for _, _, x in chunks.flatten(c.children)
                              if not x.children)
            else:
                p = self.payload(c)[:1 << 16]
                got = Counter(p[i:i + 8] for i in range(0, len(p), 4))
                got.pop(bytes(8), None)
            self._sketch[c.offset] = got
        return self._sketch[c.offset]


def _similarity(a: _Side, x: Chunk, b: _Side, y: Chunk) -> float:
    """0..1; only meaningful for chunks with the same tag and form."""
    p, q = a.sketch(x), b.sketch(y)
    total = p.total() + q.total()
    shared = 2 * (p & q).total() / total if total else 1.0
    size = min(x.length, y.length) / max(x.length, y.length, 1)
    return 0.8 * shared + 0.2 * size


def _pair(a: _Side, xs: list[Chunk], b: _Side, ys: list[Chunk]) -> list[tuple[int, int]]:
    """Index pairs of siblings that correspond, in order in both lists."""
    lo, hi = 0, 0
    while lo < min(len(xs), len(ys)) and a.digest(xs[lo]) == b.digest(ys[lo]):
        lo += 1
    while hi < min(len(xs), len(ys)) - lo and a.digest(xs[-1 - hi]) == b.digest(ys[-1 - hi]):
        hi += 1
    pairs = [(i, i) for i in range(lo)]
    pairs += [(len(xs) - 1 - k, len(ys) - 1 - k) for k in range(hi)]
    n, m = len(xs) - lo - hi, len(ys) - lo - hi
    if n * m > _MAX_CELLS:                       # too many to weigh up: k-th of a tag to k-th
        seen: Counter = Counter()
        where = {}
        for j in range(lo, lo + m):
            key = (ys[j].tag, ys[j].form)
            where[key, seen[key]] = j
            seen[key] += 1
        seen.clear()
        last = -1
        for i in range(lo, lo + n):
            key = (xs[i].tag, xs[i].form)
            j = where.get((key, seen[key]), -1)
            seen[key] += 1
            if j > last:
                pairs.append((i, j))
                last = j
        return sorted(pairs)
    # best total similarity over in-order pairings
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    took = [[False] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        x = xs[lo + i]
        for j in range(m - 1, -1, -1):
            y = ys[lo + j]
            top = max(score[i + 1][j], score[i][j + 1])
            if x.tag == y.tag and x.form == y.form:
                same = a.digest(x) == b.digest(y)
                got = score[i + 1][j + 1] + (2.0 if same else 0.1 + _similarity(a, x, b, y))
                if got >= top:
                    top, took[i][j] = got, True
            score[i][j] = top
    i = j = 0
    while i < n and j < m:
        if took[i][j]:
            pairs.append((lo + i, lo + j))
            i, j = i + 1, j + 1
        elif score[i + 1][j] >= score[i][j + 1]:
            i += 1
        else:
            j += 1
    return sorted(pairs)


def _byte_changes(p: bytes, q: bytes) -> list[Change]:
    if len(p) == len(q):
        spans: list[list[int]] = []
        for i, (x, y) in enumerate(zip(p, q, strict=True)):
            if x != y:
                if spans and i - spans[-1][1] <= _JOIN:
                    spans[-1][1] = i + 1
                else:
                    spans.append([i, i + 1])
        return [Change(s, s, p[s:e], q[s:e]) for s, e in spans]
    return [Change(r.a_lo, r.b_lo, p[r.a_lo:r.a_hi], q[r.b_lo:r.b_hi])
            for r in bindiff.changed_regions(bindiff.diff(p, q, block=8))]


def _compare(a: _Side, xs: list[Chunk], b: _Side, ys: list[Chunk],
             a_pre: str, b_pre: str) -> list[Node]:
    out: list[Node] = []
    i = j = 0
    for pi, pj in [*_pair(a, xs, b, ys), (len(xs), len(ys))]:
        out += [Node("removed", xs[k], None, f"{a_pre}{k}", "") for k in range(i, pi)]
        out += [Node("added", None, ys[k], "", f"{b_pre}{k}") for k in range(j, pj)]
        i, j = pi + 1, pj + 1
        if pi == len(xs):
            break
        x, y = xs[pi], ys[pj]
        node = Node("same", x, y, f"{a_pre}{pi}", f"{b_pre}{pj}")
        if a.digest(x) != b.digest(y):
            node.kind = "changed"
            if x.children and y.children:
                node.children = _compare(a, x.children, b, y.children,
                                         node.a_idx + ".", node.b_idx + ".")
            else:
                node.changes = _byte_changes(a.payload(x), b.payload(y))
        out.append(node)
    return out


def diff(a: bytes, b: bytes) -> Result | None:
    """Compare two files chunk by chunk, or None if either is not a chunk chain."""
    first = chunks.best(a, 0, depth=_DEPTH)
    if first is None:
        return None
    lay, xs, a_end = first
    second = chunks.best(b, 0, [lay], depth=_DEPTH)
    if second is None:
        return None
    _, ys, b_end = second
    nodes = _compare(_Side(a), xs, _Side(b), ys, "", "")
    return Result(lay, nodes, chunks.count(xs), chunks.count(ys), a_end, b_end)


def walk_nodes(nodes: list[Node]) -> list[Node]:
    out = []
    for n in nodes:
        out.append(n)
        out.extend(walk_nodes(n.children))
    return out


def tally(res: Result) -> dict[str, int]:
    """How many chunks (nested ones included) are the same, changed, added, removed.

    A container that only changed because something inside it did counts as the same.
    """
    got = {"same": 0, "changed": 0, "added": 0, "removed": 0}
    for n in walk_nodes(res.nodes):
        if n.kind == "changed":
            got["same" if n.children else "changed"] += 1
        else:
            got[n.kind] += 1 + chunks.count(n.chunk.children)
    return got


def differences(res: Result) -> list[Node]:
    """The chunks to report: added, removed, or changed in their own bytes."""
    return [n for n in walk_nodes(res.nodes) if n.kind != "same" and not n.children]


def patterns(res: Result) -> list[tuple[str, int, list[tuple[int, int, int]]]]:
    """Per tag with several changed chunks: (tag, chunks, [(offset, length, times)]).

    The same offset changing in chunk after chunk is one field, not many edits.
    """
    by_tag: dict[str, list[Node]] = defaultdict(list)
    for n in walk_nodes(res.nodes):
        if n.changes and n.a and n.b and n.a.length == n.b.length:
            by_tag[n.chunk.tag].append(n)
    out = []
    for tag, nodes in by_tag.items():
        if len(nodes) < 3:
            continue
        hits = Counter(i for n in nodes for c in n.changes
                       for i in range(c.a_off, c.a_off + len(c.old)))
        spans: list[list[int]] = []
        for off in sorted(o for o, k in hits.items() if k >= max(2, len(nodes) // 2)):
            if spans and off - (spans[-1][0] + spans[-1][1]) < _JOIN:
                spans[-1][1] = off - spans[-1][0] + 1
                spans[-1][2] = max(spans[-1][2], hits[off])
            else:
                spans.append([off, 1, hits[off]])
        if spans:
            out.append((tag, len(nodes), [(s[0], s[1], s[2]) for s in spans]))
    return out


def _label(c: Chunk) -> str:
    return repr(c.tag) + (f" form {c.form!r}" if c.form else "")


def _hex(raw: bytes, most: int = 8) -> str:
    if not raw:
        return "(nothing)"
    return raw[:most].hex(" ") + (f" ... ({len(raw)} bytes)" if len(raw) > most else "")


def _edit(n: Node) -> tuple:
    return (n.chunk.tag, *((c.a_off, c.old, c.new) for c in n.changes))


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def format_report(res: Result, a_name: str, b_name: str, most: int = 6) -> str:
    t = tally(res)
    lines = [f"{a_name} vs {b_name}, chunk by chunk",
             f"  {res.layout.describe()}",
             f"  {res.a_count} chunks vs {res.b_count}: {t['same']} the same, {t['changed']} changed, "
             f"{t['added']} added, {t['removed']} removed"]
    mark = {"changed": "~", "added": "+", "removed": "-"}
    nodes = differences(res)
    twins: dict[tuple, list[str]] = defaultdict(list)     # the same edit, chunk after chunk
    for n in nodes:
        if n.changes:
            twins[_edit(n)].append(n.b_idx)
    told = set()
    for n in nodes:
        if n.changes:
            if _edit(n) in told:
                continue
            told.add(_edit(n))
        idx = n.b_idx or n.a_idx
        if n.a_idx and n.b_idx and n.a_idx != n.b_idx:
            idx = f"{n.a_idx} -> {n.b_idx}"
        line = f"  {mark[n.kind]} {idx}  {_label(n.chunk)}"
        if n.a and n.b:
            line += (f"  {n.a.length} bytes" if n.a.length == n.b.length
                     else f"  {n.a.length} -> {n.b.length} bytes")
        else:
            inside = chunks.count(n.chunk.children)
            line += f"  {n.chunk.length} bytes" + (
                f", {_plural(inside, 'chunk')} inside" if inside else "")
        lines.append(line)
        shown = n.changes if most <= 0 else n.changes[:most]
        for c in shown:
            at = f"+0x{c.a_off:x}" + (f" -> +0x{c.b_off:x}" if c.a_off != c.b_off else "")
            lines.append(f"      {at}  {_hex(c.old)}  ->  {_hex(c.new)}")
        if len(shown) < len(n.changes):
            lines.append(f"      ... {len(n.changes) - len(shown)} more (--max 0 lists all)")
        others = twins[_edit(n)][1:] if n.changes else []
        if others:
            lines.append(f"      same edit in {_plural(len(others), 'more chunk')}: "
                         + ", ".join(others[:6]) + (", ..." if len(others) > 6 else ""))
    found = patterns(res)
    if found:
        lines.append("  changes that repeat across chunks of one type:")
        for tag, k, spans in found:
            where = ", ".join(f"+0x{o:x} ({ln} byte{'s' if ln > 1 else ''}, {times}x)"
                              for o, ln, times in spans[:12])
            more = f", and {len(spans) - 12} more" if len(spans) > 12 else ""
            lines.append(f"    {tag!r}, {k} changed: {where}{more}")
    for name, why in ((a_name, res.a_end), (b_name, res.b_end)):
        if not why.startswith("reached the end"):
            lines.append(f"  note: the chain in {name} breaks off ({why}); the rest is not compared")
    return "\n".join(lines)


def to_json(res: Result, a_name: str, b_name: str) -> str:
    def side(c: Chunk | None, idx: str) -> dict | None:
        if c is None:
            return None
        return {"index": idx, "offset": c.offset, "payload": c.payload, "length": c.length}
    rows = [{"kind": n.kind, "tag": n.chunk.tag, "form": n.chunk.form,
             "a": side(n.a, n.a_idx), "b": side(n.b, n.b_idx),
             "changes": [{"a": c.a_off, "b": c.b_off, "old": c.old.hex(), "new": c.new.hex()}
                         for c in n.changes]}
            for n in differences(res)]
    return json.dumps({"a": a_name, "b": b_name, "layout": res.layout.describe(),
                       "chunks": tally(res), "differences": rows})
