"""Each command's parameters (docs/programs.md), parsed as the command line does."""

import contextlib
import re

import click
import pytest

from knobs.cli import parse
from knobs.commands import COMMANDS, Signature
from mxmod_control.options import UsageError


@pytest.fixture
def ws(tmp_path):
    for name in (
        "imported.expt",
        "strong.refl",
        "integrated.expt",
        "integrated.refl",
        "scaled.expt",
        "scaled.refl",
        "x_00001.cbf",
    ):
        (tmp_path / name).write_text("{}")
    return tmp_path


INPUTS = {
    "import": ["x_#####.cbf"],
    "generate_mask": ["imported"],
    "find_spots": ["imported"],
    "index": ["imported", "strong"],
    "refine": ["scaled"],
    "integrate": ["integrated"],
    "symmetry": ["integrated"],
    "reindex": ["scaled"],
    "scale": ["integrated"],
    "merge": ["scaled"],
    "export": ["scaled"],
}


@contextlib.contextmanager
def bad(match):
    """A Click parameter error whose message (with the option's name) matches."""
    with pytest.raises(click.BadParameter) as e:
        yield
    assert re.search(match, e.value.format_message()), e.value.format_message()


def params(ws, command, *args):
    inputs = INPUTS[command]
    if command == "import" and "--image-range" not in args:
        args = (*args, "--image-range", "1,1")
    if command == "generate_mask" and not any(a.startswith("--untrusted") for a in args):
        args = (*args, "--untrusted-pixel", "0,0")
    return parse([command, *inputs, *args], ws).params


def test_pipeline_order_and_names():
    assert list(COMMANDS) == [
        "import", "generate_mask", "find_spots", "index", "refine", "integrate",
        "report", "symmetry", "reindex", "scale", "merge", "export",
    ]  # fmt: skip
    assert all(c.program == f"dials.{name}" for name, c in COMMANDS.items())


def test_signatures():
    sig = {name: c.signature for name, c in COMMANDS.items()}
    assert sig["import"] is Signature.IMAGES
    assert sig["generate_mask"] is sig["find_spots"] is Signature.EXPT
    assert sig["integrate"] is Signature.PAIR_OR_EXPT
    # symmetry: several crystals, combined
    assert sig["scale"] is sig["symmetry"] is Signature.PAIRS
    assert {n for n, s in sig.items() if s is Signature.PAIR} == {
        "index", "refine", "report", "reindex", "merge", "export",
    }  # fmt: skip


def test_import_range(ws):
    assert params(ws, "import", "--image-range", "1,1")["image_range"] == (1, 1)
    for value in ("0,10", "10,5", "1", "1,2,3", "a,b"):
        with bad("--image-range"):
            params(ws, "import", "--image-range", value)


def test_generate_mask_shapes(ws):
    v = params(
        ws, "generate_mask",
        "--untrusted-circle", "729.3,866,40.2",
        "--untrusted-circle", "1,2,3",
        "--untrusted-rectangle", "0,0,10,5",
        "--untrusted-polygon", "0,0,10,0,5,5",
        "--untrusted-pixel", "2778,4213",
    )  # fmt: skip
    assert v["untrusted_circle"] == [(729.3, 866.0, 40.2), (1.0, 2.0, 3.0)]
    assert v["untrusted_rectangle"] == [(0.0, 0.0, 10.0, 5.0)]
    assert v["untrusted_polygon"] == [((0.0, 0.0), (10.0, 0.0), (5.0, 5.0))]
    assert v["untrusted_pixel"] == [(2778, 4213)]


@pytest.mark.parametrize(
    "flag, value",
    [
        ("--untrusted-circle", "1,2,0"),
        ("--untrusted-rectangle", "10,0,0,5"),
        ("--untrusted-polygon", "0,0,1,1"),
        ("--untrusted-polygon", "0,0,1,1,2"),
        ("--untrusted-pixel", "-1,2"),
        ("--untrusted-pixel", "1.5,2"),
    ],
)
def test_generate_mask_errors(ws, flag, value):
    with bad(flag):
        params(ws, "generate_mask", flag, value)


def test_find_spots_defaults(ws):
    assert params(ws, "find_spots") == {
        "min_spot_size": 3,
        "max_spot_size": None,
        "max_separation": None,
        "no_shoeboxes": False,
    }
    assert params(ws, "find_spots", "--max-separation", "0")["max_separation"] == 0


def test_index(ws):
    v = params(ws, "index", "--space-group", "P 43", "--known-cell", "78,78,37,90,90,90")
    assert v["space_group"] == "P 43" and v["known_cell"] == (78, 78, 37, 90, 90, 90)
    with bad("--known-cell"):
        params(ws, "index", "--known-cell", "78,78,37,90,90,180")


def test_refine_static_with_interval(ws):
    assert params(ws, "refine", "--interval", "10")["interval"] == 10
    with pytest.raises(UsageError, match="--static and --interval"):
        params(ws, "refine", "--static", "--interval", "10")


def test_resolution_order(ws):
    for cmd in ("integrate", "scale", "merge"):
        with pytest.raises(UsageError, match="--d-max"):
            params(ws, cmd, "--d-min", "3", "--d-max", "2")


def test_report_defaults(ws):
    """Reports are opt-in for every command, whatever DIALS's own defaults."""
    for cmd in ("integrate", "symmetry", "scale", "merge"):
        assert params(ws, cmd)["report"] is False, cmd
        assert params(ws, cmd, "--report")["report"] is True, cmd


def test_scale(ws):
    v = params(
        ws,
        "scale",
        "--exclude",
        "0:101:120",
        "--exclude",
        "1:1:5",
        "--absorption-level",
        "high",
        "--anomalous",
    )
    assert (
        v["exclude"] == ["0:101:120", "1:1:5"]
        and v["absorption_level"] == "high"
        and v["anomalous"]
    )
    with bad("--exclude"):
        params(ws, "scale", "--exclude", "0:120:101")
    with bad("--absorption-level"):
        params(ws, "scale", "--absorption-level", "huge")
    with pytest.raises(UsageError, match="--no-absorption and --absorption-level"):
        params(ws, "scale", "--no-absorption", "--absorption-level", "low")


def test_reindex_exclusions(ws):
    (ws / "model.pdb").write_text("")
    for other in (["--change-of-basis", "b,a,-c"], ["--space-group", "P4"]):
        with pytest.raises(UsageError, match="--reference and"):
            params(ws, "reindex", "--reference", "model.pdb", *other)
    assert (
        params(ws, "reindex", "--change-of-basis", "b,a,-c", "--space-group", "P4")[
            "change_of_basis"
        ]
        == "b,a,-c"
    )


def test_export(ws):
    v = params(
        ws, "export", "--partiality-threshold", "0.99", "--min-isigi", "-3", "--d-min", "1.8"
    )
    assert v == {"partiality_threshold": 0.99, "min_isigi": -3, "d_min": 1.8}
    with bad("--partiality-threshold"):
        params(ws, "export", "--partiality-threshold", "1.5")


def test_report_has_no_parameters():
    assert COMMANDS["report"].params == ()
