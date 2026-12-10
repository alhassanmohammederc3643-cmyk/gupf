"""Storage for GUPF services: SQLite by default, PostgreSQL by URL.

connect() returns a sqlite3.Connection-like object either way, so each
service keeps one SQL code path: question-mark placeholders, row access
by name, sqlite3.IntegrityError on constraint violations. Set LEDGER_DB /
SWITCH_DB to a postgres:// or postgresql:// URL to run on Postgres
(pg8000 driver); a plain path keeps using SQLite, unchanged.
"""
from __future__ import annotations
import re, sqlite3
from urllib.parse import urlparse

_POSTGRES_SCHEMES = ("postgres://", "postgresql://")


def is_postgres(url: str) -> bool:
    return str(url).startswith(_POSTGRES_SCHEMES)


class _Row(dict):
    """A result row: dict-like by column name, indexable by position."""

    def __init__(self, cols, values):
        super().__init__(zip(cols, values))
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return dict.__getitem__(self, key)


class _Cursor:
    def __init__(self, conn, cur):
        self._conn, self._cur = conn, cur
        self._rows = None

    def _run(self, sql, params):
        sql = sql.strip()
        if sql.upper().startswith("PRAGMA"):
            if sql.lower().startswith("pragma database_list"):
                # (seq, name, file): file identifies the database.
                self._rows = [_Row(["seq", "name", "file"], (0, "main", self._conn.url))]
            else:
                self._rows = []
            return None
        sql = sql.replace("?", "%s")
        try:
            self._cur.execute(sql, tuple(params))
        except Exception as e:
            # surface the constraint violations sqlite3 would raise, so the
            # services keep one error path
            code = str(getattr(e, "pg_code", "") or "")
            if not code:
                m = re.search(r"'C': '([0-9A-Z]{5})'", str(getattr(e, "args", "")) + " " + str(e))
                code = m.group(1) if m else ""
            if code in {"23502", "23503", "23505", "23514"}:
                raise sqlite3.IntegrityError(str(e)) from None
            raise
        return None

    def execute(self, sql, params=()):
        self._run(sql, params)
        return self

    def executescript(self, script):
        for stmt in script.split(";"):
            if stmt.strip():
                self._run(stmt, ())
        return self

    def fetchone(self):
        if self._rows is not None:
            return self._rows[0] if self._rows else None
        row = self._cur.fetchone()
        cols = [d[0] for d in self._cur.description] if self._cur.description else []
        return _Row(cols, row) if row is not None else None

    def fetchall(self):
        if self._rows is not None:
            return list(self._rows)
        rows = self._cur.fetchall() or []
        cols = [d[0] for d in self._cur.description] if self._cur.description else []
        return [_Row(cols, r) for r in rows]

    # sqlite3.Result-compat no-ops for code that calls them after INSERT
    def __iter__(self):
        return iter(self.fetchall())


class PGConnection:
    row_factory = None  # present for sqlite3.Connection attribute parity

    def __init__(self, url: str):
        self.url = url
        u = urlparse(url)
        import pg8000.dbapi as pg
        self._conn = pg.connect(
            user=u.username or "postgres",
            password=u.password or "",
            host=u.hostname or "127.0.0.1",
            port=u.port or 5432,
            database=(u.path or "/postgres").lstrip("/"),
            timeout=10,
        )

    def execute(self, sql, params=()):
        c = _Cursor(self, self._conn.cursor())
        return c.execute(sql, params)

    def executescript(self, script):
        c = _Cursor(self, self._conn.cursor())
        return c.executescript(script)

    def commit(self): self._conn.commit()
    def rollback(self): self._conn.rollback()
    def close(self): self._conn.close()


def connect(url: str, timeout: int = 10):
    if not is_postgres(url):
        return sqlite3.connect(url, timeout=timeout)
    return PGConnection(url)
