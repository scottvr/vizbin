"""Structural / visual diff of two binaries.

Naive byte-by-byte comparison is useless the moment one file has an insertion or
deletion: everything after the shift reads as "changed". Cutting both files
into blocks at fixed offsets only helps when the shift is a multiple of the
block size, so the matching is anchored on content instead: short runs that
occur exactly once in A are looked up at every position of B, each hit is
extended to the full length the two files share, and the heaviest chain of runs
in the same order in both files becomes the alignment. Each gap between runs is
diffed again the same way, and identical bytes at the edges of a gap are
trimmed, so the reported regions are exact to the byte and come out as
replace / insert / delete. ``block`` sets the anchor length (clamped to 8..64),
which trades sensitivity for speed. After 8 MiB of B in a row with nothing in
common with A, the search stops and the rest of the gap is reported as one
change, which bounds the work on unrelated files.
"""

from __future__ import annotations

from dataclasses import dataclass

from vizbin.canvas import Raster
from vizbin.projections import _interleave_gray, _lay_out

# region colours in the diff image
_C_REPLACE = (222, 52, 52)    # red   -- bytes present in both, changed
_C_INSERT = (54, 200, 84)     # green -- bytes only in B (added)


@dataclass
class Region:
    tag: str        # equal | replace | insert | delete
    a_lo: int
    a_hi: int
    b_lo: int
    b_hi: int

    @property
    def a_len(self) -> int:
        return self.a_hi - self.a_lo

    @property
    def b_len(self) -> int:
        return self.b_hi - self.b_lo


@dataclass
class DiffResult:
    size_a: int
    size_b: int
    block: int
    similarity: float          # fraction of bytes identical, 0..1
    regions: list              # list[Region], in order, covering both files


