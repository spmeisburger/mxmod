"""The job digest: a rendering of the job record.

    render(record, sidecar_path) -> lines for stdout

The banner and the command; for each program its ▸ line and status line; the job's boxed summary
(its results, with plots); then what was written and the time. Everything comes from the record,
so `summary` renders a finished job as it printed.
"""

from __future__ import annotations

import os
import re
import shlex
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mxmod_control.frontend import FrontEnd
    from mxmod_control.sidecar import Record

USER_SOURCES = ("cli", "file:")  # command parameters' sources are their flags ("--…")

# Attention: a result line holding a value past its threshold starts with MARK, in
# a gutter of its own, so nothing else moves; the thresholds draw attention, they don't judge.
MARK = "!"
_MARKED = "\x00"  # a renderer's line starting with this is marked


def marked(line: str, condition: bool = True) -> str:
    return _MARKED + line if condition else line


# a renderer's `Key: value` line: the key, this, the value (the box aligns the values)
_KEY = "\x01"
_ON, _OFF = "\x02", "\x03"  # around a value in a renderer's line: coloured; the rest of the box dim


def kv(key: str, value: Any, mark: bool = False) -> str:
    """A result with a key (`Space group: P 41`), the keys of a box right-aligned, their values in
    one column; table rows and plots have headers and titles instead."""
    return marked(f"{key}{_KEY}{value}", mark)


def v(value: Any) -> str:
    """A value in a renderer's line, coloured (the `value` style); everything else in a summary box
    is dim: keys, headers, titles, words and constants around the values.
    Mostly a number alone, its unit outside (`{v(12.9)} Å²`); a result inside an aside too
    (`({v(36000)} reflections)`), a threshold not (`limit 0.3`)."""
    return f"{_ON}{value}{_OFF}"


def _spans(text: str) -> list[tuple[str, bool]]:
    """A renderer's text as (text, is a value) runs."""
    runs, value = [], False
    for part in re.split(f"([{_ON}{_OFF}])", text):
        if part in (_ON, _OFF):
            value = part == _ON
        elif part:
            runs.append((part, value))
    return runs


def _wrap_runs(
    runs: list[tuple[str, bool]], width: int, indent: int
) -> list[list[tuple[str, bool]]]:
    """Runs wrapped at word boundaries (on their visible text), later lines indented; each line
    as runs again."""
    plain = "".join(t for t, _ in runs)
    flags = [f for t, f in runs for _ in t]
    words = [(m.start(), m.end()) for m in re.finditer(r"\S+", plain)]
    if len(plain) <= width or not words:
        breaks = [(0, len(plain))]
    else:
        breaks, start, end = [], 0, None
        for ws, we in words:
            limit = width if not breaks else width - indent
            if end is not None and we - start > limit:
                breaks.append((start, end))
                start = ws
            end = we
        breaks.append((start, end))
    out = []
    for n, (a, b) in enumerate(breaks):
        line: list[tuple[str, bool]] = [(" " * indent, False)] if n else []
        for i in range(a, b):
            if line and line[-1][1] == flags[i]:
                line[-1] = (line[-1][0] + plain[i], flags[i])
            else:
                line.append((plain[i], flags[i]))
        out.append(line)
    return out


from mxmod_control.console import duration

# How the digest being rendered colours its plots (set by job_summary): the bars in the solid
# `plot` style, the axis dim; plain off a terminal.
_PAINT = (lambda text, role: text, lambda text, role: text)


def plot_lines(title: str, series: dict[str, Any], **axis) -> list[str]:
    """A plot of a series from the record (plot.py), under its title, with its caption. `axis`:
    y_min/y_max (a bound, default 0, or None for a free end), unit."""
    from mxmod_control.plot import record_plot

    if not [v for v in series.get("values", []) if v is not None]:
        return [f"{title}  (no data)"]
    axis.setdefault("y_min", 0.0)
    bars, axis_style = _PAINT
    return record_plot(
        series,
        title=title,
        caption_line=False,
        paint=lambda t: bars(t, "plot"),
        paint_axis=lambda t: axis_style(t, "dim"),
        **axis,
    )


def group(*plots: list[str], label: str | None = None) -> list[str]:
    """A group of plots, set off by a blank line above and below; with a label (its data set's
    index in the box's Images key), each plot's title prefixed with it (`1: Scale`)."""
    parts = [list(p) for p in plots if p]
    if label is not None:
        for p in parts:
            p[0] = f"{label}: {p[0]}"
    lines = [line for p in parts for line in p]
    return ["", *lines, ""] if lines else []


