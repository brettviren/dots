"""The properties the design promises: idempotent, hermetic, early cutoff,
transient intermediates, safe failure."""

import os

from conftest import counter


def cmd(name, needs=(), inputs=(), outputs=(), transient=False, extra="", run=None, where=None):
    """TOML for a counting cmd node; optionally writes ``outputs`` from ``inputs``."""
    lines = [f"[node.{name}]", 'kind = "cmd"']
    if needs:
        lines.append("needs = [" + ", ".join(f'"{n}"' for n in needs) + "]")
    if inputs:
        lines.append("inputs = [" + ", ".join(f'"{{root}}/{i}"' for i in inputs) + "]")
    if outputs:
        lines.append("outputs = [" + ", ".join(f'"{{root}}/{o}"' for o in outputs) + "]")
    if transient:
        lines.append("transient = true")
    if where:
        lines.append(f'where = "{where}"')
    body = run or counter(name)
    if outputs and run is None:
        # "build": concatenate inputs into every output
        srcs = " ".join(f"{{root}}/{i}" for i in inputs) or "/dev/null"
        body += "".join(f" && cat {srcs} > {{root}}/{o}" for o in outputs)
    lines.append("run = '''" + body + "'''")
    if extra:
        lines.append(extra)
    return "\n".join(lines) + "\n"


def test_first_run_applies_everything_second_run_nothing(world):
    world.write("a.txt", "A")
    cfg = world.cfg(cmd("one", inputs=["a.txt"]) + cmd("two", needs=["one"]))
    assert world.run(cfg).status() == {"one": "applied", "two": "applied"}
    assert world.run(cfg).status() == {"one": "clean", "two": "clean"}
    assert (world.runs("one"), world.runs("two")) == (1, 1)


def test_own_input_change_runs_only_that_node_and_its_dependents(world):
    world.write("a.txt", "A")
    world.write("b.txt", "B")
    cfg = world.cfg(
        cmd("a", inputs=["a.txt"]) + cmd("b", inputs=["b.txt"]) + cmd("c", needs=["a", "b"])
    )
    world.run(cfg)
    world.write("b.txt", "B2")
    rep = world.run(cfg)
    assert rep.status() == {"a": "clean", "b": "applied", "c": "applied"}


def test_early_cutoff_downstream_skips_when_upstream_output_unchanged(world):
    world.write("a.txt", "A")
    cfg = world.cfg(
        cmd("build", inputs=["a.txt"], outputs=["out.txt"]) + cmd("use", needs=["build"])
    )
    world.run(cfg)
    # input changes, but the build output is byte-identical (cat of a file with same bytes,
    # then we make the input differ only by being a different file with the same content)
    world.write("a2.txt", "A")
    cfg2 = world.cfg(
        cmd("build", inputs=["a2.txt"], outputs=["out.txt"]) + cmd("use", needs=["build"])
    )
    rep = world.run(cfg2)
    assert rep.status() == {"build": "applied", "use": "clean"}
    assert world.runs("use") == 1


def test_stale_downstream_is_found_even_if_upstream_did_not_run(world):
    """Hermeticity: upstream clean must not imply downstream clean."""
    world.write("a.txt", "A")
    cfg = world.cfg(cmd("up", inputs=["a.txt"], outputs=["up.txt"]) + cmd("down", needs=["up"], outputs=["down.txt"], run=counter("down") + " && echo d > {root}/down.txt"))
    world.run(cfg)
    os.unlink(world.root / "down.txt")
    rep = world.run(cfg)
    assert rep.status() == {"up": "clean", "down": "applied"}
    assert world.runs("up") == 1 and world.runs("down") == 2


def test_modified_output_is_rebuilt(world):
    world.write("a.txt", "A")
    cfg = world.cfg(cmd("b", inputs=["a.txt"], outputs=["o.txt"]))
    world.run(cfg)
    world.write("o.txt", "tampered")
    assert world.run(cfg).status() == {"b": "applied"}
    assert world.read("o.txt") == "A"


def test_definition_change_reruns_node(world):
    cfg1 = world.cfg(cmd("a", extra="timeout = 10"))
    cfg2 = world.cfg(cmd("a", extra="timeout = 11"))
    world.run(cfg1)
    assert world.run(cfg2).status() == {"a": "applied"}


def test_failure_blocks_dependents_and_is_retried(world):
    world.write("flag", "")
    cfg = world.cfg(
        cmd("bad", run="test -s {root}/flag") + cmd("after", needs=["bad"]) + cmd("independent")
    )
    rep = world.run(cfg)
    assert rep.status() == {"bad": "failed", "after": "blocked", "independent": "applied"}
    assert rep.failed
    world.write("flag", "ok")
    rep = world.run(cfg)
    assert rep.status() == {"bad": "applied", "after": "applied", "independent": "clean"}


