"""`knobs ls`, on small synthetic directories."""

import os

import pytest

from knobs.cli import main
from knobs.ls import runs, scan, walk


def touch(directory, *names):
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_text("")


def rows(directory):
    """The rows of scan(directory), with entries relative to it."""
    return [
        (os.path.relpath(r.entry, directory), r.images, r.count, "; ".join(r.notes))
        for r in scan(str(directory))
    ]


def test_runs():
    assert runs([5, 1, 2, 3, 7, 8]) == [(1, 3), (5, 5), (7, 8)]
    assert runs([]) == []


def test_templates(tmp_path):
    touch(tmp_path, *(f"x_1_{n:05d}.cbf" for n in range(1, 11)))
    touch(tmp_path, *(f"x_2_{n:04d}.CBF" for n in (1, 2, 3, 7, 8, 20)))
    touch(
        tmp_path,
        "y_001.img.gz",
        "y_002.img.gz",
        "notes.txt",
        "run_12.log",
        "image.cbf",
        "dials.import.log",
    )
    assert rows(tmp_path) == [
        ("x_1_#####.cbf", "1–10", 10, ""),
        ("x_2_####.CBF", "1–20", 6, "gaps: 4–6, 9–19"),
        ("y_###.img.gz", "1–2", 2, ""),
    ]


def test_template_entries_keep_the_directory_as_given(tmp_path, monkeypatch):
    touch(tmp_path / "data", "x_00001.cbf", "x_00002.cbf")
    monkeypatch.chdir(tmp_path)
    assert [r.entry for r in scan("data")] == ["data/x_#####.cbf"]
    assert [r.entry for r in scan(str(tmp_path / "data"))] == [
        str(tmp_path / "data" / "x_#####.cbf")
    ]
    monkeypatch.chdir(tmp_path / "data")
    assert [r.entry for r in scan(".")] == ["x_#####.cbf"]


def test_broken_links_are_not_fetched(tmp_path):
    """As datalad leaves files it hasn't fetched: links to content that isn't there."""
    touch(tmp_path, *(f"x_{n:05d}.cbf" for n in (1, 2, 3)))
    for n in range(4, 11):
        os.symlink(f".git/annex/objects/{n}", tmp_path / f"x_{n:05d}.cbf")
    assert rows(tmp_path) == [
        ("x_#####.cbf", "1–10", 3, "7 not fetched (broken links); present: 1–3")
    ]


@pytest.fixture
def eiger(tmp_path):
    h5py = pytest.importorskip("h5py")

    def make(name, ranges, nimages=None):
        """A master linking one data file per (low, high) range; Eiger's nimages if given."""
        with h5py.File(tmp_path / f"{name}_master.h5", "w") as m:
            g = m.create_group("entry/data")
            if nimages is not None:
                d = m.create_group("entry/instrument/detector/detectorSpecific")
                d["nimages"], d["ntrigger"] = nimages, 1
            for i, (low, high) in enumerate(ranges, 1):
                data = f"{name}_data_{i:06d}.h5"
                with h5py.File(tmp_path / data, "w") as f:
                    ds = f.create_dataset("entry/data/data", data=[0])
                    ds.attrs["image_nr_low"], ds.attrs["image_nr_high"] = low, high
                g[f"data_{i:06d}"] = h5py.ExternalLink(data, "/entry/data/data")

    return make


def test_eiger_masters(eiger, tmp_path):
    eiger("a", [(1, 100), (101, 200), (201, 250)], nimages=250)
    eiger("b", [(1, 100), (101, 200), (201, 300)], nimages=300)
    (tmp_path / "b_data_000002.h5").unlink()
    (tmp_path / "b_data_000003.h5").unlink()
    os.symlink(".git/annex/objects/b3", tmp_path / "b_data_000003.h5")
    eiger("c", [(1, 50)])  # no nimages: the range from the data files
    assert rows(tmp_path) == [
        ("a_master.h5", "1–250", 250, "3 data files"),
        (
            "b_master.h5",
            "1–300",
            100,
            "3 data files; 1 missing; 1 not fetched (broken links); present: 1–100",
        ),
        ("c_master.h5", "1–50", 50, "1 data file"),
    ]


def test_data_files_are_opened_only_when_some_are_missing(eiger, tmp_path, monkeypatch):
    from knobs import hdf5

    opened = []
    real = hdf5.file_range
    monkeypatch.setattr(hdf5, "file_range", lambda p: opened.append(os.path.basename(p)) or real(p))
    eiger("a", [(1, 100), (101, 200), (201, 300)], nimages=300)
    assert rows(tmp_path) == [("a_master.h5", "1–300", 300, "3 data files")] and opened == []
    (tmp_path / "a_data_000003.h5").unlink()
    assert rows(tmp_path) == [
        ("a_master.h5", "1–300", 200, "3 data files; 1 missing; present: 1–200")
    ]
    assert opened == ["a_data_000001.h5", "a_data_000002.h5"]


