"""symmetry, reindex, scale, merge, export (docs/programs.md); scaling and exporting mac1."""

import json
import shutil

import pytest

from knobs.backends.dials.programs import export, merge, reindex, scale, symmetry
from knobs.cli import main
from mxmod_control.sidecar import read as sidecar_read
from testdata import MAC1_PDB

PDB = MAC1_PDB  # 7KQO (mac1, P43) as a reference model; skipped when absent


def job(params, given=(), expts=("in.expt",), refls=("in.refl",), reference=(), **options):
    opts = {"prefix": None, "outdir": None, "nproc": None}
    opts.update(options)
    return {
        "params": params,
        "given": list(given),
        "inputs": {"experiments": list(expts), "reflections": list(refls), "images": []},
        "reference": list(reference),
        "options": opts,
    }


# --- plans, without DIALS -------------------------------------------------------------------

SCALE = {
    "d_min": None, "d_max": None, "anomalous": False, "exclude": [], "absorption_level": None, "no_absorption": False,
    "report": True, "two_theta_refine": True,
}  # fmt: skip


def test_scale_plan():
    p = scale.plan(job(SCALE | {"exclude": ["0:1:5", "1:10:12"], "anomalous": True}, given=["exclude", "anomalous"],
                       expts=("a.expt", "b.expt"), refls=("a.refl", "b.refl")))  # fmt: skip
    assert p.inputs == ["a.expt", "a.refl", "b.expt", "b.refl"]  # sorted: pairs together
    assert ["exclude_images=0:1:5", "exclude_images=1:10:12"] == [
        a for a in p.args if a.startswith("exclude")
    ]
    assert "anomalous=True" in p.args
    assert p.outputs == [
        "scaled.expt",
        "scaled.refl",
        "dials.scale.log",
        "dials.scale.html",
        "dials.scale.json",
        "dials.two_theta_refine.log",
    ]
    # then dials.two_theta_refine on the scaled pair, writing its cell back into scaled.expt (a fused command)
    assert [(s.program, s.words(), s.outputs) for s in p.steps[1:]] == [
        (
            "dials.two_theta_refine",
            [
                "scaled.expt",
                "scaled.refl",
                "output.experiments=scaled.expt",
                "output.log=dials.two_theta_refine.log",
            ],
            ["scaled.expt", "dials.two_theta_refine.log"],  # scaled.expt: dials.scale's, rewritten
        )
    ]
    assert p.steps[0].outputs == p.outputs[:5] and p.check() == []
    assert {"key": "two_theta_refine", "value": "True", "source": "knobs default"} in p.params
    # chooses what runs; not a dials.scale parameter
    assert not any(a.startswith("two_theta") for a in p.args)
    p = scale.plan(
        job(
            SCALE | {"report": False, "two_theta_refine": False},
            given=["report", "two_theta_refine"],
        )
    )
    assert "output.html=None" in p.args and "output.json=None" in p.args
    assert p.outputs == ["scaled.expt", "scaled.refl", "dials.scale.log"] and len(p.steps) == 1
    p = scale.plan(job(SCALE, prefix="t"))  # the prefix applies to every program's outputs
    assert p.steps[1].words() == [
        "t_scaled.expt",
        "t_scaled.refl",
        "output.experiments=t_scaled.expt",
        "output.log=t_dials.two_theta_refine.log",
    ]


def test_merge_plan():
    p = merge.plan(job({"d_min": 2.0, "d_max": None, "report": True}, given=["d_min"], prefix="t"))
    assert "d_min=2" in p.args and "r_free_flags.generate=False" in p.args
    assert p.outputs == [
        "t_merged.mtz",
        "t_dials.merge.log",
        "t_dials.merge.html",
        "t_dials.merge.json",
    ]


