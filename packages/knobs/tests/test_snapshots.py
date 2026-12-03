"""Snapshots: what knobs prints, pinned.

- **Dry runs:** `knobs [--backend B] <command> … --dry-run` for every command and both backends,
  on a workspace of small hand-made files (the plans read only the .expt's JSON). The exit status,
  stdout and stderr are compared with `tests/knobs/snapshots/dryrun/<backend>/<name>.txt`.
- **Digests:** each record in `tests/knobs/snapshots/records/<backend>/` (real jobs on the full CHESS
  data set, the host name replaced) rendered as `knobs summary` renders it, plain, compared with
  `tests/knobs/snapshots/digest/<backend>/<command>.txt`.

A difference fails the test and shows it. After a deliberate change, rewrite the snapshots with
`KNOBS_UPDATE_SNAPSHOTS=1 pytest tests/knobs/test_snapshots.py` and review the diff before committing.
"""

from __future__ import annotations

import difflib
import json
import os
import shutil
from pathlib import Path

import pytest

from knobs.frontend import KNOBS
from mxmod_control import sidecar

SNAPSHOTS = Path(__file__).parent / "snapshots"
UPDATE = os.environ.get("KNOBS_UPDATE_SNAPSHOTS") == "1"


def check(path: Path, text: str) -> None:
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return
    if not path.exists():
        pytest.fail(
            f"no snapshot {path.relative_to(SNAPSHOTS)}; make it with KNOBS_UPDATE_SNAPSHOTS=1"
        )
    expected = path.read_text()
    if text != expected:
        diff = "".join(
            difflib.unified_diff(
                expected.splitlines(True), text.splitlines(True), "snapshot", "now"
            )
        )
        pytest.fail(f"{path.relative_to(SNAPSHOTS)} differs:\n{diff}")


# --- dry runs ------------------------------------------------------------------------------------

STEMS = (
    "imported",
    "masked",
    "strong",
    "indexed",
    "refined",
    "integrated",
    "symmetrized",
    "scaled",
)

# (snapshot name, the command line after `knobs [--backend B]`)
DRY_RUNS = [
    ("import", ["import", "data/x_#####.cbf", "--image-range", "1,10"]),
    ("import-sweeps", ["import", "data/x_#####.cbf:1:10:5"]),  # two sweeps, each its range
    ("generate_mask", ["generate_mask", "imported", "--untrusted-circle", "1220,1225,14"]),
    ("find_spots", ["find_spots", "masked"]),
    # its image paths relative to A/: mxi refuses
    ("find_spots-elsewhere", ["find_spots", "A/masked"]),
    (
        "find_spots-nproc-prefix",
        ["--nproc", "4", "--prefix", "p", "find_spots", "masked", "--max-separation", "2"],
    ),
    ("index", ["index", "strong"]),
    ("index-space-group", ["index", "strong", "--space-group", "P43"]),
    (
        "index-known-cell",
        ["index", "strong", "--known-cell", "88.2,88.2,39.4,90,90,90", "--space-group", "P43"],
    ),
    ("index-outdir", ["--outdir", "out", "index", "strong"]),
    # indexed.rflx is there: mxi reads it; refined.rflx is stale for DIALS
    ("refine", ["refine", "indexed"]),
    ("refine-pair", ["refine", "indexed.expt", "indexed.refl", "--static"]),
    ("integrate", ["integrate", "refined"]),
    ("integrate-report", ["integrate", "refined", "--report"]),
    ("symmetry", ["symmetry", "integrated"]),
    # several crystals: cosym first
    ("symmetry-crystals", ["symmetry", "A_integrated", "B_integrated"]),
    # DIALS: then dials.reindex
    ("symmetry-reference", ["symmetry", "integrated", "--reference", "model.pdb"]),
    (
        "symmetry-crystals-reference",
        ["symmetry", "A_integrated", "B_integrated", "--reference", "model.pdb"],
    ),
    ("scale", ["scale", "symmetrized"]),
    # several data sets: joined first with mxi
    ("scale-crystals", ["scale", "A_integrated", "B_integrated"]),
    ("scale-no-two-theta", ["scale", "symmetrized", "--no-two-theta-refine", "--d-min", "1.5"]),
    ("merge", ["merge", "scaled"]),
    ("export", ["export", "scaled"]),
    ("reindex", ["reindex", "scaled", "--space-group", "P41"]),
    ("report", ["report", "integrated"]),
    ("phil", ["index", "strong", "--phil", "indexing.method=fft1d"]),
]


