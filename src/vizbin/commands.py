"""Command implementations. The CLI in :mod:`vizbin.cli` is a thin wrapper."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys

from vizbin import bmp, checksums, gif, layout, png, projections, protobuf, streams
from vizbin.canvas import ContactStyle, Raster, contact_sheet, to_ansi_halfblocks, to_svg


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def load_region(path: str, offset: int = 0, length: int | None = None) -> bytes:
    """Read bytes from ``path``, optionally windowed by ``offset``/``length``."""
    with open(path, "rb") as fh:
        if offset:
            fh.seek(offset)
        return fh.read() if length is None else fh.read(length)


def _mode_opts(args) -> dict:
    return {
        "phase": getattr(args, "phase", 0) or 0,
        "window": getattr(args, "window", 256) or 256,
        "k": getattr(args, "k", 1) or 1,
        "plane": getattr(args, "plane", 7) if getattr(args, "plane", None) is not None else 7,
        "scale": getattr(args, "scale", 1) or 1,
        "colorize": not getattr(args, "mono_text", False),
    }


def out_name(src: str, *, width=None, mode=None, phase=None, kind=None,
             ext="bmp", suffix=None) -> str:
    stem = os.path.splitext(os.path.basename(src))[0]
    parts = [stem]
    if kind:
        parts.append(kind)
    if width is not None:
        parts.append(f"w{width}")
    if mode:
        parts.append(mode.replace("-", ""))
    if phase:
        parts.append(f"phase{phase}")
    if suffix:
        parts.append(suffix)
    return ".".join(parts) + "." + ext


def _resolve_output(args, default: str) -> str:
    out = getattr(args, "output", None)
    if out:
        return out
    outdir = getattr(args, "outdir", None)
    if outdir:
        os.makedirs(outdir, exist_ok=True)
        return os.path.join(outdir, default)
    return default


def _default_width(mode: str, data: bytes, phase: int) -> int:
    p = projections.pixel_count(mode, len(data), phase=phase)
    return layout.square_width(p)


# ---------------------------------------------------------------------------
# render
# ---------------------------------------------------------------------------

def _term_dims() -> tuple[int, int]:
    """Terminal size in *pixels* for half-block rendering: full columns wide,
    two pixels per text row (leaving a line for the status)."""
    try:
        cols, rows = os.get_terminal_size()
    except OSError:
        cols, rows = 80, 24
    return max(1, cols), max(2, (rows - 1) * 2)


def _want_truecolor(args) -> bool:
    """Decide whether `--term` should emit 24-bit or 256-colour SGR.

    `--color truecolor|256` forces it; `auto` (default) trusts `COLORTERM`,
    the de-facto truecolor advertisement. Terminals that lack 24-bit colour
    (macOS Terminal.app; kitty/others when COLORTERM isn't exported) don't set
    it, and there the 24-bit form misrenders (background never sets, stray
    colour bytes turn on blink) -- so we fall back to the 256-colour palette,
    which those terminals do support.
    """
    choice = getattr(args, "color", "auto")
    if choice == "truecolor":
        return True
    if choice == "256":
        return False
    return os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")


def _write_image(path: str, raster: Raster) -> None:
    """Write a raster as SVG (path ends .svg), PNG (.png) or BMP (anything else)."""
    low = path.lower()
    if low.endswith(".svg"):
        with open(path, "w") as fh:
            fh.write(to_svg(raster))
    elif low.endswith(".png"):
        png.write_rgb_png(path, bytes(raster.rgb), raster.width, raster.height)
    else:
        bmp.write_rgb_bmp(path, bytes(raster.rgb), raster.width, raster.height)


def _emit_render(args, data: bytes, raster: Raster, label: str,
                 default_name: str, want_hint: bool = True) -> int:
    """Output a rendered raster: to the terminal (--term) or an image file."""
    if getattr(args, "term", False):
        shown = raster.fit(*_term_dims())
        sys.stdout.write(to_ansi_halfblocks(shown, truecolor=_want_truecolor(args)))
        print(f"{args.input}: {len(data)} bytes -> {raster.width}x{raster.height} "
              f"[{label}] -> terminal ({shown.width}x{shown.height})")
    else:
        out = _resolve_output(args, default_name)
        # --format svg/png (or the output's extension) picks the format; BMP otherwise.
        fmt = getattr(args, "format", None)
        if fmt in ("svg", "png") and not out.lower().endswith("." + fmt):
            out = out.rsplit(".", 1)[0] + "." + fmt
        _write_image(out, raster)
        print(f"{args.input}: {len(data)} bytes -> {raster.width}x{raster.height} "
              f"[{label}] -> {out}")
    if want_hint and not getattr(args, "no_hints", False):
        advice = _text_advice(data)
        if advice:
            print(f"  hint: {advice}")
    return 0


def _render_pipeline(args, data: bytes, opts: dict, spec: str,
                     paint: str | None = None) -> int:
    names = [m.strip() for m in spec.split(",") if m.strip()]
    width = args.width or layout.square_width(len(data))
    try:
        raster = projections.render_pipeline(names, data, width, paint=paint, **opts)
    except (ValueError, KeyError) as e:
        print(e.args[0] if e.args else str(e), file=sys.stderr)
        return 1
    suffix = "-".join(n.replace("-", "") for n in names)
    if paint:
        suffix += f".{paint}"
    default = out_name(args.input, width=width, mode="pipe", suffix=suffix)
    label = "pipe " + ">".join(names) + (f" +{paint}" if paint else "")
    return _emit_render(args, data, raster, label, default)


def _render_channels(args, data: bytes, opts: dict, spec: str) -> int:
    names = [n.strip() for n in spec.split(",") if n.strip()]
    width = args.width or layout.square_width(len(data))
    try:
        raster = projections.render_channels(names, data, width, **opts)
    except (ValueError, KeyError) as e:
        print(e.args[0] if e.args else str(e), file=sys.stderr)
        return 1
    default = out_name(args.input, width=width, mode="rgb",
                       suffix="-".join(n.replace("-", "") for n in names))
    return _emit_render(args, data, raster, "rgb " + "/".join(names), default)


def _apply_find(args) -> int:
    """Resolve --find / --find-hex into args.offset/args.length: locate the
    pattern and centre a window (of --length bytes, default 8192) on it.
    Returns 0, or 1 (and prints to stderr) if the pattern isn't found."""
    pat = None
    if getattr(args, "find", None) is not None:
        pat = args.find.encode("utf-8", "surrogateescape")
        shown = repr(args.find)
    elif getattr(args, "find_hex", None) is not None:
        try:
            pat = bytes.fromhex(args.find_hex.replace(" ", ""))
        except ValueError:
            print(f"--find-hex: not valid hex: {args.find_hex!r}", file=sys.stderr)
            return 1
        shown = f"hex {args.find_hex}"
    if pat is None:
        return 0
    with open(args.input, "rb") as fh:
        blob = fh.read()
    idx = blob.find(pat, args.offset or 0)
    if idx < 0:
        print(f"{args.input}: pattern not found ({shown})", file=sys.stderr)
        return 1
    window = args.length or 8192
    start = max(0, idx + len(pat) // 2 - window // 2)
    start = min(start, max(0, len(blob) - window))
    args.offset = start
    args.length = window
    print(f"{args.input}: found {shown} at 0x{idx:x} ({idx}); "
          f"window [0x{start:x}, +{window}]")
    return 0


def find_all(blob: bytes, pat: bytes) -> list[int]:
    """Every offset where ``pat`` starts in ``blob``, overlapping matches included."""
    hits, i = [], blob.find(pat)
    while i >= 0:
        hits.append(i)
        i = blob.find(pat, i + 1)
    return hits


def cmd_find(args) -> int:
    pats = []
    for p in args.patterns:
        if args.hex:
            try:
                pats.append((bytes.fromhex(p.replace(" ", "")), f"hex {p}"))
            except ValueError:
                print(f"not valid hex: {p!r}", file=sys.stderr)
                return 1
        else:
            pats.append((p.encode("utf-8", "surrogateescape"), repr(p)))
    if any(not pat for pat, _ in pats):
        print("empty pattern", file=sys.stderr)
        return 1
    with open(args.input, "rb") as fh:
        blob = fh.read()
    found_any = False
    pad = max(len(shown) for _, shown in pats)
    for pat, shown in pats:
        hits = find_all(blob, pat)
        found_any = found_any or bool(hits)
        listed = hits if args.max <= 0 else hits[:args.max]
        more = f" ... (+{len(hits) - len(listed)} more)" if len(listed) < len(hits) else ""
        offs = " ".join(f"0x{h:x}" for h in listed) or "-"
        print(f"{shown:<{pad}}  x{len(hits):<3} {offs}{more}")
    return 0 if found_any else 1


def hex_rows(data: bytes, base: int = 0, width: int = 16) -> list[str]:
    """Classic hex-dump lines: offset, bytes (grouped by 8), printable-ASCII gloss."""
    lines = []
    for i in range(0, len(data), width):
        row = data[i:i + width]
        cells = [f"{b:02x}" for b in row] + ["  "] * (width - len(row))
        groups = [" ".join(cells[g:g + 8]) for g in range(0, width, 8)]
        gloss = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in row)
        lines.append(f"{base + i:08x}  {'  '.join(groups)}  |{gloss}|")
    return lines


def cmd_dump(args) -> int:
    size = os.path.getsize(args.input)
    if not 0 <= args.offset < size:
        print(f"offset 0x{args.offset:x} is past the end of the file ({size} bytes)",
              file=sys.stderr)
        return 1
    if args.width <= 0 or (args.length is not None and args.length <= 0):
        print("--width and --length must be positive", file=sys.stderr)
        return 1
    length = args.length if args.length is not None else (None if args.output else 256)
    data = load_region(args.input, args.offset, length)
    if args.output:
        with open(args.output, "wb") as fh:
            fh.write(data)
        print(f"wrote {len(data)} bytes (0x{args.offset:x}..0x{args.offset + len(data):x}) "
              f"to {args.output}")
        return 0
    print("\n".join(hex_rows(data, args.offset, args.width)))
    end = args.offset + len(data)
    if end < size and args.length is None:
        print(f"... {size - end} more bytes (--length to see more)")
    return 0


def cmd_chunks(args) -> int:
    from vizbin import chunks
    with open(args.input, "rb") as fh:
        data = fh.read()
    if not 0 <= args.offset < len(data):
        print(f"offset 0x{args.offset:x} is past the end of the file ({len(data)} bytes)",
              file=sys.stderr)
        return 1
    want = [lay for lay in chunks.layouts()
            if (args.order is None or lay.order == args.order)
            and (args.tag_len is None or lay.tag_len == args.tag_len)
            and (args.len_type is None
                 or (f"u{lay.width * 8}{lay.endian}" == args.len_type))
            and (args.align is None or lay.align == args.align)
            and (args.trailer is None or lay.trailer == args.trailer)]
    kaitai = args.format == "kaitai"
    depth = args.depth if args.depth is not None else (64 if kaitai else chunks.MAX_DEPTH)
    found = chunks.best(data, args.offset, want, depth=max(0, depth))
    if found is None:
        print(f"0x{args.offset:x}: no chunk chain starts here "
              f"({len(want)} layouts tried)", file=sys.stderr if kaitai else sys.stdout)
        return 1
    lay, got, why = found
    if kaitai:
        from vizbin import chunkksy
        meta_id = os.path.splitext(os.path.basename(args.input))[0] or "chunks"
        try:
            print(chunkksy.to_kaitai(data, args.offset, lay, got, meta_id), end="")
        except ValueError as e:
            print(f"{args.input}: {e}", file=sys.stderr)
            return 1
        if not why.startswith("reached the end"):
            print(f"chain ends early: {why}", file=sys.stderr)
        if chunks.count(got) == 1:
            print("a single chunk proves little: almost any bytes fit some layout once",
                  file=sys.stderr)
        return 0
    total = chunks.count(got)
    nested = total - len(got)
    print(f"0x{args.offset:x}: {len(got)} chunk{'s' if len(got) != 1 else ''}"
          + (f", {nested} more nested inside" if nested else "")
          + f" ({lay.describe()})")
    flat = chunks.flatten(got)
    shown = flat if args.max <= 0 else flat[:args.max]
    rows = []
    for idx, depth, c in shown:
        tag = "  " * depth + repr(c.tag)
        if c.form:
            tag += f" form {c.form!r}"
        rows.append([idx, f"0x{c.offset:x}", tag, str(c.length),
                     f"0x{c.payload:x}", f"0x{c.end:x}"])
    heads = ["#", "offset", "tag", "length", "payload", "next"]
    widths = [max(len(r[k]) for r in [heads] + rows) for k in range(len(heads))]
    for j, r in enumerate([heads] + rows):
        print("  " + "  ".join(c.ljust(w) if k != 3 or j == 0 else c.rjust(w)
                               for k, (c, w) in enumerate(zip(r, widths, strict=True))).rstrip())
        if j == 0:
            print("  " + "  ".join("-" * w for w in widths))
    if len(shown) < len(flat):
        print(f"  ... {len(flat) - len(shown)} more (--max 0 lists all)")
    print(f"  chain ends: {why}")
    if len(got) == 1 and not got[0].children:
        kids, kwhy, form = chunks.inside(data, got[0], lay)
        if kids:
            print(f"  inside it{f' (after form {form!r})' if form else ''}: "
                  f"{len(kids)} chunk{'s' if len(kids) != 1 else ''}, then {kwhy}")
        else:
            print("  (a single chunk proves little: almost any bytes fit some layout once)")
    return 0


def _search_streams(args) -> int:
    if args.output:
        print("-o needs --offset: say which stream to write", file=sys.stderr)
        return 2
    data = load_region(args.input)
    hits = streams.search(data, raw=args.format in ("auto", "raw"))
    if args.format != "auto":
        hits = [h for h in hits if h.kind == args.format]
    if not hits:
        print("no deflate streams found")
        return 1
    print(f"{len(hits)} stream{'s' if len(hits) != 1 else ''}")
    print(f"  {'offset':>10}  {'end':>10}  kind  {'in':>9}  {'out':>9}  starts with")
    for h in hits:
        gloss = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in h.head[:24])
        print(f"  {h.offset:#10x}  {h.end:#10x}  {h.kind}  {h.consumed:>9}  {h.out_size:>9}  |{gloss}|")
    if any(h.kind == "raw" for h in hits):
        print("raw streams carry no checksum: treat those as leads, not proof")
    best = max(hits, key=lambda h: h.out_size)
    fmt = " --format raw" if best.kind == "raw" else ""
    print(f"next: vizbin inflate {args.input} --offset {best.offset:#x}{fmt} -o out.bin")
    return 0


