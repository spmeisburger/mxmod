"""Three crystals from images: CHESS mac1_2, mac1_3 and mac1_5 on their first 200 images (20°)
each, indexed and integrated on their own, then symmetry against the mac1 model, scale and merge
as one, with each backend. Fewer images can mislead mxi index (a wrong cell, or a supercell, at
100 images). The full data's answer: P 4/m, then P 43 from the model, one indexing."""

import shutil

import pytest

from knobs.cli import main
from mxmod_control.sidecar import read as sidecar_read
from testdata import MAC1_PDB

AXIS = "geometry.goniometer.axis=-1,0,0"


@pytest.mark.parametrize(
    "backend",
    [
        pytest.param("dials", marks=pytest.mark.dials),
        pytest.param("mxi", marks=[pytest.mark.dials, pytest.mark.mxi]),
    ],
)
def test_three_crystals_jointly(backend, mac1_crystals, tmp_path, monkeypatch):
    if backend == "mxi" and shutil.which("mxi") is None:
        pytest.skip("mxi isn't on the PATH")
    if not MAC1_PDB.is_file():
        pytest.skip(f"local test data not found: {MAC1_PDB}")
    monkeypatch.chdir(tmp_path)
    options = ["--backend", "mxi"] if backend == "mxi" else []
    for name, master in mac1_crystals.items():
        (tmp_path / name).symlink_to(master.parent)
        imported = ["--prefix", name, "import", f"{name}/{master.name}", "--image-range", "1,200"]
        assert main([*imported, "--phil", AXIS]) == 0, name
        for step, stem in (
            ("find_spots", "imported"),
            ("index", "strong"),
            ("refine", "indexed"),
            ("integrate", "refined"),
        ):
            assert (
                main([*options, "--prefix", name, "--nproc", "4", step, f"{name}_{stem}"]) == 0
            ), (
                name,
                step,
            )

    integrated = [f"{name}_integrated" for name in mac1_crystals]
    symmetry = ["symmetry", *integrated, "--reference", str(MAC1_PDB)]
    assert main([*options, "--nproc", "4", *symmetry]) == 0
    r = sidecar_read(tmp_path / "knobs.symmetry.jsonl").footer["summary"]["results"]
    assert r["laue_group"] == "P 4/m" and r["space_group"] == ["P 43"] * 3, r
    # one indexing: the right one's CC ~0.85-0.9, the other's far lower (~0.36 by dials.reindex);
    # a crystal in the other would pull the three together to ~0.7
    assert r["reference"]["space_group"] == "P 43" and r["reference"]["cc"] > 0.8, r["reference"]

    assert main([*options, "--nproc", "4", "scale", "symmetrized", "--d-min", "1.6"]) == 0
    assert main(["merge", "scaled"]) == 0
    t = sidecar_read(tmp_path / "knobs.merge.jsonl").footer["summary"]["results"]["table1"]
    assert t["overall"]["cc_half"] > 0.98 and t["high"]["cc_half"] > 0.5, t
    assert t["overall"]["completeness"] > 80, t
