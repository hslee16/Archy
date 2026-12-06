"""Shapes the gate census reads: exits, guards, Click levers."""

import os
import sys

import click


@click.command()
@click.option("--strict", "-s", is_flag=True)
@click.option("-f", "--fail", "--fail-on-any", "failing", is_flag=True)
@click.option("--on/--no-on", default=False)
def check(strict, failing, on):
    if strict:
        sys.exit(1)
    elif failing:
        sys.exit(2)
    else:
        sys.exit(3)
    if on:
        raise SystemExit(4)


@click.command()
@click.option("--bad flag!", "weird")
@click.option("-q")
def odd_flags(weird, q):
    if weird:
        os._exit(5)
    if q:
        exit(6)


@click.command()
@click.option("--max-count", type=int, default=1)
@click.option("--dup", "twin")
@click.option("--duplicate", "twin")
@click.argument("target")
@click.option(3)
def misc(max_count, twin, target):
    if max_count and target:
        raise click.UsageError("bad")
    if twin:
        raise click.Abort


def levers(config, strict, only=False):
    if config.zeta and config.alpha:
        sys.exit(1)
    if strict:
        raise SystemExit(2)
    if only:
        sys.exit(3 if only else 4)


def more_levers(args):
    if args:
        sys.exit("message")
    if len([]):
        raise SystemExit(True)


def successes(ctx):
    sys.exit()
    sys.exit(0)
    sys.exit(None)
    sys.exit(False)
    ctx.exit()
    raise SystemExit
    raise SystemExit()
    raise SystemExit(0)


def not_successes(ctx, code):
    ctx.exit(code=0)
    ctx.exit(0.0)
    raise SystemExit(0, "x")
    raise SystemExit(code)


def others(exc):
    raise ValueError("not an exit")
    raise exc
    raise
    print("not an exit")
    value = sys.exit(9)


def try_blocks():
    try:
        sys.stdout.flush()
    except OSError:
        sys.exit(11)
    else:
        sys.exit(12)
    finally:
        sys.exit(13)


def loops(items, ready):
    for item in items:
        sys.exit(14)
    else:
        sys.exit(15)
    while ready:
        with open("x"):
            sys.exit(16)


def matches(strict, ready):
    match strict:
        case [first] if ready:
            sys.exit(17)
        case _:
            sys.exit(18)


def nested_scopes():
    class Inner:
        sys.exit(19)

    def nested():
        sys.exit(20)


async def later(strict):
    if strict:
        async with strict:
            raise click.ClickException("no")
