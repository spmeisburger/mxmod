"""knobs import: input rules, HDF5 ranges, and real imports."""

import json

import pytest

from knobs.cli import main, parse
from knobs.images import ImageInputs, check, classify, files_for, template_file
from mxmod_control.options import UsageError
from mxmod_control.sidecar import read as sidecar_read
from testdata import MAC1_CBF

# --- rules, without DIALS -------------------------------------------------------------------


@pytest.fixture
def files(tmp_path):
    for n in range(1, 4):
        (tmp_path / f"x_{n:05d}.cbf").write_text("")
    for name in ("a_master.h5", "a_data_000001.h5", "b_master.h5"):
        (tmp_path / name).write_text("")
    (tmp_path / "dir").mkdir()
    return tmp_path


def test_classify(files):
    c = classify(["x_#####.cbf", "a_master.h5", "a_data_000001.h5", "x_00001.cbf"], files)
    assert c == ImageInputs(["x_#####.cbf"], ["a_master.h5"], ["a_data_000001.h5"], ["x_00001.cbf"])


@pytest.mark.parametrize(
    "args, match",
    [
        (["dir"], "dir is a directory; give a template"),
        (["nope.cbf"], "no such file: nope.cbf"),
        (["x_##_###.cbf"], "one run of '#'"),
    ],
)
def test_classify_errors(files, args, match):
    with pytest.raises(UsageError, match=match):
        classify(args, files)


@pytest.mark.parametrize(
    "args, image_range, match",
    [
        (
            ["x_#####.cbf"],
            None,
            r"import needs --image-range A,B \(e.g. knobs import x_#####.cbf --image-range 1,720\)",
        ),
        (["a_master.h5"], None, "import needs --image-range"),
        (["x_#####.cbf"], (1, 5), r"--image-range 1,5: no x_00004.cbf, x_00005.cbf"),
        (["x_00001.cbf"], (1, 1), "the listed image files define the range; drop --image-range"),
        (["x_00001.cbf", "x_#####.cbf"], (1, 1), "not both"),
        (["a_data_000001.h5"], None, "listed without their master"),
        (
            ["a_master.h5", "a_data_000001.h5"],
            (1, 100),
            "the listed HDF5 data files define the range",
        ),
        (["x_#####.cbf", "a_master.h5", "a_data_000001.h5"], None, "applies to masters only"),
    ],
)
def test_check_errors(files, args, image_range, match):
    with pytest.raises(UsageError, match=match):
        check(classify(args, files), image_range, files)


@pytest.mark.parametrize(
    "args, image_range",
    [
        (["x_#####.cbf"], (1, 3)),
        (["x_#####.cbf", "a_master.h5"], (1, 3)),  # one range for all sweeps
        (["x_00001.cbf", "x_00002.cbf"], None),
        (["a_master.h5", "a_data_000001.h5"], None),
    ],
)
def test_check_ok(files, args, image_range):
    check(classify(args, files), image_range, files)


def test_template_file_and_files_for():
    assert template_file("d/x_#####.cbf", 12) == "d/x_00012.cbf"
    imgs = ImageInputs(["x_###.cbf"], ["m.h5"], ["m_data_000001.h5"], [])
    assert files_for(imgs, (1, 2)) == ["x_001.cbf", "x_002.cbf", "m.h5", "m_data_000001.h5"]


def test_cli_checks_before_running(files):
    with pytest.raises(UsageError, match="import needs --image-range"):
        parse(["import", "x_#####.cbf"], files)
    assert parse(["import", "x_#####.cbf", "--image-range", "1,3"], files).inputs.images == [
        "x_#####.cbf"
    ]


# --- HDF5 ranges, on small synthetic Eiger-like files -----------------------------------


@pytest.fixture
def eiger(tmp_path):
    h5py = pytest.importorskip("h5py")

    def make(name, ranges):
        """A master linking one data file per (low, high) range."""
        with h5py.File(tmp_path / f"{name}_master.h5", "w") as m:
            g = m.create_group("entry/data")
            for i, (low, high) in enumerate(ranges, 1):
                data = f"{name}_data_{i:06d}.h5"
                with h5py.File(tmp_path / data, "w") as d:
                    ds = d.create_dataset("entry/data/data", data=[0])
                    ds.attrs["image_nr_low"], ds.attrs["image_nr_high"] = low, high
                g[f"data_{i:06d}"] = h5py.ExternalLink(data, "/entry/data/data")
        return str(tmp_path / f"{name}_master.h5")

    return make


