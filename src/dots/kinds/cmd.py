"""``cmd``: run a command when what it depends on changes.

Without ``outputs`` it is a trigger (restart a service, rebuild an index): it
runs when its key changes, i.e. when any upstream node's output, any ``inputs``
file or its own definition changed.

With ``outputs`` it is a build step: it also re-runs if an output is missing or
was modified behind its back, unless ``transient = true``, in which case the
outputs may be deleted freely.  They are rebuilt only when a consumer that
actually needs to run requires them.

``check`` is an optional probe command; exit status 0 means "already in the
wanted state", anything else forces the node to run.
"""

import os
import subprocess
from pathlib import Path

from ..config import Node
from ..digest import json_digest, path_digest
from ..errors import ConfigError, NodeError
from .base import KEY_OUT, Ctx, Eval, Kind, as_list, check_opts


class CmdKind(Kind):
    """Options: ``run`` (shell string, or argv list run without a shell),
    ``inputs``, ``outputs``, ``check``, ``env`` (table), ``cwd``,
    ``timeout`` (seconds, default 300).  Commands see DOTS_HOST, DOTS_NODE,
    DOTS_STATE and DOTS_CACHE; ``@host @state @cache @config`` are substituted."""

    name = "cmd"

    def validate(self, node: Node) -> None:
        check_opts(node, {"run"}, {"inputs", "outputs", "check", "env", "cwd", "timeout"})
        run = node.opts["run"]
        if isinstance(run, list):
            if not run or not all(isinstance(a, str) for a in run):
                raise ConfigError(f"node.{node.name}.run must be a string or list of strings")
        elif not isinstance(run, str) or not run.strip():
            raise ConfigError(f"node.{node.name}.run must be a string or list of strings")
        for key in ("inputs", "outputs"):
            if not all(isinstance(p, str) for p in as_list(node.opts.get(key))):
                raise ConfigError(f"node.{node.name}.{key} must be a list of paths")
        if node.transient and not node.opts.get("outputs"):
            raise ConfigError(f"node.{node.name}: a transient cmd needs outputs (what else is transient?)")
        env = node.opts.get("env", {})
        if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
            raise ConfigError(f"node.{node.name}.env must be a table of strings")

    def _paths(self, node: Node, ctx: Ctx, key: str) -> list[Path]:
        return [ctx.path(p) for p in as_list(node.opts.get(key))]

    def _outputs_digest(self, node, ctx) -> str:
        return json_digest({str(p): path_digest(p) for p in self._paths(node, ctx, "outputs")})

    def _exec(self, node: Node, ctx: Ctx, command, tag: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.update(
            DOTS_HOST=ctx.host,
            DOTS_NODE=node.name,
            DOTS_STATE=str(ctx.state_dir),
            DOTS_CACHE=str(ctx.cache_dir),
        )
        env.update({k: ctx.expand.tokens(v) for k, v in node.opts.get("env", {}).items()})
        cwd = ctx.path(node.opts["cwd"]) if "cwd" in node.opts else Path.home()
        timeout = node.opts.get("timeout", 300)
        if isinstance(command, list):
            args, shell = [ctx.expand.tokens(a) for a in command], False
        else:
            args, shell = ctx.expand.tokens(command), True
        log = ctx.state_dir / "logs" / f"{node.name}.{tag}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        try:
            proc = subprocess.run(
                args,
                shell=shell,
                env=env,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise NodeError(f"{tag} timed out after {timeout}s") from exc
        except OSError as exc:
            raise NodeError(f"{tag} could not start: {exc}") from exc
        log.write_text(f"$ {args}\n--- stdout\n{proc.stdout}--- stderr\n{proc.stderr}--- exit {proc.returncode}\n")
        return proc

    def evaluate(self, node, ctx, stamp) -> Eval:
        inputs = {str(p): path_digest(p) for p in self._paths(node, ctx, "inputs")}
        outputs = self._paths(node, ctx, "outputs")
        parts = {"inputs": inputs, "outputs": [str(p) for p in outputs]}
        state, detail = "unknown", ""
        if not node.transient:
            if outputs:
                missing = [str(p) for p in outputs if path_digest(p) == "absent"]
                if missing:
                    state, detail = "drift", "output missing: " + ", ".join(missing)
                elif stamp and self._outputs_digest(node, ctx) != stamp.out:
                    state, detail = "drift", "output modified"
                else:
                    state = "ok"
            if "check" in node.opts:
                proc = self._exec(node, ctx, node.opts["check"], "check")
                if proc.returncode != 0:
                    state, detail = "drift", "check failed"
                elif state == "unknown":
                    state = "ok"
        return Eval(parts, None if outputs else KEY_OUT, state, authoritative=False, detail=detail)

    def apply(self, node, ctx, ev) -> str | None:
        for out in self._paths(node, ctx, "outputs"):
            out.parent.mkdir(parents=True, exist_ok=True)
        proc = self._exec(node, ctx, node.opts["run"], "run")
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout).strip().splitlines()[-5:]
            raise NodeError(f"exit {proc.returncode}: " + " | ".join(tail))
        outputs = self._paths(node, ctx, "outputs")
        if not outputs:
            return None
        missing = [str(p) for p in outputs if path_digest(p) == "absent"]
        if missing:
            raise NodeError("command succeeded but did not produce: " + ", ".join(missing))
        return self._outputs_digest(node, ctx)

    def present(self, node, ctx, stamp) -> bool:
        if not node.opts.get("outputs"):
            return True
        if any(path_digest(p) == "absent" for p in self._paths(node, ctx, "outputs")):
            return False
        return bool(stamp) and self._outputs_digest(node, ctx) == stamp.out

    def targets(self, node, ctx) -> list[Path]:
        return self._paths(node, ctx, "outputs")
