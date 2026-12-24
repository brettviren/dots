import pytest
from click.shell_completion import ShellComplete

from dots.cli import main

MANIFEST = """
[hosts.hokum]
aliases = ["hk"]
account = "me"
[hosts.haiku]
tags = ["small"]

[node.shell]
kind = "cmd"
run = "true"
[node.ssh]
kind = "cmd"
run = "true"
where = "small"
[node."two words"]
kind = "cmd"
run = "true"
"""


def complete(*args, incomplete=""):
    items = ShellComplete(main, {}, "dots", "").get_completions(list(args), incomplete)
    return {i.value: i.help for i in items}


@pytest.fixture
def manifest(tmp_path, monkeypatch):
    path = tmp_path / "m.toml"
    path.write_text(MANIFEST)
    monkeypatch.setenv("DOTS_CONFIG", str(path))
    monkeypatch.setenv("DOTS_HOST", "haiku")
    return path


def test_nodes_are_those_for_the_host(manifest):
    assert complete("plan") == {"shell": "cmd", "ssh": "cmd"}
    assert complete("--host", "hk", "apply") == {"shell": "cmd"}
    assert complete("--host", "nowhere", "apply") == {}


def test_nodes_filter(manifest):
    assert list(complete("apply", incomplete="ss")) == ["ssh"]
    assert list(complete("apply", "ssh")) == ["shell"]
    assert list(complete("apply", "ssh", "--force")) == ["shell", "ssh"]
    assert list(complete("apply", "--force", "ssh", "--force")) == ["shell"]


def test_config_option(manifest, monkeypatch):
    monkeypatch.delenv("DOTS_CONFIG")
    assert complete("plan") == {}
    assert list(complete("-c", str(manifest), "plan")) == ["shell", "ssh"]
    monkeypatch.setenv("HOME", str(manifest.parent))
    assert list(complete("-c", "~/m.toml", "plan")) == ["shell", "ssh"]


def test_hosts(manifest):
    assert complete("--host") == {"hokum": "me@hokum", "hk": "me@hokum", "haiku": "haiku"}
    assert list(complete("--host", incomplete="ha")) == ["haiku"]


@pytest.mark.parametrize("text", [None, "not [valid toml", '[node.x]\nkind = "bogus"\n'])
def test_missing_or_broken(text, tmp_path, monkeypatch, capfd):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    if text:
        (tmp_path / "bad.toml").write_text(text)
        monkeypatch.setenv("DOTS_CONFIG", str(tmp_path / "bad.toml"))
    assert complete("plan") == complete("apply", "--force") == complete("--host") == {}
    assert list(home.iterdir()) == []
    assert capfd.readouterr() == ("", "")