# The data sets of the summary being rendered (job_summary sets it from the record's
# `experiments`): each experiment's images and range, in the results' order. Boxes whose results
# are per image or per data set start with them as a key (FrontEnd.images_key), and with more than one, a
# plot's title gives its data set's index there. A box's sections (a separator with a title,
# ├─ … ┤) are kept for analyses of one job shown apart, not data sets.
_EXPERIMENTS: list[dict[str, Any]] = []

_CONTINUED = "\x04"  # a renderer's line: a keyed line's value continued, under it, with no key


def data_sets() -> list[dict[str, Any]]:
    """The data sets of the summary being rendered (the record's `experiments`), for a renderer."""
    return _EXPERIMENTS


def images_key(experiments: list[dict[str, Any]], key_width: int) -> list[str]:
    """`Images:` and a row per experiment: its index (with more than one), its images (cut on the
    left with … to fit), its range. Dim: it names the data sets, it doesn't measure them."""
    rows = [
        (
            str(i),
            e.get("images") or "?",
            f"{e['range'][0]}–{e['range'][1]}" if e.get("range") else "",
        )
        for i, e in enumerate(experiments)
    ]
    many = len(rows) > 1
    iw = max(len(r[0]) for r in rows) if many else 0
    rw = max(len(r[2]) for r in rows)
    room = (
        BOX_INNER
        - max(key_width, len("Images"))
        - 3
        - (iw + 2 if many else 0)
        - (rw + 2 if rw else 0)
    )
    pw = max(min(max(len(r[1]) for r in rows), room), 8)
    out = []
    for n, (i, path, rng) in enumerate(rows):
        path = path if len(path) <= pw else "…" + path[-(pw - 1) :]
        text = (
            (f"{i:>{iw}}  " if many else "") + f"{path:<{pw}}" + (f"  {rng}" if rng else "")
        ).rstrip()
        out.append(kv("Images", text) if n == 0 else _CONTINUED + text)
    return out


def label(kind: str, i: int, n: int) -> str | None:
    """The index, in the Images key, of plot group i of n in a box (kind: sweep, its first
    experiment's; or experiment), or None: one group, or the record names a different number of
    them (it doesn't say which is which)."""
    if n < 2 or not _EXPERIMENTS:
        return None
    if kind == "experiment":
        return str(i) if len(_EXPERIMENTS) == n else None
    first: dict[tuple, int] = {}
    # a sweep: an image set and range, numbered by its first experiment
    for k, e in enumerate(_EXPERIMENTS):
        first.setdefault((e.get("images"), tuple(e.get("range") or ())), k)
    sweeps = list(first.values())
    return str(sweeps[i]) if len(sweeps) == n else None


def _plain(text: str, role: str) -> str:
    return text


def banner(record: Record, style=_plain) -> str:
    """The line that opens a job: full width (into the gutter), green, the command's name centred
    and bold. Marks where each job begins, in a terminal and in `summary` of a directory."""
    name = f" {record.header.get('command', '?')} "
    left = (RULE_WIDTH - len(name)) // 2
    right = RULE_WIDTH - len(name) - left
    return style("─" * left, "banner") + style(name, "banner_name") + style("─" * right, "banner")


from mxmod_control.style import WIDTH as RULE_WIDTH


def wrap(line: str, indent: str = "  ", width: int = RULE_WIDTH) -> list[str]:
    """A text line wrapped at the standard width, at word boundaries, later lines indented."""
    import textwrap

    # coloured lines (plots) are laid out to fit: never wrapped
    if "\x1b" in line or len(line) <= width:
        return [line]
    return textwrap.wrap(
        line, width, subsequent_indent=indent, break_long_words=False, break_on_hyphens=False
    )


def job_lines(record: Record, sidecar_path: str, style=_plain) -> list[str]:
    """Under the banner: when the job ran and its record (at the right, dim), then the command line
    as typed."""
    import shlex

    h = record.header
    argv = h["command_line"]
    start = h.get("start", "")
    when = f"{start[:10]} {start[11:16]}" if len(start) >= 16 else start
    right = f"{when} ({sidecar_path})" if when else f"({sidecar_path})"
    command = wrap("Command: " + shlex.join(argv), indent=" " * 9)
    command[0] = style("Command:", "dim") + command[0][8:]
    return [" " * max(RULE_WIDTH - len(right), 0) + style(right, "dim"), *command]


def program_name(backend: str) -> str:
    """A backend program's name without its family: index for dials.index and mxi index."""
    return re.split(r"[. ]", backend, maxsplit=1)[-1]


