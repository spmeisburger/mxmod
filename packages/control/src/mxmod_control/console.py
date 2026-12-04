"""The controller's terminal output while a job runs.

Layout (stderr; the ▸ line before it and the summary after it go to stdout):

    ▸ dials.index imported.expt strong.refl  (+3 set by knobs)
      knobs  warning: overwriting indexed.expt, …          the front end's messages, tagged
      dials  Not enough reflections for fitting            the backend's stderr, tagged, dim

      d_min  lattice   …                                   live tables: a dim header, set off
       2.27  P 1       …                                   by blank lines
    ✓ dials.index  1:01                                    the status line, frozen at the end

- The runner's stdout and stderr are captured: stdout is the backend's log text and is discarded
  once read, keeping the last lines for the failure tail; stderr lines (warnings, tracebacks) are
  passed on as they come, tagged with the backend (their last lines kept too, to find the reason
  for a failure). With --echo both are passed on as they are, stdout to stdout and stderr to
  stderr, untagged and uncut: the backend unhidden (the runner never writes to the terminal
  itself; it has its own process group, controller._Interrupts).
- Milestones (live tables and lines) go to stderr always, terminal or not.
- The status line (the backend, the time so far, progress or the backend's latest status line) is drawn
  only on a terminal, redrawn in place, cleared before any other line; at the end it is replaced by
  a fixed line, ✓ (done), ! (done, with warnings) or ✗ (failed), printed terminal or not.
  MXMOD_STATUS=0 turns the live line off.
"""

from __future__ import annotations

import collections
import os
import re
import shutil
import threading
import time
from typing import IO, TextIO

from mxmod_control.style import WIDTH, styler

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
TAIL_LINES = 20
TAG_WIDTH = 5
ROLES = {"warning": "warning", "error": "error", "hint": "hint"}


