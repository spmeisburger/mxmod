"""The mxi backend, a prototype: mxi find, index, refine, integrate, symmetry, scale and export.
The real jobs need mxi on the PATH (marked mxi) and the mac1 pipeline (DIALS)."""

import json
import shutil

import pytest

from knobs.backends.mxi import export, find_spots, index, integrate, refine, scale, symmetry
from knobs.backends.mxi.runner import version_error
from knobs.cli import main
from knobs.renderers import RENDERERS
from mxmod_control import digest
from mxmod_control.sidecar import Record
from mxmod_control.sidecar import read as sidecar_read


def dials_pair(cwd, stem):
    """The converted pair, read with DIALS: to check results measured on the .rflx without it."""
    from dials.array_family import flex
    from dxtbx.model.experiment_list import ExperimentListFactory

    return (
        ExperimentListFactory.from_json_file(str(cwd / f"{stem}.expt"), check_format=False),
        flex.reflection_table.from_file(str(cwd / f"{stem}.refl")),
    )


def job(**params):
    defaults = {"space_group": None, "known_cell": None, "max_cell": None}
    return {
        "command": "index",
        "params": defaults | params,
        "given": sorted(params),
        "inputs": {"experiments": ["imported.expt"], "reflections": ["strong.refl"], "images": []},
        "options": {"prefix": None, "outdir": None, "nproc": None, "verbose": False},
        "backend_args": [],
    }


def test_plan():
    p = index.plan(job(max_cell=120.0))
    assert p.args == [
        # -j: the cores detected
        "imported.expt", "strong.refl", "--max-cell", "120", "-j", "8", "-o", "indexed.rflx",
    ]  # fmt: skip
    assert (
        p.outputs == ["indexed.expt", "indexed.refl", "indexed.rflx", "mxi.index.log"]
        and p.log == "mxi.index.log"
    )
    assert p.convert.argv() == [
        "mxi",
        "convert",
        "indexed.rflx",
        "--output-expt",
        "indexed.expt",
        "--output-refl",
        "indexed.refl",
        "-j",
        "8",
    ]
    # the step writes its .rflx and log; convert, the pair (and, from the runner, the summary JSON)
    assert [(s.program, s.inputs, s.outputs) for s in p.steps] == [
        ("mxi index", ["imported.expt", "strong.refl"], ["indexed.rflx", "mxi.index.log"]),
        ("mxi convert", ["indexed.rflx"], ["indexed.expt", "indexed.refl"]),
    ]
    assert p.check() == []
    assert not p.errors and not p.notes


def test_plan_prefix_and_nproc():
    j = job()
    j["options"] |= {"prefix": "a", "nproc": 4}
    p = index.plan(j)
    assert p.outputs == ["a_indexed.expt", "a_indexed.refl", "a_indexed.rflx", "a_mxi.index.log"]
    assert ["-j", "4"] == p.args[2:4]


def test_space_group_and_known_cell():
    """As dials.index's space_group= and unit_cell=: the group imposed, with a known cell or without."""
    p = index.plan(job(space_group="P43"))
    assert not p.errors and not p.notes and p.args[2:4] == ["--space-group", "P43"]
    p = index.plan(job(space_group="P43", known_cell=[89.3, 89.3, 40.2, 90, 90, 90]))
    assert not p.errors and not p.notes
    assert p.args[2:6] == ["--unit-cell", "89.3,89.3,40.2,90,90,90", "--space-group", "P43"]


def test_version_check():
    """Exact releases: mxi changes options within a minor version (1.3.5 renamed index's)."""
    assert version_error({"mxi": "1.3.5"}) is None
    assert "found 1.3.4" in version_error({"knobs": "0.2", "mxi": "1.3.4"})
    assert "found 1.4.0" in version_error({"knobs": "0.2", "mxi": "1.4.0"})
    assert "isn't on the PATH" in version_error({})


# mxi index 1.3.2's output on mac1 images 1–50 (the candidate table cut short)
PRINTED = """\
mxi 1.3.2 (Metal, AppleClang 17.0) on host: macOS arm64, Apple M4, 10 cores

Indexing 9676 reflections from 1 experiment
Searched to 1.34 A, maximum cell 118.5 A

Candidate solutions, the most indexing first
         a        b        c    alpha     beta    gamma     volume   indexed
     80.72    97.95    98.38    80.19    65.80    65.87     647474     99.9%

  cycle refined on rejected  indexed   RMSD x   RMSD y   RMSD z    index
                                         (px)     (px) (images)     RMSD
      1       4982      114     9670    0.154    0.152    0.164   0.0197
      2       4982      111     9670    0.154    0.152    0.164   0.0197
      3       4982      111     9670    0.154    0.152    0.164   0.0197

Indexed 9670 of 9676 reflections (99.9%)
Unit cell: 40.245 89.267 89.292 A, 90.010 89.988 89.992 deg; volume 320785 A^3
Beam centre 1223.78, 1228.71 px and distance 250.000 mm as given; after indexing 1223.28, 1227.89 px and 249.664 mm
Wrote indexed.expt and indexed.refl
"""


class Events:
    def __init__(self):
        self.milestones = []

    def milestone(self, text, header=None, table=None):
        self.milestones.append(text)


def test_reader():
    """Live lines only (live text never makes the record): a row per macro-cycle."""
    c = Events()
    reader = index.Reader(c)
    for line in PRINTED.splitlines():
        reader.line(line)
    assert len(c.milestones) == 3  # the candidate row isn't one
    assert not hasattr(reader, "results")


class State:
    """A Capture's place for what hooks keep (c.state)."""

    def __init__(self):
        self.state = {}


def plan_with(summary, experiments=None):
    from types import SimpleNamespace

    return SimpleNamespace(
        summary=summary, rflx_experiments=experiments, rflx="x.rflx", inputs=["x.expt"]
    )


def experiments_with(hall: str, cell: tuple[float, float, float]) -> dict:
    """An .rflx's experiment list with one crystal, orthogonal axes."""
    a, b, c = cell
    crystal = {
        "real_space_a": [a, 0, 0],
        "real_space_b": [0, b, 0],
        "real_space_c": [0, 0, c],
        "space_group_hall_symbol": hall,
    }
    return {"experiment": [{"crystal": 0}], "crystal": [crystal]}


