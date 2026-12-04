"""index, refine, integrate, report (docs/programs.md); and the pipeline from import on mac1."""

import json
import re
import shutil

import pytest

from knobs.backends.dials.programs import index, integrate, refine, report
from knobs.cli import main
from mxmod_control.sidecar import read as sidecar_read
from testdata import MAC1_CBF


def job(params, given=(), expt="in.expt", refl="in.refl", **options):
    opts = {"prefix": None, "outdir": None, "nproc": None}
    opts.update(options)
    return {
        "params": params,
        "given": list(given),
        "inputs": {"experiments": [expt], "reflections": [refl] if refl else [], "images": []},
        "options": opts,
    }


# --- plans, without DIALS -------------------------------------------------------------------

INDEX = {"space_group": None, "known_cell": None, "max_cell": None}


def test_index_plan_one_sweep(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "in.expt").write_text(json.dumps({"imageset": [{}]}))
    p = index.plan(job(INDEX, nproc=8))
    assert p.args == [
        "in.expt", "in.refl", "indexing.joint_indexing=True", "indexing.nproc=8",
        "output.experiments=indexed.expt", "output.reflections=indexed.refl", "output.log=dials.index.log",
    ]  # fmt: skip
    assert p.notes == []  # always joint (one file is one sample): no effect on one sweep


def test_index_plan_several_sweeps(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "in.expt").write_text(json.dumps({"imageset": [{}, {}]}))
    p = index.plan(job(INDEX))
    assert "indexing.joint_indexing=True" in p.args  # one crystal's sweeps, indexed together
    assert {
        "key": "indexing.joint_indexing",
        "value": "True",
        "source": "knobs",
    } in p.params and p.notes == []


def test_refine_plan():
    params = {
        "static": True,
        "interval": None,
        "no_crystal": False,
        "no_detector": True,
        "no_beam": False,
    }
    p = refine.plan(job(params, given=["static", "no_detector"]))
    assert p.args[2:4] == [
        "refinement.parameterisation.scan_varying=False",
        "refinement.parameterisation.detector.fix=all",
    ]
    p = refine.plan(
        job(params | {"static": False, "no_detector": False, "interval": 5.0}, given=["interval"])
    )
    assert "refinement.parameterisation.interval_width_degrees=5" in p.args


def test_integrate_plan():
    params = {"d_min": 1.8, "d_max": None, "report": True}
    p = integrate.plan(job(params, given=["d_min", "report"], refl=None, prefix="a", nproc=4))
    assert p.inputs == ["in.expt"]  # experiments only
    assert "prediction.d_min=1.8" in p.args and "integration.mp.nproc=4" in p.args
    assert "output.phil=None" in p.args  # no dials.integrate.phil
    assert "output.report=a_dials.integrate.report.json" in p.args
    assert p.outputs == [
        "a_integrated.expt",
        "a_integrated.refl",
        "a_dials.integrate.log",
        "a_dials.integrate.report.json",
    ]
    assert "output.report" not in " ".join(integrate.plan(job(params | {"report": False})).args)


def test_report_plan():
    p = report.plan(job({}))
    assert p.outputs == ["dials.report.html", "dials.report.json"]


# --- checks needing cctbx ---------------------------------------------------------------------


@pytest.mark.dials
@pytest.mark.parametrize(
    "args, message",
    [
        (["--space-group", "P99"], "--space-group P99: not a space group cctbx knows"),
        (
            ["--known-cell", "10,10,10,170,170,170"],
            "--known-cell 10,10,10,170,170,170: not a unit cell",
        ),
    ],
)
def test_index_checks(tmp_path, monkeypatch, capsys, args, message):
    (tmp_path / "imported.expt").write_text('{"imageset": [{}]}')
    (tmp_path / "strong.refl").write_text("")
    monkeypatch.chdir(tmp_path)
    assert main(["index", "imported", "strong", *args]) == 2
    assert message in capsys.readouterr().err


