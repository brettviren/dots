import os
import tomllib

from conftest import World

APP_CONFIG = '''auth_token = "SECRET"   # written by the app
cursor_secret = "S2"

[agents]
  [agents.claude]
    dirs = ["/a"]

[[remote_hosts]]
host = "stale"
transport = "ssh"
'''

HOSTS = '''
[hosts.haiku]
tags = ["home"]
[hosts.hokum]
tags = ["home"]
[hosts.hierocles]
tags = ["work"]
[hosts.wcgpu0]
tags = ["work"]
'''

# The scenario from the original request.  pull-X.toml is included on exactly
# the hosts that pull from X:
#   haiku, hokum -> everyone in the set but themselves
#   hierocles    -> wcgpu0 only
#   wcgpu0       -> nobody
PULLED_BY = {
    "haiku": "hokum",
    "hokum": "haiku",
    "hierocles": "haiku,hokum",
    "wcgpu0": "haiku,hokum,hierocles",
}
EXPECTED = {
    "haiku": ["hokum", "hierocles", "wcgpu0"],
    "hokum": ["haiku", "hierocles", "wcgpu0"],
    "hierocles": ["wcgpu0"],
    "wcgpu0": [],
}
MANIFEST = '''
[node.agentsview-config]
kind = "toml-merge"
target = "{root}/agentsview/config.toml"
owns = ["remote_hosts"]
''' + "".join(
    f'''
[[node.agentsview-config.sources]]
path = "{{root}}/frag/pull-{h}.toml"
where = "{w}"
'''
    for h, w in PULLED_BY.items()
)


def fragments(world: World):
    for h in ("haiku", "hokum", "hierocles", "wcgpu0"):
        world.write(f"frag/pull-{h}.toml", f'[[remote_hosts]]\nhost = "{h}"\ntransport = "ssh"\n')


def hosts_after(world: World):
    data = tomllib.loads(world.read("agentsview/config.toml"))
    return [h["host"] for h in data.get("remote_hosts", [])]


def run_as(world, host):
    world.write("agentsview/config.toml", APP_CONFIG)
    cfg = world.cfg(MANIFEST, HOSTS)
    rep = world.run(cfg, host)
    assert rep.status()["agentsview-config"] == "applied", rep.results
    return hosts_after(world)


def test_unowned_content_survives_byte_for_byte(world):
    fragments(world)
    run_as(world, "hokum")
    text = world.read("agentsview/config.toml")
    assert 'auth_token = "SECRET"   # written by the app' in text
    assert '    dirs = ["/a"]' in text
    assert "stale" not in text


def test_requested_scenario(tmp_path):
    for host, want in EXPECTED.items():
        w = World(tmp_path / host)
        fragments(w)
        w.write("agentsview/config.toml", APP_CONFIG)
        w.run(w.cfg(MANIFEST, HOSTS), host)
        assert hosts_after(w) == want, host


def test_second_run_is_clean_and_does_not_touch_the_file(world):
    fragments(world)
    run_as(world, "hokum")
    target = world.root / "agentsview/config.toml"
    before = target.stat().st_mtime_ns
    rep = world.run(world.cfg(MANIFEST, HOSTS), "hokum")
    assert rep.status() == {"agentsview-config": "clean"}
    assert target.stat().st_mtime_ns == before


def test_owned_drift_is_repaired_unowned_edits_are_not(world):
    fragments(world)
    run_as(world, "hokum")
    path = world.root / "agentsview/config.toml"
    path.write_text(path.read_text().replace('cursor_secret = "S2"', 'cursor_secret = "CHANGED"'))
    assert world.run(world.cfg(MANIFEST, HOSTS), "hokum").status() == {"agentsview-config": "clean"}
    assert "CHANGED" in world.read("agentsview/config.toml")
    # now the app (or a human) rewrites the owned key
    path.write_text(path.read_text() + '\n[[remote_hosts]]\nhost = "intruder"\n')
    rep = world.run(world.cfg(MANIFEST, HOSTS), "hokum")
    assert rep.status() == {"agentsview-config": "applied"}
    assert "intruder" not in world.read("agentsview/config.toml")
    assert "CHANGED" in world.read("agentsview/config.toml")


def test_file_created_when_missing_with_private_mode(world):
    fragments(world)
    world.run(world.cfg(MANIFEST, HOSTS), "hokum")
    path = world.root / "agentsview/config.toml"
    assert hosts_after(world) == EXPECTED["hokum"]
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_existing_mode_is_preserved(world):
    fragments(world)
    world.write("agentsview/config.toml", APP_CONFIG)
    path = world.root / "agentsview/config.toml"
    path.chmod(0o640)
    world.run(world.cfg(MANIFEST, HOSTS), "hokum")
    assert oct(path.stat().st_mode & 0o777) == "0o640"