@pytest.mark.dials  # cctbx reads the experiments' symmetry
def test_index_results(monkeypatch):
    """From the summary and the .rflx's crystals."""
    from knobs.backends.mxi import measure, rflx

    monkeypatch.setattr(rflx, "reflections", lambda path, columns: {})
    monkeypatch.setattr(measure, "pct_indexed_by_image", lambda experiments, columns: ["by image"])
    summary = {
        "indexed": 464401, "reflections": 464584, "max_cell": 116.1058321371324, "d_min": 1.5219498039804984,
        "cycles": {
            "columns": ["cycle", "refined_on", "rejected", "indexed", "rmsd_x_px", "rmsd_y_px", "rmsd_z_images"],
            "cycle": [1, 2, 3], "refined_on": [235323, 235325, 235325], "rejected": [31191, 31199, 31199],
            "indexed": [464401] * 3, "rmsd_x_px": [0.49588, 0.49596, 0.4959575], "rmsd_y_px": [0.4546, 0.4547, 0.4546636],
            "rmsd_z_images": [1.6076, 1.6077, 1.6076534],
        },
    }  # fmt: skip
    out = index.results(
        None, job(), plan_with(summary, experiments_with(" P 1", (39.905, 88.337, 88.338)))
    )
    assert out["results"] == {
        "cell": [[39.905, 88.337, 88.338, 90.0, 90.0, 90.0]], "space_group": ["P 1"],
        "n_indexed": 464401, "n_unindexed": 183, "pct_indexed": 99.96, "macro_cycles": 3,
        "rmsd": [{"x": 0.496, "y": 0.455, "z": 1.608, "n_ref": 204126}], "pct_indexed_by_image": ["by image"],
        "max_cell": 116.1, "search_d_min": 1.52,
    }  # fmt: skip
    assert "mxi" not in out


def test_program_line_with_flags():
    """The ▸ line: mxi's inputs and the user's flags; knobs's flags counted."""
    p = index.plan(job(max_cell=120.0))
    p.finish()
    record = Record(
        {
            "front_end": "knobs",
            "plan": [
                {"backend": s.program, "shown": s.line(), "set_by_front_end": s.front_end_set}
                for s in p.steps
            ],
        }
    )
    assert (
        digest.program_line(record, 0)
        == "▸ mxi index imported.expt strong.refl --max-cell 120  (+2 set by knobs)"
    )  # -j 8, detected
    assert digest.program_line(record, 1) == "▸ mxi convert indexed.rflx  (+3 set by knobs)"


@pytest.mark.mxi
@pytest.mark.dials
def test_index_job_then_dials_refine(pipeline, tmp_path, monkeypatch):
    """mxi index on DIALS's import and spots (CBF images: mxi doesn't open them); dials.refine
    takes its output; the cell is DIALS's, in P 1."""
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    root, codes = pipeline
    assert codes[:3] == [0, 0, 0]
    for name in ("imported.expt", "strong.refl"):
        shutil.copy(root / name, tmp_path / name)
    (tmp_path / "data").symlink_to((root / "data").resolve())
    monkeypatch.chdir(tmp_path)
    assert main(["--backend", "mxi", "--nproc", "2", "index", "imported", "strong"]) == 0
    rec = sidecar_read(tmp_path / "knobs.index.jsonl")
    assert rec.status == "ok" and rec.header["backend"] == "mxi index"
    assert rec.header["versions"]["mxi"].startswith("1.3")
    assert [o["path"] for o in rec.footer["outputs"]] == [
        "indexed.expt",
        "indexed.refl",
        "indexed.rflx",
        "mxi.index.log",
        "mxi.index.json",
    ]
    assert [p["backend"] for p in rec.plan] == ["mxi index", "mxi convert"]
    # convert's lines in the step's log, what the pair leaves out with them; the step's summary in its JSON
    assert "1 crystal-less experiment left out" in (tmp_path / "mxi.index.log").read_text()
    assert (
        json.loads((tmp_path / "mxi.index.json").read_text())["summary"]["program"] == "mxi_index"
    )
    assert (
        "--- mxi convert indexed.rflx" in (tmp_path / "mxi.index.log").read_text()
        and not (tmp_path / "mxi_convert.log").exists()
    )
    assert not (tmp_path / "mxi_index.log").exists()
    results = rec.footer["summary"]["results"]
    assert results["space_group"] == ["P 1"] and results["pct_indexed"] > 95
    assert results["pct_indexed_by_image"][0]["first"] == 1  # computed from mxi's output (DIALS)
    dials = sidecar_read(root / "knobs.index.jsonl").footer["summary"]["results"]
    ours, theirs = sorted(results["cell"][0][:3]), sorted(dials["cell"][0][:3])
    assert all(abs(a - b) / b < 0.005 for a, b in zip(ours, theirs))
    # measured on the .rflx without DIALS: DIALS's numbers on the pair
    from knobs.backends.dials.programs.index import _by_image

    assert results["pct_indexed_by_image"] == _by_image(
        *dials_pair(tmp_path, "indexed"), None, None
    )
    assert main(["refine", "indexed"]) == 0
    # in the space group, as dials.index space_group=; mxi refine keeps it (constrained)
    assert (
        main(
            [
                "--backend",
                "mxi",
                "--prefix",
                "g",
                "--nproc",
                "2",
                "index",
                "imported",
                "strong",
                "--space-group",
                "P43",
            ]
        )
        == 0
    )
    results = sidecar_read(tmp_path / "g_knobs.index.jsonl").footer["summary"]["results"]
    assert results["space_group"] == ["P 43"]
    a, b, c = results["cell"][0][:3]
    assert a == pytest.approx(b, abs=1e-3) and c < a
    assert main(["--backend", "mxi", "--prefix", "g", "--nproc", "2", "refine", "g_indexed"]) == 0
    refined = sidecar_read(tmp_path / "g_knobs.refine.jsonl").footer["summary"]["results"]
    assert refined["space_group"][0] == "P 43"
    a, b, _, alpha, beta, gamma = refined["cell"][0]
    assert a == pytest.approx(b, abs=1e-3) and (alpha, beta, gamma) == pytest.approx(
        (90, 90, 90), abs=1e-3
    )


def test_help_follows_the_backend(capsys):
    """--backend before the command chooses whose help it shows; DIALS's is unchanged after it."""
    assert main(["--backend", "mxi", "index", "--help"]) == 0
    out = capsys.readouterr().out
    assert "Backend: mxi index." in out and "Backend: mxi " in out and "mxi's --unit-cell" in out
    assert "dials.index" not in out
    assert main(["index", "--help"]) == 0
    assert "Backend: dials.index." in capsys.readouterr().out
    assert main(["--backend", "mxi", "merge", "--help"]) == 0
    assert "No mxi backend yet" in capsys.readouterr().out


# --- mxi find --------------------------------------------------------------------------------


def find_job(tmp_path, imageset, **params):
    expt = tmp_path / "imported.expt"
    expt.write_text(json.dumps({"imageset": [imageset]}))
    defaults = {
        "min_spot_size": 3,
        "max_spot_size": None,
        "max_separation": None,
        "no_shoeboxes": False,
    }
    return {
        "command": "find_spots",
        "params": defaults | params,
        "given": sorted(params),
        "inputs": {"experiments": [str(expt)], "reflections": [], "images": []},
        "options": {"prefix": None, "outdir": None, "nproc": 4, "verbose": False},
        "backend_args": [],
    }


def test_find_plan(tmp_path):
    p = find_spots.plan(
        find_job(tmp_path, {"template": "data/x_master.h5"}, max_separation=0, no_shoeboxes=True)
    )
    assert p.args[1:] == [
        "--min-spot-size", "3", "--max-separation", "0", "--no-shoeboxes", "-j", "4", "-o", "strong.rflx",
    ]  # fmt: skip
    assert (
        p.outputs == ["strong.expt", "strong.refl", "strong.rflx", "mxi.find.log"] and not p.errors
    )
    assert p.convert.words()[:5] == [
        "strong.rflx",
        "--output-expt",
        "strong.expt",
        "--output-refl",
        "strong.refl",
    ]


def test_find_refuses_what_mxi_cant_read(tmp_path):
    """CBF images (mxi reads NXmx only); a DIALS pixel mask without its regions (mxi can't read the
    mask itself: unmasked spots). With the regions (generate_mask writes both), it's fine."""
    cbf = find_spots.plan(find_job(tmp_path, {"template": "data/x_#####.cbf"}))
    assert "NXmx (HDF5) images only" in cbf.errors[0]
    masked = find_spots.plan(find_job(tmp_path, {"template": "x_master.h5", "mask": "pixels.mask"}))
    assert "DIALS pixel mask (pixels.mask) but not the regions" in masked.errors[0]
    regions = [{"circle": [100.5, 100.5, 10]}]
    assert not find_spots.plan(
        find_job(tmp_path, {"template": "x_master.h5", "mask": "pixels.mask", "untrusted": regions})
    ).errors


# mxi find 1.3.2's output on the CHESS mac1 images 1–100 (the histogram left out)
FIND_PRINTED = """\
mxi 1.3.2 (Metal, AppleClang 17.0) on host: macOS arm64, Apple M4, 10 cores

Finding spots on 100 images
   40%: 44 of 100 images, 2 s; about 2 s left
Found 212734 signal pixels on 100 frames
Extracted 20888 spots
Removed 4123 spots with size < 3 pixels
Removed 1 spots with size > 1000 pixels
Calculated 16764 spot centroids
Calculated 16764 spot intensities
Filtered 16748 of 16764 spots by peak-centroid distance

Histogram of spots per image:
16748 spots found on 100 images (max 361 / bin)

Spots by resolution
     d max    d min    spots
       inf     3.44     1605
      3.44     2.43     2815
      1.15     1.09        3

Ice rings: the spots crowd 3.67, 3.44, 2.67 A
Wrote 16748 reflections to strong.refl (5.4 MB, most of it shoeboxes)
"""


class FindEvents(Events):
    def __init__(self):
        super().__init__()
        self.progress_lines = []

    def progress(self, text):
        self.progress_lines.append(text)


def test_find_reader():
    c = FindEvents()
    reader = find_spots.Reader(c)
    for line in FIND_PRINTED.splitlines():
        reader.line(line)
    assert c.progress_lines == ["image 44/100"] and not c.milestones


@pytest.mark.mxi
@pytest.mark.dials
def test_find_job_matches_dials(mac1_h5, tmp_path, monkeypatch, capfd):
    """mxi find on DIALS's import of the CHESS images: DIALS's spot count; spots per image computed
    from its output as DIALS's are. Masked by generate_mask: mxi applies the regions, finding
    DIALS's spots (but on a circle's rim); a pixel mask without them is refused."""
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    monkeypatch.chdir(tmp_path)
    master = f"h5/{mac1_h5.name}"
    assert (
        main(
            ["import", master, "--image-range", "1,20", "--phil", "geometry.goniometer.axis=-1,0,0"]
        )
        == 0
    )
    assert main(["--prefix", "d", "--nproc", "4", "find_spots", "imported"]) == 0
    assert main(["--backend", "mxi", "--nproc", "4", "find_spots", "imported"]) == 0
    ours = sidecar_read(tmp_path / "knobs.find_spots.jsonl")
    theirs = sidecar_read(tmp_path / "d_knobs.find_spots.jsonl")
    assert ours.status == "ok" and ours.header["backend"] == "mxi find"
    assert (
        ours.footer["summary"]["results"]["n_spots"]
        == theirs.footer["summary"]["results"]["n_spots"]
    )
    assert ours.footer["summary"]["results"]["per_image"][0]["spots"]["last"] == 20
    assert [o["path"] for o in ours.footer["outputs"]] == [
        "strong.expt",
        "strong.refl",
        "strong.rflx",
        "mxi.find.log",
        "mxi.find.json",
    ]
    # the next mxi step given the stem reads its .rflx, and says so (the pair is there too)
    capfd.readouterr()
    assert main(["--backend", "mxi", "--dry-run", "index", "strong"]) == 0
    out, err = capfd.readouterr()
    assert "inputs:\n  strong.rflx\n" in out and "mxi index strong.rflx" in out
    assert "note: reading strong.rflx; for the pair, name strong.expt strong.refl" in err
    assert not (tmp_path / "mxi_find.log").exists()
    assert (
        main(
            [
                "generate_mask",
                "imported",
                "--untrusted-circle",
                "2074,2181,800",
                "--untrusted-rectangle",
                "0,0,1000,4362",
            ]
        )
        == 0
    )
    assert main(["--prefix", "dm", "--nproc", "4", "find_spots", "masked"]) == 0
    assert main(["--prefix", "m", "--backend", "mxi", "--nproc", "4", "find_spots", "masked"]) == 0
    ours = sidecar_read(tmp_path / "m_knobs.find_spots.jsonl").footer["summary"]["results"][
        "n_spots"
    ]
    theirs = sidecar_read(tmp_path / "dm_knobs.find_spots.jsonl").footer["summary"]["results"][
        "n_spots"
    ]
    unmasked = sidecar_read(tmp_path / "d_knobs.find_spots.jsonl").footer["summary"]["results"][
        "n_spots"
    ]
    assert ours < 0.8 * unmasked and abs(ours - theirs) <= 0.005 * theirs  # the rim: a few pixels
    expt = json.loads((tmp_path / "masked.expt").read_text())
    del expt["imageset"][0]["untrusted"]  # as plain DIALS would write it
    (tmp_path / "bare.expt").write_text(json.dumps(expt))
    assert main(["--backend", "mxi", "find_spots", "bare.expt"]) == 2


