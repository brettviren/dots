import subprocess
import threading
import time

import pytest
from click.testing import CliRunner

from dots import app, install
from dots.atomic import flock
from dots.cli import main
from dots.errors import LockTimeout
from dots.tracked import tracked_files

MANIFEST = '''
[hosts.hokum]
tags = ["home"]

[node.cfg]
kind = "copy"
source = "{root}/src"
target = "{root}/dst"

[node.reload]
kind = "cmd"
needs = ["cfg"]
run = "echo x >> {root}/reloads"
'''


@pytest.fixture
def env(world, monkeypatch):
    world.write("src", "1")
    cfgfile = world.write("config/dots/config.toml", MANIFEST.replace("{root}", str(world.root)))
    for k, v in {
        "DOTS_CONFIG": cfgfile,
        "DOTS_STATE_DIR": world.state,
        "DOTS_CACHE_DIR": world.cache,
        "DOTS_VCSH_DIR": world.root / "no-vcsh",
        "XDG_CONFIG_HOME": world.root / "config",
        "DOTS_HOST": "hokum",
    }.items():
        monkeypatch.setenv(k, str(v))
    return world


def dots(*args):
    return CliRunner().invoke(main, list(args))


def test_help_without_args():
    res = dots()
    assert "Deploy per-host config fragments" in res.output


def test_plan_apply_plan_roundtrip_and_exit_codes(env):
    res = dots("plan", "--check")
    assert res.exit_code == 1 and "would-apply" in res.output
    assert not (env.root / "dst").exists()
    res = dots("apply")
    assert res.exit_code == 0 and "applied" in res.output
    assert env.read("dst") == "1" and env.read("reloads") == "x\n"
    res = dots("plan", "--check")
    assert res.exit_code == 0 and "up to date" in res.output
    res = dots("apply")
    assert "up to date" in res.output and env.read("reloads") == "x\n"


def test_apply_exit_code_on_failure(env):
    (env.root / "src").unlink()
    res = dots("apply")
    assert res.exit_code == 1 and "failed" in res.output


def test_bad_manifest_is_a_clean_error(env, monkeypatch):
    bad = env.write("bad.toml", '[node.a]\nkind="nope"\n')
    res = dots("-c", str(bad), "plan")
    assert res.exit_code == 2 and "unknown kind" in res.output


def test_status_and_lint(env):
    dots("apply")
    res = dots("status")
    assert "cfg" in res.output and "never" not in res.output
    assert dots("lint").exit_code == 0


def test_lint_flags_tracked_target(env, monkeypatch):
    home = env.root / "home"
    home.mkdir()
    repos = env.root / "vcsh/repo.d"
    gitdir = repos / "dots.git"
    subprocess.run(["git", "init", "-q", "--bare", str(gitdir)], check=True)
    (home / "dst").write_text("tracked")
    subprocess.run(["git", f"--git-dir={gitdir}", f"--work-tree={home}", "add", "dst"], check=True, cwd=home)
    assert tracked_files(repos, home) == {str(home / "dst"): "dots"}

    monkeypatch.setenv("DOTS_VCSH_DIR", str(repos))
    monkeypatch.setenv("HOME", str(home))
    text = (env.root / "config/dots/config.toml").read_text().replace(str(env.root / "dst"), str(home / "dst"))
    cfg = env.write("lint.toml", text)
    res = dots("-c", str(cfg), "lint")
    assert res.exit_code == 1
    assert "tracked by vcsh repo 'dots'" in res.output


def test_undeclared_account_is_left_alone(env, monkeypatch):
    monkeypatch.delenv("DOTS_HOST")
    monkeypatch.setattr("socket.gethostname", lambda: "stranger.example.org")
    res = dots("apply")
    assert res.exit_code == 0 and "host stranger (not in " in res.output and "up to date" in res.output
    assert not (env.root / "dst").exists() and not (env.root / "reloads").exists()
    res = dots("--host", "stranger", "apply")
    assert res.exit_code == 2 and "no host 'stranger'" in res.output


def test_tracked_files_ignores_hook_git_env(env, monkeypatch):
    monkeypatch.setenv("GIT_DIR", "/nonexistent")
    monkeypatch.setenv("GIT_WORK_TREE", "/nonexistent")
    assert tracked_files(env.root / "none", env.root) == {}


def test_kick_during_apply_triggers_another_pass(env):
    cfgtext = (env.root / "config/dots/config.toml").read_text() + f'''
[node.kicker]
kind = "cmd"
run = "touch {env.state}/pending"
'''
    cfg = app.load_config(env.write("k.toml", cfgtext))
    reports = app.apply(cfg, "hokum")
    assert len(reports) == 2
    assert reports[1].status()["kicker"] == "clean"
    assert not app.pending_file().exists()


def test_kick_command_creates_marker(env):
    assert dots("kick").exit_code == 0
    assert app.pending_file().exists()


def test_flock_excludes_and_times_out(tmp_path):
    lock = tmp_path / "l"
    holding, release = threading.Event(), threading.Event()

    def hold():
        with flock(lock):
            holding.set()
            release.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    holding.wait(5)
    start = time.monotonic()
    with pytest.raises(LockTimeout):
        with flock(lock, timeout=0.2):
            pass
    assert time.monotonic() - start >= 0.2
    release.set()
    t.join()
    with flock(lock, timeout=1):
        pass


def test_no_wait_gives_up_when_another_apply_runs(env):
    res_holder = {}
    holding, release = threading.Event(), threading.Event()

    def hold():
        with flock(env.state / "apply.lock"):
            holding.set()
            release.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    holding.wait(5)
    res_holder["r"] = dots("apply", "--no-wait")
    release.set()
    t.join()
    assert res_holder["r"].exit_code == 2 and "could not lock" in res_holder["r"].output


def test_install_renders_and_writes_units(env):
    units = install.install(exe="/x/bin/dots", with_dee=True)
    names = {p.name for p in units}
    assert names == {"dots-apply.service", "dots-apply.path", "10-dots.conf"}
    service = next(t for p, t in units.items() if p.name == "dots-apply.service")
    assert "ExecStart=/x/bin/dots apply" in service and "OnFailure=dee-notify@%n.service" in service
    path = next(t for p, t in units.items() if p.name == "dots-apply.path")
    assert f"PathExists={env.state}/pending" in path
    for p, t in units.items():
        assert p.read_text() == t
        assert str(p).startswith(str(env.root / "config/systemd/user"))


def test_install_dry_run_writes_nothing(env):
    units = install.install(exe="dots", with_dee=False, dry_run=True)
    assert all(not p.exists() for p in units)
    assert all("dee" not in t for t in units.values())


def test_verbose_after_subcommand_shows_diff(env):
    res = dots("plan", "-v")
    assert res.exit_code == 0 and "excluded" not in res.output
    env.write("src", "1")
    dots("apply")
    env.write("src", "2")
    res = dots("plan", "-v")
    assert "would-apply" in res.output and "reload" in res.output


def test_failed_node_is_not_counted_as_a_change(env):
    (env.root / "src").unlink()
    res = dots("plan")
    assert res.exit_code == 1 and "failed or blocked" in res.output and "would change" not in res.output.replace("nothing else would change", "")
