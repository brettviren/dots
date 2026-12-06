"""Per-host stamp store: what was last applied, keyed by node.

Lives in the XDG state dir, never in vcsh: it describes this host only.
"""

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Stamp:
    key: str
    out: str
    ts: float


class Store:
    def __init__(self, conn: sqlite3.Connection, writable: bool):
        self.conn = conn
        self.writable = writable

    @classmethod
    def open(cls, path: Path, writable: bool = True) -> "Store":
        path = Path(path)
        if not writable:
            if not path.exists():
                conn = sqlite3.connect(":memory:")
                cls._schema(conn)
                return cls(conn, False)
            return cls(sqlite3.connect(f"file:{path}?mode=ro", uri=True), False)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        cls._schema(conn)
        return cls(conn, True)

    @staticmethod
    def _schema(conn):
        conn.execute(
            "CREATE TABLE IF NOT EXISTS stamps "
            "(node TEXT PRIMARY KEY, key TEXT NOT NULL, out TEXT NOT NULL, ts REAL NOT NULL)"
        )
        conn.commit()

    def get(self, node: str) -> Stamp | None:
        row = self.conn.execute("SELECT key, out, ts FROM stamps WHERE node=?", (node,)).fetchone()
        return Stamp(*row) if row else None

    def put(self, node: str, key: str, out: str) -> None:
        if not self.writable:
            raise RuntimeError("store is read-only")
        self.conn.execute(
            "INSERT INTO stamps(node,key,out,ts) VALUES(?,?,?,?) "
            "ON CONFLICT(node) DO UPDATE SET key=excluded.key, out=excluded.out, ts=excluded.ts",
            (node, key, out, time.time()),
        )
        self.conn.commit()

    def forget(self, node: str) -> None:
        self.conn.execute("DELETE FROM stamps WHERE node=?", (node,))
        self.conn.commit()

    def all(self) -> dict[str, Stamp]:
        rows = self.conn.execute("SELECT node, key, out, ts FROM stamps").fetchall()
        return {r[0]: Stamp(*r[1:]) for r in rows}

    def close(self) -> None:
        self.conn.close()