def _auto_block(size: int, target_blocks: int = 4096) -> int:
    """Block size so the matcher sees ~target_blocks blocks (bounded work)."""
    return max(8, size // target_blocks)


_MAX_DEPTH = 8         # recursion limit for nested gaps
_MAX_MISSES = 8 << 20  # stop looking after this many B positions in a row match nothing


def _common_prefix(a: bytes, a0: int, a1: int, b: bytes, b0: int, b1: int) -> int:
    lo, hi = 0, min(a1 - a0, b1 - b0)
    while lo < hi:                       # binary search on slice equality (memcmp)
        mid = (lo + hi + 1) // 2
        if a[a0:a0 + mid] == b[b0:b0 + mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _common_suffix(a: bytes, a0: int, a1: int, b: bytes, b0: int, b1: int) -> int:
    lo, hi = 0, min(a1 - a0, b1 - b0)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if a[a1 - mid:a1] == b[b1 - mid:b1]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _runs(a: bytes, a0: int, a1: int, b: bytes, b0: int, b1: int,
          k: int) -> list[tuple[int, int, int]]:
    """Shared runs (a_pos, b_pos, length), anchored on k-grams unique in A."""
    if a1 - a0 < k or b1 - b0 < k:
        return []
    seen: dict[bytes, int] = {}
    for i in range(a0, a1 - k + 1, k):
        g = a[i:i + k]
        seen[g] = -1 if g in seen else i
    index = {g: i for g, i in seen.items() if i >= 0}
    if not index:
        return []
    runs = []
    j, stop, misses = b0, b1 - k + 1, 0
    while j < stop:
        hit = index.get(b[j:j + k])
        if hit is None:
            j += 1
            misses += 1
            if misses > _MAX_MISSES:     # unrelated data: report the rest as changed
                break
            continue
        misses = 0
        n = _common_prefix(a, hit, a1, b, j, b1)
        runs.append((hit, j, n))
        j += n
    return runs


def _chain(runs: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    """Heaviest chain of runs increasing in both files (runs arrive in B order)."""
    if not runs:
        return []
    best = [r[2] for r in runs]
    prev = [-1] * len(runs)
    for x in range(len(runs)):
        ax, bx, _ = runs[x]
        for y in range(max(0, x - 64), x):       # bounded look-back keeps this linear
            ay, by, ny = runs[y]
            if ay + ny <= ax and by + ny <= bx and best[y] + runs[x][2] > best[x]:
                best[x], prev[x] = best[y] + runs[x][2], y
    x = max(range(len(runs)), key=best.__getitem__)
    out = []
    while x >= 0:
        out.append(runs[x])
        x = prev[x]
    return out[::-1]


def _gap_tag(a_len: int, b_len: int) -> str:
    return "insert" if not a_len else "delete" if not b_len else "replace"


def _align(a: bytes, a0: int, a1: int, b: bytes, b0: int, b1: int,
           k: int, depth: int, out: list[Region]) -> None:
    pre = _common_prefix(a, a0, a1, b, b0, b1)
    if pre:
        out.append(Region("equal", a0, a0 + pre, b0, b0 + pre))
        a0, b0 = a0 + pre, b0 + pre
    suf = _common_suffix(a, a0, a1, b, b0, b1)
    a1, b1 = a1 - suf, b1 - suf
    if a1 > a0 or b1 > b0:
        chain = _chain(_runs(a, a0, a1, b, b0, b1, k)) if depth > 0 else []
        if not chain:
            out.append(Region(_gap_tag(a1 - a0, b1 - b0), a0, a1, b0, b1))
        else:
            ca, cb = a0, b0
            for ra, rb, n in chain:
                if ra > ca or rb > cb:
                    _align(a, ca, ra, b, cb, rb, k, depth - 1, out)
                out.append(Region("equal", ra, ra + n, rb, rb + n))
                ca, cb = ra + n, rb + n
            if a1 > ca or b1 > cb:
                _align(a, ca, a1, b, cb, b1, k, depth - 1, out)
    if suf:
        out.append(Region("equal", a1, a1 + suf, b1, b1 + suf))


def _coalesce(regions: list[Region]) -> list[Region]:
    """Merge neighbours of the same kind, and adjacent changes into one region."""
    merged: list[Region] = []
    for r in regions:
        if r.a_len == 0 and r.b_len == 0:
            continue
        if merged:
            p = merged[-1]
            same = p.tag == r.tag == "equal"
            both_changes = p.tag != "equal" and r.tag != "equal"
            if same or both_changes:
                lo_a, lo_b = p.a_lo, p.b_lo
                hi_a, hi_b = r.a_hi, r.b_hi
                tag = "equal" if same else _gap_tag(hi_a - lo_a, hi_b - lo_b)
                merged[-1] = Region(tag, lo_a, hi_a, lo_b, hi_b)
                continue
        merged.append(r)
    return merged


def diff(a: bytes, b: bytes, block: int | None = None) -> DiffResult:
    size = max(len(a), len(b))
    if block is None:
        block = _auto_block(size)
    block = min(64, max(8, block))
    raw: list[Region] = []
    _align(a, 0, len(a), b, 0, len(b), block, _MAX_DEPTH, raw)
    regions = _coalesce(raw)
    equal_bytes = sum(r.a_len for r in regions if r.tag == "equal")
    similarity = equal_bytes / size if size else 1.0
    return DiffResult(len(a), len(b), block, similarity, regions)


def changed_regions(result: DiffResult) -> list:
    """Just the non-equal regions (the interesting ones)."""
    return [r for r in result.regions if r.tag != "equal"]


# ---------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------

def format_report(result: DiffResult, name_a: str, name_b: str,
                  max_rows: int = 40) -> str:
    lines = [f"{name_a} ({result.size_a} bytes) vs {name_b} ({result.size_b} bytes)"]
    if result.similarity >= 1.0 and result.size_a == result.size_b:
        lines.append("  identical")
        return "\n".join(lines)
    changed = changed_regions(result)
    lines.append(f"  {result.similarity * 100:.1f}% identical "
                 f"(block {result.block}); {len(changed)} changed region(s)")
    for r in changed[:max_rows]:
        if r.tag == "replace":
            span = (f"A:0x{r.a_lo:08x}-0x{r.a_hi:08x}  B:0x{r.b_lo:08x}-0x{r.b_hi:08x}"
                    f"  ({r.b_len} bytes)")
        elif r.tag == "insert":
            span = f"A:{'—':>19}  B:0x{r.b_lo:08x}-0x{r.b_hi:08x}  (+{r.b_len} bytes)"
        else:  # delete
            span = f"A:0x{r.a_lo:08x}-0x{r.a_hi:08x}  B:{'—':>19}  (-{r.a_len} bytes)"
        lines.append(f"    {r.tag:<8} {span}")
    if len(changed) > max_rows:
        lines.append(f"    ... and {len(changed) - max_rows} more")
    return "\n".join(lines)


def to_json(result: DiffResult, name_a: str, name_b: str) -> str:
    import json
    return json.dumps({
        "a": name_a, "b": name_b,
        "size_a": result.size_a, "size_b": result.size_b,
        "block": result.block,
        "similarity": round(result.similarity, 4),
        "changed_regions": [
            {"tag": r.tag, "a_offset": r.a_lo, "a_size": r.a_len,
             "b_offset": r.b_lo, "b_size": r.b_len}
            for r in changed_regions(result)
        ],
    }, indent=2)


def render_diff(b: bytes, result: DiffResult, width: int) -> Raster:
    """A diff image over the *new* file (B): identical bytes dimmed to grayscale,
    replaced bytes red, inserted bytes green. Deleted bytes aren't in B."""
    rgb = bytearray(len(b) * 3)
    for r in result.regions:
        if r.tag == "delete":
            continue  # not present in B
        lo, hi = r.b_lo, r.b_hi
        if lo >= hi:
            continue
        if r.tag == "equal":
            seg = b[lo:hi].translate(_DIM)          # dim the unchanged bytes
            rgb[lo * 3:hi * 3] = _interleave_gray(seg)
        else:
            color = _C_REPLACE if r.tag == "replace" else _C_INSERT
            rgb[lo * 3:hi * 3] = bytes(color) * (hi - lo)
    return _lay_out(rgb, len(b), width)


# byte -> a dim version of itself (unchanged regions recede behind the changes)
_DIM = bytes(v // 3 for v in range(256))
