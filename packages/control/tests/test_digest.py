"""The summary box: the standard width, marks outside it, keyed values aligned."""

import re

from mxmod_control import digest
from mxmod_control.sidecar import Record


def test_summary_box():
    results = [
        "",
        digest.kv("Space group", digest.v("P 41")),
        digest.kv("RMSD", "0.86 px", mark=True),
        "",
        "",
        "Plot title",
        digest.kv("Unit cell", "word " * 30),
        "",
    ]
    lines = digest._box("Summary (dials.x)", results)
    assert lines[0].startswith("  ╭─ Summary (dials.x) ─") and lines[-1].startswith("  ╰─")
    # the standard width, the frame closed on the right
    assert all(len(line) == 88 for line in lines)
    # leading blank dropped; values in one column
    assert lines[1] == "  │ Space group:  P 41".ljust(86) + " │"
    # keys right-aligned; the mark in the gutter, outside the box
    assert lines[2].startswith("! │        RMSD:  0.86 px")
    # blank rows never two in a row
    assert lines[3] == "  │" + " " * 84 + "│" and lines[4].startswith("  │ Plot title ")
    assert lines[5].startswith("  │   Unit cell:  word") and lines[6].startswith(
        "  │               word"
    )  # wrapped under the value
    assert lines[-2].startswith("  │ ") and lines[-2].strip("│ ") != ""  # trailing blank dropped


def test_job_and_end_lines_are_keyed():
    record = Record(
        {"command": "x", "command_line": ["toy", "x", "in"]},
        footer={"outputs": [{"path": "a.refl"}], "resources": {"wall": 3}},
    )
    assert digest.job_lines(record, "toy.x.jsonl")[1] == "Command: toy x in"
    assert digest.end_lines(record, "toy.x.jsonl") == ["Wrote: a.refl", "Time: 3 s"]


def test_values_coloured_the_rest_dim():
    """A tagging style shows each run's role; padding counts only the visible text."""
    style = lambda text, role: f"<{role}>{text}</>" if role in ("value", "dim") else text
    results = [
        digest.kv("Cutoff", f"{digest.v('none')} suggested (outer CC½ {digest.v(0.72)} ≥ 0.3)"),
        *digest.table([("Resolution", ["88.50–1.10", None])], header=("Overall", "Low")),
    ]
    lines = digest._box("Summary (dials.scale)", results, style)
    # the title dim, with the frame
    assert lines[0] == "  <dim>╭─ Summary (dials.scale) " + "─" * 60 + "╮</>"
    assert lines[1].startswith(
        "  <dim>│</> <dim>Cutoff:  </><value>none</><dim> suggested (outer CC½ </><value>0.72</><dim> ≥ 0.3)</>"
    )
    assert "Overall  Low</>" in lines[2] and "<value>" not in lines[2]  # the header row dim
    assert "<dim>Resolution  </><value>88.50–1.10</><dim>    —</>" in lines[3]  # a missing cell dim
    plain = [re.sub(r"</?\w*>", "", line) for line in lines]
    assert all(len(line) == 88 for line in plain)
