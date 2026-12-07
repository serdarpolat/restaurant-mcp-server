"""Free-form, read-only SQL over the analytic tables.

The question nobody planned for ("customers who order lahmacun on Fridays but never a
drink") is one SELECT away. The query never touches the real database: the tables it names
are built by services/analytics.py and copied into a scratch in-memory SQLite, so

- the SQL sees friendly, denormalized tables in local time (the same rows `analyze` reads);
- nothing it does can change or lock the restaurant's data;
- it runs the same whatever database the POS itself uses.

On top of that the statement must be a single SELECT, an authorizer refuses everything but
reading, and a deadline and a row limit keep a runaway query from hanging the server.
"""

import re
import sqlite3
import time
from datetime import date
from typing import Any

from sqlmodel import Session

from pos_api.errors import Invalid
from pos_api.services.analytics import TABLES, UNDATED, Data, window
from pos_api.timeutil import today

# Shortcuts for the two filters almost every sales question needs.
VIEWS = {
    "sales": ("orders", "SELECT * FROM orders WHERE status = 'paid'", "paid orders"),
    "sold_items": (
        "order_items",
        "SELECT * FROM order_items WHERE order_status = 'paid' AND status = 'active'",
        "order lines of paid orders that were not voided",
    ),
}
MAX_ROWS = 500
DEFAULT_ROWS = 100
TIMEOUT_SECONDS = 8.0
MAX_SQL_LENGTH = 4000

_SQL_TYPES = {"text": "TEXT", "int": "INTEGER", "number": "REAL", "bool": "INTEGER"}
_ALLOWED = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}
_COMMENTS = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_STRINGS = re.compile(r"'(?:[^']|'')*'")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _hint() -> str:
    return (
        f"Tables: {', '.join(TABLES)}. Views: sales (paid orders), sold_items (lines of paid "
        "orders, voids excluded). Use describe_data for the columns."
    )


def _statement(sql: str) -> str:
    """The one SELECT to run, or an error that says what is allowed."""
    text = _COMMENTS.sub(" ", sql or "").strip().rstrip(";").strip()
    if not text:
        raise Invalid("Empty query. Write one SELECT statement. " + _hint())
    if len(text) > MAX_SQL_LENGTH:
        raise Invalid(f"Query too long ({len(text)} characters, at most {MAX_SQL_LENGTH}).")
    if ";" in _STRINGS.sub("''", text):
        raise Invalid("One statement only: remove the ';' and send a single SELECT.")
    first = _WORD.match(text)
    if not first or first.group().upper() not in ("SELECT", "WITH"):
        raise Invalid(
            "Only SELECT is allowed here (this tool reads, it never changes data). Start "
            "the query with SELECT or WITH."
        )
    return text


def _authorize(action: int, arg1: str | None, arg2: str | None, *_: Any) -> int:
    if action not in _ALLOWED:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() == "load_extension":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _load(db: sqlite3.Connection, name: str, rows: list[dict[str, Any]]) -> None:
    columns = TABLES[name][1]
    # Text compares without case: a model that had found the right query at last wrote
    # ingredient = 'flatbread' for 'Flatbread', got no rows and gave up.
    spec = ", ".join(
        f'"{c.name}" {_SQL_TYPES[c.kind]}{" COLLATE NOCASE" if c.kind == "text" else ""}'
        for c in columns
    )
    db.execute(f'CREATE TABLE "{name}" ({spec})')
    marks = ", ".join("?" for _ in columns)
    names = [c.name for c in columns]
    db.executemany(
        f'INSERT INTO "{name}" VALUES ({marks})', ([row[n] for n in names] for row in rows)
    )


def run(
    session: Session,
    sql: str,
    period: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = DEFAULT_ROWS,
) -> dict[str, Any]:
    """Run one SELECT. Without a period every table holds all of its rows; with one, the
    dated tables hold only that period (customers, menu, stock... are never cut)."""
    text = _statement(sql)
    cut = bool(period or date_from or date_to)
    if cut:
        start, end, info = window(session, period, date_from, date_to)
        data = Data(session, start, end)
    else:
        data = Data(session)
        info = {
            "period": "all_time (no period given: the tables hold every day; filter on the "
            "date column or pass period)"
        }

    mentioned = {w.lower() for w in _WORD.findall(_STRINGS.sub("''", text))}
    wanted = [t for t in TABLES if t in mentioned]
    for view, (base, _, _) in VIEWS.items():
        if view in mentioned and base not in wanted:
            wanted.append(base)
    if not wanted:
        raise Invalid("The query reads none of the tables. " + _hint())

    db = sqlite3.connect(":memory:")
    try:
        for name in wanted:
            _load(db, name, data.table(name))
        for view, (base, select_sql, _) in VIEWS.items():
            if base in wanted:
                db.execute(f"CREATE VIEW {view} AS {select_sql}")
        db.create_function("today", 0, lambda: today().isoformat(), deterministic=True)
        db.commit()

        limit = max(1, min(limit, MAX_ROWS))
        deadline = time.monotonic() + TIMEOUT_SECONDS
        db.set_progress_handler(lambda: time.monotonic() > deadline, 20_000)
        db.set_authorizer(_authorize)
        try:
            cursor = db.execute(text)
            names = [d[0] for d in cursor.description or []]
            fetched = cursor.fetchmany(limit + 1)
        except sqlite3.Error as exc:
            raise Invalid(_explain(str(exc), wanted)) from None
    finally:
        db.close()

    rows = [
        {n: (round(v, 4) if isinstance(v, float) else v) for n, v in zip(names, row, strict=True)}
        for row in fetched[:limit]
    ]
    return {
        **info,
        "tables_read": {
            name: ("this period" if cut and name not in UNDATED else "all rows") for name in wanted
        },
        "columns": names,
        "rows": rows,
        "row_count": len(rows),
        "truncated": len(fetched) > limit,
    }


def _explain(message: str, wanted: list[str]) -> str:
    """A database error, with what the model needs to fix the query."""
    low = message.lower()
    if "interrupted" in low:
        return (
            f"The query ran longer than {TIMEOUT_SECONDS:.0f} seconds and was stopped. "
            "Narrow it: pass a period, filter earlier, avoid joining a table to itself "
            "without a condition."
        )
    if "not authorized" in low or "prohibited" in low:
        return "Only reading is allowed: a single SELECT over the analytic tables. " + _hint()
    if "no such table" in low:
        return f"SQL error: {message}. " + _hint()
    if "no such column" in low:
        columns = "; ".join(
            f"{name}({', '.join(c.name for c in TABLES[name][1])})" for name in wanted
        )
        return f"SQL error: {message}. Columns: {columns}."
    return (
        f"SQL error: {message}. This is SQLite: use strftime/date for dates, || to join "
        "text, CAST(x AS REAL) for decimals. today() returns today's local date."
    )