def test_data_files_are_found_in_the_listing(eiger, tmp_path, monkeypatch):
    """No stat per data file (on NFS each may be a round trip): their presence comes from the listing."""
    eiger("a", [(1, 100), (101, 200)], nimages=200)
    (tmp_path / "a_data_000002.h5").unlink()

    def no_stat(path):
        raise AssertionError(f"stat'ed {path}")

    monkeypatch.setattr("knobs.ls.os.path.isfile", no_stat)
    monkeypatch.setattr("knobs.ls.os.path.lexists", no_stat)
    assert rows(tmp_path) == [
        ("a_master.h5", "1–200", 100, "2 data files; 1 missing; present: 1–100")
    ]


def test_hdf5_opens_without_locking(eiger, tmp_path, monkeypatch):
    import h5py

    from knobs import hdf5

    eiger("a", [(1, 100)], nimages=100)
    seen = []
    real = h5py.File
    monkeypatch.setattr(
        h5py, "File", lambda *a, **k: seen.append(k.get("locking")) or real(*a, **k)
    )
    assert hdf5.master_info(str(tmp_path / "a_master.h5"))[0] == 100
    assert hdf5.file_range(str(tmp_path / "a_data_000001.h5")) == (1, 100)
    assert seen == [False, False]


def test_data_files_without_a_master_and_unfetched_masters(eiger, tmp_path):
    eiger("a", [(1, 100), (101, 200)], nimages=200)
    eiger("b", [(1, 100)], nimages=100)
    (tmp_path / "a_master.h5").unlink()
    (tmp_path / "b_master.h5").unlink()
    # a's data files are taken as its own
    os.symlink(".git/annex/objects/m", tmp_path / "a_master.h5")
    assert rows(tmp_path) == [
        ("a_master.h5", "?", 0, "not fetched (broken link)"),
        ("b_data_*.h5", "?", 0, "1 data file that no master here links"),
    ]


def test_master_with_its_images_inside(tmp_path):
    h5py = pytest.importorskip("h5py")
    with h5py.File(tmp_path / "inside.nxs", "w") as f:
        f.create_dataset("entry/data/data", shape=(40, 2, 2), dtype="u2")
    assert rows(tmp_path) == [("inside.nxs", "1–40", 40, "")]


def test_unreadable_master(tmp_path):
    pytest.importorskip("h5py")
    (tmp_path / "x_master.h5").write_text("not hdf5")
    [(entry, images, count, notes)] = rows(tmp_path)
    assert (entry, images, count) == ("x_master.h5", "?", 0) and notes.startswith("unreadable: ")


def test_recursive(tmp_path, monkeypatch):
    touch(tmp_path / "s1", "x_00001.cbf", "x_00002.cbf")
    touch(tmp_path / "s2" / "deep", "y_00001.cbf")
    touch(tmp_path / ".hidden", "z_00001.cbf")
    os.symlink("..", tmp_path / "s2" / "loop")  # a link back up the tree is visited once
    monkeypatch.chdir(tmp_path)
    assert [r.entry for r in walk(["."], recursive=False)] == []
    assert [r.entry for r in walk(["."], recursive=True)] == [
        "./s1/x_#####.cbf",
        "./s2/deep/y_#####.cbf",
    ]


def test_cli(tmp_path, monkeypatch, capsys):
    touch(tmp_path / "data", *(f"x_{n:05d}.cbf" for n in range(1, 4)))
    monkeypatch.chdir(tmp_path)
    assert main(["ls", "data"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "entry             images  count  notes",
        "data/x_#####.cbf  1–3         3",
    ]
    assert main(["ls"]) == 0
    assert capsys.readouterr().err == "knobs: no images in .\n"
    assert main(["ls", "-r"]) == 0
    assert "./data/x_#####.cbf" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv", [["--prefix", "p", "ls"], ["--dry-run", "ls"], ["--nproc", "2", "ls"]]
)
def test_cli_refuses_global_options(tmp_path, monkeypatch, capsys, argv):
    monkeypatch.chdir(tmp_path)
    assert main(argv) == 2
    assert f"{argv[0]} doesn't apply to knobs ls, which runs no job" in capsys.readouterr().err


def test_cli_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "f").write_text("")
    assert main(["ls", "nowhere"]) == 2
    assert main(["ls", "f"]) == 2
