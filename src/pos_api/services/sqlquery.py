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
from difflib import get_close_matches
from typing import Any

from sqlmodel import Session

from pos_api.errors import Invalid
from pos_api.services import recorded
from pos_api.services.analytics import (
    NAME_COLUMN,
    TABLES,
    UNDATED,
    Data,
    column_for,
    table_for,
    tables_with,
    window,
)
from pos_api.timeutil import now as local_now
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
# A string is matched first, so that a '--' inside it is text and not a comment.
_COMMENTS = re.compile(r"('(?:[^']|'')*')|--[^\n]*|/\*.*?(?:\*/|$)", re.DOTALL)
_FENCE = re.compile(r"^\s*```(?:sql|sqlite)?|```\s*$", re.IGNORECASE)
_STRINGS = re.compile(r"'(?:[^']|'')*'")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


_NOT_AN_ALIAS = (
    "on|where|join|inner|left|right|full|cross|natural|outer|group|order|having|limit|union|"
    "using|as|select|except|intersect"
)


def _hint() -> str:
    return (
        f"Tables: {', '.join(TABLES)}. Views: sales (paid orders), sold_items (lines of paid "
        "orders, voids excluded). Use describe_data for the columns."
    )


def _statement(sql: str) -> str:
    """The one SELECT to run, or an error that says what is allowed."""
    text = _FENCE.sub("", sql or "")
    text = _COMMENTS.sub(lambda m: m.group(1) or " ", text).strip().rstrip(";").strip()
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


