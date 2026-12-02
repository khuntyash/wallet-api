"""SQLite connection, schema and transaction helper."""

import os
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    balance    INTEGER NOT NULL DEFAULT 0
               CHECK (typeof(balance) = 'integer' AND balance >= 0),
    created_at TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT    NOT NULL CHECK (kind IN ('deposit', 'transfer')),
    from_account_id INTEGER REFERENCES accounts (id),  -- NULL for deposits
    to_account_id   INTEGER NOT NULL REFERENCES accounts (id),
    amount          INTEGER NOT NULL CHECK (amount > 0),
    created_at      TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    key           TEXT    PRIMARY KEY,
    request_hash  TEXT    NOT NULL,
    status_code   INTEGER NOT NULL,
    response_body TEXT    NOT NULL,
    created_at    TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def default_db_path() -> str:
    return os.environ.get("WALLET_DB_PATH", "wallet.db")


def connect(db_path: str) -> sqlite3.Connection:
    # isolation_level=None: sqlite3 never opens transactions by itself, we do it.
    # check_same_thread=False: FastAPI may open the connection (dependency) and use
    # it (endpoint) on different pool threads. One request still uses it at a time.
    conn = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")  # wait up to 5 s for the write lock
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(db_path: str) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection):
    """Run the block in one BEGIN IMMEDIATE ... COMMIT; ROLLBACK on any error.

    BEGIN IMMEDIATE takes SQLite's write lock at the start, so two writers
    never interleave. If a transaction is already open on this connection,
    the block joins it and the outer block decides COMMIT or ROLLBACK.
    """
    if conn.in_transaction:
        yield
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
