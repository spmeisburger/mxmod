"""The worked examples of docs/examples.md, run as written, on 25 images rather than 30."""

import json
import os
import shutil
import subprocess

import pytest

from knobs.cli import main
from mxmod_control.sidecar import read as sidecar_read
from testdata import HAVE_DIALS, MAC1_CBF

pytestmark = pytest.mark.dials


def record(path):
    """A job record (.jsonl), or another JSON file (an .expt)."""
    return sidecar_read(path) if path.suffix == ".jsonl" else json.loads(path.read_text())


@pytest.fixture(scope="module")
def proj(tmp_path_factory):
    """The sequential pipeline of docs/examples.md: import → generate_mask → find_spots → index → refine →
    integrate → scale → export. Returns the project directory and each step's exit status."""
    if not HAVE_DIALS:
        pytest.skip("needs DIALS")
    if not MAC1_CBF.is_dir():
        pytest.skip(f"local test data not found: {MAC1_CBF}")
    root = tmp_path_factory.mktemp("proj")
    (root / "data").symlink_to(MAC1_CBF)  # proj$ ln -s /data/als_20251015/mac1_12/crystal data
    cwd = os.getcwd()
    os.chdir(root)
    try:
        steps = [
            ["import", "data/mac1_12_1_#####.cbf", "--image-range", "1,25"],
            ["generate_mask", "imported", "--untrusted-circle", "1220,1225,14"],
            ["--nproc", "4", "find_spots", "masked"],
            ["--nproc", "4", "index", "strong", "--space-group", "P43"],
            ["refine", "indexed"],
            ["--nproc", "4", "integrate", "refined"],
            ["scale", "integrated"],
            ["export", "scaled"],
        ]
        codes = [main(step) for step in steps]
    finally:
        os.chdir(cwd)
    return root, codes


@pytest.fixture
def at(proj, monkeypatch):
    root, codes = proj
    assert codes == [0] * 8
    monkeypatch.chdir(root)
    return root


def test_1_sequential(at):
    for name in (
        "imported.expt", "dials.import.log",
        "masked.expt", "pixels.mask", "dials.generate_mask.log",
        "strong.refl", "dials.find_spots.log",
        "indexed.expt", "indexed.refl", "dials.index.log",
        "refined.expt", "refined.refl", "dials.refine.log",
        "integrated.expt", "integrated.refl", "dials.integrate.log",
        "scaled.expt", "scaled.refl", "dials.scale.log",
        "scaled.mtz", "dials.export.log",
    ):  # fmt: skip
        assert (at / name).is_file(), name
    for backend in (
        "import",
        "generate_mask",
        "find_spots",
        "index",
        "refine",
        "integrate",
        "scale",
        "export",
    ):
        assert record(at / f"knobs.{backend}.jsonl").status == "ok", backend
    assert record(at / "imported.expt")["imageset"][0]["template"] == "data/mac1_12_1_#####.cbf"
    # each .expt's history names the DIALS programs, not knobs's capture wrapping their saves
    programs = [h.split("|")[1] for h in record(at / "scaled.expt")["history"]]
    assert programs and all(p.startswith("dials.") for p in programs), programs
    # generate_mask's regions (mxi's mask), kept through every DIALS step that writes the .expt
    regions = record(at / "masked.expt")["imageset"][0]["untrusted"]
    for name in ("indexed.expt", "refined.expt", "integrated.expt", "scaled.expt"):
        assert record(at / name)["imageset"][0]["untrusted"] == regions, name
    params = record(at / "knobs.index.jsonl").header["params"]
    assert {
        "key": "indexing.known_symmetry.space_group",
        "value": "P43",
        "source": "--space-group",
    } in params
    # always (one file, one sample)
    assert {"key": "indexing.joint_indexing", "value": "True", "source": "knobs"} in params


def test_2_parameter_files(at, tmp_path, monkeypatch, capsys):
    for name in ("data", "pixels.mask", "strong.expt", "strong.refl"):
        (tmp_path / name).symlink_to(at / name)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "index.phil").write_text(
        "indexing.method = fft3d\nindexing.refinement_protocol.n_macro_cycles = 3\n"
    )
    assert (
        main(
            [
                "--nproc",
                "4",
                "index",
                "strong",
                "--phil",
                "index.phil",
                "--phil",
                "indexing.method=fft1d",
            ]
        )
        == 0
    )
    rec = record(tmp_path / "knobs.index.jsonl")
    methods = [
        (p["value"], p["source"]) for p in rec.header["params"] if p["key"] == "indexing.method"
    ]
    assert methods == [("fft3d", "file:index.phil"), ("fft1d", "cli")]  # later wins: fft1d
    (tmp_path / "old.phil").write_text("indexing.known_symmetry.space_group = P43\n")
    capsys.readouterr()
    assert main(["index", "strong", "--phil", "old.phil"]) == 2
    assert capsys.readouterr().err == (
        "knobs: error: old.phil, line 1: indexing.known_symmetry.space_group is set by knobs; use --space-group\n"
    )