# --- mxi export ------------------------------------------------------------------------------


def export_job(**params):
    defaults = {"partiality_threshold": None, "min_isigi": None, "d_min": None}
    return {
        "command": "export",
        "params": defaults | params,
        "given": sorted(params),
        "inputs": {
            "experiments": ["../ds/scaled.expt"],
            "reflections": ["../ds/scaled.refl"],
            "images": [],
        },
        "options": {"prefix": "p", "outdir": "out", "nproc": 4, "verbose": False},
        "backend_args": [],
    }


def test_export_plan():
    p = export.plan(export_job(min_isigi=-3.0, d_min=1.5))
    assert p.args == [
        "../ds/scaled.expt",
        "../ds/scaled.refl",
        "--min-isigi",
        "-3",
        "--d-min",
        "1.5",
        "-j",
        "4",
        "-o",
        "out/p_scaled.mtz",
    ]
    assert (
        p.outputs == ["out/p_scaled.mtz", "out/p_mxi.export.log"]
        and p.log == "out/p_mxi.export.log"
    )
    assert {"key": "--min-isigi", "value": "-3", "source": "--min-isigi"} in p.params
    assert not p.errors and not p.notes


def test_export_results():
    assert export.results(None, {}, None) == {"results": {}}  # dials.export records nothing either
    assert not hasattr(export, "Reader")  # it prints nothing for the live display


@pytest.mark.mxi
@pytest.mark.dials
def test_export_job_matches_dials(pipeline, tmp_path, monkeypatch):
    """mxi export and dials.export of the same integrated pair: the same batches, rows within 0.2%;
    --outdir allowed (no image paths in an MTZ)."""
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    import iotbx.mtz

    root, codes = pipeline
    assert codes == [0] * 6
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ds").symlink_to(root)
    (tmp_path / "m").mkdir()
    (tmp_path / "d").mkdir()
    assert main(["--backend", "mxi", "--outdir", "m", "export", "ds/integrated"]) == 0
    assert main(["--outdir", "d", "export", "ds/integrated"]) == 0
    rec = sidecar_read(tmp_path / "m" / "knobs.export.jsonl")
    assert rec.status == "ok" and rec.header["backend"] == "mxi export"
    # the record's in m/
    assert [o["path"] for o in rec.footer["outputs"]] == ["integrated.mtz", "mxi.export.log"]
    assert (tmp_path / "m" / "mxi.export.log").is_file()
    assert not (tmp_path / "mxi_export.log").exists()
    ours, theirs = (iotbx.mtz.object(str(tmp_path / d / "integrated.mtz")) for d in "md")
    assert (
        f"Wrote {ours.n_reflections()} reflections"
        in (tmp_path / "m" / "mxi.export.log").read_text()
    )
    assert ours.n_batches() == theirs.n_batches()
    # integrated data: dials.export combines partials (mtz.combine_partials) before its filters, mxi
    # doesn't the same way (9672 rows against 9665 here); scaled data give the same rows
    assert abs(ours.n_reflections() - theirs.n_reflections()) <= 0.002 * theirs.n_reflections()


# --- mxi refine ------------------------------------------------------------------------------


def refine_job(tmp_path, experiments, crystals, **params):
    """A refine job on an .expt with these experiments (each its crystal index, or a dict of model
    indices) and crystals (Hall symbols)."""
    expt = tmp_path / "indexed.expt"
    expt.write_text(json.dumps({
        "experiment": [e if isinstance(e, dict) else {"crystal": e} for e in experiments],
        "crystal": [{"space_group_hall_symbol": h} for h in crystals],
    }))  # fmt: skip
    defaults = {
        "static": False,
        "interval": None,
        "no_crystal": False,
        "no_detector": False,
        "no_beam": False,
    }
    return {
        "command": "refine",
        "params": defaults | params,
        "given": sorted(params),
        "inputs": {"experiments": [str(expt)], "reflections": ["indexed.refl"], "images": []},
        "options": {"prefix": None, "outdir": None, "nproc": None, "verbose": False},
        "backend_args": [],
    }


def test_refine_plan(tmp_path):
    p = refine.plan(refine_job(tmp_path, [0], [" P 1"], interval=20.0, no_beam=True))
    expt = str(tmp_path / "indexed.expt")
    assert p.args == [
        expt,
        "indexed.refl",
        "--interval",
        "20",
        "--no-beam",
        "-j",
        "8",
        "-o",
        "refined.rflx",
    ]
    assert (
        p.outputs == ["refined.expt", "refined.refl", "refined.rflx", "mxi.refine.log"]
        and not p.notes
    )


def test_refine_follows_shared_models(tmp_path):
    """Shared models express intent (programs.md, refine), as dials.refine groups experiments: a
    shared crystal is duplicated for scan-varying refinement, so it counts only when static; any
    other shared model makes one fit; nothing shared, each sweep apart (mxi's default)."""

    def grouping(experiments, crystals=(" P 1",), **params):
        p = refine.plan(refine_job(tmp_path, experiments, list(crystals), **params))
        return [a for a in p.args if a in ("--joint", "--shared-crystal")], p.notes

    sweeps = [
        {"crystal": 0, "beam": 0, "detector": 0, "goniometer": 0},
        {"crystal": 0, "beam": 0, "detector": 0, "goniometer": 1},
    ]
    assert grouping(sweeps) == (["--joint"], [])  # the usual: one import, joint indexing
    assert grouping(sweeps, static=True) == (["--shared-crystal"], [])
    assert grouping([0, 0]) == ([], [])  # only a crystal shared: scan-varying, DIALS refines apart
    assert grouping([0, 0], static=True) == (["--shared-crystal"], [])
    assert grouping([0, 1], (" P 1", " P 1"), static=True) == ([], [])
    flags, notes = grouping([0, 0, 1], (" P 1", " P 1"), static=True)
    assert flags == ["--joint"] and "shares one crystal among all experiments or none" in notes[0]
    # P 43: constrained by mxi, as by dials.refine
    p = refine.plan(refine_job(tmp_path, [0], [" P 4cw"]))
    assert p.notes == []


