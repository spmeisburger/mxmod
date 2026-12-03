"""Short forms and signature checks."""

import pytest

from knobs.commands import COMMANDS
from knobs.inputs import resolve, resolve_reference
from mxmod_control.options import UsageError


@pytest.fixture
def ws(tmp_path):
    def make(*names):
        for name in names:
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}")
        return tmp_path

    return make


def inputs(command, *args, cwd, backend="dials"):
    return resolve(COMMANDS[command], list(args), cwd, backend)


def test_stem_expands_to_what_the_command_reads(ws):
    cwd = ws("imported.expt", "strong.refl", "indexed.expt", "indexed.refl")
    assert inputs("find_spots", "imported", cwd=cwd).experiments == ["imported.expt"]
    i = inputs("index", "imported", "strong", cwd=cwd)
    assert (i.experiments, i.reflections) == (["imported.expt"], ["strong.refl"])
    i = inputs("refine", "indexed", cwd=cwd)
    assert (i.experiments, i.reflections) == (["indexed.expt"], ["indexed.refl"])


def test_two_stems_give_the_experiments_and_the_reflections(ws):
    """Every step writes a pair (find_spots too), so a stem may hold both: with two stems for one
    pair, in either order, the experiments-only stem gives the experiments and the other the
    reflections; when that's ambiguous (two full pairs) it's an error."""
    cwd = ws("imported.expt", "strong.expt", "strong.refl")
    i = inputs("index", "imported", "strong", cwd=cwd)
    assert (i.experiments, i.reflections) == (["imported.expt"], ["strong.refl"])
    i = inputs("index", "strong", cwd=cwd)  # the normal form: one stem
    assert (i.experiments, i.reflections) == (["strong.expt"], ["strong.refl"])
    i = inputs("index", "strong", "imported", cwd=cwd)  # the order doesn't matter
    assert (i.experiments, i.reflections) == (["imported.expt"], ["strong.refl"])
    (cwd / "imported.refl").write_text("{}")  # both stems pairs: which experiments? refused
    with pytest.raises(UsageError, match="index needs an experiments file and a reflections file"):
        inputs("index", "imported", "strong", cwd=cwd)


def test_mxi_prefers_a_stems_rflx(ws):
    """With mxi, one stem of a command reading a pair means its .rflx where there is one, the pair
    kept for the checks; two stems, named files and DIALS mean the pair."""
    cwd = ws(
        "indexed.expt", "indexed.refl", "indexed.rflx", "only.rflx", "imported.expt", "strong.refl"
    )
    i = inputs("refine", "indexed", cwd=cwd, backend="mxi")
    assert (i.rflx, i.experiments, i.reflections, i.files) == (
        ["indexed.rflx"],
        ["indexed.expt"],
        ["indexed.refl"],
        ["indexed.rflx"],
    )
    assert inputs("refine", "only", cwd=cwd, backend="mxi").rflx == ["only.rflx"]  # no pair needed
    assert inputs("refine", "indexed", cwd=cwd).rflx == []  # DIALS: the pair
    # named
    assert inputs("refine", "indexed.expt", "indexed.refl", cwd=cwd, backend="mxi").rflx == []
    assert inputs("index", "imported", "strong", cwd=cwd, backend="mxi").rflx == []  # two stems
    # reads experiments only
    assert inputs("find_spots", "indexed", cwd=cwd, backend="mxi").rflx == []
    # named
    assert inputs("refine", "indexed.rflx", cwd=cwd, backend="mxi").rflx == ["indexed.rflx"]
    with pytest.raises(UsageError, match="indexed.rflx: an mxi file, which dials can't read"):
        inputs("refine", "indexed.rflx", cwd=cwd)
    with pytest.raises(UsageError, match="a .rflx is the whole input"):
        inputs("index", "imported.expt", "indexed.rflx", cwd=cwd, backend="mxi")


def test_experiments_only_command_ignores_reflections_of_stem(ws):
    cwd = ws("indexed.expt", "indexed.refl")
    i = inputs("find_spots", "indexed", cwd=cwd)
    assert (i.experiments, i.reflections) == (["indexed.expt"], [])


