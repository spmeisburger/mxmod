"""Text plots for the job digest: a per-image series as a bar chart a few rows
high, in eighth-block characters. Pure Python, no dependencies: a series and options in, lines of
text out. `demo` (demo.py) draws examples.

    series_plot(values, first=1, osc=0.1, ...)   values: one per image (None = no data)

Width follows the rotation: a full line (`width` columns, 72) is `turn` degrees (360): 5° a column
(a plot, its 8-column labels and the gutter take 82 of the 88-column standard, the data about
centred under the banner). So a 90° sweep
draws a quarter as wide (but never narrower than `min_width`, short sweeps getting several columns
per image), and a sweep over `turn` wraps into stacked plots on one y axis. Each column is the mean
of its images that have data; a column with none is drawn as `missing` on the baseline. A value
above the axis's bottom but below one eighth of a row still gets the lowest block.

Ticks are exact. Each end of the y axis is bounded or free:
- A bounded end (`y_min`/`y_max` given: 0 for counts, 0 and 100 for a percentage) is the axis's
  limit, its tick on the plot's edge: `▔` on the top line, `▁` on the bottom line (they sit on the
  line's top and bottom edges), its label on that line.
- A free end gets a tick in the middle of its end line (`─┤`) at a round value (a multiple of a
  step of 1, 2 or 5 × 10^k, at most a third of the span), and the axis's actual limit beyond it,
  unstated, follows: for R rows the middle of the top line is (R − ½)/R of the way up, so a round
  T there means a limit of T·R/(R − ½) above a bottom at 0. A bar reaching exactly T ends at the line's middle (a `▄`), level with the tick.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

BLOCKS = " ▁▂▃▄▅▆▇█"
MIN_ROWS, MAX_ROWS = 2, 12

# ANSI colours; used only when colour is set (the caller decides: a terminal, and no NO_COLOR).
# colour: False, "truecolor" (24-bit; most terminals, COLORTERM=truecolor) or "256" (xterm's cube).
_COLOURS = {"axis": "2"}  # the missing-data dot is drawn in the terminal's normal colour


def _c(text: str, role: str, colour) -> str:
    return f"\x1b[{_COLOURS[role]}m{text}\x1b[0m" if colour and text.strip() else text


def cool_r(t: float) -> tuple[float, float, float]:
    """matplotlib's 'cool', reversed: 0 → magenta (1, 0, 1), 1 → cyan (0, 1, 1)."""
    t = max(0.0, min(1.0, t))
    return 1.0 - t, t, 1.0


def colour_code(rgb: tuple[float, float, float], colour) -> str:
    """The SGR code for a foreground colour, 24-bit or the nearest in xterm's 256-colour cube."""
    if colour == "256":
        r, g, b = (round(x * 5) for x in rgb)
        return f"38;5;{16 + 36 * r + 6 * g + b}"
    r, g, b = (round(x * 255) for x in rgb)
    return f"38;2;{r};{g};{b}"


@dataclass
class Bin:
    first: int  # image numbers, inclusive
    last: int
    value: float | None  # mean of the images with data; None if none has


def _bins(values: list[float | None], first: int, size: int) -> list[Bin]:
    out = []
    for start in range(0, len(values), size):
        chunk = values[start : start + size]
        present = [v for v in chunk if v is not None]
        out.append(
            Bin(
                first + start,
                first + start + len(chunk) - 1,
                sum(present) / len(present) if present else None,
            )
        )
    return out


def layout(
    n: int, osc: float, width: int = 72, turn: float = 360.0, min_width: int = 20
) -> tuple[int, int, int]:
    """(images per line, images per column, columns per image) for n images of osc degrees.
    A line holds `turn` degrees at most; a column `turn / width` degrees, unless the sweep is so
    short that it would be narrower than min_width columns."""
    per_line = max(1, round(turn / osc)) if osc > 0 else n
    size = max(1, round(turn / width / osc)) if osc > 0 else max(1, math.ceil(n / width))
    shortest = min(n, per_line)
    if math.ceil(shortest / size) < min_width:  # a short sweep: finer columns
        if shortest >= min_width:
            size = shortest // min_width  # the largest that still gives min_width columns
        else:
            return per_line, 1, math.ceil(min_width / shortest)
    return per_line, size, 1


