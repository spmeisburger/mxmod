"""symmetry --reference: DIALS reindexes the symmetry's output against the reference (dials.reindex
after dials.symmetry, or after dials.cosym and dials.symmetry), mxi symmetry takes a model; the
indexing chosen and its CC in results.reference, for both."""

import json
import shutil
from types import SimpleNamespace

import pytest
from test_multi_crystal import crystals
from test_reindex_reference import write_model

from knobs.backends.dials.programs import reindex
from knobs.backends.mxi import symmetry
from knobs.cli import main
from knobs.renderers import RENDERERS
from mxmod_control.sidecar import read as sidecar_read
from testdata import MAC1_PDB


def mxi_job(tmp_path, reference, n=1):
    for i in range(n):
        (tmp_path / f"d{i}.expt").write_text(json.dumps({"crystal": [{}]}))
    return {
        "command": "symmetry",
        "params": {
            "max_delta": None,
            "report": False,
            "reference": reference[0] if reference else None,
        },
        "given": ["reference"],
        "inputs": {
            "experiments": [f"d{i}.expt" for i in range(n)],
            "reflections": [f"d{i}.refl" for i in range(n)],
            "images": [],
        },
        "reference": list(reference),
        "options": {"prefix": None, "outdir": None, "nproc": 4, "verbose": False},
        "backend_args": [],
    }


# --- plans ------------------------------------------------------------------------------------


@pytest.mark.dials
def test_dials_plan_reindexes_after_symmetry(tmp_path, monkeypatch, capsys):
    """One crystal: dials.symmetry, then dials.reindex on its output, rewriting it, with the
    reference's space group; several: after dials.cosym and dials.symmetry."""
    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated", "B_integrated", rflx=False)
    write_model(tmp_path / "model.pdb")
    assert main(["--dry-run", "symmetry", "A_integrated", "--reference", "model.pdb"]) == 0
    out = capsys.readouterr().out
    assert (
        "then: dials.reindex symmetrized.expt symmetrized.refl reference.file=model.pdb 'space_group=P 43' "
        "output.experiments=symmetrized.expt output.reflections=symmetrized.refl output.log=dials.reindex.log"
    ) in out
    assert (
        main(["--dry-run", "symmetry", "A_integrated", "B_integrated", "--reference", "model.pdb"])
        == 0
    )
    out = capsys.readouterr().out
    assert "then: dials.symmetry symmetrized.expt symmetrized.refl laue_group=None" in out
    assert out.index("laue_group=None") < out.index(
        "then: dials.reindex symmetrized.expt symmetrized.refl reference.file=model.pdb"
    )


@pytest.mark.dials
def test_dials_plan_reference_pair_and_refusals(tmp_path, monkeypatch, capsys):
    """A DIALS pair as the reference: one experiment, no space group set; an unreadable model is
    refused before anything runs."""
    monkeypatch.chdir(tmp_path)
    crystals(tmp_path, "A_integrated", "R", rflx=False)
    assert main(["--dry-run", "symmetry", "A_integrated", "--reference", "R"]) == 0
    out = capsys.readouterr().out
    assert (
        "reference.experiments=R.expt reference.reflections=R.refl output.experiments=symmetrized.expt"
        in out
    )
    write_model(tmp_path / "bare.pdb", cryst1=False)
    assert main(["--dry-run", "symmetry", "A_integrated", "--reference", "bare.pdb"]) == 2
    assert "--reference bare.pdb: the model has no crystal symmetry" in capsys.readouterr().err


def test_dials_reference_step_plan():
    from knobs.backends.dials.programs import Plan

    job = {"command": "symmetry", "params": {}, "given": [], "inputs": {"experiments": [], "reflections": []},
           "reference": ["R.expt", "R.refl"], "options": {"prefix": "p", "outdir": None, "nproc": None}}  # fmt: skip
    p = Plan(job, "dials.symmetry")
    reindex.reference_step(p, "p_symmetrized.expt", "p_symmetrized.refl")
    s = p.steps[-1]
    assert s.program == "dials.reindex" and s.inputs == [
        "p_symmetrized.expt",
        "p_symmetrized.refl",
        "R.expt",
        "R.refl",
    ]
    assert s.outputs == ["p_symmetrized.expt", "p_symmetrized.refl", "p_dials.reindex.log"]
    assert p.patches == ["reindex_reference"]
    assert {"key": "reference.experiments", "value": "R.expt", "source": "--reference"} in p.params


@pytest.mark.dials
def test_mxi_plan_passes_a_model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_model(tmp_path / "model.pdb")
    p = symmetry.plan(mxi_job(tmp_path, ["model.pdb"]))
    assert not p.errors and p.args[2:4] == ["--reference", "model.pdb"]
    assert "model.pdb" in p.main.inputs
    p = symmetry.plan(mxi_job(tmp_path, ["model.pdb"], n=2))  # several: joined, then the reference
    assert not p.errors and p.files_read[-1] == "model.pdb"


