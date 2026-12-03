"""The look of a job's output, in the colours of the front end's `--help`.

The roles take their styles from rich-click's default theme, as the help does (commands bold,
`warning` yellow like metavars, errors red, secondary text and borders dim, `ok` green like
switches). One rule decides colour for everything a front end prints, the job output and the plots alike
(colour_system): rich's, as for the help (a terminal or not, NO_COLOR, FORCE_COLOR; 24-bit with
COLORTERM=truecolor, 256 colours with a *-256color TERM, else the standard 16), with MXMOD_COLOR
(truecolor, 256 or none) overriding the depth. Off a terminal the text is plain.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import TextIO

# The width of what a job prints (the live part and the digest), fixed: Black's default, so a
# full-width plot's data sits about centred under the banner. Tables are laid out to fit it, text
# lines wrap at it; terminals aren't measured.
WIDTH = 88

STYLES = {
    "command": "bold",  # the backend's name in the command line (help: the usage's command)
    "dim": "dim",  # annotations: counts, the backend's own lines, table headers, rules
    # the live data feed: milestone lines and table rows (a colour --help doesn't use)
    "live": "bright_blue",
    "banner": "green",  # the full-width line that opens each job (its name in bold green)
    "banner_name": "bold green",
    # a value in the digest's summary boxes, as the live rows (the rest of a box dim)
    "value": "bright_blue",
    "plot": "bright_blue",  # the digest's plots, one solid colour
    "front_end": "bold cyan",  # the front end's source tag (help: command names)
    "backend": "dim",  # the backend's source tag
    "warning": "bold yellow",
    "error": "bold red",
    "hint": "cyan",
    "ok": "bold green",  # the finished status line's ✓
    "mark": "bold yellow",  # the digest's attention marks
    "label": "cyan",  # a result's label
}


def colour_system(stream: TextIO) -> str | None:
    """None (no colour), "standard" (16 colours), "256" or "truecolor", for this stream. rich
    decides whether to colour at all and how deep; MXMOD_COLOR overrides the depth (ssh drops
    COLORTERM, so over ssh rich finds 256 where the terminal may draw 24-bit)."""
    try:
        from rich.console import Console

        system = Console(file=stream).color_system
    except Exception:
        return None
    # rich keeps the system under NO_COLOR, stripping at render
    if system is None or os.environ.get("NO_COLOR"):
        return None
    override = os.environ.get("MXMOD_COLOR", "").lower()
    if override in ("none", "0", "no"):
        return None
    if override in ("256", "truecolor"):
        return override
    return system if system in ("standard", "256", "truecolor") else "standard"


def plot_colour(stream: TextIO) -> str | None:
    """The plots' colour mode for this stream: "256" or "truecolor", or None (no colormap on a
    16-colour terminal, or no colour at all)."""
    system = colour_system(stream)
    return system if system in ("256", "truecolor") else None


def styler(stream: TextIO) -> Callable[[str, str], str]:
    """A function (text, role) -> text, coloured as the stream allows."""
    system = colour_system(stream)
    try:
        from rich.color import ColorSystem
        from rich.style import Style
    except Exception:
        system = None
    if not system:
        return lambda text, role: text
    color_system = {
        "standard": ColorSystem.STANDARD,
        "256": ColorSystem.EIGHT_BIT,
        "truecolor": ColorSystem.TRUECOLOR,
    }.get(system, ColorSystem.STANDARD)
    cache: dict[str, Style] = {}

    def apply(text: str, role: str) -> str:
        if not text or role not in STYLES:
            return text
        style = cache.setdefault(role, Style.parse(STYLES[role]))
        return style.render(text, color_system=color_system)

    return apply