def _expt(crystals: int) -> str:
    """An .expt's JSON as the plans read it: one sweep of an HDF5 master (mxi reads NXmx only),
    with generate_mask's regions beside the pixel mask (both backends accept that)."""
    return json.dumps(
        {
            "__id__": "ExperimentList",
            "experiment": [
                {
                    "__id__": "Experiment",
                    "imageset": 0,
                    "beam": 0,
                    "detector": 0,
                    "goniometer": 0,
                    "scan": 0,
                }
                | ({"crystal": 0} if crystals else {})
            ],
            "imageset": [
                {
                    "__id__": "ImageSequence",
                    "template": "data/x_master.h5",
                    "mask": "pixels.mask",
                    "untrusted": [{"circle": [1220, 1225, 14]}],
                }
            ],
            "crystal": [{"__id__": "crystal", "space_group_hall_symbol": " P 4c"}] * crystals,
        }
    )


@pytest.fixture(scope="module")
def workspace(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("snap")
    (root / "data").mkdir()
    for i in range(1, 11):
        (root / "data" / f"x_{i:05d}.cbf").write_bytes(b"")
    (root / "data" / "x_master.h5").write_bytes(b"")
    for stem in STEMS:
        (root / f"{stem}.expt").write_text(_expt(0 if stem in ("imported", "masked") else 1))
        if stem not in ("imported", "masked"):
            (root / f"{stem}.refl").write_bytes(b"refl")
    for stem in ("indexed", "refined"):
        (root / f"{stem}.rflx").write_bytes(b"rflx")
    # two crystals, each processed with a prefix of its own
    for stem in ("A_integrated", "B_integrated"):
        (root / f"{stem}.expt").write_text(_expt(1))
        (root / f"{stem}.refl").write_bytes(b"refl")
        (root / f"{stem}.rflx").write_bytes(b"rflx")
    (root / "model.pdb").write_text(
        "CRYST1   88.400   88.400   39.900  90.00  90.00  90.00 P 43            4\nEND\n"
    )
    (root / "out").mkdir()
    (root / "A").mkdir()
    (root / "A" / "masked.expt").write_text(
        _expt(0).replace('"data/x_master.h5"', '"../data/x_master.h5"')
    )
    return root


def _available(backend: str) -> str | None:
    """Why the backend's dry runs can't run here, or None."""
    from importlib.util import find_spec

    if find_spec("dials") is None:
        return "needs DIALS"
    if backend == "mxi":
        from knobs.backends.mxi import CHECKED_VERSIONS
        from knobs.backends.mxi.runner import mxi_version
        from mxmod_control import env

        found = shutil.which("mxi") and mxi_version(shutil.which("mxi"))
        if not found or not env.matches(found, CHECKED_VERSIONS):
            return f"needs mxi {', '.join(CHECKED_VERSIONS)} on the PATH"
    return None


@pytest.mark.parametrize("backend", ["dials", "mxi"])
@pytest.mark.parametrize("name,argv", DRY_RUNS, ids=[n for n, _ in DRY_RUNS])
def test_dry_run(backend, name, argv, workspace, monkeypatch, capsys):
    if why := _available(backend):
        pytest.skip(why)
    from knobs.cli import main

    monkeypatch.chdir(workspace)
    monkeypatch.setenv("MXMOD_STATUS", "0")
    before = sorted(p.name for p in workspace.iterdir())
    rc = main(["--backend", backend, "--dry-run", *argv])
    out, err = capsys.readouterr()
    assert sorted(p.name for p in workspace.iterdir()) == before  # a dry run writes nothing
    check(
        SNAPSHOTS / "dryrun" / backend / f"{name}.txt",
        f"exit {rc}\n--- stdout\n{out}--- stderr\n{err}",
    )


# --- digests -------------------------------------------------------------------------------------

RECORDS = sorted((SNAPSHOTS / "records").glob("*/*.jsonl"))


@pytest.mark.parametrize("record", RECORDS, ids=[f"{p.parent.name}-{p.stem}" for p in RECORDS])
def test_digest(record):
    from mxmod_control import digest

    # as knobs summary shows it
    lines = digest.render(sidecar.read(record), record.name, KNOBS, machine=True)
    name = record.stem.removeprefix("knobs.")
    check(SNAPSHOTS / "digest" / record.parent.name / f"{name}.txt", "\n".join(lines) + "\n")
