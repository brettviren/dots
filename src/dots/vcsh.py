"""Thin pass-through to vcsh and clones for what people do most with the dots repo."""

import os
import shutil
import sys
from typing import NoReturn

from .errors import DotsError

REPO = "dots"
ALIASES = {
    "push": ("vcsh", REPO, "push"),
    "pull": ("vcsh", REPO, "pull"),
    "commit": ("vcsh", REPO, "commit"),
    "sync": ("clones", "--repo", REPO, "sync"),  # on all hosts
}


def argv(sub: str, args) -> list[str]:
    return [*ALIASES[sub], *args]


def run(sub: str, args) -> NoReturn:
    """Replace this process with the command that ``dots SUB ARGS...`` stands for.

    exec, not a child process: the terminal, the commit-message editor and the
    exit status are then exactly that command's own.
    """
    cmd = argv(sub, args)
    exe = shutil.which(cmd[0])
    if exe is None:
        raise DotsError(f"{cmd[0]} not found on PATH")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(exe, cmd)