def test_derive(eiger, tmp_path):
    from knobs.hdf5 import derive

    a = eiger("a", [(1, 100), (101, 200), (201, 300)])
    data = [str(tmp_path / f"a_data_00000{i}.h5") for i in (1, 2)]
    assert derive([a], data) == (1, 200)
    b = eiger("b", [(1, 100), (101, 200)])
    assert derive(
        [a, b], data + [str(tmp_path / "b_data_000001.h5"), str(tmp_path / "b_data_000002.h5")]
    ) == (1, 200)


@pytest.mark.parametrize(
    "listed, match",
    [
        (["a_data_000001.h5", "a_data_000003.h5"], "leave a gap: images 101–200"),
        (["a_data_000001.h5", "b_data_000002.h5"], "different ranges"),
        (["a_data_000001.h5"], "no data files listed for .*b_master.h5"),
        (["c_data_000001.h5"], "isn't linked from"),
    ],
)
def test_derive_errors(eiger, tmp_path, listed, match):
    from knobs.hdf5 import RangeError, derive

    masters = [eiger("a", [(1, 100), (101, 200), (201, 300)]), eiger("b", [(1, 100), (101, 200)])]
    eiger("c", [(1, 100)])
    with pytest.raises(RangeError, match=match):
        derive(masters, [str(tmp_path / f) for f in listed])


# --- real imports ---------------------------------------------------------------------------


@pytest.fixture
def data(tmp_path, monkeypatch):
    if not MAC1_CBF.is_dir():
        pytest.skip(f"local test data not found: {MAC1_CBF}")
    (tmp_path / "data").symlink_to(MAC1_CBF)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def expt_template(path):
    return json.loads(path.read_text())["imageset"][0]["template"]


def record(path):
    """A job record (.jsonl), or another JSON file (an .expt)."""
    return sidecar_read(path) if path.suffix == ".jsonl" else json.loads(path.read_text())


@pytest.mark.dials
def test_import_template(data):
    assert main(["import", "data/mac1_12_1_#####.cbf", "--image-range", "1,5"]) == 0
    assert expt_template(data / "imported.expt") == "data/mac1_12_1_#####.cbf"
    rec = record(data / "knobs.import.jsonl")
    assert rec.status == "ok"
    assert [i["path"] for i in rec.header["inputs"]] == [
        f"data/mac1_12_1_0000{n}.cbf" for n in range(1, 6)
    ]
    assert {
        "key": "geometry.scan.image_range",
        "value": "1,5",
        "source": "--image-range",
    } in rec.header["params"]
    assert rec.footer["outputs"][0]["path"] == "imported.expt"


@pytest.mark.dials
def test_import_absolute_template_stays_absolute(data):
    template = str(data / "data" / "mac1_12_1_#####.cbf")
    assert main(["import", template, "--image-range", "1,3"]) == 0
    assert expt_template(data / "imported.expt") == template


@pytest.mark.dials
def test_import_listed_files(data):
    files = [f"data/mac1_12_1_0000{n}.cbf" for n in (1, 2, 3)]
    assert main(["import", *files]) == 0
    # DIALS's absolute, made relative
    assert expt_template(data / "imported.expt") == "data/mac1_12_1_#####.cbf"


@pytest.mark.dials
def test_import_into_outdir_with_override(data):
    (data / "out").mkdir()
    assert (
        main(
            [
                "--outdir",
                "out",
                "import",
                "data/mac1_12_1_#####.cbf",
                "--image-range",
                "1,3",
                "--phil",
                "geometry.scan.oscillation=0,0.5",
            ]
        )
        == 0
    )
    assert expt_template(data / "out" / "imported.expt") == "../data/mac1_12_1_#####.cbf"
    starts = record(data / "out" / "imported.expt")["scan"][0]["properties"]["oscillation"]
    assert starts[:2] == [0.0, 0.5]  # oscillation 0,0.5: image starts 0, 0.5, …


@pytest.mark.dials
def test_import_hdf5_range_from_data_file(mac1_h5, tmp_path, monkeypatch):
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    monkeypatch.chdir(tmp_path)
    master, first = f"h5/{mac1_h5.name}", f"h5/{mac1_h5.name.replace('master', 'data_000001')}"
    assert main(["import", master, first]) == 0
    rec = record(tmp_path / "knobs.import.jsonl")
    assert {
        "key": "geometry.scan.image_range",
        "value": "1,100",
        "source": "listed data files",
    } in rec.header["params"]
    assert [i["path"] for i in rec.header["inputs"]] == [master, first]
    assert first not in rec.header["argv"]  # data files aren't passed to DIALS
    assert expt_template(tmp_path / "imported.expt") == master
    assert record(tmp_path / "imported.expt")["scan"][0]["image_range"] == [1, 100]


