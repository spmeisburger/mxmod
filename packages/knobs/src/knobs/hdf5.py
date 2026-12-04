"""The range of an Eiger HDF5 sweep from its listed data files.

A master links its data files as external links under /entry/data; each data file's
/entry/data/data carries `image_nr_low`/`image_nr_high`. For each master, knobs checks that every
listed data file is linked from it, takes the union of their ranges, and requires it contiguous;
with several masters every derived range must be the same (one range for all sweeps).

With --image-range instead, knobs finds the data files covering the range, so the sidecar lists
every file read, and refuses a range that a missing data file would leave a hole in (DIALS would
import the master's whole image count without a word).

Shared by the controller (`knobs ls`) and the DIALS runner (import); needs only h5py.
"""

from __future__ import annotations

import os


class RangeError(Exception):
    pass


def open_h5(path: str):
    """Open an HDF5 file to read, without HDF5's file lock: reading needs none, and on NFS the
    lock costs a round trip or fails outright ("unable to lock file"). h5py < 3.5 or an older
    HDF5 can't turn it off (HDF5_USE_FILE_LOCKING=FALSE in the environment does)."""
    import h5py

    try:
        return h5py.File(path, "r", locking=False)
    except (TypeError, ValueError):
        return h5py.File(path, "r")


def links(master: str) -> list[str]:
    """The data files a master links (see master_info)."""
    return master_info(master)[1]


def image_count(master: str) -> int | None:
    """The images a master describes (see master_info)."""
    return master_info(master)[0]


def master_info(master: str) -> tuple[int | None, list[str]]:
    """A master's image count and its data files, in one open. The count is Eiger's
    nimages × ntrigger, else the length of the data inside the master (/entry/data/data), else
    None; the data files are its external links under /entry/data, in link order, as paths in the
    master's form (relative stays relative)."""
    import h5py

    directory = os.path.dirname(master)
    count, out = None, []
    with open_h5(master) as f:
        specific = f.get("/entry/instrument/detector/detectorSpecific")
        if specific is not None and "nimages" in specific:
            ntrigger = int(specific["ntrigger"][()]) if "ntrigger" in specific else 1
            count = int(specific["nimages"][()]) * max(ntrigger, 1)
        group = f.get("/entry/data")
        if group is None:
            return count, out
        for name in group:
            link = group.get(name, getlink=True)
            if isinstance(link, h5py.ExternalLink):
                out.append(os.path.normpath(os.path.join(directory, link.filename)))
        # data inside the master (not following an external link, which may point at a missing file)
        if count is None and isinstance(group.get("data", getlink=True), h5py.HardLink):
            shape = group["data"].shape
            count = int(shape[0]) if shape else None
    return count, out


def linked_files(master: str) -> set[str]:
    """The data files a master links, as normalised absolute paths."""
    return {os.path.abspath(p) for p in links(master)}


def covering(master: str, first: int, last: int) -> list[str]:
    """The present data files holding images first..last of a master; an error if some image
    isn't in any. A master without external links (data inside it) needs none."""
    linked = links(master)
    if not linked:
        return []
    found = []
    for path in linked:
        if not os.path.isfile(path):  # not fetched (e.g. a datalad symlink with no content)
            continue
        low, high = file_range(path)
        if high >= first and low <= last:
            found.append((low, high, path))
    found.sort()
    expected = first
    for low, high, _ in found:
        if low > expected:
            break
        expected = max(expected, high + 1)
    if expected <= last:
        missing = len(linked) - sum(os.path.isfile(p) for p in linked)
        detail = f"; {missing} of its {len(linked)} data files are missing" if missing else ""
        raise RangeError(
            f"--image-range {first},{last}: images from {expected} on aren't in any data file of {master}{detail}"
        )
    return [path for _, _, path in found]


def file_range(data_file: str) -> tuple[int, int]:
    with open_h5(data_file) as f:
        attrs = f["/entry/data/data"].attrs
        try:
            return int(attrs["image_nr_low"]), int(attrs["image_nr_high"])
        except KeyError:
            raise RangeError(f"{data_file} has no image_nr_low/image_nr_high") from None


def derive(masters: list[str], data_files: list[str]) -> tuple[int, int]:
    """The one image range the listed data files give every master."""
    links = {m: linked_files(m) for m in masters}
    by_master: dict[str, list[str]] = {m: [] for m in masters}
    for d in data_files:
        owners = [m for m in masters if os.path.normpath(os.path.abspath(d)) in links[m]]
        if not owners:
            raise RangeError(f"{d} isn't linked from {' or '.join(masters)}")
        by_master[owners[0]].append(d)

    ranges = {}
    for master, files in by_master.items():
        if not files:
            raise RangeError(
                f"no data files listed for {master}; list them for every master, or use --image-range"
            )
        spans = sorted(file_range(f) for f in files)
        first, last = spans[0]
        for low, high in spans[1:]:
            if low > last + 1:
                raise RangeError(
                    f"the data files listed for {master} leave a gap: images {last + 1}–{low - 1}"
                )
            last = max(last, high)
        ranges[master] = (first, last)
    if len(set(ranges.values())) > 1:
        detail = ", ".join(f"{m}: {a}–{b}" for m, (a, b) in ranges.items())
        raise RangeError(
            f"the data files give different ranges ({detail}); one range for all sweeps, so import them separately"
        )
    return next(iter(ranges.values()))