class Console:
    def __init__(
        self,
        err: TextIO,
        backend: str,
        status: bool | None = None,
        echo: TextIO | None = None,
        *,
        name: str,
    ):
        self.err = err
        self.name = name  # the front end's: its messages' tag
        self.echo = echo  # --echo: the runner's stdout passed on to it as is (its stderr to err)
        self.backend = backend
        self.style = styler(err)
        self.lock = threading.Lock()
        # stdout's last lines
        self.tail: collections.deque[str] = collections.deque(maxlen=TAIL_LINES)
        self.err_tail: collections.deque[str] = collections.deque(maxlen=TAIL_LINES)  # stderr's
        self._buf = ""
        if status is None:
            status = _isatty(err) and os.environ.get("MXMOD_STATUS", "1") != "0"
        self.status_on = status
        self.progress = ""  # from the backend's progress events
        self.latest = ""  # the backend's latest status line (its status events)
        self.start = time.monotonic()
        self._drawn = False
        self._table: str | None = None  # the live table being printed, if any
        self._stop = threading.Event()
        self._ticker: threading.Thread | None = None
        self._readers: list[threading.Thread] = []

    @property
    def tag(self) -> str:
        """The backend's source tag: its family (dials for dials.index)."""
        return re.split(r"[. ]", self.backend)[0]

    # --- lines ---------------------------------------------------------------------------------
    def line(self, text: str, table: str | None = None) -> None:
        """A line on stderr, under the status line. Tables are set off by blank lines: one before a
        table's first line, one after its last (when a line from elsewhere follows)."""
        with self.lock:
            self._clear()
            if table != self._table:
                self.err.write("\n")
            self._table = table
            self.err.write(text if text.endswith("\n") else text + "\n")
            self.err.flush()
            self._draw()

    def message(self, source: str, text: str, kind: str | None = None) -> None:
        """A message, tagged with who says it: the front end, or the backend (dim). The front end's
        wrap at the standard width, under their text; the backend's lines are cut there with …
        (all of them are in its log, and its warnings and traceback in the job record)."""
        tag = self.style(
            f"{source:<{TAG_WIDTH}}", "front_end" if source == self.name else "backend"
        )
        room = WIDTH - 4 - TAG_WIDTH
        if kind:
            import textwrap

            lines = []
            # explicit line breaks stay; each part wraps
            for i, paragraph in enumerate(text.split("\n")):
                part = f"{kind}: {paragraph}" if i == 0 else paragraph.strip()
                lines += textwrap.wrap(
                    part, room, break_long_words=False, break_on_hyphens=False
                ) or ([f"{kind}:"] if i == 0 else [])
            lines[0] = lines[0].replace(f"{kind}:", self.style(kind + ":", ROLES.get(kind, "")), 1)
            self.line(f"  {tag}  {lines[0]}")
            for more in lines[1:]:
                self.line(" " * (4 + TAG_WIDTH) + more)
            return
        if len(text) > room:
            text = text[: room - 1] + "…"
        self.line(f"  {tag}  {self.style(text, 'dim') if source != self.name else text}")

    def milestone(self, text: str, header: str | None = None, table: str | None = None) -> None:
        """A live line from the backend's progress; a table's rows come with its header, printed
        before the first row, the table set off by blank lines."""
        if table is not None and table != self._table and header:
            self.line("  " + self.style(header, "dim"), table)
        self.line("  " + self.style(text, "live"), table)

    def write(self, text: str) -> None:
        """A stream's write, for the front end's messages written as `NAME: kind: text` (_say)."""
        self._buf += text
        if not self._buf.endswith("\n"):
            return  # a message is written whole (_say): wait for its end
        lines, self._buf = self._buf.rstrip("\n").split("\n"), ""
        while lines:
            first = lines.pop(0)
            m = re.match(rf"{re.escape(self.name)}: (\w+): (.*)", first, re.DOTALL)
            if not m:
                self.line(first)
                continue
            body = [m.group(2)]
            while lines and lines[0].startswith(" "):  # its continuation lines (indented)
                body.append(lines.pop(0))
            self.message(self.name, "\n".join(body), m.group(1))

    def flush(self) -> None:
        pass

    # --- the backend's output ------------------------------------------------------------------
    def capture(self, stdout: IO[bytes] | None, stderr: IO[bytes] | None) -> None:
        """Read the runner's pipes on threads: stdout kept as the tail, stderr passed on too."""
        for stream, passed_on in ((stdout, False), (stderr, True)):
            if stream is not None:
                t = threading.Thread(target=self._read, args=(stream, passed_on), daemon=True)
                t.start()
                self._readers.append(t)

    def _read(self, stream: IO[bytes], passed_on: bool) -> None:
        for raw in iter(stream.readline, b""):
            text = raw.decode(errors="replace").rstrip("\n")
            with self.lock:
                (self.err_tail if passed_on else self.tail).append(text)
                if self.echo is not None:
                    to = self.err if passed_on else self.echo
                    to.write(raw.decode(errors="replace"))
                    to.flush()
                    continue
            if passed_on:
                # the runner's own messages (e.g. no usable input)
                if text.startswith(f"{self.name}: "):
                    self.write(text + "\n")
                else:
                    self.message(self.tag, text)
        stream.close()

    def join(self) -> None:
        for t in self._readers:
            t.join()

    # --- the status line -----------------------------------------------------------------------
    def start_status(self) -> None:
        self.start = time.monotonic()
        if self.status_on and self._ticker is None:
            self._ticker = threading.Thread(target=self._tick, daemon=True)
            self._ticker.start()

    def _tick(self) -> None:
        while not self._stop.wait(0.2):
            with self.lock:
                self._clear()
                self._draw()

    def pause(self) -> None:
        """Stop drawing the status line (it can start again, for a fused command's next program)."""
        self._stop.set()
        if self._ticker:
            self._ticker.join()
        self._ticker, self._stop = None, threading.Event()
        with self.lock:
            self._clear()

    def stop(self) -> None:
        self.pause()
        self.status_on = False

    def finish(self, outcome: str, elapsed: float, note: str = "") -> None:
        """Replace the status line with a fixed one for the program that ended: ✓ done, ! done with
        warnings, ✗ failed."""
        self.pause()
        icon, role = {"ok": ("✓", "ok"), "warnings": ("!", "warning"), "failed": ("✗", "error")}[
            outcome
        ]
        text = (
            f"{self.style(icon, role)} {self.style(self.backend, 'command')}  {duration(elapsed)}"
        )
        self.line(text + (f"  {note}" if note else ""))

    def _draw(self) -> None:
        if not (self.status_on and self._ticker):
            return
        spin = SPINNER[int(time.monotonic() * 5) % len(SPINNER)]
        head = f"{spin} {self.backend}  {_clock(time.monotonic() - self.start)}  "
        tail = self.progress or self.latest
        # one terminal line at most, or the redraw leaves fragments: the terminal's width or the
        # standard width, whichever is smaller
        width = max(min(shutil.get_terminal_size((80, 24)).columns, WIDTH) - 1, 10)
        if len(head) + len(tail) > width:
            tail = tail[: max(width - len(head) - 1, 0)] + "…"
        # progress events (image 675/1800) as they are; the backend's own status line dim (low information)
        self.err.write(head + (tail if self.progress else self.style(tail, "dim")))
        self.err.flush()
        self._drawn = True

    def _clear(self) -> None:
        if self._drawn:
            self.err.write("\r\x1b[2K")
            self._drawn = False


def _clock(seconds: float) -> str:
    s = int(seconds)
    return (
        f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"
    )


def duration(seconds: float) -> str:
    """A finished job's time, as the digest gives it: 5 s, 1:01, 1:02:03."""
    s = round(seconds)
    if s < 60:
        return f"{s} s"
    return _clock(s)


def _isatty(stream) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False