@pytest.mark.dials
def test_mxi_plan_refuses_what_isnt_a_model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data.mtz").write_bytes(b"")
    (tmp_path / "data.cif").write_text("data_x\n_refln.index_h 1\n")
    write_model(tmp_path / "bare.pdb", cryst1=False)
    errors = {
        ref: symmetry.plan(mxi_job(tmp_path, [ref] if isinstance(ref, str) else list(ref))).errors
        for ref in ("data.mtz", "data.cif", "bare.pdb", ("R.expt", "R.refl"))
    }
    assert errors["data.mtz"] == [
        "--reference data.mtz: mxi symmetry takes a model (PDB or mmCIF), not intensities; use the DIALS backend"
    ]
    assert errors["data.cif"][0].startswith("--reference data.cif: not a model")
    assert errors["bare.pdb"] == [
        "--reference bare.pdb: the model has no crystal symmetry (CRYST1, or its mmCIF equivalent); mxi symmetry takes a model (PDB or mmCIF)"
    ]
    assert errors[("R.expt", "R.refl")] == [
        "--reference R: mxi symmetry takes a model (PDB or mmCIF), not a DIALS pair; use the DIALS backend"
    ]


# --- results ----------------------------------------------------------------------------------


@pytest.mark.dials
def test_mxi_results_reference(tmp_path):
    from test_mxi import experiments_with, plan_with

    model = write_model(tmp_path / "model.pdb")
    summary = {
        "laue_group": "P 4/m", "reindex": "a,b,c", "space_group": "P 43", "reference_indexing": "k,h,-l", "reference_cc": 0.81512,
        "subgroups": {"patterson_group": ["P 4/m"], "likelihood": [0.9], "net_z_cc": [6.1], "cc_for": [0.95], "reindex": ["a,b,c"]},
    }  # fmt: skip
    job = {"reference": [model]}
    r = symmetry.results(
        None, job, plan_with(summary, experiments_with(" P 4cw", (88.4, 88.4, 39.9)))
    )["results"]
    assert r["reference"] == {
        "file": model,
        "space_group": "P 43",
        "reindex": "k,h,-l",
        "cc": 0.8151,
    }
    assert r["space_group"] == ["P 43"]
    del summary["reference_indexing"]
    assert (
        "reference"
        not in symmetry.results(
            None, {}, plan_with(summary, experiments_with(" P 4cw", (88.4, 88.4, 39.9)))
        )["results"]
    )


def test_mxi_warnings_are_passed_on():
    """mxi's WARNING lines, from any program: the job's warnings."""
    from knobs.backends.mxi import runner

    sent = []
    c = SimpleNamespace(status=lambda text: None, send=sent.append)
    runner._status(
        c,
        "  WARNING: the best is not clearly better than the next -- the reference may not be this crystal",
    )
    runner._status(c, "  margin 0.731, 32.7 standard errors")
    assert [e.text for e in sent] == [
        "the best is not clearly better than the next -- the reference may not be this crystal"
    ]


def test_cc_from_the_comparisons_table():
    table = """\
+----------------------+-------------------+-----------------+
| Reindex op           |   CC to reference |   N reflections |
|----------------------+-------------------+-----------------|
| a, b, c (no reindex) |           0.36257 |           12000 |
| a,-b,-c              |           0.90205 |           12000 |
+----------------------+-------------------+-----------------+"""
    assert reindex._cc(table, "a,-b,-c") == 0.9021
    assert reindex._cc(table, "a, b, c (no reindex)") == 0.3626
    assert reindex._cc("", "a,-b,-c") is None


def test_summary_box_shows_the_reference():
    ref = {"file": "model.pdb", "space_group": "P 43", "reindex": "h,-k,-l", "cc": 0.902}
    lines = RENDERERS["symmetry"](
        {"results": {"space_group": ["P 43"], "cell": [], "absences": "checked", "reference": ref}}
    )
    text = "".join(ch for ch in "\n".join(lines) if ch not in "\x01\x02\x03")
    assert "model.pdb (P 43): indexing h,-k,-l, CC 0.902" in text
    assert RENDERERS["reindex"]({"results": {"reference": None}}) == []


# --- on mac1 ----------------------------------------------------------------------------------


def copy_integrated(tmp_path, *pipelines):
    for name, (root, codes) in zip("AB", pipelines):
        assert codes == [0] * 6
        for ext in ("expt", "refl"):
            shutil.copy(root / f"integrated.{ext}", tmp_path / f"{name}_integrated.{ext}")
    (tmp_path / "data").symlink_to(pipelines[0][0] / "data")
    if not MAC1_PDB.is_file():
        pytest.skip(f"local test data not found: {MAC1_PDB}")
    shutil.copy(MAC1_PDB, tmp_path / "model.pdb")