def program_line(record: Record, i: int, style=_plain) -> str:
    """A program's ▸ line: the backend in bold, its inputs and the parameters the user gave, and a
    dim count of the rest (as the plan made them: plan.Step.line)."""
    entry = record.plan[i]  # the HEADER's
    words = [w if w.startswith("…") else shlex.quote(w) for w in entry["shown"]]
    line = " ".join([entry["backend"], *words])
    if entry["set_by_front_end"]:
        line += f"  (+{entry['set_by_front_end']} set by {record.front_end})"
    command = (
        entry["backend"] if line.startswith(entry["backend"] + " ") else line.partition(" ")[0]
    )
    rest = line[len(command) + 1 :]
    rest, sep, count = rest.partition("  (+")
    if len(line) + 2 > RULE_WIDTH:  # too long: the command wrapped, the count on a line of its own
        lines = wrap("▸ " + command + (" " + rest if rest else ""), indent="    ")
        lines[0] = lines[0].replace(command, style(command, "command"), 1)
        if sep:
            lines.append("    " + style("(+" + count, "dim"))
        return "\n".join(lines)
    return (
        "▸ "
        + style(command, "command")
        + (" " + rest if rest else "")
        + (style("  (+" + count, "dim") if sep else "")
    )


def program_status(record: Record, i: int, style=_plain) -> str:
    """A finished program's fixed status line, as the job left it (its BODY): ✓ (or ✗) program time."""
    body = record.steps[i]
    ok = body.get("exit_code") == 0
    icon = style("✓", "ok") if ok else style("✗", "error")
    wall = body.get("wall")
    return (
        f"{icon} {style(record.plan[i]['backend'], 'command')}"
        + (f"  {duration(wall)}" if wall is not None else "")
        + ("" if ok else "  failed")
    )


def job_summary(
    record: Record, front: FrontEnd, style=_plain, plot_colour: str | None = None
) -> list[str]:
    """The job's summary box, one per job after its last program, from the
    FOOTER only: the command's renderer (the front end's) over the results set (keys left null are
    left out), the Images key first for results about particular images; a gutter for the
    attention marks."""
    global _PAINT, _EXPERIMENTS
    _PAINT = (style, style)
    footer = record.footer or {}
    _EXPERIMENTS = footer.get("experiments") or []
    command = record.header.get("command", "")
    summary = footer.get("summary") or {}
    results = {k: v for k, v in (summary.get("results") or {}).items() if v is not None}
    renderer = front.renderers.get(command)
    lines: list[str] = []
    if renderer and results:
        try:
            lines += renderer({**summary, "results": results})
        except Exception as e:  # a digest must never fail a job
            lines.append(f"(no summary: {type(e).__name__}: {e})")
        if _EXPERIMENTS and command in front.images_key and any(lines):
            keys = [line.lstrip(_MARKED).partition(_KEY)[0] for line in lines if _KEY in line]
            # one list with the box's own keyed lines; set off from a table
            first = next((line for line in lines if line), "")
            gap = [] if _KEY in first else [""]
            lines = [
                *images_key(_EXPERIMENTS, max((len(k) for k in keys), default=0)),
                *gap,
                *lines,
            ]
    elif footer.get("summary_error"):
        lines.append(f"(no summary: {footer['summary_error']})")
    if not any(lines):
        return []
    return _box("Summary", lines, style)


_ANSI = re.compile(r"\x1b\[[0-9;]*m")
BOX_INNER = RULE_WIDTH - 6  # the box's content: indent, "│ " and " │" off the standard width


def _box(title: str, results: list[str], style=_plain) -> list[str]:
    """Results in a dim box under the program's lines, indented two columns, its title dim: the
    attention marks in the gutter outside it; keyed lines with their keys right-aligned, the
    colons and values in one column; values coloured, the rest dim; plots as they're painted;
    blank lines (they set off plot groups) never two in a row, none opening or closing it."""
    keys = [line.lstrip(_MARKED).partition(_KEY)[0] for line in results if _KEY in line]
    key_width = max((len(k) for k in keys), default=0)

    def row(text: str, visible: int, mark: bool = False) -> str:
        pad = " " * max(BOX_INNER - visible, 0)
        return (
            (style(MARK, "mark") if mark else " ")
            + " "
            + style("│", "dim")
            + " "
            + text
            + pad
            + " "
            + style("│", "dim")
        )

    def paint(runs: list[tuple[str, bool]]) -> str:
        return "".join(
            style(t, "value") if value else style(t, "dim") if t.strip() else t for t, value in runs
        )

    fill = "─" * max(BOX_INNER - 1 - len(title), 0)
    lines = ["  " + style(f"╭─ {title} {fill}╮", "dim")]
    while results and results[0] == "":
        results = results[1:]
    while results and results[-1] == "":
        results = results[:-1]
    blank = False
    for line in results:
        if line == "":
            if not blank:
                lines.append(row("", 0))
            blank = True
            continue
        blank = False
        mark = line.startswith(_MARKED)
        line = line[1:] if mark else line
        if "\x1b" in line:  # a plot, painted already and laid out to fit
            lines.append(row(line, len(_ANSI.sub("", line)), mark))
            continue
        if _KEY in line:
            key, _, value = line.partition(_KEY)
            runs = [(f"{key:>{key_width}}:  ", False), *_spans(value)]
            indent = key_width + 3
        elif line.startswith(_CONTINUED):  # under the value of the keyed line above
            runs, indent = [(" " * (key_width + 3), False), *_spans(line[1:])], key_width + 3
        else:
            runs, indent = _spans(line), 2
        for n, wrapped in enumerate(_wrap_runs(runs, BOX_INNER, indent)):
            lines.append(row(paint(wrapped), sum(len(t) for t, _ in wrapped), mark and n == 0))
    lines.append("  " + style("╰" + "─" * (BOX_INNER + 2) + "╯", "dim"))
    return lines