def test_3_prefix_branch(at, tmp_path, monkeypatch, capsys):
    for name in ("data", "integrated.expt", "integrated.refl", "scaled.expt", "scaled.refl"):
        (tmp_path / name).symlink_to(at / name)
    monkeypatch.chdir(tmp_path)
    assert main(["--prefix", "truncated", "scale", "integrated", "--d-min", "2.5"]) == 0
    for name in (
        "truncated_scaled.expt",
        "truncated_scaled.refl",
        "truncated_dials.scale.log",
        "truncated_knobs.scale.jsonl",
    ):
        assert (tmp_path / name).is_file(), name
    assert main(["merge", "scaled"]) == 0
    assert all((tmp_path / n).is_file() for n in ("merged.mtz", "dials.merge.log"))
    assert main(["--prefix", "truncated", "merge", "truncated_scaled"]) == 0
    assert (tmp_path / "truncated_merged.mtz").is_file()
    capsys.readouterr()
    assert main(["merge", "truncated_scaled"]) == 0
    err = capsys.readouterr().err
    err = err.replace("\n" + " " * 9, " ")  # knobs's messages wrap
    assert (
        "  knobs  warning: inputs are prefixed 'truncated_' but outputs are not; use --prefix truncated?"
        in err
    )
    assert "  knobs  warning: overwriting merged.mtz" in err


def test_4_directory_branch(at, monkeypatch):
    (at / "truncated").mkdir(exist_ok=True)
    monkeypatch.chdir(at / "truncated")
    assert main(["scale", "../integrated", "--d-min", "2.5"]) == 0
    assert main(["merge", "scaled"]) == 0
    assert (at / "truncated" / "merged.mtz").is_file()
    rec = record(at / "truncated" / "knobs.scale.jsonl")
    assert [i["path"] for i in rec.header["inputs"]] == ["../integrated.expt", "../integrated.refl"]


def test_5_multi_sweep_import(at, tmp_path, monkeypatch, capfd):
    """Two templates (here two links to the same images), one range for both."""
    (tmp_path / "a").symlink_to(MAC1_CBF)
    (tmp_path / "b").symlink_to(MAC1_CBF)
    monkeypatch.chdir(tmp_path)
    assert (
        main(["import", "a/mac1_12_1_#####.cbf", "b/mac1_12_1_#####.cbf", "--image-range", "1,5"])
        == 0
    )
    imagesets = record(tmp_path / "imported.expt")["imageset"]
    assert [i["template"] for i in imagesets] == ["a/mac1_12_1_#####.cbf", "b/mac1_12_1_#####.cbf"]
    assert [s["image_range"] for s in record(tmp_path / "imported.expt")["scan"]] == [
        [1, 5],
        [1, 5],
    ]
    (tmp_path / "strong.refl").write_text("")
    capfd.readouterr()
    assert main(["--dry-run", "index", "imported", "strong"]) == 0
    out, err = capfd.readouterr()
    # always joint: one crystal's sweeps, no note
    assert "indexing.joint_indexing = True" in out and "sweeps" not in err


def test_6_several_data_sets(pipeline, pipeline2, tmp_path, monkeypatch):
    (tmp_path / "ds1").symlink_to(pipeline[0])
    (tmp_path / "ds2").symlink_to(pipeline2[0])
    (tmp_path / "data").symlink_to(MAC1_CBF)
    (tmp_path / "merge").mkdir()
    monkeypatch.chdir(tmp_path / "merge")
    assert main(["scale", "../ds1/integrated", "../ds2/integrated"]) == 0
    rec = record(tmp_path / "merge" / "knobs.scale.jsonl")
    assert [i["path"] for i in rec.header["inputs"]] == [
        "../ds1/integrated.expt", "../ds1/integrated.refl", "../ds2/integrated.expt", "../ds2/integrated.refl",
    ]  # fmt: skip


def test_7_file_from_plain_dials(at, tmp_path, monkeypatch):
    (tmp_path / "data").symlink_to(MAC1_CBF)
    for name in ("indexed.expt", "indexed.refl"):
        shutil.copy(at / name, tmp_path / name)
    subprocess.run(
        ["dials.refine", "indexed.expt", "indexed.refl"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    monkeypatch.chdir(tmp_path)
    assert main(["--nproc", "4", "integrate", "refined"]) == 0
    assert record(tmp_path / "knobs.integrate.jsonl").status == "ok"


def test_8_failed_run_and_rerun(at, tmp_path, monkeypatch, capfd):
    """It fails partway (here: only images 1–5 of 10 present), after writing its log."""
    (tmp_path / "data").mkdir()
    for n in range(1, 6):
        (tmp_path / "data" / f"mac1_12_1_{n:05d}.cbf").symlink_to(
            MAC1_CBF / f"mac1_12_1_{n:05d}.cbf"
        )
    for name in ("refined.expt", "refined.refl"):
        shutil.copy(at / name, tmp_path / name)
    monkeypatch.chdir(tmp_path)
    capfd.readouterr()
    assert main(["integrate", "refined"]) == 1  # fails partway; writes dials.integrate.log
    err = capfd.readouterr().err
    err = err.replace("\n" + " " * 9, " ")  # knobs's messages wrap
    assert "  knobs  error: dials.integrate failed (exit 1): " in err and err.rstrip().endswith(
        "; see dials.integrate.log"
    )
    assert record(tmp_path / "knobs.integrate.jsonl").status == "failed"
    assert main(["integrate", "refined", "--phil", "nproc=4"]) == 2
    assert (
        "knobs: error: integration.mp.nproc is set by knobs; use --nproc\n"
        in capfd.readouterr().err
    )
    shutil.rmtree(tmp_path / "data")
    (tmp_path / "data").symlink_to(MAC1_CBF)
    assert main(["--nproc", "4", "integrate", "refined"]) == 0
    assert (
        "  knobs  warning: overwriting dials.integrate.log, knobs.integrate.jsonl\n"
        in capfd.readouterr().err
    )
    assert record(tmp_path / "knobs.integrate.jsonl").status == "ok"
