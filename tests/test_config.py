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


def test_transient_rules():
    with pytest.raises(ConfigError, match="transient"):
        config.loads('[node.a]\nkind="cmd"\nrun="true"\ntransient=true\n')
    with pytest.raises(ConfigError, match="transient"):
        config.loads('[node.a]\nkind="symlink"\nlink="/x"\nto="/y"\ntransient=true\n')


def test_hosts_borrowed_and_overridden(tmp_path):
    other = tmp_path / "dee.toml"
    other.write_text('[hosts.a]\ntags=["x"]\n[hosts.b]\ntags=["y"]\n')
    cfg = config.loads(f'hosts_from=["{other}", "{tmp_path}/missing.toml"]\n[hosts.b]\ntags=["z"]\n')
    assert cfg.tags_of("a") == ("x",)
    assert cfg.tags_of("b") == ("z",)
    assert cfg.tags_of("nobody") == ()


def test_topo_order_respects_needs_then_declaration():
    cfg = config.loads(
        '[node.c]\nkind="cmd"\nrun="true"\nneeds=["a"]\n'
        '[node.a]\nkind="cmd"\nrun="true"\n'
        '[node.b]\nkind="cmd"\nrun="true"\n'
    )
    assert cfg.order() == ["a", "c", "b"]
