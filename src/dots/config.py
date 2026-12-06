"""Manifest loading and validation.

Manifest layout (``~/.config/dots/config.toml``)::

    hosts_from = ["~/.config/dee/config.toml"]   # optional: borrow [hosts.*]

    [hosts.hokum]              # local declarations override borrowed ones
    tags = ["home"]

    [node.NAME]
    kind = "toml-merge"        # copy | symlink | toml-merge | cmd
    where = "*"                # host selector (default: every host)
    needs = ["other-node"]     # upstream nodes
    transient = false          # intermediate: its output need not exist
    allow_tracked = false      # permit writing files a vcsh repo tracks
    ...                        # kind-specific options
"""

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import selector
from .errors import ConfigError, SelectorError


@dataclass(frozen=True)
class Node:
    name: str
    kind: str
    where: str = "*"
    needs: tuple[str, ...] = ()
    transient: bool = False
    allow_tracked: bool = False
    opts: dict = field(default_factory=dict)


@dataclass
class Config:
    path: Path | None
    hosts: dict[str, tuple[str, ...]]
    nodes: dict[str, Node]

    def tags_of(self, host: str) -> tuple[str, ...]:
        return self.hosts.get(host, ())

    def order(self) -> list[str]:
        return topo_order(self.nodes)


def _as_list(value, what: str) -> list:
    if value is None:
        return []
    if isinstance(value, (str, int)):
        return [value]
    if isinstance(value, list):
        return value
    raise ConfigError(f"{what} must be a string or list")


def _hosts_from(table: dict) -> dict[str, tuple[str, ...]]:
    out = {}
    for name, spec in (table or {}).items():
        if not isinstance(spec, dict):
            raise ConfigError(f"hosts.{name} must be a table")
        tags = _as_list(spec.get("tags"), f"hosts.{name}.tags")
        out[name] = tuple(str(t) for t in tags)
    return out


def parse(data: dict, path: Path | None = None) -> Config:
    hosts: dict[str, tuple[str, ...]] = {}
    for ref in _as_list(data.get("hosts_from"), "hosts_from"):
        src = Path(os.path.expanduser(os.path.expandvars(str(ref))))
        try:
            with open(src, "rb") as fh:
                hosts.update(_hosts_from(tomllib.load(fh).get("hosts")))
        except FileNotFoundError:
            continue  # a borrowed manifest that is not on this host is fine
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{src}: {exc}") from exc
    hosts.update(_hosts_from(data.get("hosts")))

    from .kinds import registry  # late: kinds import this module

    nodes: dict[str, Node] = {}
    for name, spec in (data.get("node") or {}).items():
        if not isinstance(spec, dict):
            raise ConfigError(f"node.{name} must be a table")
        spec = dict(spec)
        kind = spec.pop("kind", None)
        if kind not in registry:
            raise ConfigError(f"node.{name}: unknown kind {kind!r} (have: {', '.join(sorted(registry))})")
        where = str(spec.pop("where", "*"))
        try:
            selector.parse(where)
        except SelectorError as exc:
            raise ConfigError(f"node.{name}.where: {exc}") from exc
        needs = tuple(str(n) for n in _as_list(spec.pop("needs", None), f"node.{name}.needs"))
        transient = bool(spec.pop("transient", False))
        allow_tracked = bool(spec.pop("allow_tracked", False))
        node = Node(name, kind, where, needs, transient, allow_tracked, spec)
        registry[kind].validate(node)
        nodes[name] = node

    for node in nodes.values():
        for need in node.needs:
            if need not in nodes:
                raise ConfigError(f"node.{node.name}.needs: unknown node {need!r}")
    topo_order(nodes)  # reject cycles now
    return Config(path, hosts, nodes)


def loads(text: str, path: Path | None = None) -> Config:
    try:
        return parse(tomllib.loads(text), path)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path or '<string>'}: {exc}") from exc


def load(path: Path) -> Config:
    try:
        text = Path(path).read_text()
    except FileNotFoundError as exc:
        raise ConfigError(f"no manifest at {path}") from exc
    return loads(text, Path(path))


def topo_order(nodes: dict[str, Node]) -> list[str]:
    """Dependency order, otherwise declaration order."""
    order: list[str] = []
    state: dict[str, int] = {}  # 1 visiting, 2 done

    def visit(name: str, trail: tuple[str, ...]):
        if state.get(name) == 2:
            return
        if state.get(name) == 1:
            raise ConfigError("dependency cycle: " + " -> ".join(trail + (name,)))
        state[name] = 1
        for need in nodes[name].needs:
            visit(need, trail + (name,))
        state[name] = 2
        order.append(name)

    for name in nodes:
        visit(name, ())
    return order
