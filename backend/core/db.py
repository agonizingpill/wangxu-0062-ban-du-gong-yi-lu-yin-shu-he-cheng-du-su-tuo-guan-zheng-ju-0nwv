from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from core.config import DATABASE_URL


@contextmanager
def transaction():
    """Open a unit of work and commit on clean exit, rolling back on error.

    psycopg's connection context manager only closes the connection; without an
    explicit commit an unhandled block would silently roll DDL and writes back,
    so the commit boundary is made explicit here.
    """
    with psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=5) as conn:
        try:
            yield conn
        except Exception:
            conn.rollback()
            raise
        conn.commit()
