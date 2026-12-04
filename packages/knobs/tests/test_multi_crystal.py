"""Several crystals combined at symmetry: the inputs decide cosym; knobs
checks the cells agree; DIALS runs dials.cosym then dials.symmetry (laue_group=None), mxi runs
mxi combine (a pair without its .rflx converted first), mxi symmetry and mxi convert. mxi scale joins
several data sets the same way (no cosym)."""

import json
import shutil

import pytest

from knobs import cells
from knobs.cli import main
from knobs.commands import COMMANDS
from knobs.inputs import resolve
from mxmod_control.sidecar import read as sidecar_read

SYMMETRY = COMMANDS["symmetry"]
SCALE = COMMANDS["scale"]


def experiment_list(cell=(88.4, 88.4, 39.9), crystals=1):
    a, b, c = cell
    crystal = {
        "real_space_a": [a, 0, 0],
        "real_space_b": [0, b, 0],
        "real_space_c": [0, 0, c],
        "space_group_hall_symbol": " P 1",
    }
    return {
        "experiment": [{"crystal": i} for i in range(crystals)],
        "crystal": [crystal] * crystals,
    }


def expt(path, cell=(88.4, 88.4, 39.9), crystals=1):
    path.write_text(json.dumps(experiment_list(cell, crystals)))


def _encode(group, value):
    """A JSON value as mxi encodes it in a .rflx (rflx.decode's inverse, for what tests need)."""
    import h5py

    from knobs.backends.mxi.rflx import _escape

    items = enumerate(value) if isinstance(value, list) else value.items()
    group.attrs["__type__"] = "list" if isinstance(value, list) else "dict"
    if isinstance(value, list):
        group.attrs["__len__"] = len(value)
    for key, v in items:
        name = str(key) if isinstance(value, list) else _escape(key)
        if isinstance(v, dict) or (
            isinstance(v, list) and any(not isinstance(x, (int, float)) for x in v)
        ):
            _encode(group.create_group(name), v)
        elif v is None:
            group.attrs[name] = h5py.Empty("f")
        else:
            group.attrs[name] = v


def write_rflx(path, experiments):
    """A .rflx holding an experiment list (what the plans' checks read)."""
    import h5py

    with h5py.File(path, "w") as f:
        f.attrs["format_version"] = "1"
        _encode(f.create_group("experiments"), experiments)


def crystals(tmp_path, *stems, rflx=True, cell=None):
    for i, stem in enumerate(stems):
        data = experiment_list(cell if cell and i else (88.4, 88.4, 39.9))
        (tmp_path / f"{stem}.expt").write_text(json.dumps(data))
        (tmp_path / f"{stem}.refl").write_bytes(b"refl")
        if rflx:
            write_rflx(tmp_path / f"{stem}.rflx", data)


def test_several_stems_resolve_each_on_its_own(tmp_path):
    """symmetry takes several pairs; with mxi, each stem its .rflx where there is one."""
    crystals(tmp_path, "A_integrated", "B_integrated")
    dials = resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path)
    assert dials.experiments == ["A_integrated.expt", "B_integrated.expt"] and not dials.rflx
    mxi = resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path, "mxi")
    assert mxi.rflx == ["A_integrated.rflx", "B_integrated.rflx"]
    assert mxi.experiments == []  # the pairs beside them aren't read
    (tmp_path / "B_integrated.rflx").unlink()
    mixed = resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path, "mxi")
    # the plan converts it; the order given kept
    assert mixed.rflx == ["A_integrated.rflx"] and mixed.experiments == ["B_integrated.expt"]
    assert mixed.sets == ["A_integrated.rflx", "B_integrated.expt"]


def test_cells_compared(tmp_path):
    expt(tmp_path / "a.expt")
    expt(tmp_path / "b.expt", cell=(88.9, 88.4, 39.9))  # 0.6%
    expt(tmp_path / "c.expt", cell=(92.8, 88.4, 39.9))  # 5%
    assert cells.mismatched(["a.expt", "b.expt"], tmp_path) == []
    (error,) = cells.mismatched(["a.expt", "b.expt", "c.expt"], tmp_path)
    assert error.startswith("c.expt: its cell differs from a.expt's by 5%")
    # unreadable: the backend's checks apply
    assert cells.mismatched(["a.expt", "missing.expt"], tmp_path) == []


def mxi_job(*stems, inputs, command="symmetry"):
    params = {"max_delta": None, "report": False}
    if command == "scale":
        params = {"report": False, "d_min": None, "d_max": None, "anomalous": False, "exclude": [], "absorption_level": None,
                  "no_absorption": False, "two_theta_refine": True}  # fmt: skip
    return {
        "command": command,
        "params": params,
        "given": [],
        "inputs": inputs,
        "options": {"prefix": None, "outdir": None, "nproc": 4, "rflx": None},
        "backend_args": [],
    }


def test_mxi_combines_several_crystals(tmp_path, monkeypatch):
    from knobs.backends.mxi import symmetry

    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated", "B_integrated")
    p = symmetry.plan(
        mxi_job(
            inputs=resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path, "mxi").__dict__
        )
    )
    assert not p.errors
    assert [s.program for s in p.steps] == [
        "mxi combine",
        "mxi symmetry",
        "mxi convert",
    ] and p.main_index == 1
    assert p.steps[0].words() == [
        "A_integrated.rflx",
        "B_integrated.rflx",
        "-o",
        "mxi.combined.rflx",
        "-j",
        "4",
    ]
    # several crystals: cosym
    assert p.main.words()[0] == "mxi.combined.rflx" and "--no-cosym" not in p.main.words()
    assert "mxi.combined.rflx" in p.transient() and "mxi.combined.rflx" not in p.outputs
    one = symmetry.plan(
        mxi_job(inputs=resolve(SYMMETRY, ["A_integrated"], tmp_path, "mxi").__dict__)
    )
    assert "--no-cosym" in one.main.words() and one.combine is None  # one sample: pooled as it is


def test_mxi_converts_a_pair_before_combining(tmp_path, monkeypatch):
    """A stem with only the pair (integrated by DIALS, or reindexed) is converted to a .rflx for mxi
    combine, in the order given; a crystal in another directory is taken as it is."""
    from knobs.backends.mxi import symmetry

    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated")
    crystals(tmp_path, "B_integrated", rflx=False)
    (tmp_path / "C").mkdir()
    crystals(tmp_path / "C", "integrated")
    inputs = resolve(
        SYMMETRY, ["A_integrated", "B_integrated", "C/integrated"], tmp_path, "mxi"
    ).__dict__
    p = symmetry.plan(mxi_job(inputs=inputs))
    assert not p.errors
    assert [s.program for s in p.steps] == [
        "mxi convert",
        "mxi combine",
        "mxi symmetry",
        "mxi convert",
    ]
    assert p.steps[0].words() == [
        "B_integrated.expt",
        "B_integrated.refl",
        "-o",
        "mxi.converted.2.rflx",
        "-j",
        "4",
    ]
    assert p.combine.words()[:3] == [
        "A_integrated.rflx",
        "mxi.converted.2.rflx",
        "C/integrated.rflx",
    ]
    assert {"mxi.converted.2.rflx", "mxi.combined.rflx"} <= set(
        p.transient()
    ) and "mxi.converted.2.rflx" not in p.outputs
    assert p.files_read == [
        "A_integrated.rflx",
        "B_integrated.expt",
        "B_integrated.refl",
        "C/integrated.rflx",
    ]


def test_mxi_pairs_named_files_in_order(tmp_path, monkeypatch):
    """Files named whose stems differ are paired in the order given, as DIALS pairs them."""
    from knobs.backends.mxi import symmetry

    monkeypatch.chdir(tmp_path)
    for name in ("A", "B"):
        expt(tmp_path / f"{name}.expt")
    for name in ("A_copy", "B_copy"):
        (tmp_path / f"{name}.refl").write_bytes(b"refl")
    named = ["A.expt", "A_copy.refl", "B.expt", "B_copy.refl"]
    p = symmetry.plan(mxi_job(inputs=resolve(SYMMETRY, named, tmp_path, "mxi").__dict__))
    assert not p.errors
    assert [s.words()[:2] for s in p.steps[:2]] == [
        ["A.expt", "A_copy.refl"],
        ["B.expt", "B_copy.refl"],
    ]


def test_mxi_scale_joins_several_data_sets(tmp_path, monkeypatch):
    """Data sets already in one setting (reindexed: DIALS pairs) joined for mxi scale, no cosym;
    their cells checked; one data set read as it is."""
    from knobs.backends.mxi import scale

    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_reindexed", "B_reindexed", rflx=False)
    inputs = resolve(SCALE, ["A_reindexed", "B_reindexed"], tmp_path, "mxi").__dict__
    p = scale.plan(mxi_job(inputs=inputs, command="scale"))
    assert not p.errors
    assert [s.program for s in p.steps] == [
        "mxi convert",
        "mxi convert",
        "mxi combine",
        "mxi scale",
        "mxi convert",
    ]
    assert p.main.words()[0] == "mxi.combined.rflx"
    # D's differs
    crystals(tmp_path, "A_reindexed", "D_reindexed", rflx=False, cell=(92.8, 88.4, 39.9))
    inputs = resolve(SCALE, ["A_reindexed", "D_reindexed"], tmp_path, "mxi").__dict__
    assert any(
        "its cell differs from A_reindexed.expt's by 5%" in e
        for e in scale.plan(mxi_job(inputs=inputs, command="scale")).errors
    )
    expt(tmp_path / "E_reindexed.expt")  # another space group: refused, as dials.scale refuses it
    data = json.loads((tmp_path / "E_reindexed.expt").read_text())
    data["crystal"][0]["space_group_hall_symbol"] = " P 4w"
    (tmp_path / "E_reindexed.expt").write_text(json.dumps(data))
    (tmp_path / "E_reindexed.refl").write_bytes(b"refl")
    inputs = resolve(SCALE, ["A_reindexed", "E_reindexed"], tmp_path, "mxi").__dict__
    (error,) = scale.plan(mxi_job(inputs=inputs, command="scale")).errors
    assert error.startswith(
        "E_reindexed.expt: in space group Hall 'P 4w', A_reindexed.expt in 'P 1'"
    )
    one = scale.plan(
        mxi_job(inputs=resolve(SCALE, ["A_reindexed"], tmp_path, "mxi").__dict__, command="scale")
    )
    assert one.combine is None and one.main.words()[:2] == ["A_reindexed.expt", "A_reindexed.refl"]


def test_mxi_refuses_crystals_whose_cells_differ(tmp_path, monkeypatch):
    from knobs.backends.mxi import symmetry

    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated", "B_integrated", cell=(92.8, 88.4, 39.9))
    inputs = resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path, "mxi").__dict__
    assert any(
        "its cell differs from A_integrated.rflx's by 5%" in e
        for e in symmetry.plan(mxi_job(inputs=inputs)).errors
    )


@pytest.mark.dials
def test_dials_runs_cosym_then_symmetry(tmp_path, monkeypatch, capsys):
    """The plan (a dry run): dials.cosym on every pair, clustering off; then dials.symmetry with the
    Laue group from the file. --phil is cosym's (dimensions); a cell 5% apart is refused."""
    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated", "B_integrated", rflx=False)
    assert (
        main(["--dry-run", "symmetry", "A_integrated", "B_integrated", "--phil", "dimensions=2"])
        == 0
    )
    out = capsys.readouterr().out
    assert (
        "dials.cosym A_integrated.expt A_integrated.refl B_integrated.expt B_integrated.refl dimensions=2 unit_cell_clustering.threshold=None"
        in out
    )
    assert "then: dials.symmetry symmetrized.expt symmetrized.refl laue_group=None" in out
    # dials.symmetry has no dimensions
    assert main(["--dry-run", "symmetry", "A_integrated", "--phil", "dimensions=2"]) == 2
    assert "dimensions is not a knobs parameter for symmetry" in capsys.readouterr().err
    expt(tmp_path / "B_integrated.expt", cell=(92.8, 88.4, 39.9))
    assert main(["--dry-run", "symmetry", "A_integrated", "B_integrated"]) == 2
    assert (
        "B_integrated.expt: its cell differs from A_integrated.expt's by 5%"
        in capsys.readouterr().err
    )


@pytest.mark.dials
def test_dials_symmetry_of_two_crystals(pipeline, pipeline2, tmp_path, monkeypatch):
    """Two data sets (mac1 images 1–25 and 26–50, each indexed and integrated on its own), as two
    crystals: dials.cosym (one setting, the Laue group), then dials.symmetry (the space group)."""
    for name, (root, codes) in (("A", pipeline), ("B", pipeline2)):
        assert codes == [0] * 6
        for ext in ("expt", "refl"):
            shutil.copy(root / f"integrated.{ext}", tmp_path / f"{name}_integrated.{ext}")
    (tmp_path / "data").symlink_to(pipeline[0] / "data")
    monkeypatch.chdir(tmp_path)
    assert main(["symmetry", "A_integrated", "B_integrated"]) == 0
    rec = sidecar_read(tmp_path / "knobs.symmetry.jsonl")
    assert (
        rec.status == "ok"
        and rec.header["backend"] == "dials.cosym"
        and "summary_error" not in rec.footer
    )
    assert [p["backend"] for p in rec.plan] == ["dials.cosym", "dials.symmetry"]
    r = rec.footer["summary"]["results"]
    assert (
        r["laue_group"] == "P 4/m"
        and r["space_group"][0] in ("P 41", "P 43")
        and r["absences"] == "checked"
    )
    assert len(rec.footer["experiments"]) == 2 and all(
        e["crystal"] is not None for e in rec.footer["experiments"]
    )
    assert (
        rec.steps[0]["artifacts"]["dials"]["dimensions"] >= 1
        and r["subgroup_scores"][0]["group"] == "P 4/m"
    )


@pytest.mark.mxi
@pytest.mark.dials
def test_mxi_symmetry_of_two_crystals(mac1_h5, tmp_path, monkeypatch):
    """CHESS images 1–40 and 41–80, each processed with mxi on its own (a prefix each), as two
    crystals: mxi combine, mxi symmetry (cosym, then the space group), mxi convert; the combined
    file removed, combine's lines in the log. (Two 4° wedges are too thin for the Laue group: mxi
    finds C 1 2/m 1, where the full data give P 4/m; the job's mechanics are what's tested.)"""
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    monkeypatch.chdir(tmp_path)
    for name, first, last in (("A", 1, 40), ("B", 41, 80)):
        assert (
            main(
                [
                    "--prefix",
                    name,
                    "import",
                    f"h5/{mac1_h5.name}",
                    "--image-range",
                    f"{first},{last}",
                    "--phil",
                    "geometry.goniometer.axis=-1,0,0",
                ]
            )
            == 0
        )
        for step in (
            ["find_spots", f"{name}_imported"],
            ["index", f"{name}_strong"],
            ["refine", f"{name}_indexed"],
            ["integrate", f"{name}_refined"],
        ):
            assert main(["--backend", "mxi", "--prefix", name, "--nproc", "4", *step]) == 0, (
                name,
                step,
            )
    assert main(["--backend", "mxi", "symmetry", "A_integrated", "B_integrated"]) == 0
    rec = sidecar_read(tmp_path / "knobs.symmetry.jsonl")
    assert (
        rec.status == "ok"
        and rec.header["backend"] == "mxi symmetry"
        and "summary_error" not in rec.footer
    )
    assert [p["backend"] for p in rec.plan] == ["mxi combine", "mxi symmetry", "mxi convert"]
    r = rec.footer["summary"]["results"]
    assert r["laue_group"] and r["space_group"] and r["absences"]
    # the crystals; their sweeps' experiments of unindexed spots left out
    assert len(rec.footer["experiments"]) == 2
    assert not (tmp_path / "mxi.combined.rflx").exists()
    assert (
        (tmp_path / "mxi.symmetry.log")
        .read_text()
        .startswith("--- mxi combine A_integrated.rflx B_integrated.rflx")
    )
    # knobs's file actions: combine's output into the log, mxi's log moved, the
    # combined file removed after the steps
    assert {
        "action": "output",
        "paths": [],
        "into": "mxi.symmetry.log",
        "how": "prepend",
    } in rec.steps[0]["actions"]
    assert {
        "action": "move",
        "paths": ["mxi_symmetry.log"],
        "into": "mxi.symmetry.log",
    } in rec.steps[1]["actions"]
    assert rec.footer["actions"] == [{"action": "remove", "paths": ["mxi.combined.rflx"]}]
    # B as a DIALS pair only (as integrated by DIALS, or reindexed): converted first
    for ext in ("expt", "refl"):
        shutil.copy(tmp_path / f"B_integrated.{ext}", tmp_path / f"P_integrated.{ext}")
    assert (
        main(["--backend", "mxi", "--prefix", "p", "symmetry", "A_integrated", "P_integrated"]) == 0
    )
    rec = sidecar_read(tmp_path / "p_knobs.symmetry.jsonl")
    assert rec.status == "ok" and [p["backend"] for p in rec.plan] == [
        "mxi convert",
        "mxi combine",
        "mxi symmetry",
        "mxi convert",
    ]
    assert rec.footer["actions"] == [
        {"action": "remove", "paths": [f]}
        for f in ("p_mxi.converted.2.rflx", "p_mxi.combined.rflx")
    ]
    log = (tmp_path / "p_mxi.symmetry.log").read_text()
    assert (
        log.startswith("--- mxi convert P_integrated.expt P_integrated.refl")
        and "--- mxi combine A_integrated.rflx" in log
    )
    # mxi scale on two symmetrized sets, A's as mxi's file and C's (A's images again, imported anew)
    # as a pair only, joined the same way. (B's 4° alone has no observations mxi scale can fit.)
    axis = "geometry.goniometer.axis=-1,0,0"
    assert (
        main(
            [
                "--prefix",
                "C",
                "import",
                f"h5/{mac1_h5.name}",
                "--image-range",
                "1,40",
                "--phil",
                axis,
            ]
        )
        == 0
    )
    for step in (
        ["find_spots", "C_imported"],
        ["index", "C_strong"],
        ["refine", "C_indexed"],
        ["integrate", "C_refined"],
    ):
        assert main(["--backend", "mxi", "--prefix", "C", "--nproc", "4", *step]) == 0, step
    for name in ("A", "C"):
        assert main(["--backend", "mxi", "--prefix", name, "symmetry", f"{name}_integrated"]) == 0
    (tmp_path / "C_symmetrized.rflx").unlink()
    assert (
        main(["--backend", "mxi", "--prefix", "s", "scale", "A_symmetrized", "C_symmetrized"]) == 0
    )
    rec = sidecar_read(tmp_path / "s_knobs.scale.jsonl")
    assert rec.status == "ok" and [p["backend"] for p in rec.plan] == [
        "mxi convert",
        "mxi combine",
        "mxi scale",
        "mxi convert",
    ]
    assert "table1" in rec.footer["summary"]["results"] and len(rec.footer["experiments"]) == 2
    assert not list(tmp_path.glob("*mxi.co*.rflx"))