def test_all_absent_deletes_owned_key(world):
    fragments(world)
    world.write("agentsview/config.toml", APP_CONFIG)
    world.run(world.cfg(MANIFEST, HOSTS), "wcgpu0")
    assert "remote_hosts" not in world.read("agentsview/config.toml")
    assert 'auth_token = "SECRET"' in world.read("agentsview/config.toml")


def test_unowned_key_in_fragment_is_an_error(world):
    world.write("frag/pull-haiku.toml", 'bogus = 1\n[[remote_hosts]]\nhost="x"\n')
    for h in ("hokum", "hierocles", "wcgpu0"):
        world.write(f"frag/pull-{h}.toml", "")
    rep = world.run(world.cfg(MANIFEST, HOSTS), "hokum")
    assert rep.results["agentsview-config"].status == "failed"
    assert "bogus" in rep.results["agentsview-config"].reason


def test_invalid_target_is_refused_not_clobbered(world):
    fragments(world)
    world.write("agentsview/config.toml", "this is = = not toml")
    rep = world.run(world.cfg(MANIFEST, HOSTS), "hokum")
    assert rep.results["agentsview-config"].status == "failed"
    assert world.read("agentsview/config.toml") == "this is = = not toml"


def test_missing_fragment_fails_unless_optional(world):
    rep = world.run(world.cfg(MANIFEST, HOSTS), "hokum")
    assert rep.results["agentsview-config"].status == "failed"
    opt = MANIFEST.replace("[[node.agentsview-config.sources]]", "[[node.agentsview-config.sources]]\noptional = true")
    rep = world.run(world.cfg(opt, HOSTS), "hokum")
    # nothing exists, so nothing is wanted: no file is created
    assert rep.results["agentsview-config"].status == "adopted"
    assert not (world.root / "agentsview/config.toml").exists()


def test_arrays_concatenate_and_tables_merge(world):
    world.write("a.toml", '[agents.claude]\ndirs = ["/a"]\nx = 1\n')
    world.write("b.toml", '[agents.claude]\ndirs = ["/a", "/b"]\nx = 2\n')
    cfg = world.cfg(
        '''
[node.n]
kind = "toml-merge"
target = "{root}/t.toml"
owns = ["agents.claude"]
[[node.n.sources]]
path = "{root}/a.toml"
[[node.n.sources]]
path = "{root}/b.toml"
'''
    )
    world.run(cfg)
    data = tomllib.loads(world.read("t.toml"))
    assert data == {"agents": {"claude": {"dirs": ["/a", "/b"], "x": 2}}}


def test_comment_only_fragment_change_adopts_and_does_not_rerun_downstream(world):
    fragments(world)
    manifest = MANIFEST + f'''
[node.restart]
kind = "cmd"
needs = ["agentsview-config"]
run = "{{counter}}"
'''.replace("{counter}", "mkdir -p {root}/runs && echo x >> {root}/runs/restart")
    cfg = world.cfg(manifest, HOSTS)
    world.run(cfg, "hokum")
    assert world.runs("restart") == 1
    # a comment in a fragment: different bytes, identical wishes
    p = world.root / "frag/pull-haiku.toml"
    p.write_text("# just a note\n" + p.read_text())
    rep = world.run(cfg, "hokum")
    assert rep.status() == {"agentsview-config": "adopted", "restart": "clean"}
    assert world.runs("restart") == 1
    # a real change does restart
    (world.root / "frag/pull-haiku.toml").write_text('[[remote_hosts]]\nhost = "haiku2"\n')
    rep = world.run(cfg, "hokum")
    assert rep.status() == {"agentsview-config": "applied", "restart": "applied"}
    assert world.runs("restart") == 2


def test_aot_rendering_is_array_of_tables(world):
    fragments(world)
    run_as(world, "hokum")
    assert "[[remote_hosts]]" in world.read("agentsview/config.toml")


def test_lock_option_is_taken_and_released(world):
    fragments(world)
    cfg = world.cfg(MANIFEST.replace('owns = ["remote_hosts"]', 'owns = ["remote_hosts"]\nlock = "{root}/agentsview/config.toml.lock"'), HOSTS)
    assert world.run(cfg, "hokum").status() == {"agentsview-config": "applied"}
    assert (world.root / "agentsview/config.toml.lock").exists()
