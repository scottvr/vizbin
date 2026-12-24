"""Structural fingerprint of a blob.

`profile` distills a file into a compact, machine-readable description -- overall
entropy, byte-class mix, a coarse entropy-band **region** map, and (if present) a
detected record stride. Emitted as JSON/JSONL, it turns vizbin into a *sensor*:
fingerprint a whole corpus and cluster / triage / anomaly-detect it in the
terminal -- something interactive visualizers structurally cannot do.

The `regions` map (adjacent windows merged by entropy class) is also the seed for
finding *heterogeneous* blobs -- a file with several differently-structured parts.

Pure stdlib; leans on :mod:`vizbin.projections` for the byte classes so the
fingerprint lines up with the ``byteclass`` render, and on :mod:`vizbin.infer`
for the optional record stride.
"""

from __future__ import annotations

import math
import struct
from collections import Counter
from dataclasses import asdict, dataclass
from dataclasses import field as dc_field

from vizbin import projections

_CLASS_NAMES = ("nul", "ff", "whitespace", "ascii", "control", "high")


def _entropy_from_counter(c: "Counter[int]", total: int) -> float:
    if total == 0:
        return 0.0
    # + 0.0 normalizes a single-symbol window's -0.0 to 0.0
    return -sum((n / total) * math.log2(n / total) for n in c.values()) + 0.0


def _printable_frac(data: bytes) -> float:
    if not data:
        return 0.0
    return sum(data.translate(projections._TEXTISH_TABLE)) / len(data)


# 16-bit sampled signals (audio and other waveforms) look like noise byte by
# byte, but their two byte lanes behave very differently: the high byte of each
# sample changes slowly while the low byte looks random. Score a window by the
# mean step size of the smoother lane over the rougher one. Random bytes score
# ~1; a sampled tone scores far lower (the high lane's step is the sample step
# divided by 256). The high lane is read with its sign bit flipped so a zero
# crossing (0x00 <-> 0xff) is a step of 1, not 255.
_PCM_SMOOTH = 0.35
_PCM_MAX_BYTES = 8192    # judge at most this much of each window (speed)
_SIGN_FLIP = bytes(b ^ 0x80 for b in range(256))


def _lane_step(lane: bytes) -> float:
    return sum(abs(y - x) for x, y in zip(lane, lane[1:], strict=False)) / max(1, len(lane) - 1)


def _pcm16_score(chunk: bytes) -> tuple[float, str]:
    """(score, byte order) for a window read as 16-bit samples; lower = smoother.

    The byte order assumes samples start at even offsets within the window: a
    smooth odd lane means the high byte comes second (little-endian).
    """
    raw = chunk[:_PCM_MAX_BYTES]
    if len(raw) < 64:
        return math.inf, ""
    even = _lane_step(raw[0::2].translate(_SIGN_FLIP))
    odd = _lane_step(raw[1::2].translate(_SIGN_FLIP))
    hi, lo, endian = (odd, _lane_step(raw[0::2]), "le") if odd <= even else \
                     (even, _lane_step(raw[1::2]), "be")
    if lo < 16:              # the "noisy" lane isn't noisy: not a sampled signal
        return math.inf, ""
    return hi / lo, endian


# Arrays of floats also look dense byte by byte, but their bytes aren't alike: the
# byte holding the sign and exponent takes few values while the mantissa bytes look
# random. So compare entropy by byte position (mod 4, mod 8). Machine code and RGBA
# pixels can have one quiet byte in four as well, so the values must then make sense
# as floats: ordinary magnitudes within a limited range of exponents.
_FLOAT_CONTRAST = 1.5    # bits the exponent byte must sit below the mantissa bytes
_FLOAT_MAX_BYTES = 8192  # judge at most this much of each window (speed)
_FLOAT_SPAN = 32         # powers of two covered by the middle 94% of the values
_FLOAT_LAYOUTS = ((4, "I", 23, 0xFF), (8, "Q", 52, 0x7FF))   # size, int code, mantissa bits, exponent


@dataclass
class _Floats:
    size: int        # bytes per value
    lane: int        # offset (mod size) of the sign/exponent byte
    margin: float    # evidence for byte order: > 0 little-endian, < 0 big-endian

    def kind(self) -> str:
        return f"float{8 * self.size}{'le' if self.margin >= 0 else 'be'}"

    def phase(self) -> int:
        """Offset (mod size) of the first byte of a value."""
        return (self.lane + 1) % self.size if self.margin >= 0 else self.lane


