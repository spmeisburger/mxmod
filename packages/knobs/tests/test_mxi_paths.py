"""Relative image paths with mxi: inputs elsewhere refused where mxi opens the images, and each
.rflx's paths rewritten relative to it (backends/mxi/paths.py)."""

import json
import os

import pytest

from knobs.backends.mxi import paths
from knobs.backends.mxi.rflx import Rflx


def write_rflx(path, *imagesets, as_dataset=False):
    """A .rflx with only what paths.py reads: the format version and the image sets, each a dict
    group (mxi's encoding, rflx.py), strings as attributes (or the template as a dataset)."""
    import h5py

    with h5py.File(path, "w") as f:
        f.attrs["format_version"] = "1"
        f.attrs["format"] = "dxtbx_h5"
        e = f.create_group("experiments")
        sets = e.create_group("imageset")
        sets.attrs["__type__"] = "list"
        sets.attrs["__len__"] = len(imagesets)
        for i, s in enumerate(imagesets):
            g = sets.create_group(str(i))
            g.attrs["__type__"] = "dict"
            for key, value in s.items():
                if key == "template" and as_dataset:
                    g.create_dataset(key, data=value, dtype=h5py.string_dtype())
                elif key == "images":
                    g.attrs[key] = value
                else:
                    g.attrs[key] = value


def templates(path):
    with Rflx(str(path)) as f:
        return [s.get("template") for s in f.experiments()["imageset"]]


def expt(path, template):
    path.write_text(
        json.dumps({"experiment": [{"imageset": 0}], "imageset": [{"template": template}]})
    )


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """data/ beside A/ and B/; the job runs in tmp_path."""
    for d in ("data", "A", "B", "out"):
        (tmp_path / d).mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_rewritten_relative_to_the_output(tree):
    write_rflx(tree / "A" / "integrated.rflx", {"template": "../data/a_master.h5"})
    # what mxi wrote in the working directory from A/'s file: the path as A/ had it
    write_rflx(tree / "symmetrized.rflx", {"template": "../data/a_master.h5"})
    assert paths.rewrite("symmetrized.rflx", ["A/integrated.rflx"])
    assert templates(tree / "symmetrized.rflx") == ["data/a_master.h5"]
    # --outdir out, the input here: relative to out/
    write_rflx(tree / "here.rflx", {"template": "data/a_master.h5"})
    write_rflx(tree / "out" / "x.rflx", {"template": "data/a_master.h5"})
    assert paths.rewrite("out/x.rflx", ["here.rflx"])
    assert templates(tree / "out" / "x.rflx") == ["../data/a_master.h5"]


def test_combined_from_several_directories(tree):
    write_rflx(tree / "A" / "integrated.rflx", {"template": "../data/a_master.h5"})
    write_rflx(
        tree / "B" / "integrated.rflx",
        {"template": "../data/b_master.h5"},
        {"template": "/abs/c_master.h5"},
    )
    write_rflx(
        tree / "combined.rflx",
        {"template": "../data/a_master.h5"},
        {"template": "../data/b_master.h5"},
        {"template": "/abs/c_master.h5"},
    )
    assert paths.rewrite("combined.rflx", ["A/integrated.rflx", "B/integrated.rflx"])
    assert templates(tree / "combined.rflx") == [
        "data/a_master.h5",
        "data/b_master.h5",
        "/abs/c_master.h5",
    ]
    with pytest.raises(ValueError, match="2 image sets written, 3 read"):
        write_rflx(tree / "two.rflx", {"template": "x"}, {"template": "y"})
        paths.rewrite("two.rflx", ["A/integrated.rflx", "B/integrated.rflx"])


def test_unchanged_in_the_same_directory(tree):
    write_rflx(tree / "integrated.rflx", {"template": "data/a_master.h5"})
    write_rflx(tree / "symmetrized.rflx", {"template": "data/a_master.h5"})
    assert not paths.rewrite("symmetrized.rflx", ["integrated.rflx"])
    expt(tree / "A" / "imported.expt", "https://host/a_master.h5")
    write_rflx(tree / "strong.rflx", {"template": "https://host/a_master.h5"})
    assert not paths.rewrite("strong.rflx", ["A/imported.expt"])  # a URL stays


def test_a_template_stored_as_a_dataset(tree):
    expt(tree / "A" / "imported.expt", "../data/a_master.h5")
    write_rflx(
        tree / "strong.rflx",
        {"template": "../data/a_master.h5", "mask": "../A/pixels.mask"},
        as_dataset=True,
    )
    assert paths.rewrite("strong.rflx", ["A/imported.expt"])
    with Rflx(str(tree / "strong.rflx")) as f:
        assert f.experiments()["imageset"][0] == {
            "template": "data/a_master.h5",
            "mask": "A/pixels.mask",
        }