def test_failed_command_does_not_record_a_stamp(world):
    cfg = world.cfg(cmd("bad", run="exit 3"))
    world.run(cfg)
    assert world.run(cfg).status() == {"bad": "failed"}


def test_check_command_forces_run_when_state_is_wrong(world):
    cfg = world.cfg(cmd("svc", extra="check = 'test -e {root}/ok'"))
    world.run(cfg)  # check fails (no file): runs
    assert world.run(cfg).status() == {"svc": "applied"}  # still failing: runs again
    world.write("ok", "")
    assert world.run(cfg).status() == {"svc": "clean"}


def test_where_excludes_node_and_dependents_ignore_it(world):
    cfg = world.cfg(cmd("a", where="elsewhere") + cmd("b", needs=["a"]))
    rep = world.run(cfg)
    assert rep.status() == {"a": "excluded", "b": "applied"}


def test_only_runs_closure(world):
    cfg = world.cfg(cmd("a") + cmd("b", needs=["a"]) + cmd("c"))
    rep = world.run(cfg, only=["b"])
    assert set(rep.status()) == {"a", "b"}


def test_force_runs_a_clean_node(world):
    cfg = world.cfg(cmd("a"))
    world.run(cfg)
    assert world.run(cfg, force=["a"]).status() == {"a": "applied"}
    assert world.runs("a") == 2


# ---- dry run ---------------------------------------------------------------


def test_dry_run_changes_nothing_and_reports(world):
    world.write("a.txt", "A")
    cfg = world.cfg(cmd("a", inputs=["a.txt"], outputs=["o.txt"]) + cmd("b", needs=["a"]))
    rep = world.run(cfg, dry_run=True)
    assert rep.status() == {"a": "would-apply", "b": "pending"}
    assert not (world.root / "o.txt").exists()
    assert not (world.state / "stamps.sqlite").exists()
    assert world.runs("a") == 0
    world.run(cfg)
    assert world.run(cfg, dry_run=True).status() == {"a": "clean", "b": "clean"}


def test_dry_run_predicts_downstream_of_file_kinds(world):
    world.write("src", "1")
    cfg = world.cfg(
        '[node.f]\nkind="copy"\nsource="{root}/src"\ntarget="{root}/dst"\n' + cmd("restart", needs=["f"])
    )
    world.run(cfg)
    world.write("src", "2")
    rep = world.run(cfg, dry_run=True)
    assert rep.status() == {"f": "would-apply", "restart": "would-apply"}
    assert world.read("dst") == "1"


# ---- transient intermediates ---------------------------------------------------

TRANSIENT = (
    cmd("prep", inputs=["src.txt"], outputs=["tmp/prep.txt"], transient=True)
    + cmd("c1", needs=["prep"], inputs=["c1.in"], outputs=["c1.out"], run=counter("c1") + " && cat {root}/tmp/prep.txt {root}/c1.in > {root}/c1.out")
    + cmd("c2", needs=["prep"], inputs=["c2.in"], outputs=["c2.out"], run=counter("c2") + " && cat {root}/tmp/prep.txt {root}/c2.in > {root}/c2.out")
)


def setup_transient(world):
    world.write("src.txt", "S")
    world.write("c1.in", "1")
    world.write("c2.in", "2")
    return world.cfg(TRANSIENT)


def test_transient_builds_on_first_run(world):
    cfg = setup_transient(world)
    rep = world.run(cfg)
    assert rep.status() == {"prep": "applied", "c1": "applied", "c2": "applied"}
    assert world.read("c1.out") == "S1" and world.read("c2.out") == "S2"


def test_deleting_a_transient_output_causes_no_work(world):
    cfg = setup_transient(world)
    world.run(cfg)
    os.unlink(world.root / "tmp/prep.txt")
    assert world.run(cfg).status() == {"prep": "clean", "c1": "clean", "c2": "clean"}
    assert not (world.root / "tmp/prep.txt").exists()
    assert world.runs("prep") == 1


def test_transient_is_rebuilt_on_demand_for_only_the_consumer_that_runs(world):
    cfg = setup_transient(world)
    world.run(cfg)
    os.unlink(world.root / "tmp/prep.txt")
    world.write("c1.in", "one")
    eng = world.engine(cfg)
    rep = eng.run()
    assert rep.status() == {"prep": "clean", "c1": "applied", "c2": "clean"}
    assert rep.rebuilt == ["prep"]
    assert world.read("c1.out") == "Sone"
    assert world.runs("c2") == 1
    assert world.runs("prep") == 2  # rebuilt once