def test_covering(eiger, tmp_path):
    from knobs.hdf5 import covering

    a = eiger("a", [(1, 100), (101, 200), (201, 300)])
    data = [str(tmp_path / f"a_data_00000{i}.h5") for i in (1, 2, 3)]
    assert covering(a, 1, 100) == data[:1]
    assert covering(a, 50, 150) == data[:2]
    assert covering(a, 1, 300) == data


def test_covering_missing_data_file(eiger, tmp_path):
    from knobs.hdf5 import RangeError, covering

    a = eiger("a", [(1, 100), (101, 200), (201, 300)])
    (tmp_path / "a_data_000002.h5").unlink()
    assert len(covering(a, 1, 100)) == 1
    with pytest.raises(
        RangeError,
        match=r"--image-range 1,300: images from 101 on aren't in any data file .*1 of its 3 data files are missing",
    ):
        covering(a, 1, 300)


@pytest.mark.dials
def test_import_hdf5_with_range_records_data_files(mac1_h5, tmp_path, monkeypatch, capsys):
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    monkeypatch.chdir(tmp_path)
    master, first = f"h5/{mac1_h5.name}", f"h5/{mac1_h5.name.replace('master', 'data_000001')}"
    assert main(["import", master, "--image-range", "1,50"]) == 0
    assert [i["path"] for i in record(tmp_path / "knobs.import.jsonl").header["inputs"]] == [
        master,
        first,
    ]
    # past the data files present (100 images each)
    present = len(list(mac1_h5.parent.glob("*_data_*.h5")))
    assert main(["import", master, "--image-range", f"1,{100 * present + 50}"]) == 2
    assert f"images from {100 * present + 1} on aren't in any data file" in capsys.readouterr().err


@pytest.mark.dials
def test_hdf5_with_dials_own_format_class(mac1_h5, tmp_path, monkeypatch):
    """CHESS's Eiger data through DIALS's own FormatNXmxEigerFilewriter (DIALS 3.30; no format class
    outside DIALS), the rotation axis given at import; spots found on the trimmed master's images."""
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    monkeypatch.chdir(tmp_path)
    master = f"h5/{mac1_h5.name}"
    assert (
        main(
            ["import", master, "--image-range", "1,10", "--phil", "geometry.goniometer.axis=-1,0,0"]
        )
        == 0
    )
    classes = record(tmp_path / "knobs.import.jsonl").footer["summary"]["results"]["format_class"]
    if any("CHESS" in c for c in classes):
        pytest.skip(
            f"a CHESS format class is installed and takes precedence ({classes}); DIALS's own isn't tested"
        )
    assert classes == ["FormatNXmxEigerFilewriter"]
    assert record(tmp_path / "imported.expt")["goniometer"][0]["rotation_axis"] == [-1.0, 0.0, 0.0]
    assert main(["--nproc", "4", "find_spots", "imported"]) == 0
    assert (
        record(tmp_path / "knobs.find_spots.jsonl").footer["summary"]["results"]["n_spots"] > 1000
    )


# --- sweeps given with their ranges (xia2's image=PATH:START:END[:CHUNK]) ----------------------


def test_sweeps_with_ranges():
    from knobs.images import Sweep, sweeps

    assert sweeps(["data/x_master.h5", "a.cbf"]) is None  # none ranged
    assert sweeps(["data/x_master.h5:1:900", "data/y_#####.cbf:5:20"]) == [
        Sweep("data/x_master.h5", 1, 900), Sweep("data/y_#####.cbf", 5, 20),
    ]  # fmt: skip
    assert sweeps(["x_master.h5:1:100:40"]) == [
        Sweep("x_master.h5", 1, 40),
        Sweep("x_master.h5", 41, 80),
        Sweep("x_master.h5", 81, 100),
    ]
    # the range is the end's
    assert sweeps(["run:2/x_master.h5:1:10"]) == [Sweep("run:2/x_master.h5", 1, 10)]
    for bad, message in (
        (["x_master.h5:1:100", "y_master.h5"], "y_master.h5: give every input its range"),
        (["x_master.h5:10:1"], "expected 1 <= START <= END"),
        (["x_master.h5:1:10:20"], "CHUNK is images per sweep, 1 to 10"),
    ):
        with pytest.raises(UsageError, match=message):
            sweeps(bad)


