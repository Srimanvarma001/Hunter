"""SQLite connection helper.

No business logic here — just a consistently configured connection.
PRAGMAs are per-connection, so they must be set every time.
"""

import sqlite3

import config


def get_connection(db_path=None):
    """Open a connection with row access as dicts and FK enforcement on.

    Reads the default path from config.DB_PATH at call time so tests can
    point the whole app at a temp DB by monkeypatching config.DB_PATH.
    """
    conn = sqlite3.connect(db_path if db_path is not None else config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn
