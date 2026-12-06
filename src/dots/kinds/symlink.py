"""``symlink``: make ``link`` point at the first existing candidate in ``to``.

``to = ["x.@host", "x.default"]`` is the usual per-host override pattern.
"""

import os
from pathlib import Path

from ..atomic import symlink_atomic
from ..config import Node
from ..digest import path_digest
from ..errors import ConfigError, NodeError
from .base import Ctx, Eval, Kind, as_list, check_opts, require_str, require_strs


class SymlinkKind(Kind):
    """Options: ``link``, ``to`` (path or candidate list), ``relative``
    (default false), ``force`` (replace a non-symlink at ``link``; default false)."""

    name = "symlink"

    def validate(self, node: Node) -> None:
        check_opts(node, {"link", "to"}, {"relative", "force"})
        require_str(node, "link")
        require_strs(node, "to")
        if node.transient:
            raise ConfigError(f"node.{node.name}: symlink nodes cannot be transient")

    def _dest(self, node: Node, ctx: Ctx) -> Path:
        cands = [ctx.path(s) for s in as_list(node.opts["to"])]
        for cand in cands:
            if cand.exists():
                return cand
        raise NodeError("no link target exists: " + ", ".join(map(str, cands)))

    def _value(self, node: Node, ctx: Ctx, dest: Path) -> str:
        link = ctx.path(node.opts["link"])
        if node.opts.get("relative", False):
            return os.path.relpath(dest, link.parent)
        return str(dest)

    def evaluate(self, node, ctx, stamp) -> Eval:
        dest = self._dest(node, ctx)
        value = self._value(node, ctx, dest)
        link = ctx.path(node.opts["link"])
        digest = path_digest(dest)
        parts = {"link": str(link), "value": value, "dest_digest": digest}
        if link.is_symlink():
            cur = os.readlink(link)
            state, detail = ("ok", "") if cur == value else ("drift", f"points to {cur}")
        elif link.exists():
            state, detail = "drift", "exists and is not a symlink"
        else:
            state, detail = "drift", "link missing"
        return Eval(parts, digest, state, authoritative=True, detail=detail, payload=value)

    def apply(self, node, ctx, ev) -> str:
        link = ctx.path(node.opts["link"])
        if link.exists() and not link.is_symlink() and not node.opts.get("force", False):
            raise NodeError(f"{link} exists and is not a symlink (set force = true to replace it)")
        if link.is_dir() and not link.is_symlink():
            raise NodeError(f"{link} is a directory; refusing to replace it")
        symlink_atomic(link, ev.payload)
        return path_digest(self._dest(node, ctx))

    def targets(self, node, ctx) -> list[Path]:
        return [ctx.path(node.opts["link"])]