class Milestones:
    def __init__(self):
        self.rows = []

    def milestone(self, row, header, name):
        self.rows.append(row)


def test_refine_reader():
    c = Milestones()
    r = refine.Reader(c)
    for line in """\
Refining against 16748 reflections from 1 experiment

Scan-static: 17 parameters
  cycle reflections rejected   RMSD x   RMSD y   RMSD z
                                 (px)     (px) (images)
      1       16258      295    0.247    0.273    0.259
      3       16226        0    0.245    0.270    0.259

Scan-varying, 5 control points: 47 parameters; the detector held where the scan-static pass put it
  cycle reflections rejected   RMSD x   RMSD y   RMSD z
                                 (px)     (px) (images)
      1       16209       17    0.245    0.267    0.259

Refined on 16208 of 16748 reflections: 345 rejected as outliers, 158 with an undetermined rotation angle; 6 steps
RMSD over those 16208: 0.2445 px, 0.2673 px, 0.2588 images
""".splitlines():
        r.line(line)
    assert len(c.rows) == 3 and c.rows[2].split()[0] == "varying"  # live rows, each with its pass


@pytest.mark.mxi
@pytest.mark.dials
def test_refine_job_then_dials_integrate(pipeline, tmp_path, monkeypatch):
    """mxi refine on DIALS's indexed pair (P 43; CBF images, which mxi doesn't open): the models and
    RMSDs measured on its output as for DIALS; dials.integrate takes it."""
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    root, codes = pipeline
    assert codes == [0] * 6
    for name in ("indexed.expt", "indexed.refl"):
        shutil.copy(root / name, tmp_path / name)
    (tmp_path / "data").symlink_to((root / "data").resolve())
    monkeypatch.chdir(tmp_path)
    assert main(["--backend", "mxi", "--nproc", "2", "refine", "indexed"]) == 0
    rec = sidecar_read(tmp_path / "knobs.refine.jsonl")
    assert (
        rec.status == "ok"
        and rec.header["backend"] == "mxi refine"
        and "summary_error" not in rec.footer
    )
    assert [o["path"] for o in rec.footer["outputs"]] == [
        "refined.expt",
        "refined.refl",
        "refined.rflx",
        "mxi.refine.log",
        "mxi.refine.json",
    ]
    results = rec.footer["summary"]["results"]
    assert (
        results["space_group"] == ["P 43"]
        and results["cell_esd"] == [None]
        and "mxi" not in rec.footer["summary"]
    )
    (ours,) = results["rmsd"]
    # mxi's own, at full precision
    step = json.loads((tmp_path / "mxi.refine.json").read_text())["summary"]
    assert step["program"] == "mxi_refine"
    assert (
        abs(ours["x"] - step["rmsd_px_px_images"][0]) < 0.001
        and ours["n_ref"] <= step["refined_on"]
    )  # measured on the output
    assert results["residuals_by_image"][0]["x"]["first"] == 1
    dials = sidecar_read(root / "knobs.refine.jsonl").footer["summary"]["results"]
    assert all(abs(a - b) / b < 0.005 for a, b in zip(results["cell"][0][:3], dials["cell"][0][:3]))
    # measured on the .rflx without DIALS: DIALS's numbers on the pair (mxi's unpredicted left out)

    from knobs.backends.dials.programs import refine as dials_refine

    experiments, reflections = dials_pair(tmp_path, "refined")
    reflections.unset_flags(
        reflections["xyzcal.px"].norms() == 0, reflections.flags.used_in_refinement
    )
    expected = dials_refine.models(experiments)
    for key in ("cell", "space_group", "beam_centre", "cell_volume_change", "cell_volume_by_image"):
        assert results[key] == expected[key], key
    assert results["rmsd"] == dials_refine.rmsd_by_experiment(reflections)
    assert results["residuals_by_image"] == dials_refine.residuals_by_image(
        experiments, reflections
    )
    assert main(["--nproc", "2", "integrate", "refined"]) == 0


# --- mxi symmetry ----------------------------------------------------------------------------


def symmetry_job(tmp_path, n_crystals=1, **params):
    expt = tmp_path / "integrated.expt"
    expt.write_text(json.dumps({"crystal": [{}] * n_crystals}))
    defaults = {"max_delta": None, "report": False}
    return {
        "command": "symmetry",
        "params": defaults | params,
        "given": sorted(params),
        "inputs": {"experiments": [str(expt)], "reflections": ["integrated.refl"], "images": []},
        "options": {"prefix": None, "outdir": None, "nproc": None, "verbose": False},
        "backend_args": [],
    }


def test_symmetry_plan(tmp_path):
    p = symmetry.plan(symmetry_job(tmp_path, max_delta=3.0))
    assert p.args[1:] == [
        "integrated.refl",
        "--max-delta",
        "3",
        "--no-cosym",
        "-j",
        "8",
        "-o",
        "symmetrized.rflx",
    ]  # one input: one sample
    assert (
        p.outputs
        == ["symmetrized.expt", "symmetrized.refl", "symmetrized.rflx", "mxi.symmetry.log"]
        and not p.errors
    )
    # pooled as they are, as DIALS
    assert "--no-cosym" in symmetry.plan(symmetry_job(tmp_path, n_crystals=2)).args
    assert symmetry.plan(symmetry_job(tmp_path, report=True)).errors == [
        "--report: mxi symmetry writes no report; leave it out, or use the DIALS backend"
    ]


