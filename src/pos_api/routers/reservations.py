from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from sqlmodel import select

from pos_api.db.models import DiningTable, Reservation, ReservationStatus
from pos_api.deps import SessionDep
from pos_api.errors import Invalid
from pos_api.schemas import ReservationRead
from pos_api.text import matches, names, normalize
from pos_api.timeutil import day_range, resolve_dates, to_local

router = APIRouter(prefix="/reservations", tags=["reservations"])


@router.get("", response_model=list[ReservationRead])
def list_reservations(
    session: SessionDep,
    date_from: Annotated[date | None, Query(description="Local date. Default: today")] = None,
    date_to: Annotated[date | None, Query(description="Inclusive")] = None,
    status: ReservationStatus | None = None,
    table: Annotated[str | None, Query(description="Table name, e.g. 'Garden 2'")] = None,
    guest: Annotated[str | None, Query(description="Part of the name on the booking")] = None,
):
    """Bookings by the day the table is reserved for, earliest first."""
    start, end = day_range(*resolve_dates(date_from, date_to))
    stmt = (
        select(Reservation, DiningTable.name)
        .join(DiningTable, DiningTable.id == Reservation.table_id)
        .where(Reservation.reserved_for >= start, Reservation.reserved_for < end)
        .order_by(Reservation.reserved_for)
    )
    if status:
        stmt = stmt.where(Reservation.status == status)
    rows = session.exec(stmt).all()
    if table:
        existing = {
            name for _, name in session.exec(select(DiningTable.id, DiningTable.name)).all()
        }
        wanted = {n for n in existing if normalize(n) == normalize(table)} or {
            n for n in existing if names(table, n)
        }
        if not wanted:
            raise Invalid(f"No table matches '{table}'. Tables: {', '.join(sorted(existing))}.")
        rows = [(r, name) for r, name in rows if name in wanted]
    if guest:
        rows = [(r, name) for r, name in rows if matches(guest, r.guest_name)]
    return [
        ReservationRead(
            id=r.id,
            table=name,
            guest_name=r.guest_name,
            party_size=r.party_size,
            reserved_for=to_local(r.reserved_for),
            status=r.status,
            source=r.source,
            created_at=to_local(r.created_at),
            order_id=r.order_id,
            note=r.note,
        )
        for r, name in rows
    ]
