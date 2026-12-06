"""Node-kind interface.

A kind turns a declared node into (a) a description of what the world should
look like (``evaluate``, side-effect free) and (b) the action that makes it so
(``apply``).  The engine owns all decisions about *whether* to apply.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import selector
from ..config import Node
from ..errors import ConfigError
from ..paths import Expander
from ..store import Stamp

KEY_OUT = "@key"  # Eval.out sentinel: the node's output digest is derived from its key


@dataclass
class Ctx:
    host: str
    tags: tuple[str, ...]
    expand: Expander
    state_dir: Path
    cache_dir: Path

    @property
    def names(self) -> frozenset[str]:
        return frozenset((self.host, *self.tags))

    def where(self, expr: str) -> bool:
        return selector.matches(expr, self.names)

    def path(self, text: str) -> Path:
        return Path(self.expand(text))


@dataclass
class Eval:
    """What a node wants, computed without side effects.

    key_parts   everything (besides the spec and upstream outputs) that should
                make the node run again when it changes, e.g. input digests.
    out         digest other nodes see as this node's output: known now for
                file kinds, ``KEY_OUT`` to derive it from the key, or ``None``
                if only running the node can tell.
    state       "ok" / "drift" for the world vs. the wish, "unknown" if the
                kind cannot or should not look (transient nodes).
    authoritative  if True, state "ok" means *nothing to do* even when the key
                changed; the engine only refreshes the stamp.
    """

    key_parts: dict
    out: str | None
    state: str = "unknown"
    authoritative: bool = False
    detail: str = ""
    diff: Callable[[], str] | None = None
    payload: Any = field(default=None, repr=False)


class Kind:
    name = ""
    version = 1

    def validate(self, node: Node) -> None:
        """Raise ConfigError for a malformed node.  Called at load time."""

    def evaluate(self, node: Node, ctx: Ctx, stamp: Stamp | None) -> Eval:
        raise NotImplementedError

    def apply(self, node: Node, ctx: Ctx, ev: Eval) -> str | None:
        """Make the world match.  Return the output digest (None: use the key's)."""
        raise NotImplementedError

    def present(self, node: Node, ctx: Ctx, stamp: Stamp | None) -> bool:
        """Is this (transient) node's output on disk and as recorded?"""
        return True

    def targets(self, node: Node, ctx: Ctx) -> list[Path]:
        """Files this node writes, for the tracked-by-vcsh guard."""
        return []


def check_opts(node: Node, required: set[str], optional: set[str]) -> None:
    have = set(node.opts)
    missing = required - have
    if missing:
        raise ConfigError(f"node.{node.name}: missing {', '.join(sorted(missing))}")
    unknown = have - required - optional
    if unknown:
        raise ConfigError(f"node.{node.name}: unknown option(s) {', '.join(sorted(unknown))}")


def as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def require_str(node: Node, key: str) -> str:
    val = node.opts.get(key)
    if not isinstance(val, str) or not val:
        raise ConfigError(f"node.{node.name}.{key} must be a non-empty string")
    return val


def require_strs(node: Node, key: str) -> list[str]:
    vals = as_list(node.opts.get(key))
    if not vals or not all(isinstance(v, str) and v for v in vals):
        raise ConfigError(f"node.{node.name}.{key} must be a string or non-empty list of strings")
    return vals
