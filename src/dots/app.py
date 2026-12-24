"""Assembly: wire config, host facts, store and engine together.  No CLI here."""

import os
import socket
from pathlib import Path

from . import paths
from .atomic import flock
from .config import Config, load
from .engine import Engine, Report
from .kinds.base import Ctx
from .paths import Expander
from .store import Store
from .tracked import tracked_files

MAX_PASSES = 5


def current_host(cfg: Config, name: str | None = None) -> str:
    """The declared name of a host, by default of this account.

    An account that is not declared goes by its hostname, and nothing is selected for it.
    """
    return cfg.host(name or os.environ.get("DOTS_HOST")) or socket.gethostname().split(".")[0]


def make_ctx(cfg: Config, host: str) -> Ctx:
    state, cache = paths.state_dir(), paths.cache_dir()
    return Ctx(host, lambda where: cfg.matches(where, host), Expander(host, state, cache, paths.config_home()), state, cache)


def make_engine(cfg: Config, host: str, dry_run: bool, on_result=None) -> Engine:
    ctx = make_ctx(cfg, host)
    store = Store.open(ctx.state_dir / "stamps.sqlite", writable=not dry_run)
    return Engine(
        cfg,
        ctx,
        store,
        dry_run=dry_run,
        tracked=lambda: tracked_files(paths.vcsh_repo_dir()),
        on_result=on_result,
    )


def pending_file() -> Path:
    return paths.state_dir() / "pending"


def kick() -> Path:
    marker = pending_file()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    return marker


def apply(cfg: Config, host: str, only=None, force=(), wait: float = 300.0, on_result=None) -> list[Report]:
    """Apply under the host-wide lock; repeat while another kick arrived meanwhile."""
    reports = []
    with flock(paths.state_dir() / "apply.lock", timeout=wait):
        for _ in range(MAX_PASSES):
            pending_file().unlink(missing_ok=True)
            engine = make_engine(cfg, host, dry_run=False, on_result=on_result)
            try:
                reports.append(engine.run(only, force))
            finally:
                engine.store.close()
            force = ()  # only the first pass is forced
            if not pending_file().exists():
                break
    return reports


def plan(cfg: Config, host: str, only=None, on_result=None) -> Report:
    engine = make_engine(cfg, host, dry_run=True, on_result=on_result)
    try:
        return engine.run(only)
    finally:
        engine.store.close()


def load_config(path: Path | None) -> Config:
    return load(path or paths.config_file())