SYMMETRY_OUT = """\
Resolution from CC half above 0.6: 0.00 A; from <I>/<sigma> above 4: 1.49 A; the finer, 0.00 A, used
Normalised by an anisotropic Wilson model, 8715 reflections fitted in 6 steps: B 17.89, 17.14, -26.85 A^2 along a*, b*, c*
9889 reflections merged in P1, Friedel mates apart; the lattice has 8 rotations, 7 symmetry elements, 10 subgroups
E(CC; S) 0.982, from the intensities 0.963 and from the identity 1.000; sigma(CC) factor 0.697

Scoring each symmetry element
       operator         pairs     CC    Z-CC likelihood
  d    2 |(1,0,0)         174  0.987    9.87      0.939 ***

Scoring all possible subgroups
  Patterson group     likelihood  NetZcc   Zcc+   Zcc-    CC   CC-  reindex              elements
  P 4/m          ***      0.917    7.41   9.74   2.32  0.97  0.27  b,c,a                a..d.f.
  P 1 2/m 1               0.074    5.10   9.87   4.77  0.99  0.42  -b,a,c               a..d...
  P -1                    0.005   -5.93   0.00   5.93  0.00  0.53  a,b,c                a......

Space groups with Patterson group P 4/m, judged by their absences
  space group      tested  <I/sigma>  
  P 4                   0       0.00  consistent
  P 41                  3      -0.02  consistent

Recommended space group: P 41
  indistinguishable by its absences from P 43
Reindex operator: b,c,a
"""


@pytest.mark.dials  # cctbx reads the experiments' symmetry
def test_symmetry_results():
    """From the summary, the .rflx's crystal and cctbx; no Reader (nothing live)."""
    summary = {
        "laue_group": "P 4/m", "reindex": "b,c,a", "space_group": "P 41",
        "subgroups": {
            "columns": ["patterson_group", "likelihood", "net_z_cc", "cc_for", "cc_against", "reindex"],
            "patterson_group": ["P 1 2/m 1", "P 4/m", "P -1"], "likelihood": [0.0809875, 0.9053449, 0.0074561],
            "net_z_cc": [4.2604, 6.1400, 3.3149], "cc_for": [0.9466, 0.9495, 0.9445], "cc_against": [0.54, 0.33, 0.60],
            "reindex": ["-b,a,c", "b,c,a", "a,b,c"],
        },
    }  # fmt: skip
    out = symmetry.results(
        None, {}, plan_with(summary, experiments_with(" P 4w", (88.3759, 88.3759, 39.9231)))
    )
    scores = out["results"].pop("subgroup_scores")
    assert out["results"] == {
        "laue_group": "P 4/m", "likelihood": 0.905,
        "reindex": "b,c,a", "absences": "checked", "mx_group": "P 4", "space_group": ["P 41"],
        "cell": [[88.3759, 88.3759, 39.9231, 90.0, 90.0, 90.0]], "enantiomorph": "P 43",
    }  # fmt: skip
    assert scores[1] == {
        "group": "P 1 2/m 1",
        "likelihood": 0.081,
        "z_cc_net": 4.26,
        "cc": 0.95,
        "reindex": "-b,a,c",
    }  # by likelihood
    r = symmetry.Reader(Events())  # live lines only: cosym's choice for each crystal
    r.line(
        "  experiment 1: h,k,l to -k,h,l; cosine 0.999; CC with the first 0.984 over 1256 reflections"
    )
    assert len(r.c.milestones) == 1 and "-k,h,l" in r.c.milestones[0]
    # nothing for the absences to choose: "none to check"
    assert symmetry.space_groups("P -1") == ["P 1"]


def test_symmetry_digest_without_dials_only_values():
    """mxi gives no confidence and no counts of what it analysed: the summary says nothing of them."""
    lines = RENDERERS["symmetry"]({"results": {
        "laue_group": "P 4/m", "likelihood": 0.917, "reindex": "b,c,a",
        "space_group": ["P 41"], "cell": [], "absences": "checked",
    }})  # fmt: skip
    # the value and key marks
    text = "".join(ch for ch in "\n".join(lines) if ch not in "\x01\x02\x03")
    assert "confidence" not in text and "Analysed" not in text and "Absences" in text


@pytest.mark.mxi
@pytest.mark.dials
def test_symmetry_job_then_dials_scale(pipeline, tmp_path, monkeypatch):
    """mxi symmetry on DIALS's integrated pair: DIALS's Laue group and reindexing; dials.scale
    takes its output."""
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    root, codes = pipeline
    assert codes == [0] * 6
    for name in ("integrated.expt", "integrated.refl"):
        shutil.copy(root / name, tmp_path / name)
    monkeypatch.chdir(tmp_path)
    assert main(["--backend", "mxi", "symmetry", "integrated"]) == 0
    rec = sidecar_read(tmp_path / "knobs.symmetry.jsonl")
    assert (
        rec.status == "ok"
        and rec.header["backend"] == "mxi symmetry"
        and "summary_error" not in rec.footer
    )
    assert [o["path"] for o in rec.footer["outputs"]] == [
        "symmetrized.expt",
        "symmetrized.refl",
        "symmetrized.rflx",
        "mxi.symmetry.log",
        "mxi.symmetry.json",
    ]
    r = rec.footer["summary"]["results"]
    assert (
        r["laue_group"] == "P 4/m"
        and r["mx_group"] == "P 4"
        and r["space_group"][0].startswith("P 4")
    )
    # the crystals from the .rflx without dxtbx: DIALS's reading of the pair
    from knobs.backends.dials.results import cell, space_group

    experiments, _ = dials_pair(tmp_path, "symmetrized")
    assert r["space_group"] == [space_group(e.crystal) for e in experiments]
    assert r["cell"] == [cell(e.crystal) for e in experiments]
    assert main(["scale", "symmetrized", "--no-two-theta-refine"]) == 0


# --- mxi scale -------------------------------------------------------------------------------


def scale_job(n=1, **params):
    defaults = {
        "d_min": None, "d_max": None, "anomalous": False, "exclude": [], "absorption_level": None,
        "no_absorption": False, "report": False, "two_theta_refine": True,
    }  # fmt: skip
    return {
        "command": "scale",
        "params": defaults | params,
        "given": sorted(params),
        "inputs": {
            "experiments": [f"ds{i}/symmetrized.expt" for i in range(n)],
            "reflections": [f"ds{i}/symmetrized.refl" for i in range(n)],
            "images": [],
        },
        "options": {"prefix": None, "outdir": None, "nproc": 4, "verbose": False},
        "backend_args": [],
    }


def test_scale_plan():
    p = scale.plan(
        scale_job(
            d_min=1.5, anomalous=True, exclude=["0:1:5", "0:90:100"], absorption_level="medium"
        )
    )
    assert p.args == [
        "ds0/symmetrized.expt", "ds0/symmetrized.refl", "--d-min", "1.5", "--anomalous", "--exclude", "0:1:5",
        "--exclude", "0:90:100", "--absorption-level", "medium", "-j", "4", "-o", "scaled.rflx",
    ]  # fmt: skip
    assert (
        p.outputs == ["scaled.expt", "scaled.refl", "scaled.rflx", "mxi.scale.log"] and not p.errors
    )
    assert p.notes == [
        "mxi scale's 2θ cell isn't written to scaled.expt (kept as results.cell_refined)"
    ]  # the default
    p = scale.plan(scale_job(two_theta_refine=False))
    assert p.notes == ["--no-two-theta-refine: mxi scale always refines the cell against 2θ"]
    two = scale.plan(scale_job(n=2))  # joined first (test_multi_crystal.py)
    assert not two.errors and two.main.words()[0] == "mxi.combined.rflx"
    assert scale.plan(scale_job(report=True)).errors == [
        "--report: mxi scale writes no report; leave it out, or use the DIALS backend"
    ]


def test_scale_results():
    """From the summary, the cell from 2θ too; no Reader (nothing live)."""
    summary = {"resolution_cc_half": 1.03428441830304, "error_model_a": 1.0895301946760128, "error_model_b": 0.05466567082712047,
               "error_model_a_background": 1.0117109810597467,
               "two_theta_cell": [88.367172, 88.367172, 39.914409, 90.0, 90.0, 90.0],
               "two_theta_cell_esd": [2.6e-05, 2.6e-05, 3.1e-05, 0.0, 0.0, 0.0]}  # fmt: skip
    out = scale.results(State(), {}, plan_with(summary))
    assert out == {
        "results": {
            "d_min_suggested": 1.03,
            "cc_half_limit": 0.3,
            "error_model": [
                {"type": None, "a": 1.0895, "b": 0.0547, "isa": 16.79, "a_no_signal": 1.0117}
            ],
            "cell_refined": [88.36717, 88.36717, 39.91441, 90.0, 90.0, 90.0],
            "cell_refined_esd": [2.6e-05, 2.6e-05, 3.1e-05, 0.0, 0.0, 0.0],
            "cell_refined_saved": False,
        }
    }
    assert not hasattr(scale, "Reader")


@pytest.mark.mxi
@pytest.mark.dials
def test_scale_job_then_dials_merge(pipeline, tmp_path, monkeypatch):
    """mxi scale on DIALS's integrated pair (P 43, from indexing): Table 1 measured on its output as
    for DIALS; dials.merge takes it."""
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    root, codes = pipeline
    assert codes == [0] * 6
    for name in ("integrated.expt", "integrated.refl"):
        shutil.copy(root / name, tmp_path / name)
    monkeypatch.chdir(tmp_path)
    assert main(["--backend", "mxi", "--no-rflx", "scale", "integrated"]) == 0
    rec = sidecar_read(tmp_path / "knobs.scale.jsonl")
    assert not (tmp_path / "scaled.rflx").exists()  # converted, then removed
    assert "mxi's scale model left out" in (tmp_path / "mxi.scale.log").read_text()
    assert (
        rec.status == "ok"
        and rec.header["backend"] == "mxi scale"
        and "summary_error" not in rec.footer
    )
    assert [o["path"] for o in rec.footer["outputs"]] == [
        "scaled.expt",
        "scaled.refl",
        "mxi.scale.log",
        "mxi.scale.json",
    ]  # --no-rflx
    t = rec.footer["summary"]["results"]["table1"]
    # the step and the model, the .rflx gone
    saved = json.loads((tmp_path / "mxi.scale.json").read_text())
    assert (
        set(t) == {"overall", "low", "high"}
        and t["overall"]["n_obs"] == saved["summary"]["observations"]
    )
    assert (
        0 < t["overall"]["r_merge"] < 0.2
        and len(rec.footer["summary"]["results"]["cell_refined"]) == 6
    )
    # the scale curves from mxi's model, plotted as DIALS's (results.scale_by_image) ...
    (curves,) = rec.footer["summary"]["results"]["scale_by_image"]
    assert curves["scale"]["first"] == 1 and len(curves["relative_b"]["values"]) > 1
    # ... from a model that gives back the scales mxi wrote: g = C(t) exp(B(t) / 2d²), no absorption here
    import numpy as np
    from dials.array_family import flex

    (model,) = saved["scaling_model"]
    assert model["absorption"]["lmax"] == 0
    table = flex.reflection_table.from_file(str(tmp_path / "scaled.refl"))
    table = table.select(table.get_flags(table.flags.scaled))
    first, last = json.loads((tmp_path / "scaled.expt").read_text())["scan"][0]["image_range"]
    t_scan = (np.asarray(table["xyzcal.px"].parts()[2]) - (first - 1)) / (last - first + 1)
    d = np.asarray(table["d"])
    g = scale.spline(model["scale"]["parameters"], t_scan) * np.exp(
        scale.spline(model["decay"]["parameters"], t_scan) / (2 * d**2)
    )
    assert np.allclose(g, np.asarray(table["inverse_scale_factor"]), rtol=1e-6)
    assert main(["merge", "scaled"]) == 0


# --- mxi integrate ---------------------------------------------------------------------------


def integrate_job(tmp_path, imageset, refls=("refined.refl",), **params):
    expt = tmp_path / "refined.expt"
    expt.write_text(json.dumps({"imageset": [imageset]}))
    defaults = {"d_min": None, "d_max": None, "report": False}
    return {
        "command": "integrate",
        "params": defaults | params,
        "given": sorted(params),
        "inputs": {"experiments": [str(expt)], "reflections": list(refls), "images": []},
        "options": {"prefix": None, "outdir": None, "nproc": 4, "verbose": False},
        "backend_args": [],
    }