@pytest.mark.dials
def test_command_parameter_and_its_override(tmp_path, monkeypatch, capsys):
    for name in ("indexed.expt", "indexed.refl"):
        (tmp_path / name).write_text("")
    monkeypatch.chdir(tmp_path)
    assert main(["refine", "indexed", "--no-detector", "--phil", "detector.fix=distance"]) == 2
    err = capsys.readouterr().err
    assert (
        "refinement.parameterisation.detector.fix is set by --no-detector; give one or the other"
        in err
    )


# --- the pipeline on mac1 images 1–25 -----------------------------------------------------------


def record(root, program):
    # dials.index -> knobs.index.jsonl
    return sidecar_read(root / (program.replace("dials.", "knobs.") + ".jsonl"))


@pytest.mark.dials
def test_pipeline_runs(pipeline):
    root, codes = pipeline
    assert codes == [0] * 6
    for program in (
        "dials.import",
        "dials.find_spots",
        "dials.index",
        "dials.refine",
        "dials.integrate",
        "dials.report",
    ):
        assert record(root, program).status == "ok", program


@pytest.mark.dials
def test_pipeline_outputs(pipeline):
    root, _ = pipeline
    assert not (root / "dials.integrate.phil").exists()
    assert (root / "dials.integrate.report.json").is_file()
    assert (root / "dials.report.html").is_file() and (root / "dials.report.json").is_file()
    # dials.report writes no log; the sidecar records the job
    assert not (root / "dials.report.log").exists()
    # the relative template survives every step
    for expt in ("imported", "indexed", "refined", "integrated"):
        templates = {
            i["template"] for i in json.loads((root / f"{expt}.expt").read_text())["imageset"]
        }
        assert templates == {"data/mac1_12_1_#####.cbf"}, expt


@pytest.mark.dials
def test_pipeline_sources(pipeline):
    root, _ = pipeline
    params = record(root, "dials.index").header["params"]
    assert {
        "key": "indexing.known_symmetry.space_group",
        "value": "P43",
        "source": "--space-group",
    } in params
    assert {"key": "indexing.nproc", "value": "4", "source": "--nproc"} in params
    assert {"key": "output.phil", "value": "None", "source": "knobs default"} in record(
        root, "dials.integrate"
    ).header["params"]


@pytest.mark.dials
def test_integrate_experiments_only(pipeline, tmp_path, monkeypatch):
    """Re-integrating with the profile already in the .expt."""
    root, _ = pipeline
    (tmp_path / "data").symlink_to(MAC1_CBF)
    shutil.copy(root / "integrated.expt", tmp_path / "integrated.expt")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out").mkdir()
    assert (
        main(["--outdir", "out", "--nproc", "4", "integrate", "integrated.expt", "--d-min", "3"])
        == 0
    )
    assert (tmp_path / "out" / "integrated.refl").is_file()


@pytest.mark.dials
def test_two_sweeps_indexed_jointly(tmp_path, monkeypatch, capfd):
    if not MAC1_CBF.is_dir():
        pytest.skip(f"local test data not found: {MAC1_CBF}")
    (tmp_path / "data").symlink_to(MAC1_CBF)
    monkeypatch.chdir(tmp_path)
    # a gap: two sweeps
    images = [f"data/mac1_12_1_{n:05d}.cbf" for n in (*range(1, 7), *range(8, 14))]
    assert main(["import", *images]) == 0
    assert len(json.loads((tmp_path / "imported.expt").read_text())["imageset"]) == 2
    assert main(["--nproc", "4", "find_spots", "imported"]) == 0
    assert main(["--nproc", "4", "index", "imported", "strong", "--space-group", "P43"]) == 0
    # one crystal: one file, one sample
    assert len(json.loads((tmp_path / "indexed.expt").read_text())["crystal"]) == 1


# --- the digest's results, recorded in each sidecar ------------------------


