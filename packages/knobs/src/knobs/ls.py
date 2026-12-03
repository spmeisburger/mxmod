"""`knobs ls`: what images a directory holds, as `knobs import` would take them.

One row per data set, found by name, as import tells inputs apart:
    template   image files that differ only in their last run of digits, as name_#####.cbf
               (the run's width kept); the range and any gaps come from the names
    master     an HDF5/NeXus file that isn't an Eiger data file; its range is the master's image
               count (nimages × ntrigger); with every data file present, all of them are its images,
               else those in the data files present (their image_nr_low/high)
Eiger data files belong to the master that links them; any that no master links get a row of their
own. Files are listed, and their presence read from the listing (a broken link, e.g. a datalad file
not fetched, has no content);
only masters are opened, and data files only when some of a master's are missing (on a cold disk an
HDF5 open costs ~20 ms, and a beamtime may have thousands of data files).
"""

from __future__ import annotations

import itertools
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field

from knobs.images import _DATA_FILE, HDF5_EXTENSIONS

# Image files by extension (case ignored; optionally compressed), as dxtbx's formats name them.
_IMAGE = re.compile(r"\.(cbf|img|mccd|osc|sfrm|smv|tiff?|mar\d*)(\.(gz|bz2|xz))?$", re.IGNORECASE)
_NUMBERED = re.compile(r"^(.*?)(\d+)(\D*)$")


@dataclass
class Row:
    entry: str
    first: int | None = None
    last: int | None = None
    count: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def images(self) -> str:
        return "?" if self.first is None else f"{self.first}–{self.last}"


def runs(numbers: list[int]) -> list[tuple[int, int]]:
    """Sorted numbers as contiguous (first, last) runs."""
    out: list[tuple[int, int]] = []
    for n in sorted(numbers):
        if out and n == out[-1][1] + 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def show_runs(spans: list[tuple[int, int]], most: int = 4) -> str:
    text = ", ".join(f"{a}–{b}" if a != b else str(a) for a, b in spans[:most])
    return text + (f", … ({len(spans)} runs)" if len(spans) > most else "")


