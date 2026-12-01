"""Snapshots em SQLite para medir velocidade de vendas ao longo do tempo.

O ML não informa vendas por período de anúncios de terceiros. Guardando
``sold_quantity`` (quando a API retorna) e a posição nos mais vendidos a cada
varredura, calculamos vendas/dia reais por diferença entre snapshots.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshot (
  ts REAL NOT NULL,
  ref_id TEXT NOT NULL,          -- id do produto de catálogo ou item
  category_id TEXT,
  title TEXT,
  price REAL,
  sold_quantity INTEGER,
  competitors INTEGER,
  rank INTEGER
);
CREATE INDEX IF NOT EXISTS ix_snap ON snapshot(ref_id, ts);
"""


class Store:
    def __init__(self, path: str | Path = "mlopp.db"):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(SCHEMA)

    def save(self, ref_id, category_id=None, title=None, price=None, sold_quantity=None,
             competitors=None, rank=None, ts: float | None = None):
        self.db.execute("INSERT INTO snapshot VALUES (?,?,?,?,?,?,?,?)",
                        (time.time() if ts is None else ts, ref_id, category_id, title, price,
                         sold_quantity, competitors, rank))
        self.db.commit()

    def daily_sales(self, ref_id: str, min_days: float = 1.0) -> float | None:
        rows = self.db.execute(
            "SELECT ts, sold_quantity FROM snapshot WHERE ref_id=? AND sold_quantity IS NOT NULL"
            " ORDER BY ts", (ref_id,)).fetchall()
        if len(rows) < 2:
            return None
        (t0, q0), (t1, q1) = rows[0], rows[-1]
        days = (t1 - t0) / 86400
        if days < min_days or q1 < q0:
            return None
        return (q1 - q0) / days
