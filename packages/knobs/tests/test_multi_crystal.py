"""Several crystals combined at symmetry: the inputs decide cosym; knobs
checks the cells agree; DIALS runs dials.cosym then dials.symmetry (laue_group=None), mxi runs
mxi combine, mxi symmetry and mxi convert."""

from mxmod_control.sidecar import read as sidecar_read
import json
import shutil

import pytest

from knobs import cells
from knobs.cli import main
from knobs.commands import COMMANDS
from knobs.inputs import resolve

SYMMETRY = COMMANDS["symmetry"]


def expt(path, cell=(88.4, 88.4, 39.9), crystals=1):
    a, b, c = cell
    crystal = {"real_space_a": [a, 0, 0], "real_space_b": [0, b, 0], "real_space_c": [0, 0, c], "space_group_hall_symbol": " P 1"}
    path.write_text(json.dumps({"experiment": [{"crystal": i} for i in range(crystals)], "crystal": [crystal] * crystals}))


def crystals(tmp_path, *stems, rflx=True, cell=None):
    for i, stem in enumerate(stems):
        expt(tmp_path / f"{stem}.expt", cell=(cell if cell and i else (88.4, 88.4, 39.9)))
        (tmp_path / f"{stem}.refl").write_bytes(b"refl")
        if rflx:
            (tmp_path / f"{stem}.rflx").write_bytes(b"rflx")


def test_several_stems_resolve_each_on_its_own(tmp_path):
    """symmetry takes several pairs; with mxi, each stem its .rflx where there is one."""
    crystals(tmp_path, "A_integrated", "B_integrated")
    dials = resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path)
    assert dials.experiments == ["A_integrated.expt", "B_integrated.expt"] and not dials.rflx
    mxi = resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path, "mxi")
    assert mxi.rflx == ["A_integrated.rflx", "B_integrated.rflx"]
    assert mxi.experiments == ["A_integrated.expt", "B_integrated.expt"]  # beside them, for the checks
    (tmp_path / "B_integrated.rflx").unlink()
    mixed = resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path, "mxi")
    assert mixed.rflx == ["A_integrated.rflx"] and "B_integrated.expt" in mixed.experiments  # the plan refuses it


def test_cells_compared(tmp_path):
    expt(tmp_path / "a.expt")
    expt(tmp_path / "b.expt", cell=(88.9, 88.4, 39.9))  # 0.6%
    expt(tmp_path / "c.expt", cell=(92.8, 88.4, 39.9))  # 5%
    assert cells.mismatched(["a.expt", "b.expt"], tmp_path) == []
    (error,) = cells.mismatched(["a.expt", "b.expt", "c.expt"], tmp_path)
    assert error.startswith("c.expt: its cell differs from a.expt's by 5%")
    assert cells.mismatched(["a.expt", "missing.expt"], tmp_path) == []  # unreadable: the backend's checks apply


def mxi_job(*stems, inputs):
    return {
        "command": "symmetry",
        "params": {"max_delta": None, "report": False},
        "given": [],
        "inputs": inputs,
        "options": {"prefix": None, "outdir": None, "nproc": None, "rflx": None},
        "backend_args": [],
    }


def test_mxi_combines_several_crystals(tmp_path, monkeypatch):
    from knobs.backends.mxi import symmetry

    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated", "B_integrated")
    p = symmetry.plan(mxi_job(inputs=resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path, "mxi").__dict__))
    assert not p.errors
    assert [s.program for s in p.steps] == ["mxi combine", "mxi symmetry", "mxi convert"] and p.main_index == 1
    assert p.steps[0].words() == ["A_integrated.rflx", "B_integrated.rflx", "-o", "mxi.combined.rflx"]
    assert p.main.words()[0] == "mxi.combined.rflx" and "--no-cosym" not in p.main.words()  # several crystals: cosym
    assert "mxi.combined.rflx" in p.transient() and "mxi.combined.rflx" not in p.outputs
    one = symmetry.plan(mxi_job(inputs=resolve(SYMMETRY, ["A_integrated"], tmp_path, "mxi").__dict__))
    assert "--no-cosym" in one.main.words() and one.combine is None  # one sample: pooled as it is


def test_mxi_refuses_what_combine_cant_join(tmp_path, monkeypatch):
    from knobs.backends.mxi import symmetry

    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated")
    crystals(tmp_path, "B_integrated", rflx=False)
    (tmp_path / "C").mkdir()
    crystals(tmp_path / "C", "integrated")
    inputs = resolve(SYMMETRY, ["A_integrated", "B_integrated", "C/integrated"], tmp_path, "mxi").__dict__
    errors = symmetry.plan(mxi_job(inputs=inputs)).errors
    assert any(e.startswith("B_integrated.expt: a DIALS pair; mxi combine joins mxi's own files") for e in errors)
    assert not any(e.startswith("C/") for e in errors)  # another directory: its image paths rewritten after combine


