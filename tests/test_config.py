import pytest

from dots import config
from dots.errors import ConfigError


def test_cycle_rejected():
    with pytest.raises(ConfigError, match="cycle"):
        config.loads(
            '[node.a]\nkind="cmd"\nrun="true"\nneeds=["b"]\n[node.b]\nkind="cmd"\nrun="true"\nneeds=["a"]\n'
        )


def test_unknown_need_kind_option_and_selector():
    with pytest.raises(ConfigError, match="unknown node"):
        config.loads('[node.a]\nkind="cmd"\nrun="true"\nneeds=["zz"]\n')
    with pytest.raises(ConfigError, match="unknown kind"):
        config.loads('[node.a]\nkind="nope"\n')
    with pytest.raises(ConfigError, match="unknown option"):
        config.loads('[node.a]\nkind="cmd"\nrun="true"\nbogus=1\n')
    with pytest.raises(ConfigError, match="where"):
        config.loads('[node.a]\nkind="cmd"\nrun="true"\nwhere="a+"\n')
    with pytest.raises(ConfigError, match="node.a.where: nobody: not a name or tag in hosts"):
        config.loads('[node.a]\nkind="cmd"\nrun="true"\nwhere="nobody"\n')
    with pytest.raises(ConfigError, match=r"node.a.sources\[1\].where: nobody"):
        config.loads('[node.a]\nkind="toml-merge"\ntarget="t"\nowns=["x"]\n'
                     'sources=[{path="p"}, {path="p", where="!nobody"}]\n')  # fmt: skip
    with pytest.raises(ConfigError, match="unknown keys nodes"):
        config.loads("[nodes.a]\n")


def test_transient_rules():
    with pytest.raises(ConfigError, match="transient"):
        config.loads('[node.a]\nkind="cmd"\nrun="true"\ntransient=true\n')
    with pytest.raises(ConfigError, match="transient"):
        config.loads('[node.a]\nkind="symlink"\nlink="/x"\nto="/y"\ntransient=true\n')


def test_hosts_file(tmp_path, monkeypatch):
    hosts = tmp_path / "hosts.toml"
    hosts.write_text('[tags]\nlaptop.tags=["seat"]\n[hosts.a]\ntags=["laptop"]\naliases=["a2"]\n[hosts.b]\ncolour="red"\n')
    monkeypatch.setenv("HOSTS_CONFIG", str(hosts))
    cfg = config.loads('[node.n]\nkind="cmd"\nrun="true"\nwhere="seat"\n')
    assert cfg.tags_of("a") == ("laptop", "seat") and cfg.host("a2") == "a"
    assert cfg.matches("seat", "a") and not cfg.matches("seat", "b") and cfg.matches("!seat", "b")
    assert "colour" in cfg.warnings[0]  # a newer hosts file must not stop an older dots
    with pytest.raises(ConfigError, match="no host 'zz'"):
        cfg.host("zz")
    assert not any(cfg.matches(where, "zz") for where in ("*", "!seat"))


def test_hosts_from_is_ignored_but_said(tmp_path):
    (tmp_path / "old.toml").write_text('[hosts.a]\n')
    cfg = config.loads(f'hosts_from=["{tmp_path}/old.toml"]\n')
    assert not cfg.is_declared("a") and "hosts_from has no effect" in cfg.warnings[0]


def test_topo_order_respects_needs_then_declaration():
    cfg = config.loads(
        '[node.c]\nkind="cmd"\nrun="true"\nneeds=["a"]\n'
        '[node.a]\nkind="cmd"\nrun="true"\n'
        '[node.b]\nkind="cmd"\nrun="true"\n'
    )
    assert cfg.order() == ["a", "c", "b"]