def test_inputs_elsewhere(tree):
    expt(tree / "A" / "imported.expt", "../data/a_master.h5")
    error = paths.elsewhere("A/imported.expt", "mxi find")
    assert error.startswith(
        "A/imported.expt: in another directory, with image paths relative to it"
    )
    assert "Run in A" in error
    expt(tree / "B" / "imported.expt", str(tree / "data" / "a_master.h5"))
    # absolute: read the same anywhere
    assert paths.elsewhere("B/imported.expt", "mxi find") is None
    expt(tree / "imported.expt", "data/a_master.h5")
    assert paths.elsewhere("imported.expt", "mxi find") is None
    # here, named absolute
    assert paths.elsewhere(os.path.join(str(tree), "imported.expt"), "mxi find") is None


def test_applies_to_the_checked_releases():
    """A newly checked mxi: does it still read image paths from the working directory, and copy them
    as written? If it resolves them itself, drop it from PATHS_FROM_CWD (the rewrite would then be
    wrong) and lift find's and integrate's refusal."""
    from knobs.backends.mxi import CHECKED_VERSIONS

    assert all(paths.applies(v) for v in CHECKED_VERSIONS)
    assert paths.applies("1.3.4") and not paths.applies("9.0.0") and not paths.applies(None)


@pytest.mark.mxi
def test_runner_refuses_find_and_integrate_elsewhere(tree, monkeypatch, capsys):
    import shutil

    from knobs.cli import main

    # the runner is a process of its own, which checks the mxi it finds
    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    (tree / "data" / "a_master.h5").write_bytes(b"")
    expt(tree / "A" / "imported.expt", "../data/a_master.h5")
    monkeypatch.setenv("MXMOD_STATUS", "0")
    assert main(["--backend", "mxi", "--dry-run", "find_spots", "A/imported"]) == 2
    assert "A/imported.expt: in another directory" in capsys.readouterr().err


@pytest.mark.mxi
@pytest.mark.dials
def test_mxi_jobs_across_directories(mac1_h5, tmp_path, monkeypatch):
    """Imported and spots found in A/; indexed from the parent, into B/C/ and here: each .rflx and pair
    with the image path relative to its own directory, the images found from anywhere. mxi find
    from the parent is refused."""
    import shutil

    from dxtbx.model.experiment_list import ExperimentListFactory

    from knobs.cli import main
    from mxmod_control.sidecar import read as sidecar_read

    if shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    for d in ("A", "B/C"):
        (tmp_path / d).mkdir(parents=True)
    master = f"h5/{mac1_h5.name}"
    monkeypatch.chdir(tmp_path / "A")
    assert (
        main(
            [
                "import",
                f"../{master}",
                "--image-range",
                "1,50",
                "--phil",
                "geometry.goniometer.axis=-1,0,0",
            ]
        )
        == 0
    )
    monkeypatch.chdir(tmp_path)
    assert main(["--backend", "mxi", "find_spots", "A/imported"]) == 2
    monkeypatch.chdir(tmp_path / "A")
    assert main(["--backend", "mxi", "--nproc", "4", "find_spots", "imported"]) == 0
    monkeypatch.chdir(tmp_path)
    assert main(["--backend", "mxi", "--nproc", "4", "--outdir", "B/C", "index", "A/strong"]) == 0
    assert main(["--backend", "mxi", "--nproc", "4", "index", "A/strong"]) == 0
    for where, expected in (("B/C", f"../../{master}"), (".", master)):
        assert templates(tmp_path / where / "indexed.rflx") == [expected]
        expt = tmp_path / where / "indexed.expt"
        assert json.loads(expt.read_text())["imageset"][0]["template"] == expected
        monkeypatch.chdir(tmp_path / "A")  # from another directory, with the images
        assert len(ExperimentListFactory.from_json_file(str(expt), check_format=True)) >= 1
        monkeypatch.chdir(tmp_path)
    record = sidecar_read(tmp_path / "B" / "C" / "knobs.index.jsonl")
    assert record.status == "ok" and record.header["patches"] == [paths.PATCH]
    index_step = record.steps[0]  # mxi index; mxi convert reads what it rewrote
    assert index_step["patches"] == [
        {"name": paths.PATCH, "changes_outputs": True, "took_effect": True}
    ]