def _local_clock(text: str) -> str:
    """SQLite's clock is UTC, the tables are in the restaurant's time: for the first hours of
    the day date('now') was yesterday."""
    now = local_now()
    text = re.sub(r",\s*'(?:localtime|utc)'", "", text, flags=re.IGNORECASE)
    # DATE('-29'), DATE('-30', today()) and DATE('today') are NULL in SQLite, and a comparison
    # with NULL keeps no row: "0 refunds in the last 30 days" (13), with no error to see.
    days = r"'\s*([+-]\d+)(?:\s*days?)?\s*'"
    clock = r"(?:today\s*\(\s*\)|current_date|'now'|'today')"
    text = re.sub(
        rf"\bdate\s*\(\s*{days}\s*(?:,\s*{clock}\s*)?\)",
        r"date('now', '\1 days')",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"\bdate\s*\(\s*({clock})\s*,\s*{days}\s*\)",
        r"date(\1, '\2 days')",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\bdate\s*\(\s*'today'", "date('now'", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\bdate\s*\(\s*'yesterday'\s*\)", "date('now', '-1 days')", text, flags=re.IGNORECASE
    )
    text = re.sub(r"'now'", f"'{now:%Y-%m-%d %H:%M:%S}'", text, flags=re.IGNORECASE)
    for word, value in (
        ("current_date", f"'{now:%Y-%m-%d}'"),
        ("current_timestamp", f"'{now:%Y-%m-%d %H:%M:%S}'"),
        ("current_time", f"'{now:%H:%M:%S}'"),
    ):
        text = _outside_strings(rf"\b{word}\b", value, text)
    return text


def _quoted_columns(text: str, wanted: list[str]) -> str | None:
    """SQLite reads "name" as the text 'name' when no such column exists: SELECT "name" FROM
    menu answered 'name' for every dish. Refuse it where a column is meant, not a value."""
    for m in re.finditer(r"(\S*)\s*\"(\w+)\"", _STRINGS.sub("''", text)):
        before, name = m.group(1), m.group(2)
        if re.search(r"(?:[=<>(]|\b(?:like|as|glob))$", before, re.IGNORECASE):
            continue
        if any(c.name == name.lower() for t in wanted for c in TABLES[t][1]):
            continue
        for table in wanted:
            if (name.lower() in ("id", "name")) and (right := column_for(table, name)):
                return f'SQL error: no column "{name}", {table} calls it {right}.'
    return None


def _tables_in(text: str) -> list[str]:
    mentioned = {w.lower() for w in _WORD.findall(_STRINGS.sub("''", text))}
    wanted = [t for t in TABLES if t in mentioned]
    for view, (base, _, _) in VIEWS.items():
        if view in mentioned and base not in wanted:
            wanted.append(base)
    return wanted


def _create_views(db: sqlite3.Connection, tables: list[str]) -> None:
    for view, (base, select_sql, _) in VIEWS.items():
        if base in tables:
            db.execute(f"CREATE VIEW {view} AS {select_sql}")


def _outside_strings(pattern: str, replacement: str, text: str) -> str:
    """Replace names in the SQL, never in the text values it compares with."""
    parts = re.split(r"('(?:[^']|'')*')", text)
    return "".join(
        part if n % 2 else re.sub(pattern, replacement, part, flags=re.IGNORECASE)
        for n, part in enumerate(parts)
    )


def _sources(text: str) -> dict[str, str]:
    """What the query calls each table: {'r': 'recipes', 'recipes': 'recipes'}."""
    bases = {**{t: t for t in TABLES}, **{v: base for v, (base, _, _) in VIEWS.items()}}
    names = "|".join(bases)
    found = {}
    for m in re.finditer(
        rf"(?:\bfrom|\bjoin|,)\s+({names})\b(?:\s+(?:as\s+)?(?!(?:{_NOT_AN_ALIAS})\b)(\w+))?",
        _STRINGS.sub("''", text),
        re.IGNORECASE,
    ):
        base = bases[m.group(1).lower()]
        found[m.group(1).lower()] = base
        if m.group(2):
            found[m.group(2).lower()] = base
    return found


def _repair(text: str) -> tuple[list[str], str | None]:
    """Every wrong name in the query, and the query with all of them put right.

    SQLite names one wrong column at a time. A model that had guessed three of them got
    the list of columns with the first, resent the same statement four times and told the
    user that recipes are not recorded. So: find them all, and hand back a statement that
    compiles. It is not run in the model's place - the model must see what was changed.
    None instead of a statement when a name could only be guessed at.
    """
    db = sqlite3.connect(":memory:")
    problems: list[str] = []
    try:
        for name in TABLES:
            _load(db, name, [])
        _create_views(db, list(TABLES))
        db.create_function("today", 0, lambda: "", deterministic=True)
        for _ in range(15):
            try:
                db.execute("EXPLAIN " + text)
                return problems, text if problems else None
            except sqlite3.Error as exc:
                message = str(exc)
            kind, _, name = message.partition(": ")
            if kind == "no such table":
                right = table_for(name)
                if not right:
                    return [*problems, f"no table '{name}'."], None
                problems.append(f"no table '{name}', it is {right}.")
                text = _outside_strings(rf"\b{re.escape(name)}\b", right, text)
            elif kind == "no such column":
                problem, old, new = _wrong_column(name.split(" - ")[0], _sources(text), text)
                problems.append(problem)
                if not new:
                    return problems, None
                text = _outside_strings(rf"(?<![\w.]){re.escape(old)}\b", new, text)
            else:  # names are right now, something else is not
                return ([*problems, f"Then: {message}."] if problems else []), None
        return problems, None
    finally:
        db.close()


def _wrong_column(name: str, sources: dict[str, str], text: str) -> tuple[str, str, str | None]:
    """(what is wrong, the text to replace, its replacement or None)."""
    alias, dot, column = name.rpartition(".")
    if dot:
        table = sources.get(alias.lower())
        if not table and re.search(rf"\b{re.escape(alias)}\s+as\s*\(", text, re.IGNORECASE):
            return f"no column {name}: {alias} has only what its SELECT names.", name, None
        if not table:
            known = ", ".join(f"{a} ({t})" if a != t else a for a, t in sources.items())
            return f"'{alias}' in {name} is not a table of this query. It has: {known}.", name, None
        tables = [table]
    else:
        tables = list(dict.fromkeys(sources.values()))
    meant = {t: c for t in tables if (c := column_for(t, column))}
    if column.lower() in meant.values():
        return _out_of_reach(name, column.lower(), tables), name, None
    if len(set(meant.values())) == 1:
        right = next(iter(meant.values()))
        where = next(iter(meant)) if len(meant) == 1 else " and ".join(meant)
        return f"no column {name}, {where} calls it {right}.", name, f"{alias}{dot}{right}"
    if len(meant) > 1:
        choices = " or ".join(f"{t}.{c}" for t, c in meant.items())
        return f"no column {name}: {choices}?", name, None
    elsewhere = [t for t in tables_with(column) if t not in tables]
    if column.lower().endswith("_id") and column.lower() != "order_id":
        problem = (
            f"no column {name}: {', '.join(tables)} has no such id. Join on the name instead: "
            "item, ingredient, staff, table_name and supplier are the same in every table."
        )
        return problem, name, None
    parts = {p for p in column.lower().split("_") if len(p) > 2}
    near = [c.name for t in tables for c in TABLES[t][1] if parts & {*c.name.split("_")}]
    hint = (
        f" It is a column of {', '.join(elsewhere)}."
        if elsewhere
        else f" Is it {' or '.join(dict.fromkeys(near))}?"  # orders_paid: there is orders
        if near
        else " No table has it: if the question needs it, it is not recorded. Tell the user so."
    )
    return f"no column {name} in {', '.join(tables) or 'the query'}.{hint}", name, None


def _out_of_reach(name: str, column: str, tables: list[str]) -> str:
    """A right name in the wrong place: SELECT item FROM sold_items WHERE ingredient IN
    (SELECT ingredient FROM ingredients ...). The subquery has the column, the query around it
    does not. Told only "no such column", the model gave up and said it is not recorded."""

    def has(table: str, wanted: str) -> bool:
        return any(c.name == wanted for c in TABLES[table][1])

    having = [t for t in tables if has(t, column)]
    without = [t for t in tables if not has(t, column)]
    if not without:
        return f"{name} is used where its table ({', '.join(having)}) is not in the FROM."
    problem = (
        f"{', '.join(without)} has no column {column}; {', '.join(having)} has it, but a column "
        "of another SELECT cannot be used there."
    )
    for table in without:
        key = NAME_COLUMN.get(table)
        link = next((t for t in tables_with(column) if key and t != table and has(t, key)), None)
        if link:
            columns = ", ".join(c.name for c in TABLES[link][1])
            return (
                f"{problem} The table with both {key} and {column} is {link}({columns}): read it "
                f"alone, or write WHERE {key} IN (SELECT {key} FROM {link} WHERE ...)."
            )
    return problem


def _resend(fixed: str | None) -> str:
    return f" This version works, send it: {' '.join(fixed.split())}" if fixed else ""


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

    text = _local_clock(text)
    wanted = _tables_in(text)
    if not wanted:
        problems, fixed = _repair(text)
        if problems:
            raise Invalid(f"SQL error: {' '.join(problems)}{_resend(fixed) or ' ' + _hint()}")
        raise Invalid("The query reads none of the tables. " + _hint())

    if problem := _quoted_columns(text, wanted):
        raise Invalid(problem)

    gaps = recorded.missing(session)
    db = sqlite3.connect(":memory:")
    try:
        for name in wanted:
            _load(db, name, recorded.blank_rows(gaps, data.table(name)))
        _create_views(db, wanted)
        db.create_function("today", 0, lambda: today().isoformat(), deterministic=True)
        db.commit()

        limit = max(1, min(limit, MAX_ROWS))
        deadline = time.monotonic() + TIMEOUT_SECONDS
        db.set_progress_handler(lambda: time.monotonic() > deadline, 20_000)
        db.set_authorizer(_authorize)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)  # printf('%.*c', 500000000, 'x')
        try:
            cursor = db.execute(text)
            names = _distinct_names([d[0] for d in cursor.description or []])
            fetched = cursor.fetchmany(limit + 1)
        except sqlite3.Error as exc:
            raise Invalid(_explain(str(exc), wanted, text)) from None
        fixes: dict[str, tuple[str, str]] = {}
        notes = _doubts(db, text, wanted, fixes)
        readings = []
        for note, when, other in [] if fixes else _other_readings(db, text):
            db.set_authorizer(_authorize)
            try:
                found = db.execute(other).fetchmany(6)
            except sqlite3.Error:
                continue
            if found != fetched[:6]:
                notes.append(f"{note} See other_reading.")
                readings.append(
                    {
                        "use_this_if": when,
                        "sql": " ".join(other.split()),
                        "rows": [
                            {n: _plain(v) for n, v in zip(names, row, strict=True)}
                            for row in found[:5]
                        ],
                    }
                )
    finally:
        db.close()

    if fixes:
        # category = 'Beverage' ran, matched nothing, and "755 of 755 orders had no beverage"
        # was the answer: the note that no row has that value was not read.
        fixed, said = text, []
        for wrong, (column, right) in fixes.items():
            fixed = fixed.replace(f"'{wrong}'", f"'{right}'")
            said.append(f"No row has {column} = '{wrong}': it is called '{right}'.")
        raise Invalid(f"{' '.join(said)}{_resend(fixed)}")

    rows = [{n: _plain(v) for n, v in zip(names, row, strict=True)} for row in fetched[:limit]]
    lost = recorded.in_query(gaps, wanted, {w.lower() for w in _WORD.findall(text)})
    return {
        **info,
        **({"not_recorded": lost} if lost else {}),
        "tables_read": {
            name: ("this period" if cut and name not in UNDATED else "all rows") for name in wanted
        },
        **({"note": " ".join(notes)} if notes else {}),
        **({"other_reading": readings} if readings else {}),
        "columns": names,
        "rows": rows,
        "row_count": len(rows),
        "truncated": len(fetched) > limit,
    }


def _plain(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 4)
    return value.hex() if isinstance(value, bytes) else value


def _distinct_names(names: list[str]) -> list[str]:
    """Two columns of one name would be one key in the answer: item, item -> item, item_2."""
    out: list[str] = []
    for name in names:
        n, unique = 2, name
        while unique in out:
            unique, n = f"{name}_{n}", n + 1
        out.append(unique)
    return out


def _doubts(
    db: sqlite3.Connection,
    text: str,
    wanted: list[str],
    fixes: dict[str, tuple[str, str]] | None = None,
) -> list[str]:
    """What is probably wrong with a query that ran. A failed query is tried again; one that
    runs and means something else ends up in the answer as a figure."""
    bare = _STRINGS.sub("''", text)
    words = {w.lower() for w in _WORD.findall(bare)}
    sources = _sources(text)
    notes = []
    if words & {"orders", "order_items"} and not words & {
        "status",
        "order_status",
        "sales",
        "sold_items",
    }:
        notes.append(
            "These rows include cancelled and open orders (and voided lines). For sales, read "
            "FROM sales instead of orders and sold_items instead of order_items."
        )

    # SUM(o.total) over orders joined with their lines counts an order once per line.
    whole = {
        "total",
        "subtotal",
        "discount",
        "tip",
        "tax",
        "commission",
        "delivery_fee",
        "refunded",
    }
    for m in re.finditer(r"\b(?:sum|avg|total)\s*\(\s*(?:(\w+)\.)?(\w+)\s*\)", bare, re.IGNORECASE):
        alias, column = (m.group(1) or "").lower(), m.group(2).lower()
        of_orders = sources.get(alias) == "orders" if alias else "orders" in sources.values()
        joined = {"order_items", "payments", "refunds"} & set(sources.values())
        if column in whole and of_orders and joined and bare.lower().count("select") == 1:
            notes.append(
                f"WRONG TOTAL: joined with {min(joined)}, each order is repeated once per "
                f"row of it, so {m.group(0)} counts an order several times. Sum line_total of "
                "sold_items, or leave the join out."
            )
            break

    if re.search(
        r"\b(?:opened|closed)_at\b[^()]*?(?:between\s+'[^']*'\s+and|<=)\s*'\d{4}-\d\d-\d\d'",
        text,
        re.IGNORECASE,
    ):
        notes.append(
            "opened_at and closed_at hold a time too, so the last day is left out here. Compare "
            "the column date instead."
        )
    return notes + _unknown_values(db, text, sources, fixes)


_COMPARED = re.compile(
    r"(?:(\w+)\.)?\b(\w+)\s*(?:(?:=|==)\s*((?:'(?:[^']|'')*')|\d+)|in\s*\(([^()]*)\))",
    re.IGNORECASE,
)
_VALUE = re.compile(r"'((?:[^']|'')*)'|(\d+)")


def _unknown_values(
    db: sqlite3.Connection,
    text: str,
    sources: dict[str, str],
    fixes: dict[str, tuple[str, str]] | None = None,
) -> list[str]:
    """Values the query compares a text column with that no row has: channel = 'dine_in' is
    an answer of 0, not an error, and 'no dine-in orders' is what the user was told."""
    db.set_authorizer(None)
    notes = []
    for alias, column, value, listed in _COMPARED.findall(text):
        tables = [sources[alias.lower()]] if alias.lower() in sources else set(sources.values())
        for table in tables:
            spec = next((c for c in TABLES[table][1] if c.name == column.lower()), None)
            if not spec or spec.kind != "text" or spec.name in ("date", "month", "week"):
                continue
            rows = db.execute(
                f'SELECT DISTINCT "{spec.name}" FROM "{table}" WHERE "{spec.name}" IS NOT NULL'
            )
            existing = [str(v) for (v,) in rows]
            known = {v.lower() for v in existing}
            for quoted, number in _VALUE.findall(value or listed):
                wanted = quoted.replace("''", "'") or number
                if wanted and existing and wanted.lower() not in known:
                    near = get_close_matches(wanted, existing, n=3, cutoff=0.5)
                    shown = sorted(existing)[:20] if len(existing) <= 20 else near
                    valid = f" It has: {', '.join(shown)}." if shown else ""
                    notes.append(f"No row here has {table}.{spec.name} = '{wanted}'.{valid}")
                    sure = get_close_matches(wanted, existing, n=2, cutoff=0.85)
                    if quoted and len(sure) == 1 and fixes is not None:
                        fixes[wanted] = (f"{table}.{spec.name}", sure[0])
    return list(dict.fromkeys(notes))[:5]


_BOUNDED = re.compile(r"(?:(\w+)\.)?\b(\w+)\s*(>=|<=)\s*(\d+(?:\.\d+)?)\b")


def _other_readings(db: sqlite3.Connection, text: str) -> list[tuple[str, str, str]]:
    """(note, when it is the right one, statement) for the same question read another way.

    A note that a query may mean something else was read and the figure given anyway: "29
    orders above 5,000 TRY" from total >= 5000 with two orders of exactly 5,000, and 40
    orders without a beverage from order_items, where a voided drink still counts. The
    other reading is run as well, so that its figure is there to be used."""
    sources, out = _sources(text), []
    for m in _BOUNDED.finditer(_STRINGS.sub(lambda s: " " * len(s.group()), text)):
        alias, column, sign, number = m.groups()
        tables = [sources[alias.lower()]] if (alias or "").lower() in sources else sources.values()
        for table in dict.fromkeys(tables):
            spec = next((c for c in TABLES[table][1] if c.name == column.lower()), None)
            if not spec or spec.kind not in ("int", "number") or spec.name == "hour":
                continue
            (on_it,) = db.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE "{spec.name}" = ?', (float(number),)
            ).fetchone()
            if on_it:
                strict = sign[0]
                word = "above" if strict == ">" else "below"
                out.append(
                    (
                        (
                            f"{on_it} rows of {table} have {spec.name} = {number} exactly, and "
                            f"{sign} takes them in."
                        ),
                        (
                            f"the user said '{word}', 'over', 'under', 'more than' or 'less than' "
                            f"{number}, and not '{number} or more' / '{number} or less'"
                        ),
                        text[: m.start(3)] + strict + text[m.end(3) :],
                    )
                )
                break
    words = {w.lower() for w in _WORD.findall(_STRINGS.sub("''", text))}
    if "order_items" in words and not re.search(r"'(?:void|active)'", text, re.IGNORECASE):
        out.append(
            (
                "order_items also holds voided lines, of paid orders too.",
                "the question is about what was sold or served (voided lines left out)",
                _outside_strings(r"\border_items\b", "sold_items", text),
            )
        )
    return out[:2]


def _explain(message: str, wanted: list[str], text: str) -> str:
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
    if "no such table" in low or "no such column" in low:
        problems, fixed = _repair(text)
        what = f"SQL error: {message}. {' '.join(problems)}"
        if fixed:
            return what + _resend(fixed)
        if "no such table" in low:
            return f"{what} {_hint()}"
        columns = "; ".join(
            f"{name}({', '.join(c.name for c in TABLES[name][1])})" for name in wanted
        )
        return f"{what} Columns: {columns}."
    return (
        f"SQL error: {message}. This is SQLite. The tables have date, month, week, weekday, hour "
        "and daypart ready to group by; the last 7 days: date >= date(today(), '-6 days') (no "
        "NOW, INTERVAL, DATE_TRUNC or EXTRACT); LIMIT instead of TOP; || joins text; "
        "CAST(x AS REAL) for decimals."
    )