def test_transient_input_change_reruns_all_consumers(world):
    cfg = setup_transient(world)
    world.run(cfg)
    world.write("src.txt", "T")
    rep = world.run(cfg)
    assert rep.status() == {"prep": "applied", "c1": "applied", "c2": "applied"}
    assert world.read("c1.out") == "T1" and world.read("c2.out") == "T2"


def test_transient_rebuild_is_shared_by_two_running_consumers(world):
    cfg = setup_transient(world)
    world.run(cfg)
    os.unlink(world.root / "tmp/prep.txt")
    world.write("c1.in", "x")
    world.write("c2.in", "y")
    rep = world.run(cfg)
    assert rep.status() == {"prep": "clean", "c1": "applied", "c2": "applied"}
    assert world.runs("prep") == 2  # not 3


def test_transient_dry_run_unknown_output_makes_consumers_pending(world):
    cfg = setup_transient(world)
    world.run(cfg)
    world.write("src.txt", "T")
    assert world.run(cfg, dry_run=True).status() == {"prep": "would-apply", "c1": "pending", "c2": "pending"}


# ---- copy and symlink ----------------------------------------------------------


def test_copy_and_drift(world):
    world.write("src", "v1")
    cfg = world.cfg('[node.f]\nkind="copy"\nsource="{root}/src"\ntarget="{root}/out/dst"\nmode=0o600\n')
    assert world.run(cfg).status() == {"f": "applied"}
    assert oct((world.root / "out/dst").stat().st_mode & 0o777) == "0o600"
    assert world.run(cfg).status() == {"f": "clean"}
    world.write("out/dst", "edited")
    assert world.run(cfg).status() == {"f": "applied"}
    assert world.read("out/dst") == "v1"
    world.write("src", "v2")
    assert world.run(cfg).status() == {"f": "applied"}


def test_copy_candidates_first_existing_wins(world):
    world.write("x.default", "default")
    cfg = world.cfg('[node.f]\nkind="copy"\nsource=["{root}/x.@host", "{root}/x.default"]\ntarget="{root}/dst"\n')
    world.run(cfg, "hokum")
    assert world.read("dst") == "default"
    world.write("x.hokum", "special")
    world.run(cfg, "hokum")
    assert world.read("dst") == "special"


def test_symlink_per_host_with_fallback(world):
    world.write("conf/app.default", "d")
    world.write("conf/app.haiku", "h")
    cfg = world.cfg(
        '[node.l]\nkind="symlink"\nlink="{root}/live/app"\nto=["{root}/conf/app.@host", "{root}/conf/app.default"]\n'
    )
    assert world.run(cfg, "haiku").status() == {"l": "applied"}
    assert os.readlink(world.root / "live/app") == str(world.root / "conf/app.haiku")
    assert world.run(cfg, "haiku").status() == {"l": "clean"}
    assert world.run(cfg, "hokum").status() == {"l": "applied"}  # same state dir, other host: key differs
    assert os.readlink(world.root / "live/app") == str(world.root / "conf/app.default")


def test_symlink_repaired_and_never_clobbers_a_real_file(world):
    world.write("conf/a", "a")
    cfg = world.cfg('[node.l]\nkind="symlink"\nlink="{root}/live/app"\nto="{root}/conf/a"\nrelative=true\n')
    world.run(cfg)
    assert os.readlink(world.root / "live/app") == "../conf/a"
    os.unlink(world.root / "live/app")
    world.write("live/app", "precious")
    rep = world.run(cfg)
    assert rep.status() == {"l": "failed"}
    assert world.read("live/app") == "precious"
    forced = cfg_force = world.cfg('[node.l]\nkind="symlink"\nlink="{root}/live/app"\nto="{root}/conf/a"\nforce=true\n')
    assert world.run(forced).status() == {"l": "applied"}


def test_symlink_target_content_change_propagates_downstream(world):
    world.write("conf/a", "1")
    cfg = world.cfg(
        '[node.l]\nkind="symlink"\nlink="{root}/live/app"\nto="{root}/conf/a"\n' + cmd("reload", needs=["l"])
    )
    world.run(cfg)
    world.write("conf/a", "2")
    assert world.run(cfg).status() == {"l": "adopted", "reload": "applied"}


# ---- guard ---------------------------------------------------------------------


def test_tracked_target_is_refused_unless_allowed(world):
    world.write("src", "x")
    text = '[node.f]\nkind="copy"\nsource="{root}/src"\ntarget="{root}/dst"\n'
    tracked = lambda: {str(world.root / "dst"): "dots"}
    rep = world.run(world.cfg(text), tracked=tracked)
    assert rep.results["f"].status == "failed" and "tracked by vcsh repo 'dots'" in rep.results["f"].reason
    assert not (world.root / "dst").exists()
    ok = world.run(world.cfg(text + "allow_tracked = true\n"), tracked=tracked)
    assert ok.status() == {"f": "applied"}