def test_mxi_refuses_crystals_whose_cells_differ(tmp_path, monkeypatch):
    from knobs.backends.mxi import symmetry

    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated", "B_integrated", cell=(92.8, 88.4, 39.9))
    inputs = resolve(SYMMETRY, ["A_integrated", "B_integrated"], tmp_path, "mxi").__dict__
    assert any("its cell differs from A_integrated.expt's by 5%" in e for e in symmetry.plan(mxi_job(inputs=inputs)).errors)


@pytest.mark.dials
def test_dials_runs_cosym_then_symmetry(tmp_path, monkeypatch, capsys):
    """The plan (a dry run): dials.cosym on every pair, clustering off; then dials.symmetry with the
    Laue group from the file. --phil is cosym's (dimensions); a cell 5% apart is refused."""
    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated", "B_integrated", rflx=False)
    assert main(["--dry-run", "symmetry", "A_integrated", "B_integrated", "--phil", "dimensions=2"]) == 0
    out = capsys.readouterr().out
    assert "dials.cosym A_integrated.expt A_integrated.refl B_integrated.expt B_integrated.refl dimensions=2 unit_cell_clustering.threshold=None" in out
    assert "then: dials.symmetry symmetrized.expt symmetrized.refl laue_group=None" in out
    assert main(["--dry-run", "symmetry", "A_integrated", "--phil", "dimensions=2"]) == 2  # dials.symmetry has no dimensions
    assert "dimensions is not a knobs parameter for symmetry" in capsys.readouterr().err
    expt(tmp_path / "B_integrated.expt", cell=(92.8, 88.4, 39.9))
    assert main(["--dry-run", "symmetry", "A_integrated", "B_integrated"]) == 2
    assert "B_integrated.expt: its cell differs from A_integrated.expt's by 5%" in capsys.readouterr().err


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
    assert rec.status == "ok" and rec.header["backend"] == "dials.cosym" and "summary_error" not in rec.footer
    assert [p["backend"] for p in rec.plan] == ["dials.cosym", "dials.symmetry"]
    r = rec.footer["summary"]["results"]
    assert r["laue_group"] == "P 4/m" and r["space_group"][0] in ("P 41", "P 43") and r["absences"] == "checked"
    assert len(rec.footer["experiments"]) == 2 and all(e["crystal"] is not None for e in rec.footer["experiments"])
    assert rec.steps[0]["artifacts"]["dials"]["dimensions"] >= 1 and r["subgroup_scores"][0]["group"] == "P 4/m"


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
        assert main(["--prefix", name, "import", f"h5/{mac1_h5.name}", "--image-range", f"{first},{last}", "--phil", "geometry.goniometer.axis=-1,0,0"]) == 0
        for step in (["find_spots", f"{name}_imported"], ["index", f"{name}_strong"], ["refine", f"{name}_indexed"], ["integrate", f"{name}_refined"]):
            assert main(["--backend", "mxi", "--prefix", name, "--nproc", "4", *step]) == 0, (name, step)
    assert main(["--backend", "mxi", "symmetry", "A_integrated", "B_integrated"]) == 0
    rec = sidecar_read(tmp_path / "knobs.symmetry.jsonl")
    assert rec.status == "ok" and rec.header["backend"] == "mxi symmetry" and "summary_error" not in rec.footer
    assert [p["backend"] for p in rec.plan] == ["mxi combine", "mxi symmetry", "mxi convert"]
    r = rec.footer["summary"]["results"]
    assert r["laue_group"] and r["space_group"] and r["absences"]
    assert len(rec.footer["experiments"]) == 2  # the crystals; their sweeps' experiments of unindexed spots left out
    assert not (tmp_path / "mxi.combined.rflx").exists()
    assert (tmp_path / "mxi.symmetry.log").read_text().startswith("--- mxi combine A_integrated.rflx B_integrated.rflx")
    # knobs's file actions: combine's output into the log, mxi's log moved, the
    # combined file removed after the steps
    assert {"action": "output", "paths": [], "into": "mxi.symmetry.log", "how": "prepend"} in rec.steps[0]["actions"]
    assert {"action": "move", "paths": ["mxi_symmetry.log"], "into": "mxi.symmetry.log"} in rec.steps[1]["actions"]
    assert rec.footer["actions"] == [{"action": "remove", "paths": ["mxi.combined.rflx"]}]