@pytest.mark.dials
def test_pipeline_summaries(pipeline):
    root, _ = pipeline
    for program in (
        "dials.import",
        "dials.find_spots",
        "dials.index",
        "dials.refine",
        "dials.integrate",
    ):
        rec = record(root, program)
        assert "summary_error" not in rec.footer, (program, rec.footer.get("summary_error"))
        assert set(rec.footer["resources"]) == {
            "wall",
            "cpu_user",
            "cpu_system",
            "max_rss",
            "results",
        }
    r = record(root, "dials.import").footer["summary"]
    assert r["results"]["sweeps"] == [{"first": 1, "last": 25, "images": 25}]
    assert r["results"]["format_class"] == ["FormatCBFMiniPilatus"]
    r = record(root, "dials.find_spots").footer["summary"]["results"]
    assert r["n_spots"] > 1000 and len(r["per_image"]) == 1
    spots = r["per_image"][0]["spots"]
    assert (spots["first"], spots["last"], len(spots["values"])) == (1, 25, 25) and sum(
        spots["values"]
    ) == r["n_spots"]
    r = record(root, "dials.index").footer["summary"]["results"]
    assert r["space_group"] == ["P 43"] and r["pct_indexed"] > 90 and r["macro_cycles"] >= 1
    assert r["rmsd"][0]["z"] < 1 and len(r["pct_indexed_by_image"][0]["values"]) == 25
    r = record(root, "dials.refine").footer["summary"]["results"]
    assert len(r["cell"][0]) == 6 and len(r["cell_esd"][0]) == 6 and r["rmsd"][0]["n_ref"] > 0
    assert set(r["residuals_by_image"][0]) == {"x", "y", "z"}
    whole = record(root, "dials.integrate")
    rec = whole.footer["summary"]
    phases = whole.steps[0]["artifacts"]["dials"]["phases"]  # the step's own
    assert 0 < rec["results"]["sigma_m"][0] < 1 and [p["phase"] for p in phases] == [
        "modelling",
        "integrating",
    ]
    shells = rec["results"]["integration"][0]
    assert set(shells) == {"overall", "low", "high"} and shells["overall"]["i_over_sigma_prf"] > 0


@pytest.mark.dials
def test_digest_on_stdout(pipeline, tmp_path, monkeypatch, capfd):
    root, _ = pipeline
    (tmp_path / "data").symlink_to(root / "data")
    for name in ("imported.expt", "strong.refl"):
        (tmp_path / name).write_bytes((root / name).read_bytes())
    monkeypatch.chdir(tmp_path)
    from knobs.cli import main

    assert main(["--nproc", "2", "index", "imported", "strong", "--space-group", "P43"]) == 0
    out, err = capfd.readouterr()
    lines = out.splitlines()
    assert lines[0].strip("─") == " index "  # the banner
    assert lines[1].endswith(" (knobs.index.jsonl)")  # when, where, the record
    # as typed
    assert lines[2] == "Command: knobs --nproc 2 index imported strong --space-group P43"
    assert (
        lines[3]
        == "▸ dials.index imported.expt strong.refl space_group=P43 nproc=2  (+4 set by knobs)"
    )
    assert lines[4].startswith("  ╭─ Summary ──")  # the job's summary, boxed under its programs
    # results in a gutter (marks)
    assert any(re.match(r"  │ +Space group:  P 43 ", line) for line in lines)
    # a plot group: a blank row, the title, the plot
    i = next(i for i, line in enumerate(lines) if line.startswith("  │ Indexed (%) "))
    blank = "  │" + " " * 84 + "│"
    assert (
        lines[i - 1] == blank
        and "▔│" in lines[i + 1]
        and "image" in lines[i + 5]
        and lines[i + 6].startswith("  ╰─")
    )  # no blank row closing the box
    assert all(len(line) == 88 for line in lines[4 : i + 7])  # the box: the standard width
    assert lines[-2:] == ["Wrote: indexed.expt indexed.refl dials.index.log", lines[-1]] and lines[
        -1
    ].startswith("Time: ")
    # the live table, the frozen line
    assert "  d_min  lattice " in err and "\n✓ dials.index  " in err
    assert "Indexed crystal models" not in out + err  # DIALS's own text: in the log only
    rec = sidecar_read(tmp_path / "knobs.index.jsonl")
    assert rec.header["command_line"] == [
        "knobs",
        "--nproc",
        "2",
        "index",
        "imported",
        "strong",
        "--space-group",
        "P43",
    ]