def _gaps(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    return [(a[1] + 1, b[0] - 1) for a, b in itertools.pairwise(spans)]


def scan(directory: str) -> list[Row]:
    """The data sets in one directory (not its subdirectories). Entries are paths as
    `directory` was given, so a row's entry and range go straight into `knobs import`."""
    with os.scandir(directory) as it:
        names = {e.name: e.is_file() for e in it if not e.name.startswith(".") and not e.is_dir()}
    join = (lambda n: n) if directory in ("", ".") else (lambda n: os.path.join(directory, n))

    groups: dict[tuple[str, int, str], dict[int, bool]] = defaultdict(dict)
    masters, data_files = [], []
    for name, present in names.items():
        if _DATA_FILE.search(name):
            data_files.append(name)
        elif name.lower().endswith(HDF5_EXTENSIONS):
            masters.append(name)
        elif _IMAGE.search(name) and (m := _NUMBERED.match(name)):
            head, digits, tail = m.groups()
            groups[(head, len(digits), tail)][int(digits)] = present

    rows = []
    for (head, width, tail), numbers in groups.items():
        rows.append(_template_row(join(head + "#" * width + tail), numbers))
    linked: set[str] = set()
    unread: set[str] = set()  # masters whose links couldn't be read: their data files go unlisted
    for name in masters:
        row, links = _master_row(join(name), present=names[name], listing=(directory, names))
        rows.append(row)
        if links is None:
            unread.add(name)
        else:
            linked |= links
    orphans: dict[str, int] = defaultdict(int)
    for name in data_files:
        if os.path.abspath(join(name)) in linked or _DATA_FILE.sub("_master.h5", name) in unread:
            continue
        orphans[_DATA_FILE.sub("_data_*.h5", name)] += 1
    for pattern, n in orphans.items():
        rows.append(Row(join(pattern), notes=[f"{_n(n, 'data file')} that no master here links"]))
    return sorted(rows, key=lambda r: _natural(r.entry))


def _n(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _natural(text: str) -> list:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]


def _template_row(template: str, numbers: dict[int, bool]) -> Row:
    spans = runs(list(numbers))
    row = Row(template, spans[0][0], spans[-1][1], sum(numbers.values()))
    if len(spans) > 1:
        row.notes.append(f"gaps: {show_runs(_gaps(spans))}")
    absent = len(numbers) - row.count
    if absent:
        row.notes.append(f"{absent} not fetched (broken links)")
        if row.count:
            row.notes.append(f"present: {show_runs(runs([n for n, p in numbers.items() if p]))}")
    return row


def _master_row(
    master: str, present: bool, listing: tuple[str, dict[str, bool]]
) -> tuple[Row, set[str] | None]:
    """A master's row, and the data files it links (None if it couldn't be read)."""
    row = Row(master)
    if not present:
        row.notes.append("not fetched (broken link)")
        return row, None
    try:
        import h5py  # noqa: F401
    except ImportError:
        row.notes.append("h5py is needed to read it")
        return row, None
    from knobs import hdf5

    try:
        total, links = hdf5.master_info(master)
    except Exception as e:  # not an HDF5 file knobs can read: say so on its row
        row.notes.append(f"unreadable: {e}")
        return row, None
    if not links:  # images inside the master (if any)
        if total:
            row.first, row.last, row.count = 1, total, total
        else:
            row.notes.append("no images found")
        return row, set()

    states = [_state(p, listing) for p in links]
    missing = states.count("missing")
    present = [p for p, state in zip(links, states) if state == "file"]
    absent = states.count("broken")
    spans = []
    if total and len(present) == len(links):
        # every data file is here: take the master's count, without opening them all
        spans.append((1, total))
    else:  # some are missing: which images are present needs their ranges
        for path in present:
            try:
                spans.append(hdf5.file_range(path))
            except Exception:
                row.notes.append(f"unreadable data file: {os.path.basename(path)}")
    covered = runs([n for low, high in spans for n in range(low, high + 1)])
    row.count = sum(b - a + 1 for a, b in covered)
    if total:
        row.first, row.last = 1, total
    elif covered:
        row.first, row.last = covered[0][0], covered[-1][1]
    row.notes.append(_n(len(links), "data file"))
    if missing:
        row.notes.append(f"{missing} missing")
    if absent:
        row.notes.append(f"{absent} not fetched (broken links)")
    if (missing or absent) and covered:
        row.notes.append(f"present: {show_runs(covered)}")
    return row, {os.path.abspath(p) for p in links}


def _state(path: str, listing: tuple[str, dict[str, bool]]) -> str:
    """ "file", "broken" (a link with no content) or "missing". A data file in the listed directory
    (as Eiger's are, next to their master) is looked up in that listing, not stat'ed: on NFS each
    stat may be a round trip, and a beamtime has thousands of data files."""
    directory, names = listing
    if os.path.dirname(os.path.abspath(path)) == os.path.abspath(directory):
        name = os.path.basename(path)
        return "missing" if name not in names else "file" if names[name] else "broken"
    if os.path.isfile(path):
        return "file"
    return "broken" if os.path.lexists(path) else "missing"


def walk(directories: list[str], recursive: bool) -> list[Row]:
    rows: list[Row] = []
    seen: set[str] = set()
    for top in directories:
        if not recursive:
            rows += scan(top)
            continue
        for current, subdirs, _ in os.walk(top, followlinks=True):
            real = os.path.realpath(current)
            if real in seen:  # a link back up the tree
                subdirs[:] = []
                continue
            seen.add(real)
            subdirs[:] = sorted((d for d in subdirs if not d.startswith(".")), key=_natural)
            rows += scan(current)
    return rows


def table(rows: list[Row]) -> str:
    header = ("entry", "images", "count", "notes")
    lines = [(r.entry, r.images, str(r.count), "; ".join(r.notes)) for r in rows]
    w0 = max(len(header[0]), *(len(line[0]) for line in lines))
    w1 = max(len(header[1]), *(len(line[1]) for line in lines))
    w2 = max(len(header[2]), *(len(line[2]) for line in lines))
    out = [f"{header[0]:<{w0}}  {header[1]:<{w1}}  {header[2]:>{w2}}  {header[3]}"]
    out += [f"{e:<{w0}}  {i:<{w1}}  {c:>{w2}}  {n}".rstrip() for e, i, c, n in lines]
    return "\n".join(out)
