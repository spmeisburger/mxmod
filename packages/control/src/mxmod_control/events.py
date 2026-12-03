"""A backend's events, as the runner sends them to the controller (protocol.py): results, the
data sets they're listed by, the front end's file actions, live lines and progress; and its hooks, guarded
so that one that raises is recorded (`summary_error`) and never fails the job. Only the runner's own
process sends: a backend's worker processes, forked from it, inherit the object, so every send
checks the process id. A backend may extend it."""

from __future__ import annotations

import dataclasses
import os
import time
import traceback
from collections.abc import Callable
from typing import Any

from mxmod_control.protocol import Action, Event, Experiments, Milestone, Progress, Result, Status


class Events:
    def __init__(self, channel):
        self.channel = channel
        self.pid = os.getpid()
        self.seq = 0
        self.errors: list[str] = []
        self.state: dict[str, Any] = {}  # what hooks keep between calls
        self.program = ""  # the program running: results are tagged with it

    # --- events --------------------------------------------------------------------------------
    def send(self, event: Event) -> None:
        if os.getpid() != self.pid or self.channel is None:
            return
        self.seq += 1
        try:
            self.channel.send(dataclasses.replace(event, seq=self.seq, time=time.time()))
        except Exception:
            self.channel = None  # the controller has gone; the backend carries on

    def result(self, data: dict, early: bool = False) -> None:
        self.send(Result(data=data, early=early, program=self.program))

    def action(
        self,
        action: str,
        paths: list[str] | None = None,
        into: str | None = None,
        how: str | None = None,
    ) -> None:
        """What the front end did to files around the backend, for the record's step."""
        self.send(
            Action(program=self.program, action=action, paths=list(paths or []), into=into, how=how)
        )

    def experiments(self, items: list[dict[str, Any]]) -> None:
        self.send(Experiments(items=items))

    def milestone(self, text: str, header: str | None = None, table: str | None = None) -> None:
        """A live line; a table's rows name their table and carry its header (printed once, before
        the first row)."""
        self.send(Milestone(text=text, header=header if table else None, table=table))

    def progress(self, text: str) -> None:
        self.send(Progress(text=text))

    def status(self, text: str) -> None:
        self.send(Status(text=text))

    # --- hooks -------------------------------------------------------------------------------------
    def guard(self, what: str, fn: Callable, *args, **kwargs):
        """Call a hook; record and swallow anything it raises."""
        if os.getpid() != self.pid:
            return None
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            self.errors.append(f"{what}: {type(e).__name__}: {e}")
            if os.environ.get("MXMOD_DEBUG"):
                traceback.print_exc()
            return None
