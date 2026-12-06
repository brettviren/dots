"""``copy``: make ``target`` a regular file with the content of ``source``."""

import stat
from pathlib import Path

from ..atomic import write_atomic
from ..config import Node
from ..digest import path_digest
from ..errors import ConfigError, NodeError
from .base import Ctx, Eval, Kind, as_list, check_opts, require_str, require_strs


class CopyKind(Kind):
    """Options: ``source`` (path or candidate list, first existing wins),
    ``target``, optional ``mode`` (e.g. 0o600)."""

    name = "copy"

    def validate(self, node: Node) -> None:
        check_opts(node, {"source", "target"}, {"mode"})
        require_strs(node, "source")
        require_str(node, "target")
        if "mode" in node.opts and not isinstance(node.opts["mode"], int):
            raise ConfigError(f"node.{node.name}.mode must be an integer such as 0o600")

    def _source(self, node: Node, ctx: Ctx) -> Path:
        cands = [ctx.path(s) for s in as_list(node.opts["source"])]
        for cand in cands:
            if cand.is_file():
                return cand
        raise NodeError("no source file exists: " + ", ".join(map(str, cands)))

    def evaluate(self, node, ctx, stamp) -> Eval:
        src = self._source(node, ctx)
        digest = path_digest(src)
        target = ctx.path(node.opts["target"])
        mode = node.opts.get("mode")
        parts = {"source": str(src), "source_digest": digest, "target": str(target)}
        if node.transient:
            return Eval(parts, digest, "unknown")
        state, detail = "ok", ""
        if target.is_symlink():
            state, detail = "drift", "target is a symlink"
        elif target.is_dir():
            raise NodeError(f"target {target} is a directory")
        elif not target.exists():
            state, detail = "drift", "target missing"
        elif path_digest(target) != digest:
            state, detail = "drift", "content differs"
        elif mode is not None and stat.S_IMODE(target.stat().st_mode) != mode:
            state, detail = "drift", "mode differs"
        return Eval(parts, digest, state, authoritative=True, detail=detail, payload=src)

    def apply(self, node, ctx, ev) -> str:
        src: Path = ev.payload or self._source(node, ctx)
        target = ctx.path(node.opts["target"])
        data = src.read_bytes()
        mode = node.opts.get("mode")
        if mode is None and target.is_file() and not target.is_symlink():
            mode = stat.S_IMODE(target.stat().st_mode)
        write_atomic(target, data, mode)
        return path_digest(target)

    def present(self, node, ctx, stamp) -> bool:
        target = ctx.path(node.opts["target"])
        return bool(stamp) and path_digest(target) == stamp.out

    def targets(self, node, ctx) -> list[Path]:
        return [ctx.path(node.opts["target"])]
