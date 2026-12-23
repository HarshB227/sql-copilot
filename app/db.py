import re
from pathlib import Path

from sqlalchemy import Engine, create_engine


def normalize_localhost(url: str) -> str:
    """Use 127.0.0.1 instead of localhost: on Windows, localhost tries IPv6 first and every new
    connection pays a ~2 s fallback to IPv4."""
    return re.sub(r"(://[^/]*@)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", url)


def make_engine(url: str) -> Engine:
    return create_engine(normalize_localhost(url))


def run_sql_file(engine: Engine, path: Path) -> None:
    """Run a multi-statement SQL script in one transaction.

    Uses the raw DBAPI cursor so psycopg runs the script with the simple query
    protocol (no parameter processing, multiple statements allowed).
    """
    raw = engine.raw_connection()
    try:
        with raw.cursor() as cur:
            cur.execute(Path(path).read_text(encoding="utf-8"))
        raw.commit()
    except Exception:
        raw.rollback()
        raise
    finally:
        raw.close()
