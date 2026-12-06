"""``toml-merge``: own some keys of a TOML file that an application also edits.

The node declares ``owns``, a list of dotted key paths.  Those keys are set
from the fragments in ``sources`` (those whose ``where`` matches this host) and
**deleted** when no fragment provides them.  Every other key, comment and
bit of formatting in the target is left exactly as the application wrote it.

Merging fragments, per owned key, in order:

* tables merge recursively, later fragments winning on conflicts;
* arrays concatenate (identical elements once), so each fragment can
  contribute one ``[[remote_hosts]]`` entry;
* anything else: the later fragment wins.

A fragment that sets a key outside ``owns`` is an error: it would silently do
nothing, which is never what was meant.
"""

import difflib
import os
import stat
import tomllib
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError

from .. import selector
from ..atomic import flock, write_atomic
from ..config import Node
from ..digest import json_digest, sha
from ..errors import ConfigError, NodeError, SelectorError
from .base import Ctx, Eval, Kind, as_list, check_opts, require_str


def get_path(data: dict, dotted: str):
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def merge_values(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        out = dict(a)
        for k, v in b.items():
            out[k] = merge_values(a[k], v) if k in a else v
        return out
    if isinstance(a, list) and isinstance(b, list):
        out = list(a)
        out.extend(x for x in b if x not in out)
        return out
    return b


def unowned_keys(data: dict, owns: list[str], prefix: str = "") -> list[str]:
    """Dotted paths in ``data`` that no ``owns`` entry covers."""
    bad = []
    for key, val in data.items():
        path = prefix + key
        if path in owns:
            continue
        if isinstance(val, dict) and any(o.startswith(path + ".") for o in owns):
            bad.extend(unowned_keys(val, owns, path + "."))
        else:
            bad.append(path)
    return bad


def slice_of(data: dict, owns: list[str]) -> dict:
    out = {}
    for path in owns:
        found, val = get_path(data, path)
        out[path] = ["present", val] if found else ["absent"]
    return out


def _set_path(doc, parts: list[str], value) -> None:
    cur = doc
    for part in parts[:-1]:
        if part not in cur or not hasattr(cur[part], "keys"):
            cur[part] = tomlkit.table()
        cur = cur[part]
    cur[parts[-1]] = tomlkit.item(value)


def _del_path(doc, parts: list[str]) -> None:
    cur = doc
    for part in parts[:-1]:
        if part not in cur or not hasattr(cur[part], "keys"):
            return
        cur = cur[part]
    if parts[-1] in cur:
        del cur[parts[-1]]


def render(old_text: str, desired: dict) -> str:
    """Apply ``desired`` (a slice) to ``old_text``, touching only differing keys."""
    try:
        current = slice_of(tomllib.loads(old_text), list(desired))
        doc = tomlkit.parse(old_text)
    except (tomllib.TOMLDecodeError, TOMLKitError) as exc:
        raise NodeError(f"target is not valid TOML, refusing to touch it: {exc}") from exc
    for path, want in desired.items():
        if current[path] == want:
            continue
        parts = path.split(".")
        if want[0] == "present":
            _set_path(doc, parts, want[1])
        else:
            _del_path(doc, parts)
    new_text = tomlkit.dumps(doc)
    if slice_of(tomllib.loads(new_text), list(desired)) != desired:
        raise NodeError("internal error: rendered TOML does not match the wanted keys")
    return new_text


class TomlMergeKind(Kind):
    """Options: ``target``, ``owns`` (dotted key paths), ``sources`` (array of
    tables: ``path``, optional ``where``, optional ``optional``), optional
    ``lock`` (file to flock while writing) and ``mode`` (for a new file;
    default 0o600)."""

    name = "toml-merge"

    def validate(self, node: Node) -> None:
        check_opts(node, {"target", "owns", "sources"}, {"lock", "mode"})
        require_str(node, "target")
        owns = node.opts["owns"]
        if (
            not isinstance(owns, list)
            or not owns
            or not all(isinstance(o, str) and o and "" not in o.split(".") for o in owns)
        ):
            raise ConfigError(f"node.{node.name}.owns must be a non-empty list of dotted key paths")
        sources = node.opts["sources"]
        if not isinstance(sources, list) or not sources:
            raise ConfigError(f"node.{node.name}.sources must be a non-empty array of tables")
        for i, src in enumerate(sources):
            where = f"node.{node.name}.sources[{i}]"
            if not isinstance(src, dict) or not isinstance(src.get("path"), str):
                raise ConfigError(f"{where}: needs a string 'path'")
            extra = set(src) - {"path", "where", "optional"}
            if extra:
                raise ConfigError(f"{where}: unknown option(s) {', '.join(sorted(extra))}")
            try:
                selector.parse(str(src.get("where", "*")))
            except SelectorError as exc:
                raise ConfigError(f"{where}.where: {exc}") from exc
        if "lock" in node.opts:
            require_str(node, "lock")
        if "mode" in node.opts and not isinstance(node.opts["mode"], int):
            raise ConfigError(f"node.{node.name}.mode must be an integer such as 0o600")
        if node.transient:
            raise ConfigError(f"node.{node.name}: toml-merge nodes cannot be transient")

    def _target(self, node: Node, ctx: Ctx) -> Path:
        return ctx.path(node.opts["target"])

    def _desired(self, node: Node, ctx: Ctx):
        owns = list(node.opts["owns"])
        used, docs = [], []
        for spec in node.opts["sources"]:
            if not ctx.where(str(spec.get("where", "*"))):
                continue
            path = ctx.path(spec["path"])
            if not path.is_file():
                if spec.get("optional", False):
                    continue
                raise NodeError(f"fragment {path} does not exist")
            raw = path.read_bytes()
            try:
                data = tomllib.loads(raw.decode())
            except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
                raise NodeError(f"fragment {path}: {exc}") from exc
            bad = unowned_keys(data, owns)
            if bad:
                raise NodeError(f"fragment {path} sets keys this node does not own: {', '.join(bad)}")
            used.append({"path": str(path), "digest": sha(raw)})
            docs.append(data)
        desired = {}
        for path in owns:
            found, merged = False, None
            for data in docs:
                ok, val = get_path(data, path)
                if ok:
                    merged = merge_values(merged, val) if found else val
                    found = True
            desired[path] = ["present", merged] if found else ["absent"]
        return used, desired

    def _read(self, target: Path) -> str:
        try:
            return target.read_text()
        except FileNotFoundError:
            return ""

    def evaluate(self, node, ctx, stamp) -> Eval:
        target = self._target(node, ctx)
        used, desired = self._desired(node, ctx)
        owns = list(node.opts["owns"])
        old_text = self._read(target)
        try:
            current = slice_of(tomllib.loads(old_text), owns)
        except tomllib.TOMLDecodeError as exc:
            raise NodeError(f"target {target} is not valid TOML, refusing to touch it: {exc}") from exc
        differing = [p for p in owns if current[p] != desired[p]]
        state = "drift" if differing else "ok"
        detail = ""
        if differing:
            detail = "; ".join(self._describe(p, current[p], desired[p]) for p in differing)

        def diff() -> str:
            if not differing:
                return ""
            new_text = render(old_text, desired)
            return "".join(
                difflib.unified_diff(
                    old_text.splitlines(True),
                    new_text.splitlines(True),
                    f"{target} (current)",
                    f"{target} (wanted)",
                )
            )

        return Eval(
            {"target": str(target), "fragments": used},
            json_digest(desired),
            state,
            authoritative=True,
            detail=detail,
            diff=diff,
            payload=desired,
        )

    @staticmethod
    def _describe(path: str, cur: list, want: list) -> str:
        def size(v):
            if v[0] == "absent":
                return "absent"
            if isinstance(v[1], list):
                n = len(v[1])
                return f"{n} {'entry' if n == 1 else 'entries'}"
            return "set"

        return f"{path}: {size(cur)} -> {size(want)}"

    def apply(self, node, ctx, ev) -> str:
        desired = ev.payload
        target = self._target(node, ctx)
        real = Path(os.path.realpath(target))

        def write():
            old_text = self._read(real)
            new_text = render(old_text, desired)
            if new_text == old_text:
                return
            if real.exists():
                mode = stat.S_IMODE(real.stat().st_mode)
            else:
                mode = node.opts.get("mode", 0o600)
            write_atomic(real, new_text.encode(), mode)

        if "lock" in node.opts:
            with flock(ctx.path(node.opts["lock"])):
                write()
        else:
            write()
        return json_digest(desired)

    def targets(self, node, ctx) -> list[Path]:
        return [self._target(node, ctx)]
