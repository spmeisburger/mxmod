"""Control's value types (Click parameter types) and resource helpers."""

import click
import pytest

from mxmod_control.options import Memory, NProc, Numbers, Prefix, UsageError, number, resolve_nproc


def convert(t, value):
    return t.convert(value, None, None)


def test_numbers():
    t = Numbers(3, what="X,Y,R")
    assert convert(t, "1,2.5,3") == (1.0, 2.5, 3.0)
    for bad in ("1,2", "1,2,3,4", "1,,3", "a,b,c", "1, 2 ,"):
        with pytest.raises(click.BadParameter, match="expected X,Y,R"):
            convert(t, bad)


def test_numbers_check_and_variable_count():
    t = Numbers(
        None,
        what="pairs",
        min_count=4,
        even=True,
        check=lambda v: None if v[0] >= 0 else "negative",
    )
    assert convert(t, "0,1,2,3") == (0.0, 1.0, 2.0, 3.0)
    with pytest.raises(click.BadParameter, match="expected pairs"):
        convert(t, "0,1,2")
    with pytest.raises(click.BadParameter, match="negative"):
        convert(t, "-1,1,2,3")


def test_number_ranges():
    assert convert(number(above=0), "1.5") == 1.5
    with pytest.raises(click.BadParameter):
        convert(number(above=0), "0")
    assert convert(number(int, min=1), "3") == 3
    with pytest.raises(click.BadParameter):
        convert(number(int, min=1), "0")


def test_nproc():
    assert convert(NProc(), "4") == 4 and convert(NProc(), "-1") == -1
    with pytest.raises(click.BadParameter, match="not a core count"):
        convert(NProc(), "0")
    assert resolve_nproc(4, cores=8) == 4
    assert resolve_nproc(-1, cores=8) == 8
    assert resolve_nproc(-2, cores=8) == 7
    with pytest.raises(UsageError, match="only 8 cores"):
        resolve_nproc(-9, cores=8)


@pytest.mark.parametrize(
    "text, expected",
    [("16G", 16 * 2**30), ("3.6G", int(3.6 * 2**30)), ("3600M", 3600 * 2**20), ("1T", 2**40)],
)
def test_memory(text, expected):
    assert convert(Memory(), text) == expected


@pytest.mark.parametrize("text", ["16", "16GB", "16g", "G", "-1G", "0G"])
def test_memory_errors(text):
    with pytest.raises(click.BadParameter):
        convert(Memory(), text)


@pytest.mark.parametrize("text", ["", "a/b", ".", ".."])
def test_prefix_errors(text):
    with pytest.raises(click.BadParameter):
        convert(Prefix(), text)
