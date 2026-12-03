"""Relative image paths in .expt files."""

import json
import os
import subprocess
import sys

import pytest
from fakes import FAKE

from knobs.paths import absolute_paths, make_relative, relative_imageset_paths
from mxmod_control.sidecar import read as sidecar_read
from testdata import MAC1_CBF

# --- without DIALS --------------------------------------------------------------------------


def test_relative_imageset_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    imagesets = [
        {"template": "/data/x_#####.cbf", "mask": str(tmp_path / "pixels.mask"), "gain": None},
        {"images": ["data/a.cbf", "/abs/b.cbf"], "template": None},
        {"template": "https://host/x.h5"},
    ]
    assert relative_imageset_paths(imagesets, "out")
    expected_root = os.path.relpath("/data/x_#####.cbf", tmp_path / "out")
    assert imagesets[0]["template"] == expected_root
    assert imagesets[0]["mask"] == "../pixels.mask"
    assert imagesets[0]["gain"] is None
    assert imagesets[1]["images"][0] == "../data/a.cbf"
    assert imagesets[2]["template"] == "https://host/x.h5"


def test_keep_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    imagesets = [{"template": "/fast/data/x_#####.cbf", "mask": str(tmp_path / "pixels.mask")}]
    relative_imageset_paths(imagesets, ".", keep={"/fast/data/x_#####.cbf"})
    assert imagesets[0] == {"template": "/fast/data/x_#####.cbf", "mask": "pixels.mask"}


