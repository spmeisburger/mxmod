"""A stand-in for a front end's runner, driven by the FAKE_RUNNER environment variable (JSON). It
speaks only control's protocol; the fixture that configures it names the front end's record.

Keys (all optional but record):
    record    the job record's name (the front end's: toy.fake.jsonl), for dump and peek
    program   the program it runs (default fake.run; its family, fake, the backend's tag)
    outputs   base names it plans (prefix and outdir applied as the controller does)
    write     base names it writes on go (default: all outputs)
    content   base name -> file content (default "written")
    extra     paths (relative to cwd) it also writes, unplanned
    rc        its exit status (default 0)
    errors    report errors
    warnings  report warnings
    done_warnings  the front end's warnings it sends in done
    die       stop before reporting
    dump      a path: write the job and the sidecar's status at go time there
    stdout    lines it prints on stdout after go (the backend's log text)
    stderr    lines it prints on stderr after go
    events    event messages it sends after go ({"type": …, …}; seq added; "write_first": files
              it writes before sending that event)
    peek      a path: after the events, wait a moment, then write the sidecar as it is there
    raw       a line it sends in place of its report (a malformed message)
    error     the error it reports in done (and traceback, hint)
    kill      a signal number: it kills itself with it after go (no done)
    programs  every program the job runs, as the report lists them (backend, argv, inputs, outputs,
              shown, set_by_front_end); default one, `program`
    sleep     seconds it sleeps after the events (a job running, to interrupt)
    on_sigint "exit" (default: ends the job interrupted, as the executor does) or "ignore" (a hung
              program, which only SIGTERM or SIGKILL ends)
    child     a path: it starts a child process (a DIALS worker) that ignores SIGINT and writes its
              pid there

As the executor (control.executor), it starts the first program at go, ends the one running when the
events start another (unless they end it), and ends the last before done.
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from mxmod_control.outputs import place
from mxmod_control.protocol import (
    EVENT_TYPES,
    Channel,
    Done,
    Go,
    ProgramEvent,
    ProgramPlan,
    Report,
    Setting,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fd", type=int, required=True)
    fd = parser.parse_args().fd
    config = json.loads(os.environ["FAKE_RUNNER"])
    program = config.get("program", "fake.run")
    channel = Channel.from_fd(fd)
    job = channel.recv()
    if config.get("die"):
        return 3
    opts = job.options
    if "raw" in config:
        channel._file.write(config["raw"].encode() + b"\n")
        channel._file.flush()
        channel.recv()  # until the controller goes
        return 2
    planned = [
        place(o, opts.prefix, opts.outdir) for o in config.get("outputs", ["fake.out", "fake.log"])
    ]
    channel.send(
        Report(
            params=[Setting("x", "1", "default")],
            outputs=planned,
            inputs=job.reads,
            versions={"fake": "1.0"},
            patches=["print_help"],
            warnings=config.get("warnings", []),
            errors=config.get("errors", []),
            programs=[ProgramPlan(**{"inputs": [], **p}) for p in config["programs"]]
            if "programs" in config
            else [
                ProgramPlan(program, [program, *job.reads, "x=1"], job.reads, planned, job.reads, 1)
            ],
        )
    )
    if config.get("errors"):
        return 2
    reply = channel.recv()
    if not isinstance(reply, Go):
        return 0
    if "dump" in config:
        sidecar = place(config["record"], opts.prefix, opts.outdir)
        from mxmod_control.sidecar import read

        status = read(Path(sidecar)).status
        with open(config["dump"], "w") as f:
            json.dump({"job": job.as_dict(), "sidecar_status_at_go": status}, f)
    names = [p["backend"] for p in config["programs"]] if "programs" in config else [program]
    current = [names[0]]
    began = [time.monotonic()]

    def send(event):
        channel.send(event)
        if isinstance(event, ProgramEvent) and event.phase == "start":
            channel.recv()  # shown

    def end(rc=0):
        if current[0] is not None:
            send(
                ProgramEvent(
                    phase="end",
                    program=current[0],
                    exit_code=rc,
                    wall=round(time.monotonic() - began[0], 2),
                )
            )
            current[0] = None

    if config.get("on_sigint", "exit") == "exit":

        def interrupted(signum, frame):
            end(130)
            send(Done(error="interrupted"))
            os._exit(130)

        signal.signal(signal.SIGINT, interrupted)
    else:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    if "child" in config:
        child = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(60)",
            ]
        )
        with open(config["child"], "w") as f:
            f.write(str(child.pid))
    send(ProgramEvent(phase="start", program=names[0]))
    for text in config.get("stdout", []):
        print(text, flush=True)
    for text in config.get("stderr", []):
        print(text, file=sys.stderr, flush=True)
    for seq, event in enumerate(config.get("events", []), 1):
        for path in event.pop("write_first", []):
            with open(place(path, opts.prefix, opts.outdir), "w") as f:
                f.write(f"written before event {seq}\n")
        kind = event.pop("type")
        if kind == "result":
            event.setdefault("program", "")  # credited to no program unless the test names one
        if kind == "program" and event["phase"] == "start":
            end()
            current[0], began[0] = event["program"], time.monotonic()
        if kind == "program" and event["phase"] == "end":
            current[0] = None
        send(EVENT_TYPES[kind](seq=seq, **event))
    time.sleep(config.get("sleep", 0))
    if "peek" in config:
        time.sleep(0.5)
        sidecar = place(config["record"], opts.prefix, opts.outdir)
        with open(sidecar) as f, open(config["peek"], "w") as g:
            g.write(f.read())
    if "kill" in config:
        sys.stdout.flush()
        os.kill(os.getpid(), config["kill"])
    write = config.get("write")
    content = config.get("content", {})
    for base in config.get("outputs", ["fake.out", "fake.log"]) if write is None else write:
        with open(place(base, opts.prefix, opts.outdir), "w") as f:
            f.write(content.get(base, "written\n"))
    for path in config.get("extra", []):
        with open(path, "w") as f:
            f.write("extra\n")
    end(config.get("rc", 0))
    channel.send(
        Done(
            **{k: config[k] for k in ("error", "traceback", "hint") if k in config}
            | {"warnings": config.get("done_warnings", [])}
        )
    )
    return config.get("rc", 0)


if __name__ == "__main__":
    sys.exit(main())