def test_export_plan_names_after_reflections():
    params = {"partiality_threshold": None, "min_isigi": -3, "d_min": None}
    p = export.plan(
        job(
            params,
            given=["min_isigi"],
            expts=("../ds/scaled.expt",),
            refls=("../ds/scaled.refl",),
            prefix="p",
            outdir="out",
        )
    )
    assert "format=mtz" in p.args and "mtz.min_isigi=-3" in p.args
    assert "mtz.hklout=out/p_scaled.mtz" in p.args
    assert p.outputs == ["out/p_scaled.mtz", "out/p_dials.export.log"]


def test_reindex_needs_something(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = reindex.plan(job({"reference": None, "change_of_basis": None, "space_group": None}))
    assert p.errors == ["reindex needs --reference, --change-of-basis or --space-group"]


def test_reindex_dials_reference_must_be_one_experiment(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "in.expt").write_text(json.dumps({"experiment": [{}, {}]}))
    (tmp_path / "ref.expt").write_text(json.dumps({"experiment": [{}, {}]}))
    p = reindex.plan(
        job(
            {"reference": "ref", "change_of_basis": None, "space_group": None},
            reference=("ref.expt", "ref.refl"),
        )
    )
    assert p.errors == ["--reference ref.expt has 2 experiments; a DIALS reference must have one"]
    assert p.warnings == [
        "in.expt has 2 experiments; dials.reindex applies one operator to all.\n"
        "                For crystals indexed apart, reindex each in its own file."
    ]


# --- on mac1 ----------------------------------------------------------------------------------


def here(tmp_path, monkeypatch, *pipelines):
    """A working directory with links to the pipelines' directories, as ds1, ds2, …"""
    (tmp_path / "data").symlink_to(pipelines[0][0] / "data")
    for i, (root, codes) in enumerate(pipelines, 1):
        assert codes == [0] * 6
        (tmp_path / f"ds{i}").symlink_to(root)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def record(root, name):
    # dials.scale -> knobs.scale.jsonl
    return sidecar_read(root / (name.replace("dials.", "knobs.") + ".jsonl"))


@pytest.mark.dials
def test_symmetry(pipeline, tmp_path, monkeypatch):
    cwd = here(tmp_path, monkeypatch, pipeline)
    assert main(["symmetry", "ds1/integrated"]) == 0
    for name in ("symmetrized.expt", "symmetrized.refl", "dials.symmetry.log"):
        assert (cwd / name).is_file(), name
    # opt-in
    assert not (cwd / "dials.symmetry.html").exists() and not (cwd / "dials.symmetry.json").exists()
    rec = record(cwd, "dials.symmetry")
    assert "summary_error" not in rec.footer, rec.footer.get("summary_error")
    r = rec.footer["summary"]["results"]
    assert r["laue_group"] and 0 <= r["likelihood"] <= 1 and r["reindex"] and r["space_group"]


@pytest.fixture
def scaled(pipeline, tmp_path, monkeypatch):
    cwd = here(tmp_path, monkeypatch, pipeline)
    assert main(["scale", "ds1/integrated"]) == 0
    return cwd


@pytest.mark.dials
def test_scale_merge_export(scaled):
    cwd = scaled
    assert [o["path"] for o in record(cwd, "dials.scale").footer["outputs"]] == [
        "scaled.expt", "scaled.refl", "dials.scale.log", "dials.two_theta_refine.log",
    ]  # fmt: skip
    assert not (cwd / "dials.scale.html").exists()  # reports are opt-in
    rec = record(cwd, "dials.scale")
    # the fused command's two programs: each as planned, and its body
    first, second = ({**p, **b} for p, b in zip(rec.plan, rec.steps))
    assert first["backend"] == "dials.scale" and "results.table1" in first["results"]
    assert (
        second["backend"] == "dials.two_theta_refine"
        and second["exit_code"] == 0
        and second["wall"] >= 0
    )
    assert (
        second["outputs"] == ["scaled.expt", "dials.two_theta_refine.log"]
        and "results.cell_refined" in second["results"]
    )
    assert (
        first["shown"] == ["ds1/integrated.expt", "ds1/integrated.refl"]
        and first["set_by_front_end"] == 6
    )
    # the patches in effect during each step, each marked: whether it can change
    # outputs, and whether it took effect there (the image paths: once, when first written)
    names = {u["name"]: u for u in second["patches"]}
    assert set(names) == {"print_help", "expt_untrusted", "expt_relative_paths"}
    assert (
        names["expt_relative_paths"]["changes_outputs"] is True
        and names["print_help"]["changes_outputs"] is False
    )
    assert {u["name"] for u in first["patches"] if u["took_effect"]} >= {"expt_relative_paths"}
    r = rec.footer["summary"]["results"]
    assert len(r["cell_refined"]) == 6 and r["cell_refined_esd"][0] > 0 and r["space_group"]
    # each program writes its own log only
    assert "two_theta" not in (cwd / "dials.scale.log").read_text()
    rec = record(cwd, "dials.scale")
    assert "summary_error" not in rec.footer, rec.footer.get("summary_error")
    t = rec.footer["summary"]["results"]["table1"]
    assert set(t) == {"overall", "low", "high"} and 0 < t["overall"]["completeness"] <= 100
    assert rec.footer["summary"]["results"]["error_model"][0]["a"] > 0
    # the fit's limit, from the call (logged only with a suggestion)
    assert rec.footer["summary"]["results"]["cc_half_limit"] == 0.3
    assert main(["merge", "scaled", "--report"]) == 0
    overall = record(cwd, "dials.merge").footer["summary"]["results"]["table1"]["overall"]
    assert overall["cc_half"] is not None and overall["wilson_b"] > 0  # merge's Wilson B, kept
    import iotbx.mtz

    labels = [c.label() for c in iotbx.mtz.object(str(cwd / "merged.mtz")).columns()]
    assert "IMEAN" in labels and "F" in labels and "FreeR_flag" not in labels  # no R-free flags
    assert (cwd / "dials.merge.html").is_file() and (cwd / "dials.merge.json").is_file()
    assert main(["--prefix", "p", "export", "scaled", "--min-isigi", "-3"]) == 0
    assert (cwd / "p_scaled.mtz").is_file() and (cwd / "p_dials.export.log").is_file()
    assert "mtz.min_isigi=-3" in record(cwd, "p_dials.export").header["argv"]


@pytest.mark.dials
def test_scale_options(pipeline, tmp_path, monkeypatch):
    cwd = here(tmp_path, monkeypatch, pipeline)
    assert (
        main(
            [
                "--prefix",
                "t",
                "scale",
                "ds1/integrated",
                "--no-report",
                "--d-min",
                "2.5",
                "--exclude",
                "0:9:10",
                "--anomalous",
            ]
        )
        == 0
    )
    rec = record(cwd, "t_dials.scale")
    assert rec.status == "ok" and not (cwd / "t_dials.scale.html").exists()
    assert {"key": "exclude_images", "value": "0:9:10", "source": "--exclude"} in rec.header[
        "params"
    ]


@pytest.mark.dials
def test_scale_two_data_sets(pipeline, pipeline2, tmp_path, monkeypatch):
    cwd = here(tmp_path, monkeypatch, pipeline, pipeline2)
    assert main(["scale", "ds1/integrated", "ds2/integrated"]) == 0
    assert len(json.loads((cwd / "scaled.expt").read_text())["experiment"]) == 2
    assert [i["path"] for i in record(cwd, "dials.scale").header["inputs"]] == [
        "ds1/integrated.expt", "ds1/integrated.refl", "ds2/integrated.expt", "ds2/integrated.refl",
    ]  # fmt: skip


@pytest.mark.dials
def test_reindex(scaled, capfd):
    cwd = scaled
    assert main(["reindex", "scaled", "--change-of-basis", "b,a,-c"]) == 0
    assert record(cwd, "dials.reindex").status == "ok"
    if not PDB.is_file():
        pytest.skip(f"local test data not found: {PDB}")
    shutil.copy(PDB, cwd / "model.pdb")
    capfd.readouterr()
    assert main(["reindex", "scaled", "--reference", "model.pdb"]) == 0
    rec = record(cwd, "dials.reindex")
    # the reference is recorded as an input
    assert "model.pdb" in [i["path"] for i in rec.header["inputs"]]
    assert "reference.file=model.pdb" in rec.header["argv"]
    # a DIALS pair as the reference: one experiment
    assert main(["--prefix", "r", "reindex", "scaled", "--reference", "reindexed"]) == 0
    assert "reference.experiments=reindexed.expt" in record(cwd, "r_dials.reindex").header["argv"]


@pytest.mark.dials
def test_reindex_reference_in_the_enantiomorph(scaled, capfd):
    """P 41 data against the P 43 model: the reference's space group for the output, the indexing
    chosen by the backported comparison (the reindex_reference patch)."""
    if not PDB.is_file():
        pytest.skip(f"local test data not found: {PDB}")
    from cctbx import sgtbx

    cwd = scaled
    shutil.copy(PDB, cwd / "model.pdb")
    assert main(["--prefix", "p41", "reindex", "scaled", "--space-group", "P41"]) == 0
    assert main(["reindex", "p41_reindexed", "--reference", "model.pdb"]) == 0
    rec = record(cwd, "dials.reindex")
    assert "space_group=P 43" in rec.header["argv"]
    assert "reindex_reference" in rec.header["patches"]
    hall = json.loads((cwd / "reindexed.expt").read_text())["crystal"][0]["space_group_hall_symbol"]
    assert (
        sgtbx.space_group_info(symbol=f"Hall: {hall}").group()
        == sgtbx.space_group_info(symbol="P 43").group()
    )
    assert "N reflections" in (cwd / "dials.reindex.log").read_text()  # the backport's table


@pytest.mark.dials
def test_reindex_warns_on_several_experiments(pipeline, pipeline2, tmp_path, monkeypatch, capfd):
    if not PDB.is_file():
        pytest.skip(f"local test data not found: {PDB}")
    cwd = here(tmp_path, monkeypatch, pipeline, pipeline2)
    assert main(["scale", "ds1/integrated", "ds2/integrated", "--no-report"]) == 0
    shutil.copy(PDB, cwd / "model.pdb")
    capfd.readouterr()
    assert main(["reindex", "scaled", "--reference", "model.pdb"]) == 0
    err = capfd.readouterr().err
    err = err.replace("\n" + " " * 9, " ")  # knobs's messages wrap
    assert (
        "  knobs  warning: scaled.expt has 2 experiments; dials.reindex applies one operator to all. For crystals"
        in err
    )
    assert "For crystals indexed apart, reindex each in its own file.\n" in err


def test_inputs_sorted_however_typed():
    """Explicit files in any order give the same command line."""
    a = scale.plan(job(SCALE, expts=("b/x.expt", "a/x.expt"), refls=("a/x.refl", "b/x.refl")))
    b = scale.plan(job(SCALE, expts=("a/x.expt", "b/x.expt"), refls=("b/x.refl", "a/x.refl")))
    assert a.inputs == b.inputs == ["a/x.expt", "a/x.refl", "b/x.expt", "b/x.refl"]


def test_symmetry_report_flag():
    p = symmetry.plan(job({"max_delta": None, "report": True}))
    assert p.outputs == [
        "symmetrized.expt",
        "symmetrized.refl",
        "dials.symmetry.log",
        "dials.symmetry.html",
        "dials.symmetry.json",
    ]
    p = symmetry.plan(job({"max_delta": 2.0, "report": False}, given=["max_delta", "report"]))
    assert (
        "output.html=None" in p.args
        and "output.json=None" in p.args
        and "lattice_symmetry_max_delta=2" in p.args
    )
    assert p.outputs == ["symmetrized.expt", "symmetrized.refl", "dials.symmetry.log"]
