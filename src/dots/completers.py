"""Shell completion of node and host names, from the manifest and the hosts file.

These run while a command line is being typed, so whatever goes wrong they say nothing.
"""

import click
from click.shell_completion import CompletionItem

from . import app
from .config import Config


def _load(ctx: click.Context) -> tuple[Config, str | None]:
    """The manifest and the --host given; click does not run the group itself to complete."""
    given = ctx.find_root().params
    path = given.get("config")
    return app.load_config(path and path.expanduser()), given.get("host")


def complete_node(ctx: click.Context, param: click.Parameter, incomplete: str) -> list[CompletionItem]:
    """Nodes that are for the host."""
    try:
        cfg, host = _load(ctx)
        host = app.current_host(cfg, host)
        nodes = [n for n in cfg.nodes.values() if cfg.matches(n.where, host)]
    except Exception:  # a traceback would garble the command line being typed
        return []
    given = ctx.params.get(param.name) or ()
    return [CompletionItem(n.name, help=n.kind) for n in nodes
            if n.name.startswith(incomplete) and n.name not in given and not any(c.isspace() for c in n.name)]


def complete_host(ctx: click.Context, param: click.Parameter, incomplete: str) -> list[CompletionItem]:
    """Declared hosts, and their aliases."""
    try:
        cfg, _ = _load(ctx)
        found = {name: h["destination"] for h in cfg.model.entities("hosts") for name in (h.name, *h["aliases"])}
    except Exception:  # as above
        return []
    return [CompletionItem(name, help=dest) for name, dest in found.items() if name.startswith(incomplete)]
