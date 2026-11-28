"""SQLite connection and migrations. watson.db is the single master copy."""
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from watson import config


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    """Today's date in my timezone (config.TZ), YYYY-MM-DD."""
    return datetime.now(config.TZ).date().isoformat()


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 10000")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    """Apply migrations/NNN_*.sql newer than PRAGMA user_version."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    files = sorted(
        f for f in resources.files("watson.migrations").iterdir() if f.name.endswith(".sql")
    )
    for f in files:
        version = int(f.name.split("_", 1)[0])
        if version > current:
            conn.executescript(f"BEGIN;\n{f.read_text()}\nPRAGMA user_version = {version};\nCOMMIT;")
            current = version
    return current


@contextmanager
def transaction(conn: sqlite3.Connection):
    """Atomic block. Nested calls join the outer transaction."""
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
