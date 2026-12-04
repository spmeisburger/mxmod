"""`summary`: the digest of finished jobs, rendered from their records.

    <front end> summary [RECORD | DIRECTORY]...

Each job record (`[PREFIX_]<front end>.<command>.jsonl`) is rendered as the job printed it: the
command line, then the summary between rules (with plots), from the same code; a failed or
unfinished job shows its status and reason. A directory stands for the records in it, in the order
the jobs started; none given, the current directory. Reads only; for iterating on the digest's look
without rerunning jobs, and for looking back at a directory's jobs.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TextIO

from mxmod_control import digest, sidecar
from mxmod_control.frontend import FrontEnd
from mxmod_control.style import plot_colour, styler


def is_record(name: str, front: FrontEnd) -> bool:
    """A front end's record by its name: [PREFIX_]<front end>.<command>.jsonl."""
    return bool(re.match(rf"^(?:.+_)?{re.escape(front.name)}\.\w+\.jsonl$", os.path.basename(name)))


def records_in(directory: Path, front: FrontEnd) -> list[Path]:
    """The job records in a directory, in the order the jobs started."""
    found = [p for p in directory.iterdir() if p.is_file() and is_record(p.name, front)]

    def start(path: Path) -> str:
        try:
            return sidecar.read(path).header.get("start", "")
        except (OSError, ValueError):
            return ""

    return sorted(found, key=lambda p: (start(p), p.name))


def render(path: Path, out: TextIO, front: FrontEnd) -> list[str]:
    """One record's digest, as its job printed it (stdout's part), or why it can't be shown."""
    name = front.name
    try:
        record = sidecar.read(path)
    except OSError as e:
        return [f"{path}: not a job record ({e})"]
    except ValueError:  # no header line: some other JSON, or not JSON
        return [
            f"{path}: not a {name} job record (those are named [PREFIX_]{front.record_name('COMMAND')})"
        ]
    # the layout, control's; then what the front end put in, its own
    if record.format.startswith(f"{name}-job/"):  # an older layout, named for the front end
        return [
            f"{path}: made by an older version of {name} (format {record.format!r}; this one reads {sidecar.FORMAT})"
        ]
    if not record.format.startswith("mxmod-job/"):
        return [
            f"{path}: not a {name} job record (those are named [PREFIX_]{front.record_name('COMMAND')})"
        ]
    if record.format != sidecar.FORMAT:
        return [
            f"{path}: made by another version of {name} (format {record.format!r}; this one reads {sidecar.FORMAT})"
        ]
    if record.front_end != name:
        return [f"{path}: a {record.front_end or 'different'} job record, not {name}'s"]
    if record.front_end_format != front.results_format:
        return [
            f"{path}: made by another version of {name} ({record.front_end_format!r}; this one reads {front.results_format})"
        ]
    style = styler(out)
    status = record.status
    h, f = record.header, record.footer or {}
    lines = digest.render(record, str(path), front, style, plot_colour(out), machine=True)
    if status == "ok":
        return lines
    if status == "failed":
        lines += _said("error", f.get("error") or f"exit {f.get('exit_code')}", "error", style)
        if f.get("hint"):
            lines += _said("hint", f["hint"], "hint", style)
    else:
        host = (h.get("machine") or {}).get("host", "?")
        text = f"started {h.get('start', '?')} on {host} (pid {h.get('pid', '?')}); no end recorded"
        lines += _said(status or "unknown", text, "warning", style)
    return lines


def _said(kind: str, text: str, role: str, style) -> list[str]:
    """`  kind: text`, wrapped at the standard width under the text (as the live messages);
    the text's own line breaks kept."""
    out = []
    indent = " " * (len(kind) + 4)
    for i, paragraph in enumerate(str(text).split("\n")):
        first = f"  {kind}: {paragraph}" if i == 0 else indent + paragraph.strip()
        out += digest.wrap(first, indent=indent)
    out[0] = out[0].replace(f"{kind}:", style(f"{kind}:", role), 1)
    return out


def run(paths: list[str], out: TextIO, front: FrontEnd) -> int:
    targets: list[Path] = []
    for p in paths or ["."]:
        path = Path(p)
        targets += records_in(path, front) if path.is_dir() else [path]
    if not targets:
        return 1
    blocks = ["\n".join(render(t, out, front)) for t in targets]
    out.write("\n\n".join(blocks) + "\n")
    return 0


def completer(front: FrontEnd):
    """Shell completion for a front end's records, and directories (to look inside)."""
    return lambda ctx, param, incomplete: complete(incomplete, front)


def complete(incomplete: str, front: FrontEnd):
    from click.shell_completion import CompletionItem

    directory, _, stem = incomplete.rpartition("/")
    base = Path(directory or ".")
    items = []
    try:
        entries = sorted(base.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.startswith(stem) or entry.name.startswith("."):
            continue
        text = f"{directory}/{entry.name}" if directory else entry.name
        if entry.is_dir():
            items.append(CompletionItem(text, type="dir"))
        elif is_record(entry.name, front):
            items.append(CompletionItem(text))
    return items