def cmd_inflate(args) -> int:
    if args.offset is None:
        return _search_streams(args)
    size = os.path.getsize(args.input)
    if not 0 <= args.offset < size:
        print(f"offset 0x{args.offset:x} is past the end of the file ({size} bytes)",
              file=sys.stderr)
        return 1
    data = load_region(args.input, args.offset)
    res = streams.inflate(data, args.format)
    for line in streams.describe(args.offset, res):
        print(line)
    if not res.output:
        return 0 if res.ok else 1
    head = res.output[:32]
    gloss = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in head)
    print("  out    " + " ".join(f"{b:02x}" for b in head) + f"  |{gloss}|")
    if args.output:
        with open(args.output, "wb") as fh:
            fh.write(res.output)
        print(f"  wrote {len(res.output)} bytes to {args.output}")
    return 0 if res.ok else 1


def cmd_filetype(args) -> int:
    from vizbin import filetype
    known = False
    for i, path in enumerate(args.input):
        data = load_region(path, args.offset, args.length)
        if not data:
            print(f"{path}: nothing to read at 0x{args.offset:x}", file=sys.stderr)
            continue
        whole = args.offset == 0 and args.length is None
        rep = filetype.identify(data, not args.no_file, path if whole else None)
        known = known or bool(rep.findings)
        if args.json:
            print(json.dumps(filetype.to_json(rep, path, args.offset)))
            continue
        if i:
            print()
        for line in filetype.describe(rep, path, args.offset):
            print(line)
    return 0 if known else 1


