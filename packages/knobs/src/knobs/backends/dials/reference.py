"""The space group of a reindexing reference, as dials.reindex reads it.

dials.util.reference.intensities_from_reference_file, without computing a model's intensities: the
same dispatch on the file's name, the same readers, the same order for a .cif (data, then a model,
then an inorganic structure).
"""

from __future__ import annotations


def space_group(path: str):
    """The reference's cctbx space_group_info. ValueError where DIALS couldn't use it."""
    from dials.util import reference
    from iotbx import cif

    if path.endswith(".pdb"):
        return _model(path)
    if path.endswith(".cif"):
        try:
            return reference.intensity_array_from_cif_data_file(path).space_group_info()
        except KeyError:
            pass
        try:
            return _model(path)
        except AssertionError:
            structure = next(iter(cif.reader(file_path=path).build_crystal_structures().values()))
            return structure.space_group_info()
    if path.endswith(".mtz"):
        try:
            return reference.intensity_array_from_mtz_file(path).space_group_info()
        except KeyError as e:
            raise ValueError(str(e).strip("'\"")) from None
    raise ValueError("expected a .pdb, .cif or .mtz file")


def _model(path: str):
    """What dials.reindex's model takes its symmetry from (xray_structure_simple), before it
    computes intensities; refused where it has none, as DIALS would substitute a box."""
    from iotbx import pdb

    symmetry = pdb.hierarchy.input(file_name=path).input.crystal_symmetry()
    if symmetry is None or symmetry.space_group_info() is None or symmetry.unit_cell() is None:
        raise ValueError("the model has no crystal symmetry (CRYST1, or its mmCIF equivalent)")
    return symmetry.space_group_info()
