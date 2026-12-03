"""knobs as control's front end (frontend.py): what it declares, exercised through the controller
with the fake runner (fakes.py) or the command line: the experiments read at the end, the summary
boxes and their Images key, the record tools, and knobs's own plots of binned results."""

import io
import json

import pytest
from fakes import FAKE

from knobs.cli import main
from knobs.frontend import KNOBS
from knobs.request import Inputs, Request, job
from knobs.results import binned
from mxmod_control import controller, digest
from mxmod_control.plot import record_plot
from mxmod_control.sidecar import Record
from mxmod_control.sidecar import read as sidecar_read


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "in.expt").write_text("{}")
    return tmp_path


def run(cwd, j=None):
    err, out = io.StringIO(), io.StringIO()
    rc = controller.run(
        j or job("fake", "dials", Request(inputs=Inputs(experiments=["in.expt"]))),
        cwd,
        FAKE,
        err=err,
        out=out,
    )
    return rc, out.getvalue(), err.getvalue()


def sidecar(path):
    return sidecar_read(path)


def test_record_lists_the_experiments(ws, fake_runner):
    """The record's experiments, from the .expt the job wrote: identifier, images (relative to the
    record), range, crystal; [] for a job that wrote no .expt and read none."""
    expt = json.dumps({
        "experiment": [
            {"identifier": "aaaa", "imageset": 0, "scan": 0, "crystal": 0},
            {"identifier": "bbbb", "imageset": 1, "scan": 1, "crystal": None},
        ],
        "imageset": [{"template": "data/x_master.h5"}, {"images": ["/abs/y_00001.cbf", "/abs/y_00002.cbf"]}],
        "scan": [{"image_range": [1, 100]}, {"image_range": [1, 2]}],
    })  # fmt: skip
    fake_runner(outputs=["fake.expt", "fake.log"], content={"fake.expt": expt})
    rc, _, _ = run(ws)
    assert rc == 0 and sidecar(ws / "knobs.fake.jsonl").footer["experiments"] == [
        {"identifier": "aaaa", "images": "data/x_master.h5", "range": [1, 100], "crystal": 0},
        {"identifier": "bbbb", "images": "/abs/y_00001.cbf", "range": [1, 2], "crystal": None},
    ]
    (ws / "in.expt").write_text(expt)
    fake_runner(outputs=["fake.mtz", "fake.log"])  # writes no .expt: the one it read
    run(ws)
    assert [e["identifier"] for e in sidecar(ws / "knobs.fake.jsonl").footer["experiments"]] == [
        "aaaa",
        "bbbb",
    ]


def test_hook_check_finds_what_is_missing():
    from knobs.backends.dials.check import hook_problems

    assert (
        hook_problems(
            [("json", "dumps"), ("json.decoder", "JSONDecoder.decode")], [("json", "def dumps(")]
        )
        == []
    )
    assert hook_problems(
        [("json", "nope"), ("no_such_module", "f")], [("json", "text that isn't there")]
    ) == [
        "no json.nope (AttributeError)",
        "no no_such_module.f (ModuleNotFoundError)",
        'json no longer logs "text that isn\'t there"',
    ]


def test_digest_images_key_and_indexed_plots():
    """A summary about particular images starts with the Images key: a row per data set (index,
    images, range); with more than one, each plot's title gives its index. One data set: no index;
    a record that names a different number of data sets than the box has groups: no prefixes."""
    series = {"first": 1, "last": 4, "bin": 1, "values": [1.0, 2.0, 3.0, 2.0]}
    curves = {"scale": series, "relative_b": series}
    experiments = [
        {
            "identifier": "a",
            "images": "../data/mac1_2/mac1_3_50_master.h5",
            "range": [1, 100],
            "crystal": 0,
        },
        {
            "identifier": "b",
            "images": "../data/mac1_3/mac1_3_54_master.h5",
            "range": [1, 100],
            "crystal": 1,
        },
    ]
    footer = {
        "experiments": experiments,
        "summary": {"results": {"scale_by_image": [curves, curves]}},
    }
    record = Record({"command": "scale", "plan": [{"backend": "mxi scale"}]}, footer=footer)
    lines = digest.job_summary(record, FAKE)
    assert lines[1].startswith("  │ Images:  0  ../data/mac1_2/mac1_3_50_master.h5  1–100")
    assert lines[2].startswith("  │          1  ../data/mac1_3/mac1_3_54_master.h5  1–100")
    titles = [
        line[4:].split("│")[0].strip()
        for line in lines
        if ": Scale" in line or ": Relative" in line
    ]
    assert titles == ["0: Scale", "0: Relative B (Å²)", "1: Scale", "1: Relative B (Å²)"]
    assert all(len(line) <= 88 for line in lines)
    footer["experiments"] = experiments[:1]  # names one: the key without an index, no prefixes
    lines = digest.job_summary(record, FAKE)
    assert lines[1].startswith("  │ Images:  ../data/mac1_2/mac1_3_50_master.h5  1–100")
    assert not any(": Scale" in line for line in lines)
    merge = Record({"command": "merge", "plan": [{"backend": "dials.merge"}]}, footer=footer)
    # the data as a whole: no key
    assert not any("Images" in line for line in digest.job_summary(merge, FAKE))
    # a long path: cut on the left with …, the box's width kept
    footer["experiments"] = [
        {
            **experiments[0],
            "images": "a_very_long_directory_name/" * 4 + "x_master.h5",
            "range": [1, 3600],
        }
    ]
    lines = digest.job_summary(record, FAKE)
    assert "│ Images:  …" in lines[1] and "x_master.h5  1–3600" in lines[1]
    assert all(len(line) <= 88 for line in lines)