def _unit(span: float) -> float:
    """A round step for a span: 1, 2 or 5 × 10^k, at most a third of it (a free tick is a multiple)."""
    if span <= 0:
        return 1.0
    k = 10 ** math.floor(math.log10(span / 3))
    return max(m * k for m in (1, 2, 5) if m * k <= span / 3)


@dataclass
class Axis:
    lo: float  # the plot's limits
    hi: float
    top: float  # the tick values
    bottom: float
    top_edge: bool  # a tick on the edge (bounded), else in the middle of the end line
    bottom_edge: bool


def axis(dmin: float, dmax: float, y_min: float | None, y_max: float | None, rows: int) -> Axis:
    """The y axis for data from dmin to dmax: bounded ends at y_min/y_max, free ends at round ticks
    in the middle of the end lines, with the limits beyond them (see the module's docstring)."""
    R = rows
    if y_min is not None and y_max is not None:
        return Axis(y_min, y_max, y_max, y_min, True, True)
    if y_min is not None:  # bounded below: a round tick at the middle of the top line
        lo = y_min
        target = lo + (dmax - lo) * (R - 0.5) / R
        u = _unit(target - lo)
        T = max(math.ceil(round((target - lo) / u, 9)) * u, u) + lo
        return Axis(lo, lo + (T - lo) * R / (R - 0.5), T, lo, False, True)
    if y_max is not None:  # bounded above: a round tick at the middle of the bottom line
        hi = y_max
        target = hi - (hi - dmin) * (R - 0.5) / R
        u = _unit(hi - target)
        B = math.floor(round((target - hi) / u, 9)) * u + hi
        if B >= target:  # keep the data strictly above the bottom, so no bar is drawn empty
            B -= u
        return Axis(hi - (hi - B) * R / (R - 0.5), hi, hi, B, True, False)
    # free at both ends: round ticks in the middle of both end lines
    u = _unit(dmax - dmin) if dmax > dmin else _unit(abs(dmax)) or 1.0
    B = math.floor(round(dmin / u, 9)) * u
    T = math.ceil(round(dmax / u, 9)) * u
    if T <= B:
        T = B + u
    half = (T - B) * 0.5 / (R - 1)
    return Axis(B - half, T + half, T, B, False, False)


def _fmt(v: float) -> str:
    if v == 0:
        return "0"
    if abs(v) >= 100:
        return f"{v:.0f}"
    if abs(v) >= 10:
        return f"{v:.1f}".rstrip("0").rstrip(".")
    return f"{v:.2f}".rstrip("0").rstrip(".")


def series_plot(
    values: list[float | None],
    first: int = 1,
    osc: float = 0.0,
    *,
    rows: int = 4,
    width: int = 72,
    turn: float = 360.0,
    min_width: int = 20,
    y_min: float | None = 0.0,
    y_max: float | None = None,
    title: str = "",
    x_label: str = "image",
    missing: str = "·",
    colour=False,  # False, "truecolor" or "256" (True means "truecolor")
    cmap=cool_r,  # each row of bars is coloured by its value on the colour scale
    c_range: tuple[float, float] | None = None,  # the colour scale; default: the bounded bottom
    # (else 0) to the top tick
    c_at: str = "auto",  # a row's value for its colour: "mid" (its middle, where a free tick sits)
    # or "edges" (bottom row its lower edge, top row its upper edge, the rows between evenly: on
    # 0–100 with 4 rows, bins 0–25 … 75–100 spanning the colormap); "auto": edges when both ends
    # are bounded, else mid
    label_width: int = 5,  # the y labels' minimum width, so plots in one digest line up
    paint=None,  # a function text -> text colouring the bars in one style (e.g. the digest's
    # solid plot colour); instead of the colormap
    paint_axis=None,  # likewise for the axis and its labels
) -> list[str]:
    n = len(values)
    if n == 0 or all(v is None for v in values):
        return [title, "(no data)"] if title else ["(no data)"]
    per_line, size, repeat = layout(n, osc, width, turn, min_width)
    lines = [_bins(values[s : s + per_line], first + s, size) for s in range(0, n, per_line)]
    return _bins_plot(
        lines, repeat, rows=rows, y_min=y_min, y_max=y_max, title=title, x_label=x_label, missing=missing,
        colour=colour, cmap=cmap, c_range=c_range, c_at=c_at, label_width=label_width, paint=paint, paint_axis=paint_axis,
    )  # fmt: skip


