"""The idempotent, hermetic evaluator.

For every node, in dependency order, the engine computes a *key*::

    key = H(host, node name, kind + version, declared options,
            what the kind says it reads (e.g. fragment digests),
            the *output digest* of every upstream node)

and compares it with the stamp recorded the last time the node ran.  A node's
decision never depends on whether an upstream node *ran*, only on the digests
it can see, so:

* an upstream node that was already up to date does not hide a stale
  downstream node (its own key or its own state decides), and
* an upstream node that ran but produced identical output does not force its
  consumers to run (early cutoff).

Kinds whose state can be inspected (files, links, TOML keys) additionally
compare the world with the wish, so drift is repaired without anything having
changed upstream.  *Transient* nodes are the exception: only their recorded
key and output digest count, never their files, so deleting an intermediate
causes no work; it is rebuilt on demand when a consumer that must run needs it.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass, field

from .config import Config
from .digest import json_digest
from .errors import ConfigError, DotsError, NodeError
from .kinds import registry
from .kinds.base import KEY_OUT, Ctx
from .store import Store

CHANGES = ("applied", "adopted", "rebuilt", "would-apply", "would-adopt")


@dataclass
class Result:
    name: str
    status: str  # excluded clean adopted applied would-apply would-adopt pending blocked failed
    reason: str = ""
    key: str | None = None
    out: str | None = None
    detail: str = ""
    diff: Callable[[], str] | None = None


@dataclass
class Report:
    results: dict[str, Result] = field(default_factory=dict)
    rebuilt: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return any(r.status == "failed" for r in self.results.values())

    @property
    def changed(self) -> bool:
        return any(r.status in ("applied", "adopted", "would-apply", "would-adopt", "pending") for r in self.results.values())

    def status(self) -> dict[str, str]:
        return {n: r.status for n, r in self.results.items()}


class Engine:
    def __init__(
        self,
        cfg: Config,
        ctx: Ctx,
        store: Store,
        dry_run: bool = False,
        tracked: Callable[[], dict[str, str]] | None = None,
        on_result: Callable[[Result], None] | None = None,
    ):
        self.cfg = cfg
        self.ctx = ctx
        self.store = store
        self.dry_run = dry_run
        self._tracked_fn = tracked or (lambda: {})
        self._tracked: dict[str, str] | None = None
        self.on_result = on_result or (lambda r: None)
        self.selected: set[str] = set()
        self.report = Report()

    # -- selection ---------------------------------------------------------

    def _closure(self, only: list[str]) -> set[str]:
        want: set[str] = set()

        def add(name: str):
            if name in want:
                return
            want.add(name)
            for need in self.cfg.nodes[name].needs:
                add(need)

        for name in only:
            if name not in self.cfg.nodes:
                raise ConfigError(f"no such node: {name}")
            add(name)
        return want

    # -- main loop ---------------------------------------------------------

    def run(self, only: list[str] | None = None, force: list[str] | tuple = ()) -> Report:
        order = self.cfg.order()
        self.selected = {n for n in order if self.ctx.where(self.cfg.nodes[n].where)}
        want = self._closure(list(only)) if only else set(order)
        for name in force:
            if name not in self.cfg.nodes:
                raise ConfigError(f"no such node: {name}")
        self.report = Report()
        for name in order:
            if name not in want:
                continue
            if name not in self.selected:
                result = Result(name, "excluded", f"where = {self.cfg.nodes[name].where!r}")
            else:
                result = self._process(name, name in force)
            self.report.results[name] = result
            self.on_result(result)
        return self.report

    # -- one node ------------------------------------------------------------

    def _needs(self, name: str) -> list[str]:
        return [n for n in self.cfg.nodes[name].needs if n in self.selected]

    def _process(self, name: str, forced: bool) -> Result:
        node = self.cfg.nodes[name]
        kind = registry[node.kind]
        needs = self._needs(name)
        for need in needs:
            up = self.report.results[need]
            if up.status in ("failed", "blocked"):
                return Result(name, "blocked", f"upstream {need} {up.status}")
        ups = {n: self.report.results[n].out for n in needs}
        waiting = sorted(n for n, out in ups.items() if out is None)
        if waiting:
            return Result(name, "pending", "waiting on output of " + ", ".join(waiting))
        try:
            self._guard_tracked(node, kind)
            stamp = self.store.get(name)
            ev = kind.evaluate(node, self.ctx, stamp)
            key = json_digest(
                {
                    "host": self.ctx.host,
                    "node": name,
                    "kind": [kind.name, kind.version],
                    "transient": node.transient,
                    "spec": node.opts,
                    "needs": ups,
                    "parts": ev.key_parts,
                }
            )
            expected = json_digest(["out", key]) if ev.out == KEY_OUT else ev.out

            if forced:
                act, reason = True, "forced"
            elif ev.state == "drift":
                act, reason = True, ev.detail or "state differs"
            elif stamp is None or stamp.key != key:
                if ev.state == "ok" and ev.authoritative:
                    act, reason = False, "inputs changed but state already matches"
                else:
                    act = True
                    reason = "never applied" if stamp is None else self._why_changed(ups)
            else:
                return Result(name, "clean", key=key, out=stamp.out)

            if not act:  # adopt: record the new key/output, touch nothing
                if not self.dry_run:
                    self.store.put(name, key, expected)
                return Result(
                    name, "would-adopt" if self.dry_run else "adopted", reason, key, expected, diff=ev.diff
                )

            if self.dry_run:
                return Result(name, "would-apply", reason, key, expected, ev.detail, ev.diff)
            self._materialize(name)
            out = kind.apply(node, self.ctx, ev)
            if out is None:
                out = expected
            self.store.put(name, key, out)
            return Result(name, "applied", reason, key, out, ev.detail, ev.diff)
        except DotsError as exc:
            return Result(name, "failed", str(exc))
        except Exception as exc:  # a kind bug must not stop unrelated nodes
            return Result(name, "failed", f"{type(exc).__name__}: {exc}")

    @staticmethod
    def _why_changed(ups: dict) -> str:
        return "inputs changed" + (f" (upstream: {', '.join(ups)})" if ups else "")

    # -- transient intermediates ----------------------------------------------

    def _materialize(self, name: str) -> None:
        """Rebuild missing transient inputs of ``name``, which is about to run."""
        for need in self._needs(name):
            up = self.cfg.nodes[need]
            if not up.transient:
                continue
            kind = registry[up.kind]
            stamp = self.store.get(need)
            if kind.present(up, self.ctx, stamp):
                continue
            self._materialize(need)
            ev = kind.evaluate(up, self.ctx, stamp)
            out = kind.apply(up, self.ctx, ev)
            if out is None:
                out = stamp.out if stamp else json_digest(["out", need])
            if stamp:
                self.store.put(need, stamp.key, out)
            self.report.rebuilt.append(need)
            self.on_result(Result(need, "rebuilt", f"needed by {name}", out=out))

    # -- guard ---------------------------------------------------------------

    def _guard_tracked(self, node, kind) -> None:
        if node.allow_tracked:
            return
        targets = kind.targets(node, self.ctx)
        if not targets:
            return
        if self._tracked is None:
            self._tracked = self._tracked_fn()
        for target in targets:
            for cand in {str(target), os.path.realpath(target)}:
                if cand in self._tracked:
                    raise NodeError(
                        f"{cand} is tracked by vcsh repo '{self._tracked[cand]}'; untrack it "
                        f"(vcsh {self._tracked[cand]} rm --cached) or set allow_tracked = true"
                    )