def _plausible_floats(raw: bytes, size: int, order: str, phase: int) -> bool:
    _, code, mant_bits, exp_mask = next(x for x in _FLOAT_LAYOUTS if x[0] == size)
    n = (len(raw) - phase) // size
    words = struct.unpack_from(f"{order}{n}{code}", raw, phase)
    exps = sorted((w >> mant_bits) & exp_mask for w in words if w << 1)   # +-0 aside
    if len(exps) < 0.5 * n:
        return False
    lo, hi = exps[len(exps) * 3 // 100], exps[len(exps) * 97 // 100]
    return hi - lo <= _FLOAT_SPAN and abs((lo + hi) / 2 - (exp_mask >> 1)) <= 50


def _float_score(chunk: bytes) -> _Floats | None:
    """Does a window read as an array of floats?

    float32 is tried first: float64 data fails it, because every other word is
    all mantissa."""
    raw = chunk[:_FLOAT_MAX_BYTES]
    for size, *_ in _FLOAT_LAYOUTS:
        if len(raw) < 64 * size:
            continue
        lanes = [raw[i::size] for i in range(size)]
        ent = [_entropy_from_counter(Counter(lane), len(lane)) for lane in lanes]
        for lane in sorted(range(size), key=ent.__getitem__)[:2]:
            # every byte but the exponent's and its two neighbours is pure mantissa
            if min(ent[(lane + k) % size] for k in range(2, size - 1)) - ent[lane] \
                    < _FLOAT_CONTRAST:
                continue
            le = _plausible_floats(raw, size, "<", (lane + 1) % size)
            be = _plausible_floats(raw, size, ">", lane)
            if le and be:
                # The byte beside the exponent holds the top of the mantissa, whose
                # leading bits are less evenly spread than any lower byte's.
                below, above = (_top_bits_entropy(lanes[i]) for i in
                                (lane - 1, (lane + 1) % size))
                return _Floats(size, lane, (above - below) * len(raw))
            if le or be:
                return _Floats(size, lane, math.inf if le else -math.inf)
    return None


def _top_bits_entropy(lane: bytes) -> float:
    return _entropy_from_counter(Counter(b >> 5 for b in lane), len(lane))


def _region_kind(entropy: float, printable: float, chunk: bytes = b"") -> str:
    """Classify a window by its entropy + printability (+ how it reads as numbers)."""
    if entropy >= 6.0 and chunk:
        score, endian = _pcm16_score(chunk)
        if score < _PCM_SMOOTH and printable < 0.70:
            return f"pcm16{endian}"  # high byte entropy, but smooth as samples
        floats = _float_score(chunk)
        if floats:
            return floats.kind()
    if printable >= 0.70:
        return "text"
    if entropy < 1.0:
        return "sparse"          # zeros / padding / very repetitive
    if entropy >= 7.5:
        return "compressed"      # compressed or encrypted (near-max entropy)
    if entropy >= 6.0:
        return "code"            # native code / packed
    return "binary"              # structured binary / mixed


def _settle_floats(wins: list, kinds: list[str]) -> list[int | None]:
    """Let the windows of one float array agree on its byte order (in ``kinds``),
    and return the file offset of the first whole value in each float window."""
    starts: list[int | None] = [None] * len(wins)
    i = 0
    while i < len(wins):
        run: list[_Floats] = []
        key = None
        while i + len(run) < len(wins) and kinds[i + len(run)].startswith("float"):
            off, chunk, *_ = wins[i + len(run)]
            got = _float_score(chunk)
            if got is None or key not in (None, (got.size, (off + got.lane) % got.size)):
                break
            key = (got.size, (off + got.lane) % got.size)
            run.append(got)
        total = sum(max(-1e9, min(1e9, f.margin)) for f in run)
        for j, f in enumerate(run):
            f.margin = total
            kinds[i + j] = f.kind()
            starts[i + j] = wins[i + j][0] + f.phase()
        i += max(1, len(run))
    return starts


@dataclass
class Region:
    offset: int
    size: int
    kind: str
    entropy: float
    printable: float
    first_value: int | None = None   # float arrays: offset of the first whole value


@dataclass
class Profile:
    source: str
    size: int
    entropy: float
    distinct_bytes: int
    printable_ratio: float
    byte_classes: dict            # name -> fraction (sums to ~1)
    head_hex: str                 # first 16 bytes, for magic-based grouping
    record_stride: int | None
    regions: list                 # list[Region]
    entropy_profile: list         # fixed-length coarse entropy vector (for clustering)
    notes: list = dc_field(default_factory=list)


def _windows(data: bytes, win: int):
    for off in range(0, len(data), win):
        chunk = data[off:off + win]
        c = Counter(chunk)
        ent = _entropy_from_counter(c, len(chunk))
        printable = _printable_frac(chunk)
        yield off, chunk, ent, printable


def _resample(values: list, n: int) -> list:
    """Down/-up-sample a list to exactly ``n`` values by bucket-averaging."""
    if not values:
        return [0.0] * n
    out = []
    for i in range(n):
        lo = i * len(values) // n
        hi = max(lo + 1, (i + 1) * len(values) // n)
        bucket = values[lo:hi]
        out.append(round(sum(bucket) / len(bucket), 3))
    return out


def build_profile(data: bytes, source: str, *, detect_stride: bool = True) -> Profile:
    n = len(data)
    hist = Counter(data)
    entropy = _entropy_from_counter(hist, n)

    class_counts = {name: 0 for name in _CLASS_NAMES}
    for value, count in hist.items():
        class_counts[_CLASS_NAMES[projections._byte_class(value)]] += count
    byte_classes = {name: round(c / n, 4) if n else 0.0
                    for name, c in class_counts.items()}

    # window the file: >=1024 bytes so per-window entropy is meaningful (a 256-
    # byte window of random data only reaches ~7.1 bits, below the 'compressed'
    # threshold), capped so a huge file stays cheap.
    win = min(max(1024, n // 256), 65536) if n else 1024
    wins = list(_windows(data, win)) if n else []

    regions: list[Region] = []
    win_kinds = [_region_kind(ent, printable, chunk) for _, chunk, ent, printable in wins]
    starts = _settle_floats(wins, win_kinds)
    for (off, chunk, ent, printable), kind, first in zip(wins, win_kinds, starts, strict=True):
        size = len(chunk)
        width = 8 if "64" in kind else 4
        same = regions and regions[-1].kind == kind
        if same and first is not None:      # a slip in alignment starts a new array
            same = (first - (regions[-1].first_value or 0)) % width == 0
        if same:
            r = regions[-1]
            # size-weighted running entropy/printable as the region grows
            tot = r.size + size
            r.entropy = round((r.entropy * r.size + ent * size) / tot, 3)
            r.printable = round((r.printable * r.size + printable * size) / tot, 3)
            r.size = tot
        else:
            regions.append(Region(off, size, kind, round(ent, 3), round(printable, 3),
                                  first))

    entropy_profile = _resample([w[2] for w in wins], 32)

    stride = None
    notes: list = []
    if detect_stride and n:
        try:
            from vizbin import infer
            stride, why = infer.select_stride(data)
            if stride:
                notes.append(f"record stride {stride}: {why}")
        except Exception:  # stride detection is a bonus; never fail the profile
            stride = None
    if len(regions) > 1:
        kinds = sorted({r.kind for r in regions})
        notes.append(f"heterogeneous: {len(regions)} regions ({', '.join(kinds)})")

    return Profile(
        source=source, size=n, entropy=round(entropy, 3),
        distinct_bytes=len(hist), printable_ratio=round(_printable_frac(data), 4),
        byte_classes=byte_classes, head_hex=data[:16].hex(),
        record_stride=stride, regions=regions,
        entropy_profile=entropy_profile, notes=notes,
    )


# ---------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------

def to_dict(p: Profile) -> dict:
    d = asdict(p)
    d["regions"] = [asdict(r) for r in p.regions]
    return d


def to_json(p: Profile) -> str:
    import json
    return json.dumps(to_dict(p))  # one line -> JSONL-friendly for corpora


def _first_value(r: Region) -> str:
    return "" if r.first_value is None else f"   first value at 0x{r.first_value:x}"


def format_report(p: Profile) -> str:
    lines = [f"{p.source}:  {p.size} bytes"]
    lines.append(f"  entropy {p.entropy:.2f} bits/byte   printable {p.printable_ratio * 100:.0f}%"
                 f"   distinct {p.distinct_bytes}/256   head {p.head_hex[:16]}")
    cls = "  ".join(f"{name} {frac * 100:.0f}%"
                    for name, frac in p.byte_classes.items() if frac >= 0.01)
    lines.append(f"  byte-classes: {cls}")
    if p.record_stride:
        lines.append(f"  record stride: {p.record_stride}  (try: vizbin infer {p.source})")
    if len(p.regions) > 1:
        lines.append(f"  regions ({len(p.regions)}):")
        for r in p.regions:
            lines.append(f"    0x{r.offset:08x}  {r.size:>8}  {r.kind:<10} "
                         f"entropy {r.entropy:.2f}{_first_value(r)}")
    else:
        r = p.regions[0] if p.regions else None
        if r:
            lines.append(f"  uniform: {r.kind} (entropy {r.entropy:.2f}){_first_value(r)}")
    return "\n".join(lines)
