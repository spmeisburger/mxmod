"""The job runner, `python -m knobs.runner --fd N`: started by the controller
with the controller's Python, it serves one job (control.executor.serve) with the backend the job
names."""

from __future__ import annotations

import argparse
import sys


def _dials():
    from knobs.backends.dials.runner import Dials

    return Dials()


def _mxi():
    from knobs.backends.mxi.runner import Mxi

    return Mxi()


BACKENDS = {"dials": _dials, "mxi": _mxi}


def main(argv: list[str] | None = None) -> int:
    from mxmod_control.executor import serve
    from mxmod_control.protocol import Channel

    parser = argparse.ArgumentParser(prog="python -m knobs.runner")
    parser.add_argument("--fd", type=int, required=True, help="the channel to the controller")
    args = parser.parse_args(argv)
    return serve(Channel.from_fd(args.fd), BACKENDS)


if __name__ == "__main__":
    sys.exit(main())
