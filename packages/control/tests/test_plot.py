"""The digest's text plots (plot.py) and the demo tool."""

import pytest

from mxmod_control import demo
from mxmod_control.demo import colour_mode, synthetic
from mxmod_control.plot import axis, caption, layout, series_plot


@pytest.mark.parametrize(
    "dmin, dmax, y_min, y_max, expect",
    [
        (33, 59, 0, 100, (0, 100, 0, 100)),  # bounded at both ends: the bounds
        # bounded below: a round tick mid top line, the limit beyond
        (0, 158, 0, None, (0, 160, 0, 140)),
        (98.2, 100, None, 100, (97.71, 100, 98, 100)),  # bounded above
        (143, 162, None, None, (135.83, 169.17, 140, 165)),  # free at both ends
    ],
)
def test_axis(dmin, dmax, y_min, y_max, expect):
    ax = axis(dmin, dmax, y_min, y_max, rows=4)
    assert (round(ax.lo, 2), round(ax.hi, 2), ax.bottom, ax.top) == expect
    assert ax.lo <= dmin and dmax <= ax.hi
    assert (ax.bottom_edge, ax.top_edge) == (y_min is not None, y_max is not None)


def test_free_ticks_sit_mid_line():
    """A free tick is the value at the middle of its end line."""
    for rows in (2, 4, 12):
        ax = axis(85.5, 350, None, None, rows)
        step = (ax.hi - ax.lo) / rows
        assert ax.top == pytest.approx(ax.hi - step / 2) and ax.bottom == pytest.approx(
            ax.lo + step / 2
        )


def test_layout_follows_the_rotation():
    assert layout(3600, 0.1) == (3600, 50, 1)  # 360°: a full line (72 columns), 5° a column
    assert layout(1800, 0.1) == (3600, 50, 1)  # 180°: half as wide (36 columns)
    assert layout(7200, 0.1)[0] == 3600  # 720°: two lines
    assert layout(100, 0.1) == (3600, 5, 1)  # short: the minimum width, 20 columns
    assert layout(10, 0.1) == (3600, 1, 2)  # very short: 2 columns an image


def test_plot_lines_and_wrapping():
    lines = series_plot(synthetic(7200), 1, 0.1, rows=4, title="spots/image")
    assert lines[0] == "spots/image"
    assert len(lines) == 1 + 2 * (4 + 1)  # two stacked plots, each 4 rows and an x axis
    assert lines[5].split()[0] == "1" and lines[5].split()[-1] == "3600"
    assert lines[10].split()[0] == "3601" and lines[10].split()[-1] == "7200"
    assert "·" in "".join(lines)  # a column with no data


def test_rows_are_bounded():
    with pytest.raises(ValueError):
        series_plot([1, 2, 3], rows=1)
    with pytest.raises(ValueError):
        series_plot([1, 2, 3], rows=13)


def test_colour_rows():
    lines = series_plot(
        [i * 100 / 59 for i in range(60)], 1, 6.0, y_min=0, y_max=100, rows=4, colour="truecolor"
    )
    assert "38;2;0;255;255" in lines[0] and "38;2;255;0;255" in lines[3]  # bounded: edge to edge
    assert "\x1b" not in "".join(series_plot([1, 2, 3], colour=False))


def test_caption():
    assert caption([5, 5, 5]) == "5 throughout"
    assert caption([1, 9, 4], 11) == "lowest 1 at image 11, highest 9 at image 12"


def test_colour_mode(monkeypatch):
    class Tty:
        def isatty(self):
            return True

    for name in ("NO_COLOR", "FORCE_COLOR", "MXMOD_COLOR", "COLORTERM", "TERM_PROGRAM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    assert colour_mode("auto", Tty()) == "256"  # macOS's Terminal.app: no COLORTERM
    monkeypatch.setenv("COLORTERM", "truecolor")
    assert colour_mode("auto", Tty()) == "truecolor"  # VS Code, iTerm2
    monkeypatch.setenv("MXMOD_COLOR", "256")
    assert colour_mode("auto", Tty()) == "256"
    monkeypatch.setenv("MXMOD_COLOR", "truecolor")
    monkeypatch.delenv("COLORTERM")
    assert colour_mode("auto", Tty()) == "truecolor"  # e.g. over ssh, which drops COLORTERM
    monkeypatch.setenv("NO_COLOR", "1")
    assert colour_mode("auto", Tty()) is None
    assert colour_mode("truecolor") == "truecolor" and colour_mode("none") is None


def test_demo(capsys):
    demo.run([], colour_mode("auto"))
    out = capsys.readouterr().out
    for heading in ("env:", "glyphs:", "colour:", "plots:"):
        assert heading in out
    assert "\x1b[" not in out  # captured: not a terminal, so no colour
    demo.run(["colour"], colour_mode("truecolor"), rows=2)
    out = capsys.readouterr().out
    assert "38;2;" in out and "plots:" not in out


def test_colour_runs_close_around_missing_data():
    """A bar after a missing-data dot keeps its own colour."""
    import re

    values = [50.0] * 30 + [None] * 30 + [50.0] * 30
    lines = series_plot(
        values, 1, 1.0, rows=2, y_min=0, y_max=100, colour="truecolor", turn=90, width=90
    )
    bottom = lines[1].split("│\x1b[0m", 1)[1]  # the bars, after the (dim) axis
    # every coloured run is opened and closed; the dot is plain
    assert bottom.count("\x1b[38;2;") == bottom.count("\x1b[0m") == 2
    assert "·" in re.sub(r"\x1b\[[^m]*m", "", bottom) and "\x1b[2;31m" not in bottom