def test_sweeps_checked(tmp_path):
    from knobs.images import Sweep, check_sweeps

    (tmp_path / "data").mkdir()
    for n in range(1, 6):
        (tmp_path / "data" / f"x_{n:05d}.cbf").write_bytes(b"")
    (tmp_path / "data" / "x_data_000001.h5").write_bytes(b"")
    check_sweeps([Sweep("data/x_#####.cbf", 1, 3), Sweep("data/x_#####.cbf", 4, 5)], None, tmp_path)
    with pytest.raises(UsageError, match="drop --image-range"):
        check_sweeps([Sweep("data/x_#####.cbf", 1, 3)], (1, 3), tmp_path)
    with pytest.raises(
        UsageError, match=r"data/x_#####.cbf:4:7: no data/x_00006.cbf, … \(2 missing\)"
    ):
        check_sweeps([Sweep("data/x_#####.cbf", 4, 7)], None, tmp_path)
    with pytest.raises(UsageError, match="a range goes with a template"):
        check_sweeps([Sweep("data/x_data_000001.h5", 1, 3)], None, tmp_path)


@pytest.mark.dials
def test_one_sweep_with_its_range(mac1_h5, tmp_path, monkeypatch):
    """One sweep given with its range (master:1:20): one dials.import with that range, straight into
    imported.expt and dials.import.log (nothing to combine); its results recorded."""
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    monkeypatch.chdir(tmp_path)
    assert (
        main(["import", f"h5/{mac1_h5.name}:1:20", "--phil", "geometry.goniometer.axis=-1,0,0"])
        == 0
    )
    rec = sidecar_read(tmp_path / "knobs.import.jsonl")
    assert [p["backend"] for p in rec.plan] == ["dials.import"]
    assert "geometry.scan.image_range=1,20" in rec.plan[0]["argv"]
    assert rec.footer["summary"]["results"]["sweeps"] == [{"first": 1, "last": 20, "images": 20}]
    assert rec.footer["actions"] == [] and not rec.steps[0].get("actions")
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "dials.import.log",
        "h5",
        "imported.expt",
        "knobs.import.jsonl",
    ]


@pytest.mark.dials
def test_two_sweeps_from_one_master(mac1_h5, tmp_path, monkeypatch, capsys):
    """CHESS images 1–40 as two sweeps of 20 (master:1:40:20): a dials.import each (the --phil to
    both), then dials.combine_experiments into imported.expt; the temporaries gone, the logs joined;
    the record lists both sweeps. Indexed jointly: one crystal."""
    (tmp_path / "h5").symlink_to(mac1_h5.parent)
    monkeypatch.chdir(tmp_path)
    assert (
        main(["import", f"h5/{mac1_h5.name}:1:40:20", "--phil", "geometry.goniometer.axis=-1,0,0"])
        == 0
    )
    rec = sidecar_read(tmp_path / "knobs.import.jsonl")
    assert [p["backend"] for p in rec.plan] == [
        "dials.import",
        "dials.import",
        "dials.combine_experiments",
    ]
    assert all("geometry.goniometer.axis=-1,0,0" in p["argv"] for p in rec.plan[:2])
    assert [(e["range"], e["images"]) for e in rec.footer["experiments"]] == [
        ([1, 20], f"h5/{mac1_h5.name}"),
        ([21, 40], f"h5/{mac1_h5.name}"),
    ]
    assert rec.footer["summary"]["results"]["sweeps"] == [
        {"first": 1, "last": 20, "images": 20},
        {"first": 21, "last": 40, "images": 20},
    ]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "dials.combine_experiments.log",
        "dials.import.log",
        "h5",
        "imported.expt",
        "knobs.import.jsonl",
    ]
    assert (tmp_path / "dials.import.log").read_text().count("--- dials.import.") == 2
    # knobs's file actions, in the record: the logs joined, the temporaries removed
    assert rec.footer["actions"][0] == {
        "action": "join",
        "paths": ["dials.import.1.log", "dials.import.2.log"],
        "into": "dials.import.log",
    }
    assert {"action": "remove", "paths": ["imported.1.expt"]} in rec.footer["actions"]
    # every step's arguments
    assert all(p["args"] and p["args"][0]["role"] == "input" for p in rec.plan)
    assert "1  h5/" in capsys.readouterr().out  # the Images key: a row per sweep
    for step in (["find_spots", "imported"], ["index", "strong", "--space-group", "P43"]):
        assert main(["--nproc", "4", *step]) == 0
    # one crystal's sweeps
    assert len(json.loads((tmp_path / "indexed.expt").read_text())["crystal"]) == 1
