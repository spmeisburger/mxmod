"""knobs's backends (dials/, mxi/), and what the controller knows of each without starting it: the
files a stem names. Every backend reads and writes the DIALS pair (STEM.expt, STEM.refl); one may have
its own file holding the pair (mxi's STEM.rflx), which it reads in place of the pair when given one stem.
"""

from __future__ import annotations

from dataclasses import dataclass

PAIR = (".expt", ".refl")


@dataclass(frozen=True)
class Backend:
    name: str
    own: str | None = None  # its own file's extension, holding the pair (read in place of it)

    @property
    def stem_files(self) -> tuple[str, ...]:
        return (*PAIR, self.own) if self.own else PAIR


BACKENDS = {b.name: b for b in (Backend("dials"), Backend("mxi", own=".rflx"))}

# a stem's files, whichever backend wrote them: a job writing the stem makes the rest stale
STEM_FILES = tuple(dict.fromkeys(e for b in BACKENDS.values() for e in b.stem_files))
OWN_FILES = tuple(e for e in STEM_FILES if e not in PAIR)


# the commands' default data output names: inputs named PREFIX_<one of them> suggest --prefix
DATA_OUTPUTS = (
    "imported.expt", "masked.expt", "strong.refl",
    "indexed.expt", "indexed.refl", "refined.expt", "refined.refl", "integrated.expt", "integrated.refl",
    "symmetrized.expt", "symmetrized.refl", "reindexed.expt", "reindexed.refl", "scaled.expt", "scaled.refl",
)  # fmt: skip


def backend(name: str | None) -> Backend:
    return BACKENDS[name or "dials"]


def owner(extension: str) -> str:
    """The backend whose own file this is."""
    return next(b.name for b in BACKENDS.values() if b.own == extension)
