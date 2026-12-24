"""Manifest loading and validation.

teli reads the manifest together with the hosts file, ``~/.config/hosts.toml``
(see :mod:`teli.hosts`), which declares my accounts and their tags for several
tools.  Hosts and selectors are teli's; the nodes are read here.

Manifest layout (``~/.config/dots/config.toml``)::

    [node.NAME]
    kind = "toml-merge"        # copy | symlink | toml-merge | cmd
    where = "*"                # host selector (default: every host)
    needs = ["other-node"]     # upstream nodes
    transient = false          # intermediate: its output need not exist
    allow_tracked = false      # permit writing files a vcsh repo tracks
    ...                        # kind-specific options
"""

from dataclasses import dataclass, field
from pathlib import Path

from teli import Entity, Model, Schema, TeliError
from teli import hosts as teli_hosts

from .errors import ConfigError

# hosts_from named the file to take [hosts] from, before there was a hosts file.
SCHEMA = Schema(teli_hosts.HOSTS, settings=("node", "hosts_from"))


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
    model: Model
    nodes: dict[str, Node]
    warnings: list[str] = field(default_factory=list)

    def host(self, name: str | None = None) -> str | None:
        """A host's declared name, given that or an alias; by default this account's, None if it has none."""
        try:
            return teli_hosts.find(self.model, name).name
        except TeliError as exc:
            if name:
                raise ConfigError(str(exc)) from exc
            return None

    @property
    def _hosts(self) -> dict[str, Entity]:
        return {e.name: e for e in self.model.entities("hosts")}

    def tags_of(self, host: str) -> tuple[str, ...]:
        return tuple(e.tags) if (e := self._hosts.get(host)) else ()

    def matches(self, where: str, host: str) -> bool:
        """Whether a selector selects the host.  None does if it is not declared."""
        return host in {e.name for e in self.model.select("hosts", where)}

    def is_declared(self, host: str) -> bool:
        return host in self._hosts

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


def loads(text: str, path: Path | None = None) -> Config:
    path = path or Path("<string>")
    hosts_path = teli_hosts.default_path()
    try:
        model = SCHEMA.load(path, shared=[hosts_path], texts={path: text})
    except TeliError as exc:
        raise ConfigError(str(exc)) from exc
    warnings = list(model.warnings)
    if "hosts_from" in model.settings:
        warnings.append(f"{path}: hosts_from has no effect and can go; hosts are from {hosts_path}")

    def check_where(expr: str, what: str) -> None:
        try:
            model.selector("hosts", expr, what)
        except TeliError as exc:
            raise ConfigError(str(exc)) from exc

    from .kinds import registry  # late: kinds import this module

    nodes: dict[str, Node] = {}
    table = model.settings.get("node", {})
    if not isinstance(table, dict):
        raise ConfigError("node must be a table")
    for name, spec in table.items():
        if not isinstance(spec, dict):
            raise ConfigError(f"node.{name} must be a table")
        spec = dict(spec)
        kind = spec.pop("kind", None)
        if kind not in registry:
            raise ConfigError(f"node.{name}: unknown kind {kind!r} (have: {', '.join(sorted(registry))})")
        where = str(spec.pop("where", "*"))
        check_where(where, f"node.{name}.where")
        needs = tuple(str(n) for n in _as_list(spec.pop("needs", None), f"node.{name}.needs"))
        transient = bool(spec.pop("transient", False))
        allow_tracked = bool(spec.pop("allow_tracked", False))
        node = Node(name, kind, where, needs, transient, allow_tracked, spec)
        registry[kind].validate(node)
        for what, expr in registry[kind].selectors(node).items():
            check_where(expr, f"node.{name}.{what}")
        nodes[name] = node

    for node in nodes.values():
        for need in node.needs:
            if need not in nodes:
                raise ConfigError(f"node.{node.name}.needs: unknown node {need!r}")
    topo_order(nodes)  # reject cycles now
    return Config(path, model, nodes, warnings)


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