def test_relative_keeps_symlinks(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    monkeypatch.chdir(tmp_path)
    imagesets = [{"template": str(tmp_path / "link" / "x_#####.cbf")}]
    relative_imageset_paths(imagesets, ".")
    assert imagesets[0]["template"] == "link/x_#####.cbf"  # abspath, not realpath


def test_safety_net_rewrites(tmp_path):
    expt = tmp_path / "sub" / "a.expt"
    expt.parent.mkdir()
    expt.write_text(
        json.dumps({"imageset": [{"template": str(tmp_path / "data" / "x.cbf"), "mask": None}]})
    )
    assert absolute_paths(expt) == [str(tmp_path / "data" / "x.cbf")]
    assert make_relative(expt)
    assert json.loads(expt.read_text())["imageset"][0]["template"] == "../data/x.cbf"
    assert absolute_paths(expt) == [] and not make_relative(expt)


def _dials_finish(tmp_path, monkeypatch, written: dict, keep=(), there_before: dict | None = None):
    """The DIALS backend's last word after a job that wrote `written` (name -> .expt JSON)."""
    from types import SimpleNamespace

    from knobs.backends.dials import patches
    from knobs.backends.dials.runner import Dials
    from mxmod_control import outputs

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(patches, "KEEP_ABSOLUTE", set(keep))
    for name, data in (there_before or {}).items():
        (tmp_path / name).write_text(data)
    backend = Dials()
    backend.plan = SimpleNamespace(
        outputs=[*written, *(there_before or {})], extra_files={}, joined_logs=None, temporary=[]
    )
    backend.before = outputs.stamps(backend.plan.outputs, tmp_path)
    for name, data in written.items():
        (tmp_path / name).write_text(data)
    actions: list = []
    c = SimpleNamespace(action=lambda *a, **k: actions.append((a, k)))
    ending = backend.finish(c, 0)
    ending.actions = actions  # what the record's actions would get
    return ending


def test_safety_net(tmp_path, monkeypatch):
    """An absolute image path the user didn't give, in an .expt the job wrote, is made relative."""
    expt = json.dumps({"imageset": [{"template": str(tmp_path / "data" / "x_#####.cbf")}]})
    ending = _dials_finish(tmp_path, monkeypatch, {"fake.expt": expt})
    assert ending.warnings == [
        f"fake.expt had absolute image paths ({tmp_path}/data/x_#####.cbf, …); knobs made them relative"
    ]
    assert (
        json.loads((tmp_path / "fake.expt").read_text())["imageset"][0]["template"]
        == "data/x_#####.cbf"
    )
    # in the record
    assert ending.actions == [(("rewrite", ["fake.expt"]), {"how": "image paths made relative"})]


def test_safety_net_keeps_absolute_inputs_and_others_files(tmp_path, monkeypatch):
    """The paths the user gave absolute stay; an .expt this job didn't write is left alone."""
    given = "/fast/data/x_#####.cbf"
    stray = str(tmp_path / "pixels.mask")
    out = json.dumps({"imageset": [{"template": given, "mask": stray}]})
    old = json.dumps({"imageset": [{"template": stray}]})
    ending = _dials_finish(
        tmp_path, monkeypatch, {"fake.expt": out}, keep=[given], there_before={"old.expt": old}
    )
    assert json.loads((tmp_path / "fake.expt").read_text())["imageset"][0] == {
        "template": given,
        "mask": "pixels.mask",
    }
    assert ending.warnings == [
        f"fake.expt had absolute image paths ({stray}, …); knobs made them relative"
    ]
    assert (tmp_path / "old.expt").read_text() == old


def test_runner_warnings_are_said_and_recorded(tmp_path, fake_runner):
    import io

    from knobs.request import Inputs, Request, job
    from mxmod_control import controller

    (tmp_path / "in.expt").write_text("{}")
    fake_runner(
        done_warnings=["fake.expt had absolute image paths (/x, …); knobs made them relative"]
    )
    err = io.StringIO()
    assert (
        controller.run(
            job("fake", "dials", Request(inputs=Inputs(experiments=["in.expt"]))),
            tmp_path,
            FAKE,
            err=err,
        )
        == 0
    )
    assert "warning: fake.expt had absolute image paths" in err.getvalue()
    recorded = sidecar_read(tmp_path / "knobs.fake.jsonl").footer["warnings"]
    assert {
        "from": "knobs",
        "text": "fake.expt had absolute image paths (/x, …); knobs made them relative",
    } in recorded


# --- with DIALS: the to_dict patch on real programs -------------------------------------------

PATCHED = (
    "import sys; from knobs.backends.dials import patches; from knobs.backends.dials.runner import invoke; "
    "patches.patch_relative_paths(sys.argv[1]); patches.keep_absolute(sys.argv[2].split(',') if sys.argv[2] else []); "
    "sys.exit(invoke(sys.argv[3], sys.argv[4:])[0])"
)


def dials(cwd, program, *args, job_dir=".", patched=True, keep=()):
    """Run a DIALS program; patched as the knobs runner does, `keep` seeded as import's are."""
    cmd = (
        [sys.executable, "-c", PATCHED, job_dir, ",".join(keep), program, *args]
        if patched
        else [program, *args]
    )
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    return r


def imagesets(expt):
    return json.loads(expt.read_text())["imageset"]


def loads_from(expt, cwd):
    """The .expt loads, with its images, from another working directory."""
    code = (
        "import sys; from dxtbx.model.experiment_list import ExperimentListFactory as F; "
        "e = F.from_json_file(sys.argv[1], check_format=True); "
        "print(len(e), e[0].imageset.get_image_identifier(0))"
    )
    r = subprocess.run(
        [sys.executable, "-c", code, os.path.abspath(expt)], cwd=cwd, capture_output=True, text=True
    )
    assert r.returncode == 0, r.stderr[-2000:]
    return r.stdout


@pytest.fixture
def cbf(tmp_path):
    if not MAC1_CBF.is_dir():
        pytest.skip(f"local test data not found: {MAC1_CBF}")
    (tmp_path / "data").symlink_to(MAC1_CBF)
    (tmp_path / "out").mkdir()
    return tmp_path


@pytest.mark.dials
def test_cbf_template_into_outdir(cbf, tmp_path_factory):
    dials(cbf, "dials.import", "template=data/mac1_12_1_#####.cbf", "image_range=1,3",
          "output.experiments=out/imported.expt", "output.log=out/dials.import.log", job_dir="out")  # fmt: skip
    assert imagesets(cbf / "out" / "imported.expt")[0]["template"] == "../data/mac1_12_1_#####.cbf"
    assert "mac1_12_1_00001.cbf" in loads_from(
        cbf / "out" / "imported.expt", tmp_path_factory.mktemp("elsewhere")
    )


@pytest.mark.dials
def test_cbf_file_list(cbf):
    files = [f"data/mac1_12_1_0000{i}.cbf" for i in (1, 2, 3)]
    dials(cbf, "dials.import", *files, "output.experiments=plain.expt", patched=False)
    assert os.path.isabs(imagesets(cbf / "plain.expt")[0]["template"])  # what DIALS does alone
    dials(cbf, "dials.import", *files, "output.experiments=imported.expt")
    assert imagesets(cbf / "imported.expt")[0]["template"] == "data/mac1_12_1_#####.cbf"


@pytest.fixture
def imported(cbf):
    """imported.expt (relative template, as DIALS stores it) and abs.expt (the same, absolute)."""
    dials(
        cbf, "dials.import", "template=data/mac1_12_1_#####.cbf", "image_range=1,3", patched=False
    )
    assert imagesets(cbf / "imported.expt")[0]["template"] == "data/mac1_12_1_#####.cbf"
    data = json.loads((cbf / "imported.expt").read_text())
    data["imageset"][0]["template"] = str(cbf / "data" / "mac1_12_1_#####.cbf")
    (cbf / "abs.expt").write_text(json.dumps(data))
    return cbf


@pytest.mark.dials
def test_relative_stays_relative_from_another_directory(imported):
    """Plain DIALS would write the template absolute; knobs keeps it relative, now to out/."""
    dials(imported / "out", "dials.generate_mask", "../imported.expt", "untrusted.circle=100,100,10",
          "output.experiments=masked.expt", "output.mask=pixels.mask")  # fmt: skip
    written = imagesets(imported / "out" / "masked.expt")[0]
    assert written["template"] == "../data/mac1_12_1_#####.cbf"
    assert written["mask"] == "pixels.mask"  # made by the job, in its directory: relative
    history = json.loads((imported / "out" / "masked.expt").read_text()).get("history", [])
    assert any("dials.generate_mask" in str(h) for h in history)  # the program, not knobs, recorded


@pytest.mark.dials
def test_absolute_stays_absolute(imported):
    dials(imported / "out", "dials.generate_mask", "../abs.expt", "untrusted.circle=100,100,10",
          "output.experiments=masked.expt", "output.mask=pixels.mask")  # fmt: skip
    written = imagesets(imported / "out" / "masked.expt")[0]
    assert written["template"] == str(imported / "data" / "mac1_12_1_#####.cbf")
    assert written["mask"] == "pixels.mask"


@pytest.mark.dials
def test_plain_dials_makes_relative_absolute(imported):
    """Why every job needs the patch, not only import: the next program writes absolute paths."""
    dials(imported, "dials.generate_mask", "imported.expt", "untrusted.circle=100,100,10",
          "output.experiments=masked.expt", patched=False)  # fmt: skip
    assert os.path.isabs(imagesets(imported / "masked.expt")[0]["template"])


@pytest.mark.dials
def test_import_absolute_given_stays_absolute(cbf):
    """At import the runner seeds the paths the user gave absolute."""
    template = str(cbf / "data" / "mac1_12_1_#####.cbf")
    dials(cbf, "dials.import", f"template={template}", "image_range=1,3", keep=[template])
    assert imagesets(cbf / "imported.expt")[0]["template"] == template


@pytest.mark.dials
def test_hdf5_master(mac1_h5, tmp_path):
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    master = f"h5/{mac1_h5.name}"
    dials(
        tmp_path,
        "dials.import",
        master,
        "image_range=1,5",
        "output.experiments=plain.expt",
        patched=False,
    )
    assert os.path.isabs(imagesets(tmp_path / "plain.expt")[0]["template"])
    dials(tmp_path, "dials.import", master, "image_range=1,5")
    written = imagesets(tmp_path / "imported.expt")[0]
    assert written["template"] == master  # through the symlink, as given
    assert loads_from(tmp_path / "imported.expt", tmp_path)


@pytest.mark.dials
def test_relative_stays_right_without_the_images(cbf):
    """dxtbx returns a relative path as stored where it finds no images there; knobs resolves it
    against the .expt's directory all the same, so it isn't taken from the working directory."""
    dials(cbf, "dials.import", "template=data/mac1_12_1_#####.cbf", "image_range=1,3",
          "output.experiments=out/imported.expt", "output.log=out/dials.import.log", job_dir="out")  # fmt: skip
    (cbf / "data").rename(cbf / "moved")
    (cbf / "B").mkdir()
    code = (
        "import sys; from knobs.backends.dials import patches; patches.patch_relative_paths('B'); "
        "from dxtbx.model.experiment_list import ExperimentList; "
        "ExperimentList.from_file('out/imported.expt', check_format=False).as_file('B/copied.expt')"
    )
    r = subprocess.run([sys.executable, "-c", code], cwd=cbf, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    assert imagesets(cbf / "B" / "copied.expt")[0]["template"] == "../data/mac1_12_1_#####.cbf"