def test_live_summary_labels_data_sets_from_the_output(ws, fake_runner):
    """The backend sends the experiments of the output its results come from (an mxi step's .rflx,
    before convert writes the .expt), before them: the live summary's labels, and the record's."""
    items = [
        {"identifier": "a", "images": "data/one_master.h5", "range": [1, 100], "crystal": 0},
        {"identifier": "b", "images": "data/two_master.h5", "range": [1, 100], "crystal": 1},
    ]
    series = {"first": 1, "last": 4, "bin": 1, "values": [1.0, 2.0, 3.0, 2.0]}
    curves = {"scale": series, "relative_b": series}
    fake_runner(events=[
        {"type": "experiments", "items": items},
        {"type": "result", "program": "dials.fake", "data": {"results": {"scale_by_image": [curves, curves]}}},
    ])  # fmt: skip
    rc, out, _ = run(ws, job("scale", "dials", Request(inputs=Inputs(experiments=["in.expt"]))))
    assert rc == 0
    keyed = [line for line in out.splitlines() if "_master.h5" in line]
    assert (
        len(keyed) == 2
        and "0  data/one_master.h5  1–100" in keyed[0]
        and "1  data/two_master.h5  1–100" in keyed[1]
    )
    assert "0: Scale" in out and "1: Scale" in out
    # the record's directory is the job's
    assert sidecar(ws / "knobs.scale.jsonl").footer["experiments"] == items


def test_summary_of_a_file_that_is_no_record(ws, monkeypatch, capsys):
    (ws / "mxi.scale.json").write_text('{"summary": {}}')
    monkeypatch.chdir(ws)
    assert main(["summary", "mxi.scale.json"]) == 0
    assert "mxi.scale.json: not a knobs job record" in capsys.readouterr().out


def test_value_tags_never_print():
    record = Record(
        {"command": "merge", "plan": [{"backend": "dials.merge", "argv": []}]},
        footer={
            "summary": {
                "results": {
                    "table1": {
                        s: {"completeness": 99.0, "wilson_b": 12.9}
                        for s in ("overall", "low", "high")
                    }
                }
            }
        },
    )
    text = "\n".join(digest.job_summary(record, KNOBS))
    assert "Wilson B:  12.9 Å²" in text and not any(c in text for c in "\x00\x01\x02\x03")


def test_knobs_env(capsys):
    """knobs env: the machine, knobs (its two record versions) and both backends."""
    assert main(["env"]) == 0
    out = capsys.readouterr().out
    assert (
        out.startswith("Machine\n")
        and "Record:    mxmod-job/1, knobs-results/1" in out
        and "\nmxi (--backend mxi)\n" in out
    )


def test_demo_refuses_global_options(capsys):
    assert main(["--prefix", "p", "demo"]) == 2
    assert "--prefix doesn't apply to knobs demo, which runs no job" in capsys.readouterr().err


def test_record_bins_by_five_degrees():
    s = binned([1.0] * 7200, 1, osc=0.1)  # 720°: bins of 5° (50 images)
    assert (s["bin"], len(s["values"]), s["osc"]) == (50, 144, 0.1)
    assert binned([1.0] * 1800, 1, osc=0.1)["bin"] == 50  # 180°: 36 bins
    s = binned([1.0] * 500, 1, osc=0.1)  # 50°: fewer than 20 bins of 5°, so 20 narrower ones
    assert (s["bin"], len(s["values"])) == (25, 20)
    s = binned([1.0] * 10, 1, osc=0.1)  # under 20 images: one bin per image
    assert (s["bin"], len(s["values"])) == (1, 10)


def test_record_plot_draws_one_column_per_bin():
    def columns(lines):
        # each plot's top row
        return [len(line.split("│", 1)[1]) for line in lines if "│" in line][::4]

    s = binned([float(i % 7) for i in range(7200)], 1, osc=0.1)
    # 144 bins: two lines of 72, none repeated
    assert columns(record_plot(s, caption_line=False)) == [72, 72]
    s = binned([1.0, 2.0] * 5, 1, osc=0.1)
    assert columns(record_plot(s, caption_line=False)) == [20]  # 10 bins, each 2 columns wide
