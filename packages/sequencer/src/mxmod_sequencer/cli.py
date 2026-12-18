"""The `mxmod` command line: `status` and `graph`, read from the records under a directory."""

from __future__ import annotations

import sys
from importlib.metadata import PackageNotFoundError, version

import click

from mxmod_control.style import styler

from . import render
from .index import Index
from .scan import scan


def _version() -> str:
    try:
        return version("mxmod-sequencer")
    except PackageNotFoundError:
        return "?"


def _index(root: str) -> Index:
    records, notes = scan(root)
    for note in notes:
        click.echo(f"note: {note}", err=True)
    return Index(records, root)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(_version(), "--version", prog_name="mxmod")
def main() -> None:
    """The jobs of a project, from their records."""


@main.command()
@click.argument("directory", default=".", type=click.Path(exists=True, file_okay=False))
@click.option("--all", "every", is_flag=True, help="List every row, not the first of each kind.")
def status(directory: str, every: bool) -> None:
    """The jobs under DIRECTORY (default: here) and what needs attention: jobs running, dead or
    failed; jobs stale (an input rewritten or modified since they read it, or upstream of them);
    files modified or missing; the external files read."""
    click.echo("\n".join(render.status(_index(directory), styler(sys.stdout), every=every)))


@main.command()
@click.argument("directory", default=".", type=click.Path(exists=True, file_okay=False))
@click.option(
    "--to", "to", metavar="TARGET", help="Only what TARGET, a file or a record, came from."
)
@click.option(
    "--from", "start", metavar="TARGET", help="Only what came from TARGET, a file or a record."
)
def graph(directory: str, to: str | None, start: str | None) -> None:
    """The jobs under DIRECTORY (default: here) at a glance. Each row is a run of jobs, each
    the only reader of the one before (import → find_spots → …), joined by lines to the runs whose
    outputs it read. A ○ row is a directory of files no job drawn wrote (images, or the outputs of
    jobs elsewhere); such files beside a job are named after its step, [reference.pdb]. Parts that
    share no file follow one another, each whole. Lines may cross.

    With --to, only the jobs TARGET depends on; with --from, only those depending on TARGET; with
    both, the jobs between them."""
    try:
        lines = render.graph(_index(directory), styler(sys.stdout), to=to, start=start)
    except LookupError as e:
        raise click.ClickException(str(e)) from None
    click.echo("\n".join(lines))