def _bins_plot(
    lines: list[list[Bin]],
    repeat: int,
    *,
    rows: int = 4,
    y_min: float | None = 0.0,
    y_max: float | None = None,
    title: str = "",
    x_label: str = "image",
    missing: str = "·",
    colour=False,
    cmap=cool_r,
    c_range: tuple[float, float] | None = None,
    c_at: str = "auto",
    label_width: int = 5,
    paint=None,
    paint_axis=None,
) -> list[str]:
    """Lines of bins (each line drawn as one plot, all on one y axis), each bin `repeat` columns."""
    if not MIN_ROWS <= rows <= MAX_ROWS:
        raise ValueError(f"rows must be {MIN_ROWS}–{MAX_ROWS}, not {rows}")
    data = [b.value for bins in lines for b in bins if b.value is not None]
    if not data:
        return [title, "(no data)"] if title else ["(no data)"]
    ax = axis(min(data), max(data), y_min, y_max, rows)
    lw = max(label_width, len(_fmt(ax.top)), len(_fmt(ax.bottom)))
    if colour is True:
        colour = "truecolor"
    codes = None
    if colour and paint is None:
        vmin, vmax = c_range or ((y_min if y_min is not None else 0.0), ax.top)
        step = (ax.hi - ax.lo) / rows
        if c_at == "auto":
            c_at = "edges" if (y_min is not None and y_max is not None) else "mid"
        values_at = (
            [ax.lo + step * (r + 0.5) for r in range(rows)]
            if c_at == "mid"
            else [ax.lo + (ax.hi - ax.lo) * r / (rows - 1) for r in range(rows)]
        )
        codes = [
            colour_code(cmap((v - vmin) / (vmax - vmin) if vmax > vmin else 1.0), colour)
            for v in values_at
        ]
    out = [title] if title else []
    for bins in lines:
        out += _draw(bins, repeat, ax, rows, lw, x_label, missing, colour, codes, paint, paint_axis)
    return out


