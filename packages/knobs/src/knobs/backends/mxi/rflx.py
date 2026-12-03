"""Reading mxi's .rflx files: its encoding of JSON in HDF5 (mxi's docs/rflx.md), decoded as mxi's
own tools read it (python/src/mxi_tools.py), without them (they need gemmi and more).

An object is a group, its members attributes or members of it, names escaped (`_x` as `%5Fx`, `/`
as `%2F`); a list is a group with `__type__` "list" and `__len__`; a null an empty dataspace. Longer
numeric arrays are compressed with bitshuffle-LZ4 (HDF5 filter 32008), so hdf5plugin is needed.
"""

from __future__ import annotations

import json
from typing import Any

FORMAT_VERSIONS = ("1",)  # the .rflx format versions this decoder was checked against
_RESERVED = {"__type__", "__keys__", "__len__"}


def _h5py():
    import h5py
    import hdf5plugin  # noqa: F401  (registers bitshuffle-LZ4, which mxi compresses arrays with)

    return h5py


def _text(value) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _escape(key: str) -> str:
    if key == "":
        return "%00"
    out = key.replace("%", "%25").replace("/", "%2F")
    return "%5F" + out[1:] if out.startswith("_") else out


def _unescape(name: str) -> str:
    if name == "%00":
        return ""
    if name.startswith("%5F"):
        name = "_" + name[3:]
    return name.replace("%2F", "/").replace("%25", "%")


def _leaf(h5py, value, null: bool) -> Any:
    import numpy as np

    if null or isinstance(value, h5py.Empty):
        return None
    if isinstance(value, np.ndarray):
        if value.dtype.kind in "OSU":
            return [_text(v) for v in value.ravel()] if value.size else []
        return value.tolist()
    if isinstance(value, (bytes, str)):
        return _text(value)
    if isinstance(value, np.generic):
        return value.item()
    return value


def _member(h5py, group, name: str) -> Any:
    if name in group.attrs:
        space = group.attrs.get_id(name).get_space()
        return _leaf(h5py, group.attrs[name], space.get_simple_extent_type() == h5py.h5s.NULL)
    obj = group[name]
    if isinstance(obj, h5py.Group):
        return decode(obj)
    null = obj.id.get_space().get_simple_extent_type() == h5py.h5s.NULL
    return _leaf(h5py, None if null else obj[()], null)


def decode(group) -> Any:
    """An HDF5 group of a .rflx as the JSON value it encodes."""
    h5py = _h5py()
    if _text(group.attrs.get("__type__", "dict")) == "list":
        return [_member(h5py, group, str(i)) for i in range(int(group.attrs["__len__"]))]
    if "__keys__" in group.attrs:
        return {_text(k): _member(h5py, group, _escape(_text(k))) for k in group.attrs["__keys__"]}
    names = sorted(set(group.keys()) | {n for n in group.attrs if n not in _RESERVED})
    return {_unescape(n): _member(h5py, group, n) for n in names}


class Rflx:
    """An open .rflx: its format checked, its parts decoded on request."""

    def __init__(self, path: str):
        self.path = path
        self.file = _h5py().File(path, "r")
        version = _text(self.file.attrs.get("format_version", "?"))
        if version not in FORMAT_VERSIONS:
            self.file.close()
            raise ValueError(
                f"{path}: .rflx format version {version}, not one knobs reads ({', '.join(FORMAT_VERSIONS)})"
            )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.file.close()

    def last_step(self, program: str) -> dict:
        """The summary's last step, the one the program that wrote this file ran: checked to be
        `program` (mxi_scale, …)."""
        steps = self.file.get("summary/steps")
        if steps is None or not len(steps):
            raise ValueError(f"{self.path}: no summary")
        step = decode(steps[str(len(steps) - 1)])
        if step.get("program") != program:
            raise ValueError(
                f"{self.path}: the last summary step is {step.get('program')}'s, not {program}'s"
            )
        return step

    def experiments(self) -> dict:
        return decode(self.file["experiments"])


def write_json(path: str, step: dict, scaling_model: list | None = None) -> None:
    """mxi.<program>.json: the program's summary step, faithfully (mxi's names and structure), and
    for scale its scaling model as stored (which the DIALS pair drops)."""
    document: dict[str, Any] = {"summary": step}
    if scaling_model is not None:
        document["scaling_model"] = scaling_model
    with open(path, "w") as f:
        json.dump(document, f, indent=1)
        f.write("\n")


def reflections(path: str, columns: list[str]) -> dict:
    """A .rflx's reflection tables, joined in the order mxi writes them (shortest name first, then by
    name), as {column: numpy array}: the columns asked for (mxi_tools.read_reflections)."""
    import numpy as np

    h5py = _h5py()
    out: dict[str, list] = {}
    with h5py.File(path, "r") as f:
        group = f.get("reflections")
        if group is None:
            return {}
        names = sorted(
            (n for n in group if isinstance(group[n], h5py.Group)), key=lambda n: (len(n), n)
        )
        for name in names:
            for key in columns:
                if key in group[name]:
                    array = group[name][key][()]
                    out.setdefault(key, []).append(
                        array.reshape(array.shape[0], -1) if array.ndim == 3 else array
                    )
    return {k: np.concatenate(v) for k, v in out.items()}
