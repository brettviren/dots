import os
import stat
import subprocess
import sys

import pytest
from click.testing import CliRunner

from dots import vcsh
from dots.cli import main


def test_argv():
    assert vcsh.argv("commit", ["-m", "a b"]) == ["vcsh", "dots", "commit", "-m", "a b"]
    assert vcsh.argv("sync", []) == ["clones", "--repo", "dots", "sync"]


@pytest.mark.parametrize("sub", ["push", "pull", "commit", "sync"])
def test_help_lists_aliases(sub):
    out = CliRunner().invoke(main, ["--help"]).output
    assert sub in out and " ".join(vcsh.argv(sub, [])) in out


@pytest.mark.parametrize("sub, program", [("pull", "vcsh"), ("sync", "clones")])
def test_missing_program_is_a_clean_error(monkeypatch, sub, program):
    monkeypatch.setenv("PATH", "/nonexistent")
    res = CliRunner().invoke(main, [sub])
    assert res.exit_code == 2 and f"{program} not found" in res.output


@pytest.fixture
def fakes(tmp_path):
    """A `vcsh` and a `clones` that record their argv, one per line, and exit with status 7."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "argv.log"
    for name in ("vcsh", "clones"):
        script = bindir / name
        script.write_text(f'#!/bin/sh\nfor a in {name} "$@"; do printf "%s\\n" "$a" >> {log}; done\nexit 7\n')
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return bindir, log


def dots_process(bindir, *args):
    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
    return subprocess.run(
        [sys.executable, "-c", "from dots import main; main()", *args], env=env, capture_output=True, text=True
    )


@pytest.mark.parametrize(
    "args,expect",
    [
        (["pull"], ["vcsh", "dots", "pull"]),
        (["push", "origin", "master"], ["vcsh", "dots", "push", "origin", "master"]),
        (["commit", "-a", "-m", "two words"], ["vcsh", "dots", "commit", "-a", "-m", "two words"]),
        (["pull", "--rebase", "--autostash"], ["vcsh", "dots", "pull", "--rebase", "--autostash"]),
        (["sync"], ["clones", "--repo", "dots", "sync"]),
    ],
)
def test_alias_execs_with_args_and_gives_its_exit_status(fakes, args, expect):
    bindir, log = fakes
    proc = dots_process(bindir, *args)
    assert proc.returncode == 7  # the command's own status, via exec
    assert log.read_text().splitlines() == expect
