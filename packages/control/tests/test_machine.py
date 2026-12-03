"""The machine a job runs on (machine.py): its line, the limits a cgroup sets, and the env tool."""

import io

from toy import TOY

from mxmod_control import env, machine


def test_machine_line():
    """The machine as mxi's log header says it."""
    m = {
        "host": "node1",
        "os": "Linux",
        "arch": "x86_64",
        "cpu": "AMD EPYC 7413 24-Core Processor",
        "cores": 96,
        "memory": 503 * 2**30,
    }
    assert (
        machine.line(m) == "node1: Linux x86_64, AMD EPYC 7413 24-Core Processor, 96 cores, 503 GB"
    )
    assert machine.line({**m, "cpu": None, "memory": None}) == "node1: Linux x86_64, 96 cores"
    here = machine.detect()
    assert here["cores"] >= 1 and here["os"] and here["host"]


def test_env_shows_the_machine_the_front_end_and_its_backends():
    out = io.StringIO()
    assert env.run(out, TOY) == 0
    text = out.getvalue()
    assert text.startswith(
        "Machine\n  " + machine.line(machine.detect()) + "\n\ntoy\n  Version:   ?\n"
    )
    assert "Record:    mxmod-job/1, toy-results/1 (writes and reads; toy.<command>.jsonl)" in text
    assert text.endswith("fake (the backend)\n  Version:  1.0\n")


def _cgroup(tmp_path, proc_line, files):
    root = tmp_path / "cgroup"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text + "\n")
    root.mkdir(exist_ok=True)
    proc = tmp_path / "proc_self_cgroup"
    proc.write_text(proc_line + "\n")
    return root, proc


def test_cgroup_limits(tmp_path):
    """A container's (docker --cpus 4 --memory 16g: cgroup v2 at the namespace's root), a batch
    job's (deeper in the hierarchy, the tightest of it and its parents), v1's, and none."""
    root, proc = _cgroup(
        tmp_path / "docker", "0::/", {"cpu.max": "400000 100000", "memory.max": str(16 * 2**30)}
    )
    assert machine.cgroup_limits(root, proc) == {"cpus": 4.0, "memory": 16 * 2**30}
    # a fractional quota rounded up
    assert machine.cores({"cpus": 2.5}) == min(3, machine.cores({}))
    root, proc = _cgroup(tmp_path / "slurm", "0::/system.slice/slurm/job_7/step_0", {
        "system.slice/memory.max": "max", "system.slice/slurm/job_7/memory.max": str(8 * 2**30),
        "system.slice/slurm/job_7/cpu.max": "max 100000", "system.slice/slurm/job_7/step_0/memory.max": "max",
    })  # fmt: skip
    assert machine.cgroup_limits(root, proc) == {"memory": 8 * 2**30}
    root, proc = _cgroup(tmp_path / "v1", "4:memory:/docker/abc", {
        "cpu/cpu.cfs_quota_us": "200000", "cpu/cpu.cfs_period_us": "100000", "memory/memory.limit_in_bytes": str(2**30),
    })  # fmt: skip
    assert machine.cgroup_limits(root, proc) == {"cpus": 2.0, "memory": 2**30}
    root, proc = _cgroup(tmp_path / "none", "0::/", {"cpu.max": "max 100000", "memory.max": "max"})
    assert machine.cgroup_limits(root, proc) == {}
    # macOS: no cgroups
    assert machine.cgroup_limits(tmp_path / "absent", tmp_path / "absent_proc") == {}
    m = {
        "host": "c1",
        "os": "Linux",
        "arch": "x86_64",
        "cpu": None,
        "cores": 4,
        "memory": 16 * 2**30,
        "limited": ["cpus", "memory"],
    }
    assert machine.line(m) == "c1: Linux x86_64, 4 cores, 16 GB (cgroup limits)"
