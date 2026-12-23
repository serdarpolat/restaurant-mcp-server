"""What the database holds, and replacing it: new demo data or the restaurant's own."""

import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.engine import Engine
from sqlmodel import Session, create_engine, select

from pos_api.db import models as m
from pos_api.db.seed import refresh_allowed_by_env, seed
from pos_api.errors import Conflict, Invalid
from pos_api.schemas import DataStatus, ImportReport, ImportRequest, TableCount
from pos_api.services import importer, recorded
from pos_api.timeutil import to_local

# Link tables are left out: their rows mean nothing on their own.
TABLES = [
    ("Orders", m.Order),
    ("Order lines", m.OrderItem),
    ("Payments", m.Payment),
    ("Refunds", m.Refund),
    ("Reviews", m.Review),
    ("Customers", m.User),
    ("Reservations", m.Reservation),
    ("Menu items", m.MenuItem),
    ("Ingredients", m.Ingredient),
    ("Stock movements", m.StockMovement),
    ("Suppliers", m.Supplier),
    ("Tables", m.DiningTable),
    ("Staff", m.Staff),
    ("Shifts", m.Shift),
    ("Expenses", m.Expense),
]

LOCK_WAIT_SECONDS = 10

_replacing = threading.Lock()


def status(session: Session) -> DataStatus:
    def count(model: type) -> int:
        return session.exec(select(func.count()).select_from(model)).one()

    first, last = session.exec(
        select(func.min(m.Order.opened_at), func.max(m.Order.opened_at))
    ).one()
    info = session.exec(select(m.DataInfo)).first() or m.DataInfo()
    by_env = refresh_allowed_by_env()
    own = session.exec(select(m.ImportInfo)).first() is not None
    return DataStatus(
        tables=[TableCount(name=name, rows=count(model)) for name, model in TABLES],
        first_order=to_local(first) if first else None,
        last_order=to_local(last) if last else None,
        changes=count(m.AuditLog),
        days=info.days,
        created_at=to_local(info.created_at) if info.created_at else None,
        own_data=own,
        not_recorded=recorded.texts(recorded.missing(session)),
        auto_refresh=info.auto_refresh and by_env and not own,
        auto_refresh_locked=not by_env,
    )


def set_auto_refresh(session: Session, enabled: bool) -> None:
    if not refresh_allowed_by_env():
        raise Conflict("POS_DEMO_REFRESH=0 is set where the API runs. It turns the refresh off.")
    info = session.exec(select(m.DataInfo)).first() or m.DataInfo()
    info.auto_refresh = enabled
    session.add(info)
    session.commit()


def regenerate(engine: Engine, days: int) -> None:
    """Replace everything with new demo data."""
    _replace(engine, lambda new: seed(days=days, db_engine=new, verbose=False))


def import_files(engine: Engine, request: ImportRequest, check: bool) -> ImportReport:
    """Replace everything with the restaurant's own data, if the files have no problem."""
    data = importer.read(importer.sources(request), request.words)
    report = importer.report(data)
    if report.ok and not check:
        _replace(engine, lambda new: importer.save(data, new))
    return report


def _replace(engine: Engine, build: Callable[[Engine], None]) -> None:
    """Swap in a database that `build` fills.

    It is built in a file next door and copied over in one transaction, so a failure keeps
    the old data and nobody reads a half-filled database in between.
    """
    if engine.dialect.name != "sqlite":
        raise Invalid("The data can only be replaced in a SQLite database.")
    if not _replacing.acquire(blocking=False):
        raise Conflict("The data is already being replaced. Wait for it to finish.")
    try:
        with tempfile.TemporaryDirectory(prefix="restaurant-pos-") as folder:
            path = Path(folder) / "new.db"
            fresh = create_engine(f"sqlite:///{path.as_posix()}")
            try:
                build(fresh)
            finally:
                fresh.dispose()
            with closing(sqlite3.connect(path)) as source, closing(engine.raw_connection()) as live:
                # Read as late as possible: it may have been changed in the meantime.
                keep = _auto_refresh(live.driver_connection)
                source.execute("UPDATE data_info SET auto_refresh = ?", (keep,))
                source.commit()
                source.backup(live.driver_connection, progress=_give_up_when_locked())
    finally:
        _replacing.release()


def _auto_refresh(db: sqlite3.Connection) -> bool:
    row = db.execute("SELECT auto_refresh FROM data_info").fetchone()
    return bool(row[0]) if row else True


def _give_up_when_locked() -> Callable[[int, int, int], None]:
    """sqlite3 would wait forever for another program that keeps the database locked."""
    deadline = time.monotonic() + LOCK_WAIT_SECONDS

    def check(state: int, remaining: int, total: int) -> None:
        if state in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > deadline:
            raise Conflict("The database is in use. The data was not changed. Try again.")

    return check
