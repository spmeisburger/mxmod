"""Reindexing against a reference in another space group of the data's Laue group: the reference's
space group read as dials.reindex reads it, the plan's space_group, and the backported comparison
(the reindex_reference patch)."""

import json

import pytest

from knobs.backends.dials import CHECKED_VERSIONS, patches
from knobs.backends.dials.programs import reindex


def job(reference, expt="in.expt"):
    return {
        "params": {"reference": reference, "change_of_basis": None, "space_group": None},
        "given": ["reference"],
        "inputs": {"experiments": [expt], "reflections": ["in.refl"], "images": []},
        "reference": [reference],
        "options": {"prefix": None, "outdir": None, "nproc": None},
    }


def test_patch_still_needed():
    """Every DIALS knobs is checked with lacks dials/dials pull request 3355; once one has it, drop
    the patch (patches.patch_reindex_reference, backports/reindex_to_reference.py) for it."""
    assert set(CHECKED_VERSIONS) <= patches.REINDEX_REFERENCE_UNFIXED


def test_patch_needed_by_version():
    assert patches.needs_reindex_reference("3.30.1")
    assert not patches.needs_reindex_reference("3.99.0")


# --- with cctbx -----------------------------------------------------------------------------


def write_model(path, space_group="P 43", cryst1=True):
    line = (
        f"CRYST1   88.400   88.400   39.900  90.00  90.00  90.00 {space_group:<11}   4\n"
        if cryst1
        else ""
    )
    path.write_text(
        line
        + "ATOM      1  CA  ALA A   1      10.000  10.000  10.000  1.00 20.00           C\nEND\n"
    )
    return str(path)


def write_expt(path, space_group):
    from cctbx import sgtbx

    hall = sgtbx.space_group_info(symbol=space_group).type().hall_symbol()
    path.write_text(
        json.dumps({"experiment": [{}], "crystal": [{"space_group_hall_symbol": hall}]})
    )
    return str(path)


@pytest.mark.dials
def test_reference_space_group_of_each_file(tmp_path):
    from cctbx import crystal, miller
    from cctbx.array_family import flex
    from iotbx import pdb

    from knobs.backends.dials import reference

    model = write_model(tmp_path / "m.pdb")
    assert str(reference.space_group(model)) == "P 43"
    with pytest.raises(ValueError, match="no crystal symmetry"):
        reference.space_group(write_model(tmp_path / "bare.pdb", cryst1=False))

    hierarchy = pdb.input(file_name=model).construct_hierarchy()
    symmetry = pdb.input(file_name=model).crystal_symmetry()
    (tmp_path / "m.cif").write_text(hierarchy.as_mmcif_string(crystal_symmetry=symmetry))
    assert str(reference.space_group(str(tmp_path / "m.cif"))) == "P 43"

    cs = crystal.symmetry(unit_cell=(88.4, 88.4, 39.9, 90, 90, 90), space_group_symbol="P 41")
    indices = miller.build_set(cs, anomalous_flag=False, d_min=5).indices()
    intensities = miller.array(
        miller.set(cs, indices),
        data=flex.double(len(indices), 100),
        sigmas=flex.double(len(indices), 10),
    )
    intensities.set_observation_type_xray_intensity()
    intensities.as_mtz_dataset(column_root_label="I").mtz_object().write(str(tmp_path / "d.mtz"))
    assert str(reference.space_group(str(tmp_path / "d.mtz"))) == "P 41"

    with pytest.raises(ValueError, match="expected a .pdb, .cif or .mtz"):
        reference.space_group(str(tmp_path / "m.ent"))


@pytest.mark.dials
@pytest.mark.parametrize(
    "data, expected",
    [
        ("P 41", "space_group=P 43"),  # the enantiomorph: the reference's for the output
        ("P 4", "space_group=P 43"),  # the same Laue group
        ("P 43", None),  # the same: nothing to set
        ("P 2", None),  # another Laue group: dials.reindex refuses it
    ],
)
def test_plan_takes_the_references_space_group(tmp_path, monkeypatch, data, expected):
    monkeypatch.chdir(tmp_path)
    write_expt(tmp_path / "in.expt", data)
    p = reindex.plan(job(write_model(tmp_path / "model.pdb")))
    assert not p.errors
    assert [a for a in p.args if a.startswith("space_group=")] == ([expected] if expected else [])
    if expected:
        assert {"key": "space_group", "value": "P 43", "source": "--reference"} in p.params
    assert p.patches == ["reindex_reference"]