def end_lines(record: Record, sidecar_path: str, style=_plain) -> list[str]:
    """The job's last lines, the front end's own (unindented), from the FOOTER: the backend's
    warnings (marked; the front end's were printed when the job started), what the job wrote (its record named at
    the top), and its time."""
    lines = []
    footer = record.footer or {}
    warnings = [
        w["text"] for w in footer.get("warnings") or [] if w.get("from") != record.front_end
    ]
    if warnings:
        first = warnings[0].splitlines()[0] if warnings[0] else ""
        more = f" (and {len(warnings) - 1} more; see the record)" if len(warnings) > 1 else ""
        text = wrap(f"{MARK} Warning: {first}{more}", indent=" " * 11)
        lines += [style(MARK, "mark") + " " + style("Warning:", "dim") + text[0][10:]] + text[1:]
    wrote = [
        o["path"]
        for o in footer.get("outputs", [])
        if os.path.basename(o["path"]) != os.path.basename(sidecar_path)
    ]
    text = wrap("Wrote: " + " ".join(wrote), indent=" " * 7)
    lines += [style("Wrote:", "dim") + text[0][6:], *text[1:]]
    time = (footer.get("resources") or {}).get("wall")
    if time is not None:
        lines.append(style("Time:", "dim") + f" {duration(time)}")
    return lines


def machine_line(record: Record, style=_plain) -> list[str]:
    """The machine the job ran on, at the right, dim, under the job line (`summary` only)."""
    from mxmod_control.machine import line

    m = record.header.get("machine")
    if not m:
        return []
    text = line(m)
    if len(text) > RULE_WIDTH:
        text = "…" + text[-(RULE_WIDTH - 1) :]
    return [" " * (RULE_WIDTH - len(text)) + style(text, "dim")]


def render(
    record: Record,
    sidecar_path: str,
    front: FrontEnd,
    style=_plain,
    plot_colour: str | None = None,
    machine: bool = False,
) -> list[str]:
    """A job's whole output on stdout, as it printed it (and `summary` shows it): the banner,
    the job lines; for each program its ▸ line and its fixed status line (stderr when live); the
    job's summary; then what the job wrote and its time."""
    job = job_lines(record, sidecar_path, style)
    lines = [
        banner(record, style),
        job[0],
        *(machine_line(record, style) if machine else []),
        *job[1:],
    ]
    for i, body in enumerate(record.steps):
        if body.get("exit_code") is None and i > 0:
            break  # not reached
        lines += [program_line(record, i, style), program_status(record, i, style)]
    lines += job_summary(record, front, style, plot_colour)
    if record.status == "ok":
        lines += end_lines(record, sidecar_path, style)
    return lines


def table(rows: list[tuple], header=("Overall", "Low", "High")) -> list[str]:
    """Rows of (label, values[, format[, mark]]) under a header, the values right-aligned."""

    def fmt(v, f):
        if v is None:
            return "—"
        if isinstance(v, str):
            return v
        if f:
            return f % v
        if isinstance(v, int):
            return str(v)
        return f"{v:.3f}" if abs(v) < 1 else f"{v:.1f}" if abs(v) < 1000 else f"{v:.0f}"

    cells = [[fmt(v, row[2] if len(row) > 2 else None) for v in row[1]] for row in rows]
    marks = [bool(row[3]) if len(row) > 3 else False for row in rows]
    rows = [row[:2] for row in rows]
    lw = max([len(label) for label, _ in rows] + [8])
    widths = [
        max([len(h)] + [len(c[i]) for c in cells if i < len(c)]) for i, h in enumerate(header)
    ]
    out = [" " * lw + "".join(f"  {h:>{w}}" for h, w in zip(header, widths))]
    for (label, _), c, m in zip(rows, cells, marks):  # every cell a value but a missing one
        out.append(
            marked(
                f"{label:<{lw}}"
                + "".join(
                    "  " + " " * (w - len(x)) + (x if x == "—" else v(x)) for x, w in zip(c, widths)
                ),
                m,
            )
        )
    return out
