"""Command line.  Parsing and printing only; logic lives in app/engine."""

import sys
from pathlib import Path

import click
from teli.hosts import default_path as hosts_file

from . import app, paths, vcsh
from .completers import complete_host, complete_node
from .completions import add_completions
from .errors import DotsError
from .install import install as do_install
from .tracked import tracked_files

STYLE = {
    "applied": "green",
    "rebuilt": "green",
    "adopted": "cyan",
    "would-apply": "yellow",
    "would-adopt": "cyan",
    "pending": "yellow",
    "failed": "red",
    "blocked": "red",
    "clean": None,
    "excluded": "bright_black",
}


def _line(r, verbose: bool) -> None:
    label = click.style(f"{r.status:<11}", fg=STYLE.get(r.status))
    extra = f"  [{r.detail}]" if r.detail and r.detail != r.reason else ""
    click.echo(f"  {label} {r.name:<28} {r.reason}{extra}".rstrip())
    if verbose and r.diff and r.status in ("would-apply", "would-adopt"):
        diff = r.diff()
        if diff:
            click.echo("".join("      " + ln for ln in diff.splitlines(True)).rstrip())


class State:
    def __init__(self, config: Path | None, host: str | None, verbose: bool):
        self.config_path = config
        self.host = host  # as asked for, until cfg() finds its declared name
        self.verbose = verbose

    def cfg(self):
        cfg = app.load_config(self.config_path)
        self.host = app.current_host(cfg, self.host)
        for w in cfg.warnings:
            click.echo(f"dots: warning: {w}", err=True)
        return cfg

    def header(self, cfg) -> None:
        about = " ".join(cfg.tags_of(self.host)) or "no tags"
        if not cfg.is_declared(self.host):
            about = f"not in {hosts_file()}, so nothing is for it"
        click.echo(f"dots: host {self.host} ({about})")

    def show(self, r) -> None:
        if r.status == "excluded" and not self.verbose:
            return
        if r.status == "clean" and not self.verbose:
            return
        _line(r, self.verbose)


@click.group(context_settings={"help_option_names": ["-h", "--help"]}, no_args_is_help=True)
@click.option("-c", "--config", type=click.Path(path_type=Path), help="Manifest [default: ~/.config/dots/config.toml].")
@click.option("--host", shell_complete=complete_host, help="Act as this host [default: $DOTS_HOST, or found by hostname and login].")
@click.option("-v", "--verbose", is_flag=True, help="Also list clean/excluded nodes; show diffs.")
@click.pass_context
def main(ctx, config, host, verbose):
    """Deploy per-host config fragments, idempotently.

    The manifest lists nodes (copy, symlink, toml-merge, cmd) forming a DAG.
    A node runs only when its recorded key (its definition, its inputs'
    content and its upstream nodes' outputs) changed or its target drifted.
    """
    ctx.obj = State(config, host, verbose)


add_completions(main, "dots")


def verbose_option(fn):
    """Accept -v after the subcommand as well as before it."""

    def set_verbose(ctx, param, value):
        if value:
            ctx.obj.verbose = True
        return value

    return click.option(
        "-v", "--verbose", is_flag=True, expose_value=False, callback=set_verbose, help="Also list clean/excluded nodes; show diffs."
    )(fn)


def _run(fn):
    try:
        fn()
    except DotsError as exc:
        click.echo(f"dots: error: {exc}", err=True)
        sys.exit(2)


@main.command()
@click.argument("nodes", nargs=-1, shell_complete=complete_node)
@click.option("--check", is_flag=True, help="Exit 1 if anything would change.")
@verbose_option
@click.pass_obj
def plan(st: State, nodes, check):
    """Show what `apply` would do; change nothing."""

    def go():
        cfg = st.cfg()
        st.header(cfg)
        report = app.plan(cfg, st.host, list(nodes) or None, on_result=st.show)
        n = sum(1 for r in report.results.values() if r.status in ("would-apply", "would-adopt", "pending"))
        bad = sum(1 for r in report.results.values() if r.status in ("failed", "blocked"))
        if bad:
            click.echo(f"{bad} node(s) failed or blocked")
        click.echo(f"{n} node(s) would change" if n else "up to date" if not bad else "nothing else would change")
        if report.failed or (check and report.changed):
            sys.exit(1)

    _run(go)


