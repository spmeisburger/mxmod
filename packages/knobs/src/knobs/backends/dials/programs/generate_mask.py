"""dials.generate_mask (docs/programs.md, generate_mask).

Shapes use mxi's definitions: continuous pixel coordinates, x = fast, y = slow, pixel i spanning
[i, i+1); a pixel is masked when its centre is inside the shape (bounds inclusive); decimals allowed.
DIALS takes whole numbers, so the runner converts, as advisory:
    circle      DIALS centres on pixel (xc, yc)'s centre, (xc+0.5, yc+0.5): round(x−0.5), round(y−0.5), round(r)
    rectangle   [x0, x1] × [y0, y1] of centres → DIALS's half-open indices x0,x1,y0,y1: exact
    polygon     vertices rounded to whole pixels
    pixel       X,Y → DIALS's y,x: exact
and says so when a region's effect changes. The regions as DIALS applies them, in mxi's terms, go
into every image set of masked.expt as its `untrusted` key, which mxi reads and
knobs keeps through DIALS: the same pixels for both but on a circle's rim (DIALS leaves out a pixel
centre exactly on it, mxi doesn't: a dozen or two pixels a circle).
"""

import math

from knobs.backends.dials.programs import Plan

PROGRAM = "dials.generate_mask"

# Curated DIALS overrides: what users may set.
CURATED = ()

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "output.*": "",
    "input.*": "give inputs as positional arguments",
    "untrusted.circle": "--untrusted-circle",
    "untrusted.rectangle": "--untrusted-rectangle",
    "untrusted.polygon": "--untrusted-polygon",
    "untrusted.pixel": "--untrusted-pixel",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ()


def _round(v: float) -> int:
    return math.floor(v + 0.5)  # half up, not Python's round-half-to-even


def _show(values) -> str:
    return "(" + ", ".join(f"{v:g}" for v in values) + ")"


def circle(x: float, y: float, r: float) -> tuple[tuple[int, int, int], str | None]:
    xc, yc, rr = _round(x - 0.5), _round(y - 0.5), _round(r)
    applied = (xc + 0.5, yc + 0.5, rr)
    note = (
        None if applied == (x, y, r) else f"circle {_show((x, y, r))} applied as {_show(applied)}"
    )
    return (xc, yc, rr), note


def rectangle(x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int] | None:
    """DIALS's x0,x1,y0,y1 (half-open indices) for centres in [x0, x1] × [y0, y1]; None if empty."""
    a, b = math.ceil(x0 - 0.5), math.floor(x1 - 0.5) + 1
    c, d = math.ceil(y0 - 0.5), math.floor(y1 - 0.5) + 1
    if a >= b or c >= d:
        return None
    return (a, b, c, d)


def polygon(vertices) -> tuple[list[int], str | None]:
    rounded = [(_round(x), _round(y)) for x, y in vertices]
    flat = [v for vertex in rounded for v in vertex]
    note = None
    if [tuple(map(float, v)) for v in rounded] != [tuple(v) for v in vertices]:
        note = f"polygon {_show([c for v in vertices for c in v])} applied as {_show(flat)}"
    return flat, note


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    p.inputs += p.files()
    shapes = []  # the regions as applied, in mxi's terms: masked.expt's `untrusted` key
    for c in params["untrusted_circle"]:
        dials, note = circle(*c)
        p.set("untrusted.circle", dials, "--untrusted-circle")
        shapes.append({"circle": [dials[0] + 0.5, dials[1] + 0.5, dials[2]]})
        if note:
            p.notes.append(f"dials.generate_mask uses whole pixels: {note}")
    for r in params["untrusted_rectangle"]:
        dials = rectangle(*r)
        if dials is None:
            p.notes.append(f"rectangle {_show(r)} covers no pixel centre; skipped")
            continue
        p.set("untrusted.rectangle", dials, "--untrusted-rectangle")
        x0, x1, y0, y1 = dials  # half-open pixel indices: their edges hold exactly those centres
        shapes.append({"rectangle": [x0, y0, x1, y1]})
    for vertices in params["untrusted_polygon"]:
        dials, note = polygon(vertices)
        p.set("untrusted.polygon", dials, "--untrusted-polygon")
        shapes.append({"polygon": [[dials[i], dials[i + 1]] for i in range(0, len(dials), 2)]})
        if note:
            p.notes.append(f"dials.generate_mask uses whole pixels: {note}")
    for x, y in params["untrusted_pixel"]:
        p.set("untrusted.pixel", (y, x), "--untrusted-pixel")
        shapes.append({"rectangle": [x, y, x + 1, y + 1]})
    p.set("output.experiments", p.output("masked.expt"), "knobs")
    p.set("output.mask", p.output("pixels.mask"), "knobs")
    p.set("output.log", p.output("dials.generate_mask.log"), "knobs")
    p.untrusted = shapes
    return p