def cmd_protobuf(args) -> int:
    size = os.path.getsize(args.input)
    if not 0 <= args.offset < size:
        print(f"offset 0x{args.offset:x} is past the end of the file ({size} bytes)",
              file=sys.stderr)
        return 1
    res = protobuf.read(load_region(args.input, args.offset, args.length))
    if not res.fields:
        print(f"no protobuf at 0x{args.offset:x}: {res.why}", file=sys.stderr)
        return 1
    if args.field and not protobuf.select(res.rows, args.field):
        print(f"no field {args.field} here (run without --field to list them)", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(protobuf.to_json(res, args.offset, args.field)))
    else:
        for line in protobuf.describe(res, args.offset, args.field, args.max):
            print(line)
    return 1 if res.why and args.length is not None else 0


def _parse_range(text: str) -> tuple[int, int]:
    start, sep, end = text.partition(":")
    if not sep:
        raise ValueError(f"--range wants START:END, got {text!r}")
    return int(start, 0), int(end, 0)


def cmd_checksum(args) -> int:
    if args.list:
        for name, (width, _) in checksums.ALGOS.items():
            print(f"{name:<14} {width * 8}-bit")
        return 0
    if args.input is None or args.at is None:
        print("checksum needs a file and --at OFFSET (or --list on its own)", file=sys.stderr)
        return 1
    with open(args.input, "rb") as fh:
        blob = fh.read()
    at = args.at + len(blob) if args.at < 0 else args.at
    if not 0 <= at < len(blob):
        print(f"--at 0x{args.at:x} is outside the file ({len(blob)} bytes)", file=sys.stderr)
        return 1
    algos = None
    if args.algo:
        algos = [a.strip() for a in args.algo.split(",") if a.strip()]
        bad = [a for a in algos if a not in checksums.ALGOS]
        if bad:
            print(f"unknown algorithm(s): {', '.join(bad)} "
                  f"(choose from {', '.join(checksums.ALGOS)})", file=sys.stderr)
            return 1
    try:
        extra = [_parse_range(r) for r in args.ranges]
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    hits, tried = checksums.test(blob, at, algos, extra)
    for line in checksums.describe(blob, at, hits, tried):
        print(line)
    return 0 if hits else 1


