"""`demo`: show the terminal output on synthetic data, to check a terminal before processing
(over ssh, in tmux, in an IDE): the terminal's settings, the characters plots use, colour, and plots
of several sweeps. Nothing is read or written. Sections: env, glyphs, colour, plots (all by default).
"""

from __future__ import annotations

import math
import os
import random
import shutil
import sys

from mxmod_control.plot import BLOCKS, colour_code, cool_r, series_plot

SECTIONS = ("env", "glyphs", "colour", "plots")


def colour_mode(choice: str = "auto", stream=None) -> str | None:
    """The plots' colour: None, "256" or "truecolor". auto: the one rule (style.colour_system:
    rich's detection, MXMOD_COLOR overriding); a 16-colour terminal gets none (no colormap)."""
    if choice != "auto":
        return None if choice == "none" else choice
    from mxmod_control.style import plot_colour

    return plot_colour(stream or sys.stdout)


def synthetic(n: int, seed: int = 1) -> list[float | None]:
    """A sweep's spots per image, made up: a slow wobble with noise, decaying over the last third,
    no spots on images 2/3–3/4 of the way through (crystal out of the beam), and no data for
    images 22–26% of the way through (excluded)."""
    rng = random.Random(seed)
    out: list[float | None] = []
    for i in range(n):
        v = 300 * (1 + 0.15 * math.sin(2 * math.pi * i / max(n, 1) * 3)) * rng.uniform(0.85, 1.15)
        if i > 2 * n // 3:
            v *= 1 - 0.5 * (i - 2 * n // 3) / max(n // 3, 1)
        out.append(round(v))
    for i in range(int(n * 0.667), int(n * 0.75)):
        out[i] = 0
    for i in range(int(n * 0.22), int(n * 0.26)):
        out[i] = None
    return out


def _heading(text: str, out) -> None:
    out(f"\n── {text} " + "─" * max(0, 72 - len(text)))


def env(colour, out) -> None:
    _heading("env: the terminal as seen from here", out)
    size = shutil.get_terminal_size(fallback=(0, 0))
    for name in (
        "TERM",
        "COLORTERM",
        "TERM_PROGRAM",
        "NO_COLOR",
        "FORCE_COLOR",
        "MXMOD_COLOR",
        "LANG",
        "LC_ALL",
        "TMUX",
        "SSH_CONNECTION",
    ):
        value = os.environ.get(name)
        out(f"  {name:<15} {value if value is not None else '(unset)'}")
    out(
        f"  {'stdout':<15} {'a terminal' if sys.stdout.isatty() else 'not a terminal'}, "
        f"encoding {sys.stdout.encoding}, {size.columns}×{size.lines}"
    )
    out(f"  {'stderr':<15} {'a terminal' if sys.stderr.isatty() else 'not a terminal'}")
    out(f"  {'colour':<15} {colour or 'none'}")


def glyphs(colour, out) -> None:
    _heading("glyphs: each should be one column wide, the blocks growing from the bottom", out)
    out("  eighths    " + " ".join(BLOCKS[1:]) + "   (one to eight eighths)")
    out("  edges      ▔ on the top edge of its line, ▁ on the bottom edge")
    out("  mid ticks  a bar ending at a tick should end level with the ─:")
    out("              ─┤▄▄▄▄▄▄")
    out("               │██████")
    out("  missing    · (no data)")


def colour_strips(colour, out) -> None:
    _heading("colour: the bar colormap, magenta (bottom of the scale) to cyan (top)", out)
    if not colour:
        out(
            "  (colour is off: not a terminal, NO_COLOR or MXMOD_COLOR=none; --colour truecolor forces it)"
        )
        return
    for mode, note in (("truecolor", "24-bit: a smooth ramp"), ("256", "256 colours: steps")):
        strip = (
            "".join(f"\x1b[{colour_code(cool_r(i / 59), mode)}m█" for i in range(60)) + "\x1b[0m"
        )
        out(f"  {mode:<10} {strip}  {note}")
    out(
        f"  {'axis':<10} \x1b[2m  100 ─┤\x1b[0m  dim;  missing data ····  the terminal's normal colour"
    )
    out(f"  in use     {colour}")


def plots(colour, out, rows: int) -> None:
    def show(text, values, osc, **kw):
        _heading(text, out)
        for line in series_plot(values, 1, osc, rows=rows, colour=colour or False, **kw):
            out(line)

    note = "synthetic; decay over the last third, no spots 2/3–3/4 through, no data 22–26% through"
    out(f"\n({note})")
    for n, osc in ((10, 0.1), (900, 0.1), (3600, 0.1), (7200, 0.1)):
        show(f"plots: {n} images × {osc:g}° = {n * osc:g}°", synthetic(n), osc, title="spots/image")
    ramp = [min(100.0, 40 + 60 * i / 299 + 3 * math.sin(i / 7)) for i in range(300)]
    show("plots: bounded at both ends (0–100%)", ramp, 0.1, title="percent", y_min=0, y_max=100)
    show(
        "plots: bounded above, free below", ramp[150:], 0.1, title="percent", y_min=None, y_max=100
    )
    show(
        "plots: free at both ends",
        [v + 800 if v is not None else None for v in synthetic(600, seed=2)],
        0.1,
        title="spots/image",
        y_min=None,
    )


def run(sections: list[str], colour: str | None, rows: int = 4, out=print) -> None:
    for name in sections or SECTIONS:
        if name == "env":
            env(colour, out)
        elif name == "glyphs":
            glyphs(colour, out)
        elif name == "colour":
            colour_strips(colour, out)
        elif name == "plots":
            plots(colour, out, rows)
