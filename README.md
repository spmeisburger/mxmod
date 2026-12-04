# mxmod

Command-line tools for processing diffraction data from macromolecular crystals.

Each tool is a front end to processing programs. A command does one step, reads files and
writes files, and keeps a record of what it ran, read, wrote and found.

| Package | Command | |
|---|---|---|
| `mxmod-knobs` | `knobs` | Bragg data processing with [DIALS]; [mxi] can run some of the steps |
| `mxmod-control` | | the machinery the front ends share |

## Status

In early development. The commands and the record format will change, and there is no Python API.
Not yet released.

Planned: `jacks`, a front end to [mdx2] for diffuse scattering, and a queue for running jobs.

## Install

From source, with [pixi]:

```
git clone https://github.com/spmeisburger/mxmod.git
cd mxmod
pixi install
pixi shell
```

## Example

```
knobs import data/xtal_#####.cbf
knobs find_spots imported
knobs index strong
knobs refine indexed
knobs integrate refined
knobs symmetry integrated
knobs scale symmetrized
knobs merge scaled
```

Each step names the previous step's output. Beside its outputs it writes its record,
`knobs.<command>.jsonl`. `knobs --help` lists the commands, and `knobs <command> --help` gives
each one's parameters.

## License

MIT

[DIALS]: https://dials.github.io
[mxi]: https://pypi.org/project/mxi/
[mdx2]: https://github.com/prism-science/mdx2
[pixi]: https://pixi.sh
