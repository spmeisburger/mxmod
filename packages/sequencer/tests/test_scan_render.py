"""Finding records, and `status` and `graph` as text."""

import json
from datetime import UTC, datetime

from click.testing import CliRunner

from mxmod_sequencer import render
from mxmod_sequencer.cli import main
from mxmod_sequencer.scan import scan

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def test_scan_keeps_records_only(project):
    project.job("a", writes=["x"])
    (project.root / "other.jsonl").write_text('{"kind": "event"}\n')
    (project.root / "old.jsonl").write_text(
        json.dumps({"kind": "header", "format": "knobs/9"}) + "\n"
    )
    (project.root / ".hidden").mkdir()
    project.job("h", writes=["y"], where=".hidden")
    records, notes = scan(project.root)
    assert [p.name for p, _ in records] == ["toy.a.jsonl"]
    assert len(notes) == 1 and "another layout (knobs/9)" in notes[0]


def test_a_torn_last_line_reads_as_no_end(project):
    path = project.job("a", writes=["x"])
    text = path.read_text().splitlines()
    path.write_text(text[0] + "\n" + text[1][:20])
    records, _ = scan(project.root)
    assert records[0][1].footer is None and records[0][1].torn


def test_series():
    paths = [f"data/img_{i:05d}.cbf" for i in range(1, 51)] + [
        "data/x_master.h5",
        "data/x_data_000001.h5",
        "data/x_data_000002.h5",
        "ref.pdb",
    ]
    assert render.series(paths) == [
        ("data/img_#####.cbf", 50),
        ("data/x_master.h5", 1),
        ("data/x_data_######.h5", 2),
        ("ref.pdb", 1),
    ]


def test_status(project):
    project.write("img_001.cbf")
    project.write("img_002.cbf")
    project.job("a", reads=["img_001.cbf", "img_002.cbf"], writes=["x"])
    project.job("b", reads=["x"], writes=["y"])
    project.job("c", reads=["y"], writes=["z"])
    project.job("f", reads=["x"], writes=["q"], status="failed")
    project.write("x", "edited\n")
    lines = render.status(project.index(), now=NOW)
    assert lines[0] == f"{project.root}: 4 jobs: 3 ok, 1 failed"
    body = [" ".join(line.split()) for line in lines[1:]]
    end = render.when(project.index().jobs[-1].end, NOW)
    assert body == [
        f"failed toy.f f went wrong ({end})",
        "stale toy.b x modified since read",
        "stale toy.c upstream stale: toy.b",
        "modified ./ 1 file: x (written by toy.a, changed since)",
        "external 2 files: img_###.cbf (2 files)",
    ]


def test_status_caps_each_kind(project):
    for i in range(12):
        project.job(f"f{i}", writes=[f"x{i}"], status="failed")
    index = project.index()
    capped, every = render.status(index, now=NOW), render.status(index, now=NOW, every=True)
    assert len([x for x in capped if x.startswith("failed")]) == render.LISTED
    assert capped[-1].split() == ["…", "2", "more", "failed", "(--all)"]
    assert len([x for x in every if x.startswith("failed")]) == 12


def test_status_with_only_the_records_kept(project):
    project.job("a", writes=["x", "x.log"])
    (project.root / "x").unlink()
    (project.root / "x.log").unlink()
    lines = render.status(project.index(), now=NOW)
    assert lines[1].split() == [
        "not",
        "kept",
        "2",
        "outputs",
        "of",
        "1",
        "job",
        "(only",
        "the",
        "records",
        "are",
        "here)",
    ]


def test_cli(project, monkeypatch):
    project.job("a", writes=["x"])
    monkeypatch.chdir(project.root)
    runner = CliRunner()
    result = runner.invoke(main, ["status"])
    assert result.exit_code == 0 and "1 job: 1 ok" in result.output
    result = runner.invoke(main, ["graph", "--to", "x"])
    assert result.exit_code == 0 and result.output == "•  .  a  ok\n"
    result = runner.invoke(main, ["graph", "--to", "nothing"])
    assert result.exit_code == 1 and "nothing: no job here wrote it" in result.output
    result = runner.invoke(main, ["graph", "--from", "x"])
    assert result.exit_code == 1 and "x: no job here read it" in result.output


def test_graph_runs_and_parts(project):
    """Two crystals, each a run to integrate and one to merge, joined; a separate test after them,
    in one table."""
    for x in ("c1", "c2"):
        project.job("import", writes=["imported"], where=x)
        project.job("index", reads=["imported"], writes=["indexed"], where=x)
        project.job("integrate", reads=["indexed"], writes=["integrated"], where=x)
        project.job("merge", reads=["integrated"], writes=["merged"], where=x)
    project.job(
        "symmetry", reads=["../c1/integrated", "../c2/integrated"], writes=["sym"], where="joint"
    )
    project.job("scale", reads=["sym"], writes=["scaled"], where="joint")
    project.job("test", writes=["t"], record="p_toy.test.jsonl", status="failed", where="other")
    assert render.graph(project.index()) == [
        "•          c1     import → index → integrate  ok",
        "├─•        c1     merge  ok",
        "│   •      c2     import → index → integrate  ok",
        "│   ├─•    c2     merge  ok",
        "└───┴───•  joint  symmetry → scale  ok",
        "•          other  p_test  failed at p_test",
    ]