def cmd_render(args) -> int:
    if _apply_find(args):
        return 1
    data = load_region(args.input, args.offset, args.length)
    opts = _mode_opts(args)
    paint = getattr(args, "paint", None)

    if getattr(args, "rgb", None):
        return _render_channels(args, data, opts, args.rgb)

    if getattr(args, "transform", None):
        return _render_pipeline(args, data, opts, args.transform, paint)

    mode = projections.resolve(args.mode)
    if paint:  # -m <mode> --paint <colorizer>: mode's transform, repainted
        return _render_pipeline(args, data, opts, mode, paint)
    width = args.width or _default_width(mode, data, opts["phase"])

    raster = projections.render(mode, data, width, **opts)
    phase = opts["phase"] if mode == "raw-rgb" else None
    default = out_name(args.input, width=width, mode=mode, phase=phase)
    return _emit_render(args, data, raster, mode, default, want_hint=(mode != "text"))


# ---------------------------------------------------------------------------
# sweep
# ---------------------------------------------------------------------------

def cmd_sweep(args) -> int:
    mode = projections.resolve(args.mode)
    data = load_region(args.input, args.offset, args.length)
    opts = _mode_opts(args)
    p = projections.pixel_count(mode, len(data), phase=opts["phase"])
    widths = layout.parse_widths(args.widths, n_pixels=p)
    if not widths:
        print("no valid widths to render", file=sys.stderr)
        return 1

    phase = opts["phase"] if mode == "raw-rgb" else None
    for w in widths:
        raster = projections.render(mode, data, w, **opts)
        default = out_name(args.input, width=w, mode=mode, phase=phase)
        out = _resolve_output(args, default) if args.output else (
            os.path.join(args.outdir, default) if args.outdir else default)
        if args.outdir:
            os.makedirs(args.outdir, exist_ok=True)
        _write_image(out, raster)
        print(f"  w{w:<6} {raster.width}x{raster.height} -> {out}")
    print(f"{args.input}: {len(widths)} widths [{mode}]")
    return 0


# ---------------------------------------------------------------------------
# contact
# ---------------------------------------------------------------------------

def cmd_contact(args) -> int:
    data = load_region(args.input, args.offset, args.length)
    opts = _mode_opts(args)
    tiles: list[tuple[str, Raster]] = []

    if args.modes:
        modes = [projections.resolve(m) for m in args.modes.split(",") if m.strip()]
        width = args.width or _default_width("gray", data, 0)
        for m in modes:
            r = projections.render(m, data, width, **opts)
            tiles.append((f"{m} w{width}", r))
        vary, base_mode = "modes", "multi"
    elif args.phases:
        phases = [int(p) for p in args.phases.split(",") if p.strip() != ""]
        width = args.width or _default_width("raw-rgb", data, 0)
        for ph in phases:
            o = dict(opts, phase=ph)
            r = projections.render("raw-rgb", data, width, **o)
            tiles.append((f"rawrgb phase{ph}", r))
        vary, base_mode = "phases", "rawrgb"
    else:
        mode = projections.resolve(args.mode)
        p = projections.pixel_count(mode, len(data), phase=opts["phase"])
        widths = layout.parse_widths(args.widths, n_pixels=p)
        for w in widths:
            r = projections.render(mode, data, w, **opts)
            tiles.append((f"w{w} {mode}", r))
        vary, base_mode = "widths", mode

    if not tiles:
        print("nothing to put on the contact sheet", file=sys.stderr)
        return 1

    style = ContactStyle(cell=(args.cell, args.cell), cols=args.cols)
    sheet = contact_sheet(tiles, style)
    default = out_name(args.input, kind="contact", mode=base_mode, suffix=vary)
    out = _resolve_output(args, default)
    _write_image(out, sheet)  # BMP, or PNG/SVG by -o extension
    print(f"{args.input}: contact sheet {len(tiles)} tiles "
          f"({sheet.width}x{sheet.height}) -> {out}")
    return 0


# ---------------------------------------------------------------------------
# animate
# ---------------------------------------------------------------------------

def _animation_widths(args, n_pixels: int) -> list[int]:
    if args.widths:
        return layout.parse_widths(args.widths, n_pixels=n_pixels)
    start, stop, step = args.frm, args.to, max(1, args.step)
    return list(range(start, stop + 1, step))


def cmd_animate(args) -> int:
    mode = projections.resolve(args.mode)
    data = load_region(args.input, args.offset, args.length)
    opts = _mode_opts(args)
    p = projections.pixel_count(mode, len(data), phase=opts["phase"])
    widths = _animation_widths(args, p)
    if not widths:
        print("no widths for animation", file=sys.stderr)
        return 1

    frames: list[Raster] = []
    for w in widths:
        r = projections.render(mode, data, w, **opts)
        if args.max_size:
            r = r.fit(args.max_size, args.max_size)
        frames.append(r)

    delay_cs = max(1, round(100 / max(1, args.fps)))

    if args.format == "mp4":
        return _animate_mp4(args, frames, delay_cs)

    default = out_name(args.input, kind="anim", mode=mode, ext="gif",
                       suffix=f"{widths[0]}-{widths[-1]}")
    out = _resolve_output(args, default)
    gif.write_gif(out, frames, delay_cs=delay_cs, loop=0)
    print(f"{args.input}: {len(frames)} frames [{mode}] -> {out}")
    return 0


