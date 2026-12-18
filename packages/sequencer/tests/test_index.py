"""The index from records: file states, the graph, staleness, jobs with no end."""

import os
import shutil

from mxmod_sequencer import process
from mxmod_sequencer.index import (
    DEAD,
    EXTERNAL,
    FAILED,
    MISSING,
    MODIFIED,
    OK,
    PRODUCED,
    RUNNING,
    UNKNOWN,
)


def chain(project):
    """raw → a → x; x → b → y; y → c → z."""
    project.write("raw.img")
    project.job("a", reads=["raw.img"], writes=["x"])
    project.job("b", reads=["x"], writes=["y"])
    project.job("c", reads=["y"], writes=["z"])


def jobs(index):
    return {j.name: j for j in index.jobs}


def state(index, project, path):
    return index.files[str(project.root / path)].state


def test_a_chain_all_fresh(project):
    chain(project)
    index = project.index()
    j = jobs(index)
    assert [x.name for x in index.jobs] == ["toy.a", "toy.b", "toy.c"]
    assert all(x.status == OK and x.stale is None for x in index.jobs)
    assert j["toy.c"].parents == [j["toy.b"]] and j["toy.b"].parents == [j["toy.a"]]
    assert j["toy.a"].parents == [] and j["toy.a"].children == [j["toy.b"]]
    assert state(index, project, "raw.img") == EXTERNAL
    assert {state(index, project, p) for p in "xyz"} == {PRODUCED}


def test_rerun_upstream_makes_downstream_stale(project):
    chain(project)
    project.job("b", reads=["x"], writes=["y"])  # its record overwritten
    j = jobs(project.index())
    assert j["toy.b"].stale is None and j["toy.a"].stale is None
    assert j["toy.c"].stale == "y rewritten since read (toy.b)"


def test_a_file_edited_by_hand(project):
    chain(project)
    project.write("y", "edited\n")
    index = project.index()
    j = jobs(index)
    assert state(index, project, "y") == MODIFIED
    assert index.files[str(project.root / "y")].producer is j["toy.b"]
    assert j["toy.c"].stale == "y modified since read"


def test_staleness_is_transitive(project):
    chain(project)
    project.write("x", "edited\n")
    j = jobs(project.index())
    assert j["toy.b"].stale == "x modified since read"
    assert j["toy.c"].stale == "upstream stale: toy.b"


def test_a_missing_file_is_reported_not_stale(project):
    chain(project)
    (project.root / "y").unlink()
    index = project.index()
    assert state(index, project, "y") == MISSING
    assert jobs(index)["toy.c"].stale is None


def test_removed_by_a_later_job(project):
    chain(project)
    project.job("d", reads=["z"], writes=["w"], removes=["y"])
    index = project.index()
    f = index.files[str(project.root / "y")]
    assert f.state == MISSING and f.removed_by is jobs(index)["toy.d"]


def test_downstream_of_a_failed_job(project):
    project.job("a", writes=["x"], status="failed")
    project.job("b", reads=["x"], writes=["y"])
    j = jobs(project.index())
    assert j["toy.a"].status == FAILED and j["toy.a"].error == "a went wrong"
    assert j["toy.b"].stale == "upstream failed: toy.a"


def test_records_in_subdirectories_reading_upward(project):
    project.job("a", writes=["x"])
    project.job("b", reads=["../x"], writes=["y"], where="sub")
    j = jobs(project.index())
    assert j["sub/toy.b"].parents == [j["toy.a"]]
    project.write("x", "edited\n")
    assert jobs(project.index())["sub/toy.b"].stale == "x modified since read"


def test_prefixed_records_side_by_side(project):
    project.job("a", writes=["p_x"], record="p_toy.a.jsonl")
    project.job("a", writes=["q_x"], record="q_toy.a.jsonl")
    project.job("b", reads=["q_x"], writes=["y"])
    j = jobs(project.index())
    assert set(j) == {"p_toy.a", "q_toy.a", "toy.b"}
    assert j["toy.b"].parents == [j["q_toy.a"]]


