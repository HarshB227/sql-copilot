"""Hardened read-only executor: safety layers 2 and 3 (see spec section 5)."""
from dataclasses import dataclass

import psycopg

from app.db import normalize_localhost


class ExecutionError(Exception):
    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool


def _dsn(url: str) -> str:
    return normalize_localhost(url).replace("postgresql+psycopg://", "postgresql://", 1)


def _first_line(exc: Exception, default: str) -> str:
    lines = str(exc).splitlines()
    return lines[0] if lines and lines[0] else default


class Executor:
    def __init__(
        self,
        url: str,
        row_limit: int = 200,
        timeout_ms: int = 10000,
        max_cost: float = 5_000_000.0,
    ):
        self._dsn = _dsn(url)
        self.row_limit = int(row_limit)
        self.timeout_ms = int(timeout_ms)
        if self.row_limit < 1 or self.timeout_ms < 1:
            raise ValueError("row_limit and timeout_ms must be >= 1")
        self.max_cost = float(max_cost)

    def run(self, sql: str) -> QueryResult:
        try:
            with psycopg.connect(self._dsn) as conn:
                conn.read_only = True
                with conn.cursor() as cur:
                    # No parameters are passed anywhere: psycopg uses the simple
                    # protocol and leaves any percent sign in the SQL alone.
                    cur.execute(f"SET LOCAL statement_timeout = {self.timeout_ms}")
                    cur.execute("SET LOCAL search_path = analytics")
                    cur.execute("EXPLAIN (FORMAT JSON) " + sql)
                    cost = float(cur.fetchone()[0][0]["Plan"]["Total Cost"])
                    if cost > self.max_cost:
                        raise ExecutionError(
                            "expensive",
                            f"estimated cost {cost:,.0f} is above the limit {self.max_cost:,.0f}",
                        )
                    cur.execute(f"SELECT * FROM ({sql}) AS q LIMIT {self.row_limit + 1}")
                    columns = [d.name for d in cur.description]
                    rows = cur.fetchmany(self.row_limit + 1)
                conn.rollback()
        except ExecutionError:
            raise
        except psycopg.errors.QueryCanceled as exc:
            raise ExecutionError("timeout", f"query exceeded {self.timeout_ms} ms") from exc
        except psycopg.errors.InsufficientPrivilege as exc:
            raise ExecutionError("permission", _first_line(exc, "permission denied")) from exc
        except psycopg.Error as exc:  # includes OperationalError (connection failures)
            raise ExecutionError("database", _first_line(exc, "database error")) from exc
        truncated = len(rows) > self.row_limit
        return QueryResult(columns, rows[: self.row_limit], truncated)
