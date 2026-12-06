"""Thin pass-through to ``vcsh dots ...`` for the commands people type most."""

import os
import shutil
import sys
from typing import NoReturn

from .errors import DotsError

REPO = "dots"
ALIASES = ("push", "pull", "commit")


def argv(sub: str, args) -> list[str]:
    return ["vcsh", REPO, sub, *args]


def run(sub: str, args) -> NoReturn:
    """Replace this process with ``vcsh dots SUB ARGS...``.

    exec, not a child process: the terminal, the commit-message editor and the
    exit status are then exactly vcsh's own.
    """
    exe = shutil.which("vcsh")
    if exe is None:
        raise DotsError("vcsh not found on PATH")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(exe, [exe, *argv(sub, args)[1:]])