@pytest.mark.dials
def test_plan_refuses_an_unreadable_reference(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_expt(tmp_path / "in.expt", "P 41")
    write_model(tmp_path / "model.pdb", cryst1=False)
    p = reindex.plan(job("model.pdb"))
    assert p.errors == [
        "--reference model.pdb: the model has no crystal symmetry (CRYST1, or its mmCIF equivalent)"
    ]


@pytest.mark.dials
def test_symbol_names_the_group():
    from cctbx import sgtbx

    assert reindex.symbol(sgtbx.space_group_info(symbol="P 43")) == "P 43"
    shifted = sgtbx.space_group_info(symbol="P 41").change_basis(
        sgtbx.change_of_basis_op("x,y,z+1/8")
    )
    assert sgtbx.space_group_info(symbol=reindex.symbol(shifted)).group() == shifted.group()


# --- the backported comparison (dials/dials pull request 3355's tests) ------------------------


@pytest.mark.dials
def test_backport_same_laue_group():
    from cctbx import sgtbx
    from dials.algorithms.symmetry.cosym._generate_test_data import generate_test_data
    from dials.util import Sorry

    from knobs.backends.dials.backports.reindex_to_reference import (
        determine_reindex_operator_against_reference,
    )

    data, _ = generate_test_data(
        space_group=sgtbx.space_group_info(symbol="P41").group(), sample_size=1
    )
    reference = (
        data[0]
        .change_basis("a,-b,-c")
        .customized_copy(space_group_info=sgtbx.space_group_info(symbol="P43"))
    )
    assert determine_reindex_operator_against_reference(data[0], reference).as_abc() == "a,-b,-c"
    reference = data[0].customized_copy(space_group_info=sgtbx.space_group_info(symbol="P422"))
    with pytest.raises(Sorry):
        determine_reindex_operator_against_reference(data[0], reference)


@pytest.mark.dials
@pytest.mark.parametrize("space_group", ["P4", "P1"])
def test_backport_no_overlap(space_group):
    from cctbx import sgtbx
    from dials.algorithms.symmetry.cosym._generate_test_data import generate_test_data
    from dials.util import Sorry

    from knobs.backends.dials.backports.reindex_to_reference import (
        determine_reindex_operator_against_reference,
    )

    data, _ = generate_test_data(
        space_group=sgtbx.space_group_info(symbol=space_group).group(), sample_size=1
    )
    with pytest.raises(Sorry, match="no reflections in common"):
        determine_reindex_operator_against_reference(
            data[0].resolution_filter(d_max=2.9), data[0].resolution_filter(d_min=3)
        )


@pytest.mark.dials
def test_backport_unmerged():
    from cctbx import sgtbx
    from dials.algorithms.symmetry.cosym._generate_test_data import generate_test_data

    from knobs.backends.dials.backports.reindex_to_reference import (
        determine_reindex_operator_against_reference,
    )

    data, _ = generate_test_data(
        space_group=sgtbx.space_group_info(symbol="P4").group(), sample_size=1
    )
    merged = data[0]
    unmerged = merged.expand_to_p1().customized_copy(space_group_info=merged.space_group_info())
    reindexed = unmerged.change_basis("a,-b,-c")
    outside = (unmerged.indices() != unmerged.map_to_asu().indices()) & (
        reindexed.indices() != reindexed.map_to_asu().indices()
    )
    unmerged = unmerged.select(outside)
    assert unmerged.size() > 0
    reference = merged.change_basis("a,-b,-c").map_to_asu()
    assert determine_reindex_operator_against_reference(unmerged, reference).as_abc() == "a,-b,-c"


@pytest.mark.dials
def test_patch_installs_where_looked_up():
    """dials.util.reindex binds the function by name; both names are replaced."""
    import subprocess
    import sys

    code = (
        "from knobs.backends.dials import patches; patches.patch_reindex_reference(); "
        "from dials.util import reindex; from dials.algorithms.symmetry import reindex_to_reference as r; "
        "print(reindex.determine_reindex_operator_against_reference.__module__, r.determine_reindex_operator_against_reference.__module__)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], check=True, capture_output=True, text=True
    ).stdout.split()
    assert out == ["knobs.backends.dials.backports.reindex_to_reference"] * 2
