"""Curated phils, the compatibility check, validation and help. Needs DIALS."""

import shutil

import pytest

from knobs.backends.dials import curated
from knobs.backends.dials.check import capture, compare, definitions

pytestmark = pytest.mark.dials


@pytest.mark.parametrize("command", curated.PROGRAMS)
def test_check_passes(command):
    """The compatibility check on the pinned DIALS."""
    assert compare(command) == []


@pytest.mark.parametrize("command", curated.PROGRAMS)
def test_curated_files_are_current(command):
    """The committed phils are what the generator writes now (ignoring the header)."""
    text, stubs = curated.generate(command, "x")

    def body(t):
        return [line for line in t.splitlines() if not line.startswith("#")]

    on_disk = (curated.PHIL_DIR / f"{command}.phil").read_text()
    assert body(text) == body(on_disk)
    assert body(stubs) == body((curated.PHIL_DIR / f"{command}.owned.phil").read_text())


@pytest.fixture
def phil_copy(tmp_path, monkeypatch):
    """A writable copy of the phil directory, with the caches cleared around the test."""
    copy = tmp_path / "phil"
    shutil.copytree(curated.PHIL_DIR, copy)
    monkeypatch.setattr(curated, "PHIL_DIR", copy)
    for f in (curated.curated_scope, curated.owned_paths, curated.matching_scope):
        f.cache_clear()
    yield copy
    for f in (curated.curated_scope, curated.owned_paths, curated.matching_scope):
        f.cache_clear()


def test_check_finds_a_changed_default(phil_copy):
    path = phil_copy / "find_spots.phil"
    path.write_text(path.read_text().replace("sigma_strong = 3", "sigma_strong = 4"))
    assert any("sigma_strong: default '4', DIALS has '3'" in p for p in compare("find_spots"))


def test_check_finds_an_unclassified_output(monkeypatch):
    tables = curated.tables("report")
    monkeypatch.setattr(tables, "OWNED", {"input.*": "give inputs as positional arguments"})
    problems = compare("report")
    assert any("unclassified output or file parameter output.html" in p for p in problems)


def test_check_finds_a_renamed_nproc_path(monkeypatch):
    """The pattern spotfinder.mp.* still matches; the exact path --nproc sets doesn't."""
    monkeypatch.setattr("knobs.backends.dials.programs.find_spots.NPROC", "spotfinder.mp.nprocs")
    assert "--nproc's path spotfinder.mp.nprocs: not in dials.find_spots" in compare("find_spots")


def test_type_text_keeps_allow_none_false():
    """libtbx prints int(value_min=1, allow_none=False) as int(value_min=1)."""
    defs = definitions(capture("dials.find_spots").scope)
    converter = defs["spotfinder.filter.max_spot_size"].type
    assert str(converter) == "int(value_min=1)" and converter.allow_none is False
    text = curated.type_text(converter)
    reparsed = curated.parse(f"x = 1\n  .type = {text}\n").all_definitions()[0].object.type
    assert vars(reparsed) == vars(converter)


def test_owned_option_most_specific():
    assert curated.owned_option("find_spots", "output.shoeboxes") == "--no-shoeboxes"
    assert curated.owned_option("find_spots", "output.log") == ""
    assert curated.owned_option("find_spots", "spotfinder.mp.nproc") == "--nproc"
    assert curated.owned_option("find_spots", "spotfinder.threshold.algorithm") is None


# --- validation -----------------------------------------------------------------------------

from knobs.backends.dials.validate import validate


def phil(*args):
    return [{"kind": "phil", "value": a} for a in args]


def test_short_forms_become_full_paths(tmp_path):
    v = validate("find_spots", phil("sigma_strong=5", "kernel_size=5 5", "d_min=2"), tmp_path)
    assert v.errors == []
    assert v.args == [
        "spotfinder.threshold.dispersion.sigma_strong=5",
        "spotfinder.threshold.dispersion.kernel_size=5 5",
        "spotfinder.filter.d_min=2",
    ]
    assert {p["source"] for p in v.params} == {"cli"}


def test_files_and_order(tmp_path):
    (tmp_path / "a.phil").write_text("spotfinder.threshold.dispersion.sigma_strong = 4\n")
    args = [{"kind": "file", "value": "a.phil"}, *phil("sigma_strong=5")]
    v = validate("find_spots", args, tmp_path)
    assert v.args == [
        "spotfinder.threshold.dispersion.sigma_strong=4",
        "spotfinder.threshold.dispersion.sigma_strong=5",
    ]
    assert [p["source"] for p in v.params] == ["file:a.phil", "cli"]


@pytest.mark.parametrize(
    "command, arg, message",
    [
        ("find_spots", "nproc=4", "spotfinder.mp.nproc is set by knobs; use --nproc"),
        ("find_spots", "output.log=x.log", "output.log is set by knobs"),
        (
            "find_spots",
            "input.experiments=x.expt",
            "input.experiments is set by knobs; give inputs as positional arguments",
        ),
        (
            "index",
            "space_group=P43",
            "indexing.known_symmetry.space_group is set by knobs; use --space-group",
        ),
        ("merge", "d_min=2", "d_min is set by knobs; use --d-min"),
        (
            "merge",
            "r_free_flags.generate=True",
            "r_free_flags.generate is set by knobs; no R-free flags at merging",
        ),
        (
            "find_spots",
            "region_of_interest=1,2,3,4",
            "region_of_interest is not a knobs parameter for find_spots; see knobs find_spots --help, or run dials.find_spots directly",
        ),
        ("reindex", "hkl_offset=1,0,0", "hkl_offset is not a knobs parameter for reindex"),
        ("integrate", "algorithm=simple", "algorithm is ambiguous"),
        ("find_spots", "d_min=-1", "less than the minimum allowed value"),
        ("find_spots", "sigma_strong=abc", 'sigma_strong="abc"'),
    ],
)
def test_refusals(tmp_path, command, arg, message):
    v = validate(command, phil(arg), tmp_path)
    assert v.args == [] and len(v.errors) == 1
    assert message in v.errors[0]


def test_file_errors_name_file_and_line(tmp_path):
    (tmp_path / "old.phil").write_text(
        "indexing {\n  method = fft1d\n  known_symmetry.space_group = P43\n}\n"
    )
    v = validate("index", [{"kind": "file", "value": "old.phil"}], tmp_path)
    assert v.errors == [
        "old.phil, line 3: indexing.known_symmetry.space_group is set by knobs; use --space-group"
    ]
    assert v.args == []  # a file with any error contributes nothing


def test_quoted_values_survive(tmp_path):
    v = validate("merge", phil('project_name="my proj"'), tmp_path)
    assert v.args == ['output.project_name="my proj"']


@pytest.mark.parametrize("command", curated.PROGRAMS)
def test_manifest_matches_the_phil(command):
    """keys.json (read by help and completion) says what the curated phil says."""
    assert curated.keys(command) == curated.manifest(curated.curated_scope(command))
    assert list(curated.keys(command)) == list(curated.tables(command).CURATED)