def test_paths_in_stems(ws):
    cwd = ws("a/imported.expt")
    assert inputs("find_spots", "a/imported", cwd=cwd).experiments == ["a/imported.expt"]


def test_full_names_taken_at_face_value(ws):
    cwd = ws("indexed.expt", "other.refl")
    i = inputs("refine", "indexed.expt", "other.refl", cwd=cwd)
    assert (i.experiments, i.reflections) == (["indexed.expt"], ["other.refl"])


def test_missing(ws):
    cwd = ws()
    with pytest.raises(UsageError, match="no such file: x.expt"):
        inputs("find_spots", "x.expt", cwd=cwd)
    with pytest.raises(UsageError, match="no imported.expt or imported.refl"):
        inputs("refine", "imported", cwd=cwd)
    with pytest.raises(UsageError, match=r"no imported.expt \(from"):
        inputs("find_spots", "imported", cwd=cwd)


def test_no_inputs_gives_an_example(ws):
    with pytest.raises(
        UsageError,
        match=r"index needs an experiments file and a reflections file \(e.g. knobs index strong\)",
    ):
        inputs("index", cwd=ws())


def test_reflections_to_experiments_only_command(ws):
    cwd = ws("strong.refl")
    with pytest.raises(UsageError, match="find_spots reads no reflections file"):
        inputs("find_spots", "strong.refl", cwd=cwd)


def test_reindex_experiments_only_message(ws):
    cwd = ws("scaled.expt", "scaled.refl")
    with pytest.raises(UsageError) as e:
        inputs("reindex", "scaled.expt", cwd=cwd)
    msg = str(e.value)
    assert msg.startswith(
        "reindex needs an experiments file and a reflections file; got scaled.expt only."
    )
    assert "knobs reindex scaled    (expands to scaled.expt + scaled.refl)" in msg
    assert "If that's what you need: dials.reindex scaled.expt ..." in msg


def test_pair_too_many(ws):
    cwd = ws("a.expt", "a.refl", "b.expt", "b.refl")
    with pytest.raises(UsageError, match="got a.expt, b.expt, a.refl, b.refl"):
        inputs("merge", "a", "b", cwd=cwd)


def test_integrate_experiments_only(ws):
    cwd = ws("integrated.expt", "refined.expt", "refined.refl")
    i = inputs("integrate", "integrated", cwd=cwd)
    assert (i.experiments, i.reflections) == (["integrated.expt"], [])
    assert inputs("integrate", "refined", cwd=cwd).reflections == ["refined.refl"]


def test_scale_pairs(ws):
    cwd = ws(
        "ds1/integrated.expt", "ds1/integrated.refl", "ds2/integrated.expt", "ds2/integrated.refl"
    )
    i = inputs("scale", "ds1/integrated", "ds2/integrated", cwd=cwd)
    assert i.experiments == ["ds1/integrated.expt", "ds2/integrated.expt"]
    assert i.reflections == ["ds1/integrated.refl", "ds2/integrated.refl"]
    with pytest.raises(UsageError, match="one or more pairs"):
        inputs("scale", "ds1/integrated", "ds2/integrated.expt", cwd=cwd)


def test_import_takes_images(ws):
    i = inputs("import", "data/x_#####.cbf", "b_master.h5", cwd=ws())
    assert i.images == ["data/x_#####.cbf", "b_master.h5"]
    with pytest.raises(UsageError, match="import needs image files or templates"):
        inputs("import", cwd=ws())


def test_reference(ws):
    cwd = ws("model.pdb", "ref.expt", "ref.refl", "half.expt")
    assert resolve_reference("model.pdb", cwd).files == ("model.pdb",)
    r = resolve_reference("ref", cwd)
    assert r.files == ("ref.expt", "ref.refl") and r.is_dials
    with pytest.raises(UsageError, match="as a stem: --reference ref"):
        resolve_reference("ref.expt", cwd)
    with pytest.raises(UsageError, match="no half.refl"):
        resolve_reference("half", cwd)
    with pytest.raises(UsageError, match="no such file: other.mtz"):
        resolve_reference("other.mtz", cwd)