def test_integrate_plan(tmp_path):
    h5 = {"template": "data/x_master.h5"}
    p = integrate.plan(integrate_job(tmp_path, h5, d_min=1.5))
    assert p.args[1:] == ["refined.refl", "--d-min", "1.5", "-j", "4", "-o", "integrated.rflx"]
    assert (
        p.outputs == ["integrated.expt", "integrated.refl", "integrated.rflx", "mxi.integrate.log"]
        and not p.errors
    )
    # experiments only: the .expt's profile
    assert integrate.plan(integrate_job(tmp_path, h5, refls=())).args[1] == "-j"
    job = integrate_job(tmp_path, h5)
    job["options"]["max_memory"] = 12 * 2**30  # bytes, as --max-memory 12G gives them: mxi takes GB
    assert (
        integrate.plan(job).args[1:5] == ["refined.refl", "-j", "4", "--max-memory"]
        and integrate.plan(job).args[5] == "12.9"
    )
    (cbf,) = integrate.plan(integrate_job(tmp_path, {"template": "data/x_#####.cbf"})).errors
    assert "NXmx (HDF5) images only" in cbf and cbf.endswith("integrate with the DIALS backend")
    (mask,) = integrate.plan(integrate_job(tmp_path, h5 | {"mask": "pixels.mask"})).errors
    assert (
        "DIALS pixel mask (pixels.mask) but not the regions" in mask
        and "or integrate with the DIALS backend" in mask
    )
    regions = {"mask": "pixels.mask", "untrusted": [{"circle": [100.5, 100.5, 10]}]}
    assert not integrate.plan(integrate_job(tmp_path, h5 | regions)).errors  # generate_mask's: both
    assert integrate.plan(integrate_job(tmp_path, h5, report=True)).errors == [
        "--report: mxi integrate writes no integration report; leave it out, or use the DIALS backend"
    ]


def test_integrate_reader():
    c = Milestones()
    progress = []
    c.progress = progress.append
    r = integrate.Reader(c)
    for line in """\
Predicted 42997 reflections
   50%: 50 of 100 images, 1 s; about 1 s left
Wrote 42489 reflections, and the models with the profile model, to integrated.expt and integrated.refl
""".splitlines():
        r.line(line)
    assert progress == ["image 50/100"] and not c.rows


@pytest.mark.mxi
@pytest.mark.dials
def test_integrate_job_matches_dials(mac1_h5, tmp_path, monkeypatch):
    """mxi integrate on DIALS's refined pair, CHESS images 1–20: the summary measured on its output
    as DIALS's (IntegrationReport); I/σ close to DIALS's (σm estimators differ: each backend's
    default)."""
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    monkeypatch.chdir(tmp_path)
    assert (
        main(
            [
                "import",
                f"h5/{mac1_h5.name}",
                "--image-range",
                "1,20",
                "--phil",
                "geometry.goniometer.axis=-1,0,0",
            ]
        )
        == 0
    )
    for step in (
        ["find_spots", "imported"],
        ["index", "imported", "strong", "--space-group", "P43"],
        ["refine", "indexed"],
    ):
        assert main(["--nproc", "4", *step]) == 0, step
    assert main(["--prefix", "d", "--nproc", "4", "integrate", "refined"]) == 0
    assert main(["--backend", "mxi", "--nproc", "4", "integrate", "refined"]) == 0
    ours = sidecar_read(tmp_path / "knobs.integrate.jsonl")
    theirs = sidecar_read(tmp_path / "d_knobs.integrate.jsonl")
    assert (
        ours.status == "ok"
        and ours.header["backend"] == "mxi integrate"
        and "summary_error" not in ours.footer
    )
    assert [o["path"] for o in ours.footer["outputs"]] == [
        "integrated.expt",
        "integrated.refl",
        "integrated.rflx",
        "mxi.integrate.log",
        "mxi.integrate.json",
    ]
    a, b = (
        ours.footer["summary"]["results"]["integration"][0]["overall"],
        theirs.footer["summary"]["results"]["integration"][0]["overall"],
    )
    # 2°: the scan's edges dominate, which the two treat differently (DIALS integrates the partials
    # there, mxi leaves out what it can't measure whole), so the counts differ (within 1% on 10°)
    assert 0.5 * b["n_fitted"] < a["n_fitted"] < 1.5 * b["n_fitted"]
    assert abs(a["i_over_sigma_prf"] - b["i_over_sigma_prf"]) < 0.2 * b["i_over_sigma_prf"]
    assert ours.footer["summary"]["results"]["i_over_sigma_by_image"][0]["prf"]["last"] == 20
    # measured on the .rflx without DIALS: DIALS's numbers on the pair
    from dials.algorithms.integration.report import IntegrationReport

    from knobs.backends.dials.programs.integrate import _report
    from knobs.backends.dials.results import beam_centre

    experiments, reflections = dials_pair(tmp_path, "integrated")
    expected = _report(
        IntegrationReport(experiments, reflections),
        [e.scan.get_oscillation()[1] for e in experiments],
    )
    results = ours.footer["summary"]["results"]
    assert results["i_over_sigma_by_image"] == expected["i_over_sigma_by_image"]
    assert results["beam_centre"] == [beam_centre(e) for e in experiments]
    assert ours.footer["summary"]["results"]["sigma_m"] == [
        round(e.profile.sigma_m(deg=True), 6) for e in experiments
    ]
    assert main(["symmetry", "integrated"]) == 0


def test_stream_keeps_mxi_error_line(capfd):
    """mxi's error line (stderr: `mxi <program>: <why>`) is the step's error, as DIALS's `Sorry:`;
    stderr is passed on as it is, stdout read a line at a time."""
    import sys

    from knobs.backends.mxi.runner import stream

    script = (
        "import sys; print('mxi 1.3.2 (Metal)'); print('Predicting'); "
        "sys.stderr.write('a warning\\n'); "
        "sys.stderr.write('mxi integrate: no profile model. Give a .refl of strong spots\\n'); sys.exit(1)"
    )
    read = []
    rc, error = stream([sys.executable, "-c", script], read.append)
    assert rc == 1 and error == "no profile model. Give a .refl of strong spots"
    assert read == ["mxi 1.3.2 (Metal)", "Predicting"]
    assert "a warning\nmxi integrate: no profile model" in capfd.readouterr().err
    rc, error = stream(
        [sys.executable, "-c", "import sys; sys.stderr.write('mxi index: odd but fine\\n')"],
        read.append,
    )
    assert rc == 0 and error is None  # only a failure has a reason


def test_results_experiments_are_the_crystals_once_indexed():
    """mxi's .rflx keeps each sweep's experiment of unindexed spots; the results (and convert's
    .expt) list only those with a crystal; before index, every one."""
    from knobs.backends.mxi.runner import results_experiments

    indexed = {
        "experiment": [{"identifier": "u", "crystal": None}, {"identifier": "a", "crystal": 0}]
    }
    assert [e["identifier"] for e in results_experiments(indexed)["experiment"]] == ["a"]
    found = {"experiment": [{"identifier": "u", "crystal": None}]}
    assert [e["identifier"] for e in results_experiments(found)["experiment"]] == ["u"]
