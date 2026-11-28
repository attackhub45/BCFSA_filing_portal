"""Storage for the prototype: one JSON document in SQLite, changed under a lock.

This is a development store. It keeps the app running without a database server.
The production store is the Databricks schema in database/databricks, reached through
the Databricks SQL connector. Route and service code call only transact(), so that
swap stays in this file.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Callable, TypeVar

T = TypeVar("T")


class Store:
    def __init__(self, path: str, initial: Callable[[], dict]):
        self._path = path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK (id = 1), body TEXT NOT NULL)")
        row = self._conn.execute("SELECT body FROM state WHERE id = 1").fetchone()
        if row is None:
            self._save(initial())
        self._conn.commit()

    def _load(self) -> dict:
        row = self._conn.execute("SELECT body FROM state WHERE id = 1").fetchone()
        return json.loads(row[0])

    def _save(self, state: dict) -> None:
        self._conn.execute("INSERT OR REPLACE INTO state (id, body) VALUES (1, ?)", (json.dumps(state),))
        self._conn.commit()

    def read(self) -> dict:
        with self._lock:
            return self._load()

    def transact(self, fn: Callable[[dict], T]) -> T:
        """Run fn on the current state. The state is saved only if fn returns normally."""
        with self._lock:
            state = self._load()
            result = fn(state)
            self._save(state)
            return result