@pytest.mark.dials
def test_dials_symmetry_with_reference(pipeline, tmp_path, monkeypatch):
    """mac1 (P 43) against 7KQO: dials.symmetry, then dials.reindex; the reference's space group,
    the indexing it chose and its CC; the patched comparison."""
    copy_integrated(tmp_path, pipeline)
    monkeypatch.chdir(tmp_path)
    assert main(["symmetry", "A_integrated", "--reference", "model.pdb"]) == 0
    rec = sidecar_read(tmp_path / "knobs.symmetry.jsonl")
    assert rec.status == "ok" and "summary_error" not in rec.footer, rec.footer.get("summary_error")
    assert [p["backend"] for p in rec.plan] == ["dials.symmetry", "dials.reindex"]
    assert (
        "model.pdb" in [i["path"] for i in rec.header["inputs"]]
        and "reindex_reference" in rec.header["patches"]
    )
    r = rec.footer["summary"]["results"]
    assert (
        r["space_group"] == ["P 43"] and r["enantiomorph"] == "P 41" and r["laue_group"] == "P 4/m"
    )
    ref = r["reference"]
    assert (
        ref["file"] == "model.pdb"
        and ref["space_group"] == "P 43"
        and ref["reindex"] in ("h,k,l", "h,-k,-l")
    )
    assert ref["cc"] > 0.5
    assert (tmp_path / "dials.reindex.log").is_file() and (
        tmp_path / "dials.symmetry.log"
    ).is_file()
    # P 4 (no screw seen) to P 43: no warning
    assert not any("replaced" in str(w) for w in rec.footer["warnings"])
    assert "results.reference" in rec.steps[1]["results"]


@pytest.mark.dials
def test_dials_symmetry_of_two_crystals_with_reference(pipeline, pipeline2, tmp_path, monkeypatch):
    copy_integrated(tmp_path, pipeline, pipeline2)
    monkeypatch.chdir(tmp_path)
    assert main(["symmetry", "A_integrated", "B_integrated", "--reference", "model.pdb"]) == 0
    rec = sidecar_read(tmp_path / "knobs.symmetry.jsonl")
    assert rec.status == "ok" and "summary_error" not in rec.footer, rec.footer.get("summary_error")
    assert [p["backend"] for p in rec.plan] == ["dials.cosym", "dials.symmetry", "dials.reindex"]
    r = rec.footer["summary"]["results"]
    assert r["space_group"] == ["P 43", "P 43"] and r["reference"]["cc"] > 0.5


@pytest.mark.mxi
@pytest.mark.dials
def test_mxi_symmetry_with_reference(pipeline, tmp_path, monkeypatch):
    """mxi symmetry --reference on DIALS's integrated pair: the reference's space group, the
    indexing it chose and its CC, from mxi's summary."""
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    copy_integrated(tmp_path, pipeline)
    monkeypatch.chdir(tmp_path)
    assert main(["--backend", "mxi", "symmetry", "A_integrated", "--reference", "model.pdb"]) == 0
    rec = sidecar_read(tmp_path / "knobs.symmetry.jsonl")
    assert rec.status == "ok" and "summary_error" not in rec.footer, rec.footer.get("summary_error")
    assert "--reference" in rec.header["argv"] and "model.pdb" in [
        i["path"] for i in rec.header["inputs"]
    ]
    r = rec.footer["summary"]["results"]
    assert r["space_group"] == ["P 43"]
    ref = r["reference"]
    assert ref["file"] == "model.pdb" and ref["space_group"] == "P 43" and ref["cc"] > 0.5


@pytest.mark.dials
@pytest.mark.parametrize(
    "data, final, warned",
    [
        ("P 41", "P 43", False),  # enantiomorphs: the absences can't tell them apart
        ("P 41 2 2", "P 4 2 2", True),  # the data showed a screw axis the reference denies
        ("P 4", "P 43", False),  # no screw axis seen, none ruled out: the reference settles it
        ("P 43", "P 43", False),
    ],
)
def test_warning_where_the_reference_overrides_the_absences(data, final, warned):
    from cctbx import sgtbx, uctbx

    from mxmod_control.protocol import BackendWarning

    cell = uctbx.unit_cell((88.4, 88.4, 39.9, 90, 90, 90))
    assert (
        reindex.overridden(
            sgtbx.space_group_info(data), sgtbx.space_group_info(final).group(), cell
        )
        is warned
    )
    sent, results = [], []
    crystal = SimpleNamespace(
        get_space_group=lambda: sgtbx.space_group_info(final).group(), get_unit_cell=lambda: cell
    )
    c = SimpleNamespace(
        state={
            "reference": (
                sgtbx.change_of_basis_op("a,b,c"),
                sgtbx.space_group_info(data),
                sgtbx.space_group_info(final),
            )
        },
        saved_as=lambda suffix: [SimpleNamespace(crystal=crystal)],
        send=sent.append,
        result=results.append,
    )
    reindex.finish(c, {"command": "reindex", "reference": ["model.pdb"]}, 0)
    assert results[0]["results"]["reference"]["reindex"] == "h,k,l"
    assert [type(e) for e in sent] == ([BackendWarning] if warned else [])
    if warned:
        assert sent[0].text.startswith(
            f"the reference's space group {final} replaced {data}, whose systematic absences it lacks"
        )