def test_graph_runs_end_at_a_directory_and_their_state(project):
    project.job("a", writes=["x"])
    project.job("b", reads=["../x"], writes=["y"], where="sub")
    project.write("x", "edited\n")
    assert render.graph(project.index()) == [
        "•    .    a  ok",
        "└─•  sub  b  stale at b: x modified since read",
    ]


def test_graph_cli(project, monkeypatch):
    project.job("a", writes=["x"])
    project.job("b", reads=["x"], writes=["y"])
    monkeypatch.chdir(project.root)
    result = CliRunner().invoke(main, ["graph"])
    assert result.exit_code == 0 and result.output == "•  .  a → b  ok\n"


def test_graph_files_no_job_here_wrote(project):
    """Images in a directory of their own: a row; a file beside the job: named after its step;
    outputs of jobs elsewhere: a row each directory, from wherever the scan began."""
    project.write("c1/data/img_001.cbf")
    project.write("c1/data/img_002.cbf")
    project.write("c1/reference.pdb")
    project.job(
        "import", reads=["data/img_001.cbf", "data/img_002.cbf"], writes=["imp"], where="c1"
    )
    project.job("symmetry", reads=["imp", "reference.pdb"], writes=["sym"], where="c1")
    project.job("scale", reads=["../c1/sym"], writes=["scaled"], where="joint")
    assert render.graph(project.index()) == [
        "○      c1/data  img_###.cbf (2 files)",
        "└─•    c1       import → symmetry [reference.pdb]  ok",
        "  └─•  joint    scale  ok",
    ]
    assert render.graph(project.index(project.root / "joint")) == [
        "○    ../c1  sym",
        "└─•  .      scale  ok",
    ]


def test_graph_runs_reading_one_directory_are_one_part(project):
    project.write("data/x.img")
    project.job("a", reads=["../data/x.img"], writes=["y"], where="a")
    project.job("b", reads=["../data/x.img"], writes=["z"], where="b")
    assert render.graph(project.index()) == [
        "○      data  x.img",
        "├─•    a     a  ok",
        "└───•  b     b  ok",
    ]


def test_paths_shown_from_the_root_unless_far(project):
    index = project.index()
    root = project.root
    assert index.show(str(root / "a" / "x")) == "a/x"
    assert index.show(str(root.parent / "x")) == "../x"
    far = str(root.parent.parent.parent / "x")
    assert index.show(far) == far


def test_graph_a_version_no_record_wrote(project):
    """b read the x a wrote; a was rerun since: no record here wrote the x b read."""
    project.job("a", writes=["x"])
    project.job("b", reads=["x"], writes=["y"])
    project.job("a", writes=["x"])
    assert render.graph(project.index()) == [
        "•    .  b [x]  stale at b: x rewritten since read (toy.a)",
        "  •  .  a  ok",
    ]


def crystals(project):
    """Two crystals, each import → integrate → merge of its own; a joint merge of both."""
    for x in ("c1", "c2"):
        project.write(f"{x}/data/img_001.cbf")
        project.job("import", reads=["data/img_001.cbf"], writes=["imp"], where=x)
        project.job("integrate", reads=["imp"], writes=["int"], where=x)
        project.job("merge", reads=["int"], writes=["merged"], where=x)
    project.job("merge", reads=["../c1/int", "../c2/int"], writes=["merged"], where="joint")
    return project.index()


def test_graph_to(project):
    index = crystals(project)
    assert render.graph(index, to=str(project.root / "c1" / "merged")) == [
        "○    c1/data  img_001.cbf",
        "└─•  c1       import → integrate → merge  ok",
    ]
    assert render.graph(index, to=str(project.root / "joint" / "toy.merge.jsonl")) == [
        "○        c1/data  img_001.cbf",
        "└─•      c1       import → integrate  ok",
        "○ │      c2/data  img_001.cbf",
        "└─│─•    c2       import → integrate  ok",
        "  └─┴─•  joint    merge  ok",
    ]


def test_graph_from(project):
    """The readers of a file, the file a row of its own; the other inputs of what's drawn too."""
    index = crystals(project)
    assert render.graph(index, start=str(project.root / "c1" / "int")) == [
        "○        c1     int",
        "├─•      c1     merge  ok",
        "│   ○    c2     int",
        "└───┴─•  joint  merge  ok",
    ]


def test_graph_from_to(project):
    index = crystals(project)
    root = project.root
    assert render.graph(
        index, start=str(root / "c1" / "toy.import.jsonl"), to=str(root / "joint" / "merged")
    ) == [
        "○      c1/data  img_001.cbf",
        "└─•    c1       import → integrate  ok",
        "○ │    c2       int",
        "└─┴─•  joint    merge  ok",
    ]
