"""generate_mask: mxi's shapes on DIALS (docs/programs.md, generate_mask), and find_spots on the mask."""

import itertools
import json
import math

import pytest

from knobs.backends.dials.programs import generate_mask as gm
from knobs.cli import main, parse
from mxmod_control.options import UsageError
from mxmod_control.sidecar import read as sidecar_read
from testdata import MAC1_CBF


def mxi_rectangle(x0, y0, x1, y1, n=12):
    """mxi: pixel (i, j) masked when its centre lies in [x0, x1] × [y0, y1]."""
    return {
        (i, j)
        for i, j in itertools.product(range(n), repeat=2)
        if x0 <= i + 0.5 <= x1 and y0 <= j + 0.5 <= y1
    }


def dials_rectangle(x0, x1, y0, y1, n=12):
    """DIALS (dxtbx/masking/masking.h): indices in [x0, x1) × [y0, y1)."""
    return {
        (i, j) for i, j in itertools.product(range(n), repeat=2) if x0 <= i < x1 and y0 <= j < y1
    }


@pytest.mark.parametrize(
    "shape", [(0, 0, 4, 3), (1.2, 0.5, 6.7, 3.5), (2.5, 2.5, 3.5, 3.5), (0.6, 0.6, 0.9, 5)]
)
def test_rectangle_is_exact(shape):
    dials = gm.rectangle(*shape)
    expected = mxi_rectangle(*shape)
    assert (dials_rectangle(*dials) if dials else set()) == expected


def test_rectangle_without_pixel_centres():
    assert gm.rectangle(0.6, 0.6, 1.4, 5) is None


def test_circle():
    assert gm.circle(729.3, 866.0, 40.2) == (
        (729, 866, 40),
        "circle (729.3, 866, 40.2) applied as (729.5, 866.5, 40)",
    )
    # exactly representable: no note
    assert gm.circle(1220.5, 1225.5, 14) == ((1220, 1225, 14), None)
    assert gm.circle(1220, 1225, 14)[0] == (1220, 1225, 14)  # half up, not round-half-to-even
    # DIALS's circle, (i - xc)² + (j - yc)² < r², is centred on pixel (xc, yc)'s centre
    xc, yc, r = gm.circle(5.5, 5.5, 3)[0]
    for i, j in itertools.product(range(12), repeat=2):
        assert ((i - xc) ** 2 + (j - yc) ** 2 < r * r) == (
            math.dist((i + 0.5, j + 0.5), (5.5, 5.5)) < 3
        )


def test_polygon():
    assert gm.polygon(((10, 10), (20.6, 10), (15, 20))) == (
        [10, 10, 21, 10, 15, 20],
        "polygon (10, 10, 20.6, 10, 15, 20) applied as (10, 10, 21, 10, 15, 20)",
    )
    assert gm.polygon(((0, 0), (4, 0), (0, 4)))[1] is None


def test_plan_and_regions():
    job = {
        "params": {
            "untrusted_circle": [(729.3, 866.0, 40.2)],
            "untrusted_rectangle": [(0.0, 0.0, 10.0, 5.0), (0.6, 0.6, 1.4, 5.0)],
            "untrusted_polygon": [],
            "untrusted_pixel": [(2778, 4213)],
        },
        "given": [],
        "inputs": {"experiments": ["imported.expt"]},
        "options": {"prefix": "p", "outdir": None, "nproc": None},
    }
    p = gm.plan(job)
    assert p.args == [
        "imported.expt",
        "untrusted.circle=729,866,40",
        "untrusted.rectangle=0,10,0,5",
        "untrusted.pixel=4213,2778",  # DIALS is y,x
        "output.experiments=p_masked.expt",
        "output.mask=p_pixels.mask",
        "output.log=p_dials.generate_mask.log",
    ]
    assert (
        p.outputs == ["p_masked.expt", "p_pixels.mask", "p_dials.generate_mask.log"]
        and not p.extra_files
    )
    assert any("covers no pixel centre" in n for n in p.notes)
    # the regions as DIALS applies them, in mxi's terms: masked.expt's `untrusted` key
    assert p.untrusted == [
        {"circle": [729.5, 866.5, 40]},  # centred on a pixel centre, whole radius
        {"rectangle": [0, 0, 10, 5]},  # the second rectangle covers no pixel centre: skipped
        {"rectangle": [2778, 4213, 2779, 4214]},  # a pixel, as its 1×1 rectangle
    ]


def test_needs_a_region(tmp_path):
    (tmp_path / "imported.expt").write_text("{}")
    with pytest.raises(UsageError, match="at least one region"):
        parse(["generate_mask", "imported"], tmp_path)


@pytest.mark.dials
def test_mask_then_find_spots(tmp_path, monkeypatch, capfd):
    """import → generate_mask → find_spots: no strong spot is found inside the masked region."""
    if not MAC1_CBF.is_dir():
        pytest.skip(f"local test data not found: {MAC1_CBF}")
    (tmp_path / "data").symlink_to(MAC1_CBF)
    monkeypatch.chdir(tmp_path)
    assert main(["import", "data/mac1_12_1_#####.cbf", "--image-range", "1,5"]) == 0
    # the left half of the detector, corner to corner, mxi-style
    assert (
        main(
            [
                "generate_mask",
                "imported",
                "--untrusted-rectangle",
                "0,0,1200,2527",
                "--untrusted-circle",
                "1220,1225,14",
            ]
        )
        == 0
    )
    # knobs's messages wrap
    assert "applied as (1220.5, 1225.5, 14)" in capfd.readouterr().err.replace("\n" + " " * 9, " ")
    expt = json.loads((tmp_path / "masked.expt").read_text())
    assert expt["imageset"][0]["mask"] == "pixels.mask"
    # the regions as applied, for mxi, grouped by kind
    assert expt["imageset"][0]["untrusted"] == [
        {"circle": [1220.5, 1225.5, 14]},
        {"rectangle": [0, 0, 1200, 2527]},
    ]
    rec = sidecar_read(tmp_path / "knobs.generate_mask.jsonl")
    assert rec.status == "ok" and "expt_untrusted" in rec.header["patches"]

    assert main(["find_spots", "masked"]) == 0
    from dials.array_family import flex

    x = flex.reflection_table.from_file(str(tmp_path / "strong.refl"))["xyzobs.px.value"].parts()[0]
    assert len(x) > 100 and min(x) >= 1200  # pixel centres up to 1199.5 are masked

    # regions without a pixel mask (mxi's, say): DIALS would use every pixel, so it's refused
    del expt["imageset"][0]["mask"]
    (tmp_path / "regions.expt").write_text(json.dumps(expt))
    assert main(["find_spots", "regions.expt"]) == 2
    assert "untrusted regions but no DIALS pixel mask" in capfd.readouterr().err
