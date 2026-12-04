"""Results and live events from a running DIALS program.

The runner applies these after "go", with the other patches, before the DIALS program is imported:
- the log patch: DIALS's console handler (stdout) keeps records below WARNING; those at WARNING and
  above go to stderr instead, so they're seen while the log's text is captured. The log file is
  left alone.
- the log tap: a handler on DIALS's loggers that sees each record as it's logged, for progress and
  for the few values DIALS logs but doesn't keep; and DIALS's warnings, for the record.
- interception: a program module's `capture(c, job)` wraps the DIALS functions that compute or hold
  its results (c.wrap), and sends them as result events; `finish(c, job)` after the run.

Nothing here may fail a job: a hook that raises is recorded (`summary_error`) and DIALS carries on.
Only the runner process sends: DIALS's worker processes are forked from it and inherit the handlers
and wrappers, so every send checks the process id.
"""

from __future__ import annotations

import importlib
import logging
import os
import re
import sys
import types
from collections.abc import Callable
from typing import Any

from mxmod_control.events import Events
from mxmod_control.protocol import BackendWarning

# the status line: DIALS's log lines saying what it's doing start with a capitalised -ing word
# (Configuring refiner, Saving …, Performing …); the rest is tables, captions and statistics
STATUS_LINE = re.compile(r"^[A-Z][a-z]+ing\b")

TAPPED_LOGGERS = ("dials", "dxtbx")


class Capture(Events):
    """The DIALS backend's events, with its interception: functions wrapped (wrap), the objects
    DIALS saves kept (keep_saved), its log records tapped (tap)."""

    def __init__(self, channel):
        super().__init__(channel)
        self.taps: list[tuple[re.Pattern, Callable]] = []

    def experiments_of(self, data: dict, where: str) -> None:
        """Send the experiments of an experiment list's JSON (its relative image paths relative to
        `where`)."""
        from knobs.experiments import experiment_entries

        self.experiments(experiment_entries(data, os.path.abspath(where), os.getcwd()))

    def wrap(self, module: str, attr: str, after: Callable) -> None:
        """Wrap module.attr (a function, or Class.method as "Class.method"): call the original,
        then after(result, *args, **kwargs); return the original's result."""
        owner = importlib.import_module(module)
        *path, name = attr.split(".")
        for part in path:
            owner = getattr(owner, part)
        original = getattr(owner, name)

        def wrapper(*args, **kwargs):
            result = original(*args, **kwargs)
            self.guard(f"{module}.{attr}", after, result, *args, **kwargs)
            return result

        # The wrapper runs in the wrapped function's module, as far as a stack walk can tell: dxtbx's
        # as_json names the first caller outside dxtbx.model in the .expt's history, which would
        # otherwise be this module (knobs.backends.dials.capture) rather than the DIALS program.
        if hasattr(original, "__globals__"):
            wrapper = types.FunctionType(
                wrapper.__code__,
                original.__globals__,
                wrapper.__name__,
                wrapper.__defaults__,
                wrapper.__closure__,
            )
        setattr(wrapper, "__wrapped__", original)  # noqa: B010 (mypy: functions have no such attribute)
        setattr(owner, name, wrapper)

    def keep_saved(self) -> None:
        """Keep the experiment lists and reflection tables DIALS saves, by file name, in
        self.saved: every output in memory at the moment it's written, at no reading cost."""
        if hasattr(self, "saved"):  # already kept (a fused command's earlier program)
            return
        self.saved: dict[str, Any] = {}

        def saved(result, obj, filename, *args, **kwargs):
            self.saved[str(filename)] = obj

        self.wrap("dxtbx.model", "ExperimentList.as_file", saved)
        self.wrap("dials.array_family.flex", "reflection_table.as_file", saved)

    def saved_as(self, suffix: str):
        """The last object saved to a file ending in suffix (".expt", ".refl"), or None."""
        found = [o for name, o in getattr(self, "saved", {}).items() if name.endswith(suffix)]
        return found[-1] if found else None

    def tap(self, pattern: str, fn: Callable[[re.Match, logging.LogRecord], None]) -> None:
        """Call fn(match, record) for each DIALS log record whose message matches pattern."""
        self.taps.append((re.compile(pattern), fn))


class _Tap(logging.Handler):
    def __init__(self, capture: Capture):
        super().__init__(logging.DEBUG)
        self.capture = capture

    def emit(self, record: logging.LogRecord) -> None:
        c = self.capture
        if os.getpid() != c.pid:
            return
        try:
            message = record.getMessage()
        except Exception:
            return
        if record.levelno >= logging.WARNING:
            c.send(BackendWarning(text=message.strip()))
        elif record.levelno == logging.INFO and STATUS_LINE.match(message):
            c.status(message.split("\n", 1)[0].strip())
        for pattern, fn in c.taps:
            if m := pattern.search(message):
                c.guard(f"tap {pattern.pattern!r}", fn, m, record)


class _Below(logging.Filter):
    def __init__(self, level: int):
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno < self.level


def reset_logging() -> None:
    """Before a fused command's next program: close the handlers the last one's log.config added,
    so the next writes only to its own log."""
    for name in (*TAPPED_LOGGERS, "xfel", "py.warnings"):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass


def patch_log(capture: Capture) -> None:
    """After dials.util.log.config, split the console handler at WARNING (stdout below, stderr from
    WARNING up) and add the tap."""
    from dials.util import log

    original = log.config

    def config(*args, **kwargs):
        result = original(*args, **kwargs)
        capture.guard("log patch", _split_and_tap, capture)
        return result

    log.config = config


def _split_and_tap(capture: Capture) -> None:
    loggers = [logging.getLogger(n) for n in (*TAPPED_LOGGERS, "xfel", "py.warnings")]
    console = next(
        (
            h
            for h in logging.getLogger("dials").handlers
            if type(h) is logging.StreamHandler and h.stream is sys.stdout
        ),
        None,
    )
    if console is not None:
        console.addFilter(_Below(logging.WARNING))
        to_stderr = logging.StreamHandler(sys.stderr)
        to_stderr.setLevel(max(console.level, logging.WARNING))
        to_stderr.setFormatter(console.formatter)
        for logger in loggers:
            if console in logger.handlers:
                logger.addHandler(to_stderr)
    tap = _Tap(capture)
    for name in TAPPED_LOGGERS:
        logging.getLogger(name).addHandler(tap)