def test_mxi_plans_read_the_rflx_not_the_pair_beside(tmp_path, monkeypatch):
    """Given a .rflx, the plans read its experiment list (cells, grouping) and keep the data sets'
    order: the same plan with or without the pair beside it."""
    from knobs.backends.mxi import refine, symmetry

    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A", "C", cell=(92.8, 88.4, 39.9))
    crystals(tmp_path, "B", rflx=False)
    shared = experiment_list(crystals=2)
    shared["experiment"] = [{"crystal": 0}, {"crystal": 0}, {"crystal": None}]
    (tmp_path / "R.expt").write_text(json.dumps(shared))
    (tmp_path / "R.refl").write_bytes(b"refl")
    write_rflx(tmp_path / "R.rflx", shared)
    refine_params = {"static": True, "interval": None, "no_crystal": False, "no_detector": False,
                     "no_beam": False}  # fmt: skip

    def plans():
        sym = symmetry.plan(
            mxi_job(inputs=resolve(SYMMETRY, ["A", "B", "C"], tmp_path, "mxi").__dict__)
        )
        job = mxi_job(inputs=resolve(COMMANDS["refine"], ["R"], tmp_path, "mxi").__dict__)
        job["params"] = refine_params
        ref = refine.plan(job)
        return [s.words() for s in sym.steps], sym.errors, ref.main.words()

    before = plans()
    assert before[0][1][:3] == ["A.rflx", "mxi.converted.2.rflx", "C.rflx"]
    assert any("C.rflx: its cell differs from A.rflx's by 5%" in e for e in before[1])
    assert "--shared-crystal" in before[2]
    for stem in ("A", "C", "R"):
        for ext in (".expt", ".refl"):
            (tmp_path / f"{stem}{ext}").unlink()
    assert plans() == before
