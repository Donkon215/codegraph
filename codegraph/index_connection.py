"""Shared SQLite connection settings for all index operations."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator, Optional

from codegraph.constants import INDEX_DIR
from codegraph.storage import resolve_path

SCHEMA_VERSION = 1


def _connect(db_path: Path, readonly: bool = False) -> sqlite3.Connection:
    """Open a SQLite connection with WAL mode and proper settings (G-001, G-017)."""
    if readonly:
        # Escape URI delimiters in project names, including # and %.
        uri = f"{db_path.absolute().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=10)
    else:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.row_factory = sqlite3.Row
    return conn


def _index_dir(project_root: Path) -> Path:
    """Return the .codegraph/index/ directory path."""
    return resolve_path(project_root, INDEX_DIR)


def _check_version(conn: sqlite3.Connection) -> bool:
    """Check if schema version matches current. Returns False if rebuild needed (G-016)."""
    try:
        row = conn.execute("SELECT version FROM schema_version").fetchone()
        if row is None:
            return False
        return row[0] == SCHEMA_VERSION
    except sqlite3.OperationalError:
        return False


class IndexSchemaError(ValueError):
    """The SQLite index must be rebuilt before it can be read."""


@contextmanager
def read_index(project_root: Path) -> Iterator[Optional[sqlite3.Connection]]:
    """Read all tables from one consistent SQLite snapshot, or yield None if absent."""
    path = _index_dir(project_root) / "codegraph.db"
    if not path.exists():
        yield None
        return
    with closing(_connect(path, readonly=True)) as conn:
        conn.execute("BEGIN")
        if not _check_version(conn):
            raise IndexSchemaError("Index schema version mismatch - rebuild needed")
        yield conn