@main.command("apply")
@click.argument("nodes", nargs=-1, shell_complete=complete_node)
@click.option("--force", "forced", multiple=True, metavar="NODE", shell_complete=complete_node,
              help="Run NODE even if up to date (repeatable).")
@click.option("--no-wait", is_flag=True, help="Give up at once if another apply is running.")
@verbose_option
@click.pass_obj
def apply_cmd(st: State, nodes, forced, no_wait):
    """Make this host match the manifest."""

    def go():
        cfg = st.cfg()
        st.header(cfg)
        reports = app.apply(
            cfg, st.host, list(nodes) or None, forced, wait=0.0 if no_wait else 300.0, on_result=st.show
        )
        if reports and reports[-1].failed:
            sys.exit(1)
        if not any(r.status not in ("clean", "excluded") for rep in reports for r in rep.results.values()):
            click.echo("up to date")

    _run(go)


@main.command()
@click.pass_obj
def status(st: State):
    """List nodes for this host with when they were last applied."""
    import time

    from .store import Store

    def go():
        cfg = st.cfg()
        st.header(cfg)
        ctx = app.make_ctx(cfg, st.host)
        store = Store.open(ctx.state_dir / "stamps.sqlite", writable=False)
        stamps = store.all()
        for name in cfg.order():
            node = cfg.nodes[name]
            if not ctx.where(node.where):
                if st.verbose:
                    click.echo(f"  {'excluded':<11} {name:<28} where = {node.where!r}")
                continue
            stamp = stamps.get(name)
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp.ts)) if stamp else "never"
            tag = " (transient)" if node.transient else ""
            click.echo(f"  {node.kind:<11} {name:<28} applied {when}{tag}")

    _run(go)


@main.command()
@click.pass_obj
def lint(st: State):
    """Check the manifest, and for targets that vcsh also tracks."""

    def go():
        cfg = st.cfg()
        st.header(cfg)
        problems = len(cfg.warnings)
        ctx = app.make_ctx(cfg, st.host)
        from .kinds import registry

        tracked = tracked_files(paths.vcsh_repo_dir())
        for name, node in cfg.nodes.items():
            if node.allow_tracked:
                continue
            for target in registry[node.kind].targets(node, ctx):
                for cand in {str(target), str(target.resolve())}:
                    if cand in tracked:
                        click.echo(f"  error    {name}: {cand} is tracked by vcsh repo '{tracked[cand]}'")
                        problems += 1
        click.echo(f"{len(cfg.nodes)} node(s), {problems} problem(s)")
        if problems:
            sys.exit(1)

    _run(go)


@main.command()
def kick():
    """Ask for an apply: leaves the marker that dots-apply.path watches."""
    click.echo(f"kicked: {app.kick()}")


@main.command()
@click.option("--dee/--no-dee", "with_dee", default=None, help="Also order dots-apply before dee-sync [default: if dee exists].")
@click.option("--enable", is_flag=True, help="daemon-reload and enable --now dots-apply.path.")
@click.option("--exe", type=click.Path(readable=False), metavar="TEXT", help="Path of the dots executable for the unit [default: found on PATH].")
@click.option("-n", "--dry-run", is_flag=True, help="Print the units; write nothing.")
def install(with_dee, enable, exe, dry_run):
    """Write the systemd user units that run `dots apply` after kicks."""

    def go():
        units = do_install(exe, with_dee, enable, dry_run)
        for path, text in units.items():
            click.echo(f"{'would write' if dry_run else 'wrote'} {path}")
            if dry_run:
                click.echo("".join("    " + ln for ln in text.splitlines(True)))

    _run(go)


def _alias(sub: str) -> None:
    command = " ".join(vcsh.argv(sub, ()))

    @main.command(
        sub,
        context_settings={"ignore_unknown_options": True},
        short_help=f"Alias for `{command}`.",
        help=f"Alias for `{command}`; every further argument is passed through.",
    )
    @click.argument("args", nargs=-1, type=click.UNPROCESSED)
    def alias(args):
        _run(lambda: vcsh.run(sub, args))


for _sub in vcsh.ALIASES:
    _alias(_sub)