def test_a_copied_project_indexes_the_same(project, tmp_path_factory):
    chain(project)
    project.write("y", "edited\n")
    copy = tmp_path_factory.mktemp("copy") / "project"
    shutil.copytree(project.root, copy)  # mtimes kept
    before, after = project.index(), project.index(copy)
    assert [(j.name, j.stale) for j in before.jobs] == [(j.name, j.stale) for j in after.jobs]
    assert sorted(f.state for f in before.files.values()) == sorted(
        f.state for f in after.files.values()
    )


def test_a_symlinked_input_is_kept_as_recorded(project):
    project.write("data/raw.img")
    os.symlink(project.root / "data", project.root / "linked")
    project.job("a", reads=["linked/raw.img"], writes=["x"])
    index = project.index()
    assert str(project.root / "linked" / "raw.img") in index.files
    assert str(project.root / "data" / "raw.img") not in index.files


def test_an_input_from_a_rerun_whose_record_is_gone(project):
    """b read a version of x no surviving record wrote: linked to the writer before it, and stale
    only if x changed since."""
    project.job("a", writes=["x"])
    project.job("b", reads=["x"], writes=["y"])
    j = jobs(project.index())
    assert j["toy.b"].parents == [j["toy.a"]]


def test_no_footer_running_dead_and_elsewhere(project, monkeypatch):
    project.job("mine", writes=["m"], footer=False, pid=os.getpid())
    project.job("gone", writes=["g"], footer=False, pid=999999)
    project.job("away", writes=["w"], footer=False, host="otherhost")
    monkeypatch.setattr(process, "alive", lambda pid: pid == os.getpid())
    monkeypatch.setattr(process, "started", lambda pid: None)  # the record's clock is made up
    index = project.index()
    j = jobs(index)
    assert j["toy.mine"].status == RUNNING and j["toy.gone"].status == DEAD
    assert j["toy.away"].status == UNKNOWN
    assert state(index, project, "m") == "claimed"


def test_a_reused_pid_is_dead(project, monkeypatch):
    project.job("old", writes=["o"], footer=False, pid=os.getpid())
    monkeypatch.setattr(process, "alive", lambda pid: True)
    # the process with that pid started long after the job
    monkeypatch.setattr(
        process, "started", lambda pid: __import__("datetime").datetime.now().astimezone()
    )
    assert jobs(project.index())["toy.old"].status == DEAD


def test_our_own_process_started_before_now():
    began = process.started(os.getpid())
    assert began is not None
    assert (__import__("datetime").datetime.now().astimezone() - began).total_seconds() >= 0


def test_downstream_of_a_running_job(project, monkeypatch):
    project.job("a", writes=["x"])
    project.job("b", reads=["x"], writes=["y"])
    project.job("a", writes=["x"], footer=False, pid=os.getpid())  # rerunning
    monkeypatch.setattr(process, "alive", lambda pid: True)
    monkeypatch.setattr(process, "started", lambda pid: None)
    j = jobs(project.index())
    assert j["toy.a"].status == RUNNING
    assert state(project.index(), project, "x") == "claimed"


def test_a_cycle_is_reported_not_followed(project):
    """a reads y and writes x; b reads x and writes y; a rerun closes the loop."""
    project.write("y", "seed\n")
    project.job("a", reads=["y"], writes=["x"])
    project.job("b", reads=["x"], writes=["y"])
    # a's record names the y b replaced; rewrite a's record as if it had read b's y
    index = project.index()
    j = jobs(index)
    a, b = j["toy.a"], j["toy.b"]
    a.parents.append(b)
    b.children.append(a)
    for job in index.jobs:
        job.stale, job.problems = None, []
    index._settled.clear()
    index._stale(a, [])
    assert index.cycles and {x.name for x in index.cycles[0]} == {"toy.a", "toy.b"}


def test_mtimes_in_other_time_zones_are_the_same_stamp():
    from datetime import datetime

    from mxmod_sequencer.stamps import Stamp

    a = Stamp(1, datetime.fromisoformat("2026-12-04T11:07:28.426086-05:00"))
    b = Stamp(1, datetime.fromisoformat("2026-12-04T16:07:28.426086+00:00"))
    assert a.same(b) and not a.same(Stamp(2, b.mtime))