def _animate_mp4(args, frames: list[Raster], delay_cs: int) -> int:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("mp4 output requires ffmpeg on PATH (or use --format gif)",
              file=sys.stderr)
        return 1
    cw = max(f.width for f in frames)
    ch = max(f.height for f in frames)
    tmp = os.path.abspath(f".vizbin_frames_{os.getpid()}")
    os.makedirs(tmp, exist_ok=True)
    try:
        for i, fr in enumerate(frames):
            canvas = Raster(cw, ch, fill=(0, 0, 0))
            canvas.blit(fr, 0, 0)
            bmp.write_rgb_bmp(os.path.join(tmp, f"f{i:05d}.bmp"),
                              bytes(canvas.rgb), cw, ch)
        default = out_name(args.input, kind="anim", mode=args.mode, ext="mp4")
        out = _resolve_output(args, default)
        fps = max(1, args.fps)
        subprocess.run(
            [ffmpeg, "-y", "-framerate", str(fps),
             "-i", os.path.join(tmp, "f%05d.bmp"),
             "-pix_fmt", "yuv420p", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
             out],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        print(f"{args.input}: {len(frames)} frames [{args.mode}] -> {out}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# suggest
# ---------------------------------------------------------------------------

def _text_advice(data: bytes) -> str | None:
    """Advise the ``text`` mode when the data looks substantially printable.

    Advisory only -- vizbin never switches mode on its own; the user picks the
    hypothesis. Returns a one-line hint, or ``None`` when text mode is unlikely
    to help.
    """
    tr = projections.text_ratio(data)
    pct = round(tr * 100)
    if tr >= 0.90:
        return (f"~{pct}% of bytes are printable/whitespace -- this looks like "
                f"text; try  -m text")
    if tr >= 0.65:
        return (f"~{pct}% of bytes are printable/whitespace -- mixed text/binary; "
                f"-m text may surface the strings in place")
    return None


def _longest_run(buf: bytes) -> int:
    """Length of the longest run of printable glyphs (0x20..0x7E) in ``buf``."""
    longest = cur = 0
    for x in buf:
        if 0x20 <= x <= 0x7E:
            cur += 1
            if cur > longest:
                longest = cur
        else:
            cur = 0
    return longest


def _ascii_hint(path: str, offset: int, radius: int = 16,
                min_run: int = 6) -> str | None:
    """A 'psst, these look like text' hint for the bytes around ``offset``.

    Advisory only. Fires on either signal: the window is mostly printable
    (fraction >= 0.75, "this region is text"), OR it contains a printable run of
    at least ``min_run`` glyphs ("a string is hiding in here" -- like ``strings
    -n``, catching magic numbers/filenames embedded in binary/padding). The
    window is rendered as the string it spells, non-printables as ``.``. Returns
    ``None`` otherwise.
    """
    start = max(0, offset - radius)
    buf = load_region(path, start, 2 * radius + 1)
    if not buf:
        return None
    printable = sum(1 for x in buf if 0x20 <= x <= 0x7E or x in (0x09, 0x0A, 0x0D))
    if printable / len(buf) < 0.75 and _longest_run(buf) < min_run:
        return None
    rendered = "".join(chr(x) if 0x20 <= x <= 0x7E else "." for x in buf)
    return f'psst: bytes [{start}-{start + len(buf) - 1}] look like text: "{rendered}"'


def cmd_suggest(args) -> int:
    data = load_region(args.input, args.offset, args.length)
    suggestions = layout.suggest(data, top=args.top)
    if args.verbose:
        print("Width  Family     Score   Why")
        print("-----  ---------  ------  " + "-" * 40)
        for s in suggestions:
            print(f"{s.width:<5}  {s.family:<9}  {s.score:0.2f}    {s.why}")
    else:
        print(f"Suggested widths for {args.input}:")
        for s in suggestions:
            print(f"  {s.width:<7} {s.family}")
    if not getattr(args, "no_hints", False):
        advice = _text_advice(data)
        if advice:
            print(f"\nhint: {advice}")
    return 0


# ---------------------------------------------------------------------------
# inspect
# ---------------------------------------------------------------------------

# Class-index -> name (matches projections._byte_class ordering) and the small
# set of control mnemonics text mode is willing to name; everything else prints
# as its 0xHH literal.
_CLASS_NAMES = {0: "nul", 1: "0xff", 2: "whitespace", 3: "ascii",
                4: "control", 5: "high-bit"}
_CTRL_NAMES = {0x00: "NUL", 0x09: "TAB", 0x0A: "LF", 0x0D: "CR", 0x7F: "DEL"}


def _shannon_bits(window: list[int]) -> float:
    """Shannon entropy in bits of a byte window (matches the entropy transform)."""
    n = len(window)
    if n == 0:
        return 0.0
    counts: dict[int, int] = {}
    for b in window:
        counts[b] = counts.get(b, 0) + 1
    return math.log2(n) - sum(c * math.log2(c) for c in counts.values()) / n


def _ascii_gloss(vals: list[int]) -> str:
    """A ' -> "sta"' suffix when every byte is printable ASCII, else ''.

    Turns a run of hex bytes into the string they'd spell -- the 'psst, those
    RGB values are hex for "sta"' reveal, shown inline where we already have the
    bytes in hand.
    """
    if vals and all(0x20 <= v <= 0x7E for v in vals):
        return f' -> "{"".join(chr(v) for v in vals)}"'
    return ""


def _mode_readout(mode: str, path: str, offset: int, base: int, opts: dict) -> str | None:
    """Describe byte ``offset`` in ``mode``'s own terms, matching the renderer.

    Offsets are absolute file positions; ``base`` is where the render started, so
    the projection index is ``j = offset - base`` and predecessors/windows are
    computed region-relative (the 0x00 lead-in padding at ``j < k`` etc. matches
    what the builder actually drew). Reads only a bounded window around ``offset``,
    so it stays a cheap point query. Returns ``None`` when the mode has no readout.
    """
    j = offset - base
    if j < 0:
        return None
    k = max(1, int(opts.get("k", 1)))
    window = max(2, int(opts.get("window", 256)))
    plane = max(0, min(7, int(opts.get("plane", 7))))
    phase = int(opts.get("phase", 0)) % 3

    if mode == "entropy":
        back = window
    elif mode == "xor":
        back = k
    elif mode == "delta":
        back = 1
    elif mode == "raw-rgb":
        back = 2
    elif mode in ("s16le", "s16be"):
        back = 1
    else:
        back = 0
    fwd = 2 if mode == "raw-rgb" else 1 if mode in ("s16le", "s16be") else 0

    start = max(0, offset - back)
    buf = load_region(path, start, (offset - start) + fwd + 1)

    def at(a: int) -> int | None:
        i = a - start
        return buf[i] if 0 <= i < len(buf) else None

    b = at(offset)
    if b is None:
        return "(offset beyond data)"

    def hd(v: int) -> str:
        return f"0x{v:02x} ({v})"

    if mode == "gray":
        return f"byte {hd(b)} -> gray {b}"
    if mode == "byteclass":
        return f"byte {hd(b)} -> class '{_CLASS_NAMES[projections._byte_class(b)]}'"
    if mode == "nibble":
        return f"byte {hd(b)} -> hi 0x{b >> 4:x}, lo 0x{b & 0x0F:x}"
    if mode == "text":
        if 0x20 <= b <= 0x7E:
            ch = f"'{chr(b)}'"
        elif b in _CTRL_NAMES:
            ch = _CTRL_NAMES[b]
        else:
            ch = f"0x{b:02x}"
        return f"byte {hd(b)} = {ch}"
    if mode == "bitplane":
        return f"byte {hd(b)} -> bit[{plane}] = {(b >> plane) & 1}"
    if mode == "delta":
        if j == 0:
            return f"byte {hd(b)}, prev 0x00 (pad) -> |delta| {b}"
        pb = at(offset - 1)
        assert pb is not None  # j > 0 => predecessor is inside the read window
        return f"byte {hd(b)}, prev@{offset - 1} {hd(pb)} -> |delta| {abs(b - pb)}"
    if mode == "xor":
        if j < k:
            return f"byte {hd(b)} XOR 0x00 (pad) = {hd(b)}"
        ob = at(offset - k)
        assert ob is not None  # j >= k => operand is inside the read window
        return f"byte {hd(b)} XOR @{offset - k} {hd(ob)} = {hd(b ^ ob)}"
    if mode == "entropy":
        total = min(j + 1, window)
        lo = offset - total + 1
        wb = list(buf[lo - start:offset - start + 1])  # the `total` window bytes
        return (f"entropy {_shannon_bits(wb):.2f} bits over "
                f"{total}-byte window [{lo}-{offset}]")
    if mode == "raw-rgb":
        rel = j - phase
        if rel < 0:
            return f"in the phase-{phase} lead-in (before the first pixel)"
        p = rel // 3
        ro = base + phase + 3 * p
        r, g, bl = at(ro), at(ro + 1), at(ro + 2)
        if r is None or g is None or bl is None:
            return f"in the trailing bytes (incomplete pixel {p})"
        return (f"pixel {p} -> R@{ro}=0x{r:02x} G@{ro + 1}=0x{g:02x} "
                f"B@{ro + 2}=0x{bl:02x}" + _ascii_gloss([r, g, bl]))
    if mode in ("s16le", "s16be"):
        p = j // 2
        so = base + 2 * p
        lo_b, hi_b = at(so), at(so + 1)
        if lo_b is None or hi_b is None:
            return f"in the trailing byte (incomplete sample {p})"
        if mode == "s16be":
            lo_b, hi_b = hi_b, lo_b
        v = (hi_b << 8 | lo_b) - (0x10000 if hi_b & 0x80 else 0)
        return f"sample {p} @{so} = {v} -> gray {hi_b ^ 0x80}"
    return None


def _transform_value_at(tname: str, path: str, offset: int, base: int,
                        opts: dict) -> int | None:
    """The output byte of a single transform at ``offset`` (region-relative to
    ``base``), computed over a bounded window so it matches the rendered value."""
    tkey = projections._resolve_transform_name(tname)  # ValueError/KeyError on bad
    k = max(1, int(opts.get("k", 1)))
    window = max(2, int(opts.get("window", 256)))
    back = {"xor": k, "entropy": window, "delta": 1}.get(tkey, 0)
    start = max(base, offset - back)
    buf = load_region(path, start, (offset - start) + 1)
    li = offset - start
    if li < 0 or li >= len(buf):
        return None
    return projections.TRANSFORMS[tkey](bytes(buf), opts)[li]


def _rgb_readout(names: list[str], path: str, offset: int, base: int,
                 opts: dict) -> str | None:
    """`R(entropy)=0x.. G(delta)=0x.. B(xor)=0x..` for a `--rgb` composition."""
    labels = ("R", "G", "B")
    parts = []
    for i, n in enumerate(names[:3]):
        try:
            v = _transform_value_at(n, path, offset, base, opts)
        except (ValueError, KeyError):
            return None
        if v is None:
            return None
        parts.append(f"{labels[i]}({n})=0x{v:02x} ({v})")
    return "  ".join(parts)


def _inspect_rgb(args) -> int:
    """Inspect a `--rgb` channel composition: geometry (1:1) + per-channel values."""
    names = [n.strip() for n in args.rgb.split(",") if n.strip()]
    omap = layout.OffsetMap(width=args.width, bpp=1, base=args.base)
    tag = "/".join(names)
    if args.offset is not None:
        off = args.offset
        r = omap.offset_to_pixel(off)
        if "error" in r:
            print(r["error"], file=sys.stderr)
            return 1
        print(f"offset 0x{off:x} ({off}) [rgb {tag}, w={args.width}]")
        print(f"  -> pixel {r['pixel']} at x={r['x']}, y={r['y']}")
    elif args.x is not None and args.y is not None:
        off = omap.pixel_to_offset(args.x, args.y)["offset"]
        print(f"pixel x={args.x}, y={args.y} [rgb {tag}, w={args.width}]")
        print(f"  -> byte offset {off} (0x{off:x})")
    else:
        print("give either --offset, or both --x and --y", file=sys.stderr)
        return 1
    if args.input:
        readout = _rgb_readout(names, args.input, off, args.base, _mode_opts(args))
        if readout:
            print(f"  -> {readout}")
    return 0


def _maybe_ascii_hint(args, modes: list[str], offset: int) -> None:
    """Print the 'psst, looks like text' hint unless suppressed or redundant."""
    if (getattr(args, "input", None) and not getattr(args, "no_hints", False)
            and "text" not in modes):
        hint = _ascii_hint(args.input, offset,
                           min_run=max(1, getattr(args, "min_run", 6) or 6))
        if hint:
            print(f"  {hint}")


def _inspect_multi(modes: list[str], args) -> int:
    """Stack per-mode readouts for one coordinate under a shared header.

    Each mode is an independent *view* of the same offset, so a mode list is
    additive: ``inspect --modes raw-rgb,text`` shows both the RGB bytes and the
    character. With ``--x/--y`` each mode resolves its own byte (geometry differs
    per mode); with ``--offset`` they share the absolute offset.
    """
    if args.offset is not None:
        print(f"offset 0x{args.offset:x} ({args.offset}) [w={args.width}]")
    elif args.x is not None and args.y is not None:
        print(f"pixel x={args.x}, y={args.y} [w={args.width}]")
    else:
        print("give either --offset, or both --x and --y", file=sys.stderr)
        return 1

    opts = _mode_opts(args)
    pad = max(len(m) for m in modes)
    hint_off = args.offset
    for mode in modes:
        bpp = projections.bytes_per_pixel(mode)
        phase = (args.phase or 0) if mode == "raw-rgb" else 0
        cell = (8 * max(1, getattr(args, "scale", 1) or 1)
                if mode in projections.GLYPH_MODES else 1)
        omap = layout.OffsetMap(width=args.width, bpp=bpp, phase=phase,
                                base=args.base, cell=cell)
        if args.offset is not None:
            off = args.offset
            r = omap.offset_to_pixel(off)
            if "error" in r:
                print(f"  [{mode:<{pad}}] {r['error']}")
                continue
        else:
            off = omap.pixel_to_offset(args.x, args.y)["offset"]
        if hint_off is None:
            hint_off = off
        if args.input:
            line = _mode_readout(mode, args.input, off, args.base, opts) or "(no readout)"
        else:
            line = f"offset {off} (0x{off:x})"
        print(f"  [{mode:<{pad}}] {line}")
    if hint_off is not None:
        _maybe_ascii_hint(args, modes, hint_off)
    return 0


def _inspect_typed(args) -> int:
    """`inspect --as`: read the bytes at --offset as typed values (data-inspector view)."""
    from vizbin import typed
    if args.offset is None:
        print("--as needs --offset (the byte offset to read)", file=sys.stderr)
        return 1
    try:
        names = typed.parse_types(args.as_types)
    except ValueError as e:
        hint = ""
        if os.path.exists(args.as_types or ""):
            hint = " (if that is the input file, put it before --as)"
        print(f"{e}{hint}", file=sys.stderr)
        return 1
    endians = typed.parse_endian(args.endian)
    record = getattr(args, "record", False)
    stride = args.stride
    if record and stride is None:
        stride = typed.record_size(names)
    if stride is not None and (stride <= 0 or args.count <= 0):
        print("--stride and --count must be positive", file=sys.stderr)
        return 1
    size = os.path.getsize(args.input)
    if args.offset >= size:
        print(f"offset 0x{args.offset:x} is past the end of the file "
              f"({size} bytes)", file=sys.stderr)
        return 1
    # read only the bytes the readout can touch
    widest = max(typed.record_size(names) if record else
                 max(typed.size_of(n) for n in names), 32)
    span = (stride * (args.count - 1) if stride is not None else 0) + widest
    data = load_region(args.input, args.offset, span)
    if stride is not None:
        print(f"offset 0x{args.offset:x} ({args.offset}), stride {stride}, "
              f"up to {args.count} records")
        table = typed.record_table if record else typed.column_table
        lines = table(data, 0, stride, args.count, names, endians, base=args.offset,
                      hex_ints=args.hex)
    else:
        print(f"offset 0x{args.offset:x} ({args.offset})")
        lines = typed.inspect_at(data, 0, names, endians, hex_ints=args.hex)
    print("\n".join(lines))
    return 0


def cmd_inspect(args) -> int:
    if getattr(args, "as_types", None) is not None:
        if not args.input:
            if os.path.exists(args.as_types):
                print(f"--as took {args.as_types!r} as its type list; put the file "
                      "before --as (vizbin inspect FILE --offset N --as ...)",
                      file=sys.stderr)
            else:
                print("--as needs a source file", file=sys.stderr)
            return 1
        if args.width is not None:   # typed readout has no image geometry
            print("give either --as on its own, or -w without --as", file=sys.stderr)
            return 1
        return _inspect_typed(args)
    if args.width is None:
        print("inspect needs -w/--width (or --as for a typed readout)", file=sys.stderr)
        return 1
    if getattr(args, "rgb", None):
        return _inspect_rgb(args)

    raw_modes = getattr(args, "modes", None)
    if raw_modes:
        modes = [projections.resolve(m) for m in raw_modes.split(",") if m.strip()]
        if len(modes) > 1:
            return _inspect_multi(modes, args)
        if modes:
            args.mode = modes[0]  # single mode via --modes: use the detailed path

    mode = projections.resolve(args.mode)
    bpp = projections.bytes_per_pixel(mode)
    phase = (args.phase or 0) if mode == "raw-rgb" else 0
    # text mode is a grid of 8*scale-pixel cells; other modes are 1 px per cell.
    cell = (8 * max(1, getattr(args, "scale", 1) or 1)
            if mode in projections.GLYPH_MODES else 1)
    omap = layout.OffsetMap(width=args.width, bpp=bpp, phase=phase,
                            base=args.base, cell=cell)

    if args.offset is not None:
        r = omap.offset_to_pixel(args.offset)
        if "error" in r:
            print(r["error"], file=sys.stderr)
            return 1
        print(f"offset 0x{args.offset:x} ({args.offset}) [{mode}, w={args.width}]")
        if "px_x" in r:
            c = r["cell"]
            print(f"  -> cell col={r['x']}, row={r['y']} "
                  f"(pixels x=[{r['px_x']},{r['px_x'] + c}) "
                  f"y=[{r['px_y']},{r['px_y'] + c}))")
        else:
            chan = "" if r["channel"] is None else f", channel {r['channel']}"
            print(f"  -> pixel {r['pixel']} at x={r['x']}, y={r['y']}{chan}")
        if args.input:
            readout = _mode_readout(mode, args.input, args.offset, args.base, _mode_opts(args))
            if readout:
                print(f"  -> {readout}")
        _maybe_ascii_hint(args, [mode], args.offset)
        return 0

    if args.x is not None and args.y is not None:
        r = omap.pixel_to_offset(args.x, args.y)
        lo, hi = r["byte_range"]
        print(f"pixel x={args.x}, y={args.y} [{mode}, w={args.width}]")
        if cell > 1:
            print(f"  -> cell col={r['col']}, row={r['row']} = 1 byte at "
                  f"offset {r['offset']} (0x{r['offset']:x})")
        else:
            print(f"  -> byte offset {r['offset']} (0x{r['offset']:x})"
                  f", range [{lo}, {hi}) = {hi - lo} byte(s)")
        if args.input:
            readout = _mode_readout(mode, args.input, r["offset"], args.base, _mode_opts(args))
            if readout:
                print(f"  -> {readout}")
        _maybe_ascii_hint(args, [mode], r["offset"])
        return 0

    print("give either --offset, or both --x and --y", file=sys.stderr)
    return 1


# ---------------------------------------------------------------------------
# diff (structural / visual binary diff)
# ---------------------------------------------------------------------------

def cmd_diff(args) -> int:
    from vizbin import bindiff
    a = load_region(args.a, args.offset, args.length)
    b = load_region(args.b, args.offset, args.length)
    if args.chunks:
        from vizbin import chunkdiff
        if args.output or args.term:
            print("--chunks has no image; leave out -o/--term", file=sys.stderr)
            return 2
        res = chunkdiff.diff(a, b)
        if res is None:
            print("these files are not two chunk chains of the same layout; "
                  "try diff without --chunks", file=sys.stderr)
            return 1
        print(chunkdiff.to_json(res, args.a, args.b) if args.json
              else chunkdiff.format_report(res, args.a, args.b, args.max))
        return 0
    result = bindiff.diff(a, b, block=args.block)

    if args.json:
        print(bindiff.to_json(result, args.a, args.b))
    else:
        print(bindiff.format_report(result, args.a, args.b))

    if args.output or getattr(args, "term", False):
        width = args.width or layout.square_width(len(b))
        raster = bindiff.render_diff(b, result, width)
        if getattr(args, "term", False):
            shown = raster.fit(*_term_dims())
            sys.stdout.write(to_ansi_halfblocks(shown, truecolor=_want_truecolor(args)))
            print(f"  diff image -> terminal ({shown.width}x{shown.height})")
        else:
            out = args.output
            _write_image(out, raster)  # BMP, or PNG/SVG by -o extension
            print(f"  diff image -> {raster.width}x{raster.height} -> {out}")
    return 0


# ---------------------------------------------------------------------------
# profile (structural fingerprint)
# ---------------------------------------------------------------------------

def cmd_profile(args) -> int:
    from vizbin import profile as prof
    paths = args.input if isinstance(args.input, list) else [args.input]
    rc = 0
    first = True
    for path in paths:
        try:
            data = load_region(path, args.offset, args.length)
        except OSError as e:
            print(f"{path}: {e}", file=sys.stderr)
            rc = 1
            continue
        p = prof.build_profile(data, path, detect_stride=not args.no_stride)
        if args.json:
            print(prof.to_json(p))       # JSONL: one object per line, per file
        else:
            if not first:
                print()
            print(prof.format_report(p))
        first = False
    return rc


# ---------------------------------------------------------------------------
# infer (draft record/field layout)
# ---------------------------------------------------------------------------

def cmd_infer(args) -> int:
    from vizbin import infer
    data = load_region(args.input, args.offset, args.length)
    stride, why = infer.select_stride(data, args.stride)
    if stride is None:
        print(f"{args.input}: {why}", file=sys.stderr)
        return 1
    fields, n_rec = infer.infer_fields(data, stride)
    if not fields:
        print(f"{args.input}: stride {stride} ({why}), but too few records "
              f"to profile", file=sys.stderr)
        return 1
    fmt = getattr(args, "format", "table")
    if fmt == "json":
        print(infer.to_json(stride, why, fields, n_rec, source=args.input))
    elif fmt == "kaitai":
        meta_id = os.path.splitext(os.path.basename(args.input))[0] or "record"
        print(infer.to_kaitai(stride, fields, meta_id))
    elif fmt == "struct":
        print(infer.to_struct(fields))
    else:
        print(f"{args.input}:")
        print(infer.format_report(data, stride, why, fields, n_rec))
    return 0


def cmd_strides(args) -> int:
    from vizbin import strides
    data = load_region(args.input, args.offset, args.length)
    base = args.offset or 0
    got = strides.find_stretches(data, max(4, args.min_records))
    if args.json:
        print(strides.to_json(args.input, len(data), got, base))
    elif got:
        print(strides.format_report(args.input, len(data), got, base))
    else:
        print(f"{args.input}: no stretch of fixed-size records found "
              f"(records need at least one byte that stays the same)", file=sys.stderr)
    return 0 if got else 1


# ---------------------------------------------------------------------------
# bmp / unbmp (reversible payload mode)
# ---------------------------------------------------------------------------

def cmd_bmp(args) -> int:
    payload = load_region(args.input, args.offset, args.length)
    default = out_name(args.input, ext="bmp")
    out = _resolve_output(args, default)
    width, height, padding = bmp.write_raw_bmp(out, payload, args.width)
    print(f"{args.input}: {len(payload)} bytes -> {width}x{height}, "
          f"{padding} padding bytes -> {out}")
    print(f"  payload byte n lands at file offset {bmp.HEADER_SIZE}+n; "
          f"recover with: vizbin unbmp {out}")
    return 0


def cmd_unbmp(args) -> int:
    with open(args.input, "rb") as fh:
        data = fh.read()
    payload = bmp.unbmp(data)
    if args.output:
        with open(args.output, "wb") as fh:
            fh.write(payload)
        print(f"{args.input}: recovered {len(payload)} bytes -> {args.output}",
              file=sys.stderr)
    else:
        sys.stdout.buffer.write(payload)
    return 0
