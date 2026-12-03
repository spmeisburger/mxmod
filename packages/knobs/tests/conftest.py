"""knobs's fixtures: DIALS's marker, strict results with a pinned machine, the local data, real
pipelines, and the fake runner under knobs's front end."""

import functools
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from testdata import HAVE_DIALS, MAC1_CBF, MAC1_CRYSTALS, MAC1_H5


def pytest_collection_modifyitems(config, items):
    if HAVE_DIALS:
        return
    skip = pytest.mark.skip(reason="needs DIALS (run in the pixi environment)")
    for item in items:
        if "dials" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def plain_output(monkeypatch):
    """Output as to a pipe, wherever the tests run: rich and rich-click force a terminal under these
    (GitHub Actions sets GITHUB_ACTIONS), rich-click deciding once, at import."""
    for name in ("FORCE_COLOR", "PY_COLORS", "GITHUB_ACTIONS", "TTY_COMPATIBLE", "TTY_INTERACTIVE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("rich_click.rich_click.FORCE_TERMINAL", None)


@pytest.fixture(autouse=True)
def strict_results(monkeypatch):
    """A result outside its command's schema, or set twice, fails the test's job (schema.py)."""
    monkeypatch.setenv("MXMOD_STRICT_RESULTS", "1")
    # the machine, pinned: plans and their snapshots don't depend on the machine running the tests
    monkeypatch.setenv("MXMOD_CORES", "8")
    monkeypatch.setenv("MXMOD_MEMORY", str(16 * 2**30))


def trim_master(master: Path, into: Path) -> Path | None:
    """A copy of an Eiger master in `into` that links only the data files present, beside links to
    them; None if the first is absent. dxtbx (3.30's FormatNXmxEigerFilewriter) and mxi open every
    data file a master links to before reading any image, so a partly fetched data set can't be read
    as it is. Only a prefix of the data files is kept (data_000001 … up to the first absent one):
    both count frames through the links in order, so dropping an earlier file would shift the image
    numbers."""
    import h5py

    into.mkdir(parents=True, exist_ok=True)
    copy = into / master.name
    shutil.copyfile(master, copy)  # follows links (datalad's annex); the copy is writable
    with h5py.File(copy, "r+") as f:
        group = f["/entry/data"]
        names = sorted(k for k in group if k.startswith("data_"))
        kept, stopped = 0, False
        for name in names:
            filename = group.get(name, getlink=True).filename
            target = master.parent / filename
            if not stopped and target.is_file():
                (into / filename).symlink_to(target.resolve())
                kept += 1
            else:
                stopped = True  # this one and every later one: a prefix only
                del group[name]
    return copy if kept else None


@functools.cache
def _mac1_h5_problem() -> str | None:
    """Why the HDF5 tests can't run, or None: the data, and DIALS."""
    if not MAC1_H5.is_file():
        return f"local test data not found: {MAC1_H5}"
    if not HAVE_DIALS:
        return "needs DIALS"
    return None


def require_mac1_h5() -> None:
    """Skip unless the HDF5 test data exist and DIALS is here."""
    if problem := _mac1_h5_problem():
        pytest.skip(problem)


@pytest.fixture(scope="session")
def mac1_h5(tmp_path_factory) -> Path:
    """The CHESS master, trimmed to the data files present (trim_master), in a directory of its own
    with links to them; read by DIALS's own format class (the rotation axis, -1,0,0, given at import
    where it matters)."""
    require_mac1_h5()
    master = trim_master(MAC1_H5, tmp_path_factory.mktemp("mac1_h5"))
    if master is None:
        pytest.skip(f"the first data file of {MAC1_H5} isn't present")
    return master


@pytest.fixture(scope="session")
def mac1_crystals(tmp_path_factory) -> dict[str, Path]:
    """The three CHESS crystals' masters, by crystal, each trimmed to its data files present
    (trim_master) in a directory of its own; skipped unless each has its first two (images 1–200)."""
    if not HAVE_DIALS:
        pytest.skip("needs DIALS")
    masters = {}
    for name in ("mac1_2", "mac1_3", "mac1_5"):
        found = sorted(
            m for m in (MAC1_CRYSTALS / name).rglob("*_master.h5") if "_bg_" not in m.name
        )
        if not found:
            pytest.skip(f"local test data not found: {MAC1_CRYSTALS / name}")
        master = found[0]
        second = master.with_name(master.name.replace("_master.h5", "_data_000002.h5"))
        if not second.is_file():
            pytest.skip(f"{second} isn't present (images 101–200)")
        masters[name] = trim_master(master, tmp_path_factory.mktemp(name))
    return masters


@pytest.fixture
def fake_runner(monkeypatch):
    """Returns a function that configures control's fake runner (packages/control/tests/fake_runner.py), with
    FAKE (fakes.py) as knobs's front end."""
    from fakes import FAKE

    import knobs.frontend

    monkeypatch.setattr(knobs.frontend, "KNOBS", FAKE)

    def configure(**config):
        monkeypatch.setenv(
            "FAKE_RUNNER",
            json.dumps({"record": "knobs.fake.jsonl", "program": "dials.fake", **config}),
        )

    configure()
    return configure


@pytest.fixture(scope="session")
def mac1_imported(tmp_path_factory):
    """imported.expt for mac1_12 images 1–5, made with plain dials.import (relative template)."""
    if not HAVE_DIALS:
        pytest.skip("needs DIALS")
    if not MAC1_CBF.is_dir():
        pytest.skip(f"local test data not found: {MAC1_CBF}")
    root = tmp_path_factory.mktemp("mac1")
    (root / "data").symlink_to(MAC1_CBF)
    subprocess.run(
        ["dials.import", "template=data/mac1_12_1_#####.cbf", "image_range=1,5"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    return root


@pytest.fixture
def mac1(mac1_imported, tmp_path):
    """A fresh working directory with data/ and imported.expt."""
    (tmp_path / "data").symlink_to(MAC1_CBF)
    (tmp_path / "imported.expt").write_bytes((mac1_imported / "imported.expt").read_bytes())
    return tmp_path


def run_pipeline(root: Path, first: int, last: int) -> list[int]:
    """import → find_spots → index (P43) → refine → integrate --report → report, through knobs."""
    from knobs.cli import main

    (root / "data").symlink_to(MAC1_CBF)
    cwd = os.getcwd()
    os.chdir(root)
    try:
        steps = [
            ["import", "data/mac1_12_1_#####.cbf", "--image-range", f"{first},{last}"],
            ["--nproc", "4", "find_spots", "imported"],
            ["--nproc", "4", "index", "strong", "--space-group", "P43"],
            ["refine", "indexed"],
            ["--nproc", "4", "integrate", "refined", "--report"],
            ["report", "integrated"],
        ]
        return [main(step) for step in steps]
    finally:
        os.chdir(cwd)


def _pipeline(tmp_path_factory, name, first, last):
    if not HAVE_DIALS:
        pytest.skip("needs DIALS")
    if not MAC1_CBF.is_dir():
        pytest.skip(f"local test data not found: {MAC1_CBF}")
    root = tmp_path_factory.mktemp(name)
    return root, run_pipeline(root, first, last)


@pytest.fixture(scope="session")
def pipeline(tmp_path_factory):
    """mac1 images 1–25 (2.5°) through knobs, up to integrate and report. Fewer is too little for
    dials.scale on its own: on 10 images (1°) its model came out with non-positive scales on Linux."""
    return _pipeline(tmp_path_factory, "ds1", 1, 25)


@pytest.fixture(scope="session")
def pipeline2(tmp_path_factory):
    """A second data set: mac1 images 26–50."""
    return _pipeline(tmp_path_factory, "ds2", 26, 50)