def _draw(
    bins, repeat, ax: Axis, rows, lw, x_label, missing, colour, codes, paint=None, paint_axis=None
) -> list[str]:
    levels = rows * 8
    lo, hi = ax.lo, ax.hi

    def level(v: float) -> int:
        k = round((v - lo) / (hi - lo) * levels)
        if v > lo and k == 0:
            k = 1  # above the bottom never looks empty
        return max(0, min(levels, k))

    plot = []
    for r in reversed(range(rows)):  # top row first
        # the line as runs of one colour: a bar's colour (the row's), or none (blanks, the
        # missing-data dot), each run opened and closed on its own
        runs: list[tuple[str | None, str]] = []
        for b in bins:
            if b.value is None:
                text, code = (missing if r == 0 else " ") * repeat, None
            else:
                text = BLOCKS[max(0, min(8, level(b.value) - 8 * r))] * repeat
                code = ("paint" if paint else codes[r] if codes else None) if text.strip() else None
            if runs and runs[-1][0] == code:
                runs[-1] = (code, runs[-1][1] + text)
            else:
                runs.append((code, text))
        plot.append(
            "".join(
                paint(text) if code == "paint" else f"\x1b[{code}m{text}\x1b[0m" if code else text
                for code, text in runs
            )
        )
    span = len(bins) * repeat
    left, right = str(bins[0].first), str(bins[-1].last)
    gap = span - len(left) - len(right)
    mid = x_label if len(x_label) + 2 <= gap else ""
    lpad = (gap - len(mid)) // 2
    x_axis = left + " " * lpad + mid + " " * (gap - lpad - len(mid)) + right

    def tick(i: int) -> str:
        if i == 0:
            return f"{_fmt(ax.top):>{lw}} " + ("▔│" if ax.top_edge else "─┤")
        if i == rows - 1:
            return f"{_fmt(ax.bottom):>{lw}} " + ("▁│" if ax.bottom_edge else "─┤")
        return f"{'':>{lw}}  │"

    out = [
        (paint_axis(tick(i)) if paint_axis else _c(tick(i), "axis", colour)) + line
        for i, line in enumerate(plot)
    ]
    return out + [" " * (lw + 3) + x_axis]


def caption(
    values: list[float | None], first: int = 1, osc: float = 0.0, unit: str = "", **kw
) -> str:
    """Extremes of the plotted (binned) series and where they are: the plot's caption line."""
    _, size, _ = layout(
        len(values), osc, kw.get("width", 72), kw.get("turn", 360.0), kw.get("min_width", 20)
    )
    have = [b for b in _bins(values, first, size) if b.value is not None]
    if not have:
        return "no data"
    lo = min(have, key=lambda b: b.value)
    hi = max(have, key=lambda b: b.value)

    def where(b: Bin) -> str:
        return f"image {b.first}" if b.first == b.last else f"images {b.first}–{b.last}"

    if lo.value == hi.value:
        return f"{_fmt(lo.value)}{unit} throughout"
    return f"lowest {_fmt(lo.value)}{unit} at {where(lo)}, highest {_fmt(hi.value)}{unit} at {where(hi)}"


def expand(series: dict) -> tuple[list[float | None], int, float]:
    """A series as the job record keeps it ({first, last, bin, values[, osc]}: binned, each bin the
    mean of its images) back to one value per image, for series_plot and caption."""
    first, last, size = series["first"], series["last"], series["bin"]
    values: list[float | None] = []
    for k, v in enumerate(series["values"]):
        start = first + k * size
        values += [v] * max(0, min(size, last - start + 1))
    return values, first, float(series.get("osc") or 0.0)


def record_bins(series: dict) -> list[Bin]:
    """A series from the job record as its bins, exactly as recorded (image ranges from first,
    last and the bin size)."""
    first, last, size = series["first"], series["last"], series["bin"]
    return [
        Bin(first + k * size, min(first + (k + 1) * size - 1, last), v)
        for k, v in enumerate(series["values"])
    ]


def record_plot(series: dict, title: str = "", caption_line: bool = True, **kw) -> list[str]:
    """A series from the job record, drawn as recorded: one column per bin (never resampled), a bin
    widened to several columns only when there are fewer than min_width; `width` bins a line, then
    the plot wraps onto another line, on the same axis. The record bins by 5° (results.binned), so a
    column is 5° and a line 360° (72 columns) for sweeps of 100° or more."""
    unit = kw.pop("unit", "")
    width, min_width = kw.pop("width", 72), kw.pop("min_width", 20)
    for key in ("turn",):
        kw.pop(key, None)
    bins = record_bins(series)
    repeat = 1 if len(bins) >= min_width else math.ceil(min_width / max(len(bins), 1))
    lines = [bins[i : i + width] for i in range(0, len(bins), width)]
    out = _bins_plot(lines, repeat, title=title, **kw)
    if not caption_line:
        return out
    values, first, osc = expand(series)
    return out + [caption(values, first, osc, unit=unit)]
