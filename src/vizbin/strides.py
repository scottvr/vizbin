"""Stride map: where in a file the record stride starts, shifts or changes.

One stride rarely fits a whole file: a variable-length string or an embedded blob
knocks every later record out of step, and a second table may use another record
size. This module finds each stretch of fixed-size records on its own:

1. slide a window over the file and find its period by byte-autocorrelation;
2. note which columns hold a fixed value at that period (the stretch's *layout*);
3. follow that layout outward, record by record, until the fixed columns stop
   lining up. That break is located by bytes, not by the window size;
4. compare layouts, so the same records after an insertion are recognised and
   re-anchored to the same column 0.

A stretch whose records have no fixed byte at all can't be followed this way and is
not listed. Pure stdlib.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass

from vizbin.infer import autocorr_scores, pick_period

MIN_RECORDS = 8
_PASSES = (1024, 4096, 16384)   # window sizes: small first (sharp), then for longer records
_MAX_STRIDE = 2048
_MIN_SCORE = 0.12               # autocorrelation above chance needed to try a window
_CONST = 0.8                    # share of records agreeing for a column to count as fixed
_GOOD = 0.7                     # share of fixed columns a record must match
_MIN_FIXED = 0.1                # fixed share of a record; less is a wave, not a table
_SAMPLE = 512                   # records examined when learning a layout


@dataclass
class Stretch:
    offset: int
    stride: int
    records: int
    layout: str                 # stretches with the same letter share a record layout
    fixed: dict[int, int]       # column -> value, for the fixed columns

    @property
    def size(self) -> int:
        return self.stride * self.records

    @property
    def end(self) -> int:
        return self.offset + self.size


def _learn(data: bytes, start: int, stride: int, n_rec: int,
           share: float = _CONST) -> dict[int, int]:
    """Columns that hold one value in most of ``n_rec`` records from ``start``."""
    step = max(1, n_rec // _SAMPLE)
    out = {}
    for c in range(stride):
        col = data[start + c:start + n_rec * stride:stride * step]
        value, count = Counter(col).most_common(1)[0]
        if count >= share * len(col):
            out[c] = value
    return out


class _Matcher:
    """Does the record at an offset fit a layout?

    The commonest fixed value (usually zero) and the other fixed values are scored
    apart and both must fit, so a run of padding doesn't pass for records."""

    def __init__(self, data: bytes, stride: int, fixed: dict[int, int]):
        self.data, self.stride = data, stride
        common = Counter(fixed.values()).most_common(1)[0][0] if fixed else 0
        groups = ([(c, v) for c, v in fixed.items() if v == common],
                  [(c, v) for c, v in fixed.items() if v != common])
        self.groups = [g for g in groups if g]

    def __call__(self, at: int) -> bool:
        rec = self.data[at:at + self.stride]
        if at < 0 or len(rec) < self.stride or rec.count(rec[0]) == self.stride:
            return False
        return all(sum(rec[c] == v for c, v in g) >= _GOOD * len(g) for g in self.groups)


def _follow(fits: _Matcher, lo: int, hi: int, floor: int) -> tuple[int, int]:
    """Grow the run of records [lo, hi) both ways; one odd record is tolerated."""
    k, size = fits.stride, len(fits.data)
    while hi + k <= size:
        if fits(hi):
            hi += k
        elif fits(hi + k):
            hi += 2 * k
        else:
            break
    while lo - k >= floor:
        if fits(lo - k):
            lo -= k
        elif lo - 2 * k >= floor and fits(lo - 2 * k):
            lo -= 2 * k
        else:
            break
    return lo, hi


def _longest_run(fits: _Matcher, start: int, end: int) -> tuple[int, int]:
    k = fits.stride
    best, run = (start, start), start
    for at in range(start, end - k + 1, k):
        if not fits(at):
            run = at + k
        elif at + k - run > best[1] - best[0]:
            best = (run, at + k)
    return best


