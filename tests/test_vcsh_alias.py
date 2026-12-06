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


@pytest.mark.parametrize("sub", ["push", "pull", "commit"])
def test_help_lists_aliases(sub):
    out = CliRunner().invoke(main, ["--help"]).output
    assert sub in out and f"vcsh dots {sub}" in out


def test_missing_vcsh_is_a_clean_error(monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    res = CliRunner().invoke(main, ["pull"])
    assert res.exit_code == 2 and "vcsh not found" in res.output


@pytest.fixture
def fake_vcsh(tmp_path):
    """A `vcsh` that records its argv, one per line, and exits with status 7."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "argv.log"
    script = bindir / "vcsh"
    script.write_text(f'#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a" >> {log}; done\nexit 7\n')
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
        (["pull"], ["dots", "pull"]),
        (["push", "origin", "master"], ["dots", "push", "origin", "master"]),
        (["commit", "-a", "-m", "two words"], ["dots", "commit", "-a", "-m", "two words"]),
        (["pull", "--rebase", "--autostash"], ["dots", "pull", "--rebase", "--autostash"]),
    ],
)
def test_alias_execs_vcsh_with_args_and_its_exit_status(fake_vcsh, args, expect):
    bindir, log = fake_vcsh
    proc = dots_process(bindir, *args)
    assert proc.returncode == 7  # vcsh's own status, via exec
    assert log.read_text().splitlines() == expect
