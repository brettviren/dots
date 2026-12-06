from pathlib import Path

import pytest

from dots import config
from dots.engine import Engine
from dots.kinds.base import Ctx
from dots.paths import Expander
from dots.store import Store


class World:
    """A throwaway filesystem plus helpers to run the engine against it."""

    def __init__(self, root: Path):
        self.root = root
        self.state = root / "state"
        self.cache = root / "cache"

    def write(self, rel: str, text: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text()

    def cfg(self, text: str, hosts: str = ""):
        return config.loads(hosts + "\n" + text.replace("{root}", str(self.root)))

    def engine(self, cfg, host="hokum", dry_run=False, tracked=None) -> Engine:
        ctx = Ctx(
            host,
            cfg.tags_of(host),
            Expander(host, self.state, self.cache, self.root / "config"),
            self.state,
            self.cache,
        )
        store = Store.open(self.state / "stamps.sqlite", writable=not dry_run)
        return Engine(cfg, ctx, store, dry_run=dry_run, tracked=tracked)

    def run(self, cfg, host="hokum", **kw):
        run_kw = {k: kw.pop(k) for k in ("only", "force") if k in kw}
        eng = self.engine(cfg, host, **kw)
        try:
            return eng.run(**run_kw)
        finally:
            eng.store.close()

    def runs(self, name: str) -> int:
        """How many times a counting cmd node ran (see `counter`)."""
        p = self.root / "runs" / name
        return len(p.read_text().split()) if p.exists() else 0


def counter(name: str, root: str = "{root}") -> str:
    """Shell snippet that records one run of ``name``."""
    return f"mkdir -p {root}/runs && echo x >> {root}/runs/{name}"


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)