def _grow(data: bytes, start: int, end: int, stride: int, floor: int,
          ceil: int) -> tuple[int, int, dict[int, int]] | None:
    """Turn a window with period ``stride`` into the whole stretch around it."""
    fixed = _learn(data, start, stride, (end - start) // stride)
    if len(fixed) < _MIN_FIXED * stride:    # few columns agree: likely by luck
        return None
    limited = data[:ceil]
    lo, hi = _longest_run(_Matcher(limited, stride, fixed), start, end)
    if hi - lo < 4 * stride:
        return None
    for _ in range(2):          # follow, relearn from the longer run, follow again
        fixed = _learn(data, lo, stride, (hi - lo) // stride)
        if not fixed:
            return None
        fits = _Matcher(limited, stride, fixed)
        while lo < hi and not fits(lo):
            lo += stride
        while lo < hi and not fits(hi - stride):
            hi -= stride
        if hi - lo < 4 * stride:
            return None
        lo, hi = _follow(fits, lo, hi, floor)
    n_rec = (hi - lo) // stride
    fixed = _learn(data, lo, stride, n_rec)
    if len(fixed) < _MIN_FIXED * stride:
        return None

    # The run is aligned to the window, not to the records, and its outermost
    # records may only partly fit. From one record inside each end, walk outward to
    # the first always-fixed column that disagrees: the stretch stops at that byte.
    sure = _learn(data, lo, stride, n_rec, 0.98) or fixed
    first = lo + stride
    while first > max(floor, lo - stride):
        value = sure.get((first - 1 - lo) % stride)
        if value is not None and data[first - 1] != value:
            break
        first -= 1
    last = hi - stride
    while last < min(ceil, hi + stride):
        value = sure.get((last - lo) % stride)
        if value is not None and data[last] != value:
            break
        last += 1
    shift = (first - lo) % stride
    return first, last, {(c - shift) % stride: v for c, v in fixed.items()}


def _rotation(a: dict[int, int], b: dict[int, int], stride: int) -> int | None:
    """How far into ``b`` column 0 of the same layout ``a`` sits, or None."""
    common = Counter(a.values()).most_common(1)[0][0]
    best, best_r = 0.0, None
    for r in range(stride):
        rare = seen = hits = 0
        for c, v in a.items():
            w = b.get((c + r) % stride)
            hits += w == v
            if v != common:
                seen += 1
                rare += w == v
        score = hits / max(len(a), len(b))
        if score > best and rare >= _GOOD * seen:
            best, best_r = score, r
    return best_r if best >= 0.8 else None


def _scores(window: bytes, cap: int) -> dict[int, float]:
    """Autocorrelation above chance, for the lags worth measuring.

    Measuring every lag over a long window is the slow part, and most windows of
    text, code or compressed data have no period at all. So each lag is first tried
    on a few short probes, and only the promising ones are measured in full."""
    size = 128
    room = len(window) - cap - size
    probes = [room * i // 3 for i in range(4)] if room > 4 * size else [0]
    if len(probes) == 1:
        return autocorr_scores(window, cap)
    n = size * len(probes)
    fixed = int.from_bytes(b"".join([window[p:p + size] for p in probes]), "big")
    chance = sum((c / len(window)) ** 2 for c in Counter(window).values())
    most = n - n * (chance + 0.6 * _MIN_SCORE * (1 - chance))     # differing bytes allowed
    keep = []
    for lag in range(4, cap + 1):
        moved = int.from_bytes(b"".join([window[p + lag:p + lag + size] for p in probes]), "big")
        if n - (fixed ^ moved).to_bytes(n, "big").count(0) <= most:
            keep.append(lag)
    return autocorr_scores(window, cap, keep) if keep else {}


def find_stretches(data: bytes, min_records: int = MIN_RECORDS) -> list[Stretch]:
    """Every stretch of fixed-size records in ``data``, in file order."""
    found: list[tuple[int, int, int, dict[int, int]]] = []     # first, last, stride, fixed
    for win in _PASSES:
        gaps, pos = [], 0
        for first, last, _, _ in sorted(found, key=lambda f: f[0]):
            gaps.append((pos, first))
            pos = last
        gaps.append((pos, len(data)))
        for lo, hi in gaps:
            pos = floor = lo
            while hi - pos >= 64:
                end = min(hi, pos + win)
                got = None
                scores = _scores(data[pos:end], min((end - pos) // 4, _MAX_STRIDE))
                if scores and max(scores.values()) >= _MIN_SCORE:
                    stride = pick_period(scores)
                    got = _grow(data, pos, end, stride, floor, hi)
                if got and (got[1] - got[0]) // stride >= min_records:
                    first, last, fixed = got
                    found.append((first, last, stride, fixed))
                    pos = floor = max(last, pos + 1)
                else:
                    pos += win // 2
    return _label(sorted(found, key=lambda f: f[0]), min_records)


def _label(found, min_records: int) -> list[Stretch]:
    """Name the layouts, and re-anchor repeats of a layout to its first column 0."""
    out: list[Stretch] = []
    layouts: list[tuple[str, int, dict[int, int]]] = []
    for first, last, stride, fixed in found:
        name = ""
        for known, k, ref in layouts:
            r = _rotation(ref, fixed, stride) if k == stride else None
            if r is not None and (last - first - r) // stride >= min_records:
                name, first = known, first + r
                fixed = {(c - r) % stride: v for c, v in fixed.items()}
                break
        if not name:
            n = len(layouts)
            name = chr(65 + n) if n < 26 else f"L{n + 1}"
            layouts.append((name, stride, fixed))
        out.append(Stretch(first, stride, (last - first) // stride, name, fixed))
    return out


def to_json(source: str, size: int, stretches: list[Stretch], base: int = 0) -> str:
    return json.dumps({
        "source": source, "size": size,
        "stretches": [{"offset": base + s.offset, "size": s.size, "stride": s.stride,
                       "records": s.records, "layout": s.layout,
                       "fixed_columns": len(s.fixed)} for s in stretches]})


def format_report(source: str, size: int, stretches: list[Stretch], base: int = 0) -> str:
    n = len(stretches)
    covered = sum(s.size for s in stretches)
    lines = [f"{source}: {n} stretch{'' if n == 1 else 'es'} of fixed-size records, "
             f"{100 * covered / size:.0f}% of {size} bytes", "",
             f"  {'offset':>10}  {'size':>8}  {'stride':>6}  {'records':>7}  layout",
             f"  {'-' * 10}  {'-' * 8}  {'-' * 6}  {'-' * 7}  {'-' * 38}"]
    pos = 0
    seen: dict[str, int] = {}
    for s in stretches:
        if s.offset > pos:
            lines.append(f"  {f'0x{base + pos:x}':>10}  {s.offset - pos:>8}  {'-':>6}  {'-':>7}  "
                         f"no fixed stride")
        if s.layout in seen:
            slip = (s.offset - seen[s.layout]) % s.stride
            note = f"{s.layout} again, " + (f"shifted {slip} bytes" if slip else "in step")
        else:
            note = f"{s.layout}: {len(s.fixed)} of {s.stride} columns fixed"
        seen[s.layout] = s.offset
        lines.append(f"  {f'0x{base + s.offset:x}':>10}  {s.size:>8}  {s.stride:>6}  "
                     f"{s.records:>7}  {note}")
        pos = s.end
    if pos < size:
        lines.append(f"  {f'0x{base + pos:x}':>10}  {size - pos:>8}  {'-':>6}  {'-':>7}  "
                     f"no fixed stride")
    big = max(stretches, key=lambda s: s.size)
    lines += ["", f"  try: vizbin infer {source} --offset 0x{base + big.offset:x} "
                  f"--length {big.size} --stride {big.stride}"]
    return "\n".join(lines)
