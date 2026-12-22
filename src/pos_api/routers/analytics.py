"""Analytics: the data dictionary, an aggregation engine, read-only SQL and dashboards.

Every endpoint takes the same period arguments: a `period` name (today, last_week,
last_30_days...) or `date_from`/`date_to`. With neither, the last 30 days; the answer always
says which days it covers.
"""

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from pos_api.deps import SessionDep
from pos_api.services import analytics, insights, recorded, sqlquery
from pos_api.services.analytics import Data, window

router = APIRouter(prefix="/analytics", tags=["analytics"])

Period = Annotated[
    str | None,
    Query(description=f"One of: {', '.join(analytics.PERIODS)}, or last_N_days. Default: last 30"),
]
DateFrom = Annotated[date | None, Query(description="Local date; wins over `period`")]
DateTo = Annotated[date | None, Query(description="Inclusive. Default: same as date_from")]
Order = Literal["asc", "desc"]


class QueryRequest(BaseModel):
    dataset: str
    metrics: list[str]
    group_by: list[str] = []
    filters: dict[str, Any] = {}
    period: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    sort_by: str | None = None
    order: Order | None = None
    limit: int = Field(default=100, ge=1, le=analytics.MAX_ROWS)


class SqlRequest(BaseModel):
    sql: str
    period: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    limit: int = Field(default=sqlquery.DEFAULT_ROWS, ge=1, le=sqlquery.MAX_ROWS)


@router.get("/schema")
def schema(session: SessionDep, table: str | None = None) -> dict[str, Any]:
    """Tables, columns and metrics. With `table`: that table's columns explained."""
    lost = recorded.texts(recorded.missing(session))
    return {
        **({"not_recorded": lost} if lost else {}),
        "tables": analytics.describe(table),
        "sql_views": {name: text for name, (_, _, text) in sqlquery.VIEWS.items()},
        "periods": [*analytics.PERIODS, "last_N_days"],
    }


@router.get("/period")
def period_days(
    session: SessionDep, period: Period = None, date_from: DateFrom = None, date_to: DateTo = None
) -> dict[str, Any]:
    """The days a period name covers: the one place where weeks and months are defined."""
    return window(session, period, date_from, date_to)[2]


@router.post("/query")
def query(session: SessionDep, body: QueryRequest) -> dict[str, Any]:
    """Metrics of one dataset, grouped and filtered."""
    start, end, info = window(session, body.period, body.date_from, body.date_to)
    result = analytics.aggregate(
        Data(session, start, end),
        body.dataset,
        body.metrics,
        body.group_by,
        body.filters,
        body.sort_by,
        body.order,
        body.limit,
    )
    if body.dataset in analytics.UNDATED:
        info = {"period": "not applicable: this table has no dates (it is the state today)"}
    return {**info, **recorded.mark_query(session, result)}


@router.post("/sql")
def sql(session: SessionDep, body: SqlRequest) -> dict[str, Any]:
    """One read-only SELECT over the analytic tables."""
    return sqlquery.run(session, body.sql, body.period, body.date_from, body.date_to, body.limit)


@router.get("/overview")
def overview(
    session: SessionDep, period: Period = None, date_from: DateFrom = None, date_to: DateTo = None
) -> dict[str, Any]:
    return recorded.mark(session, insights.overview(session, period, date_from, date_to))


@router.get("/menu")
def menu(
    session: SessionDep,
    period: Period = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    category: str | None = None,
    sort_by: str = "revenue",
    order: Order = "desc",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    return recorded.mark(
        session,
        insights.menu_performance(
            session, period, date_from, date_to, category, sort_by, order, limit
        ),
    )


@router.get("/customers")
def customers(
    session: SessionDep,
    period: Period = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    customer: str | None = None,
    segment: str | None = None,
    sort_by: str = "total_spent",
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
) -> dict[str, Any]:
    return recorded.mark(
        session,
        insights.customer_insights(
            session, period, date_from, date_to, customer, segment, sort_by, limit
        ),
    )


@router.get("/pairs")
def pairs(
    session: SessionDep,
    period: Period = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    item: str | None = None,
    category: str | None = None,
    min_orders: Annotated[int, Query(ge=1)] = 5,
    sort_by: str = "orders",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    return recorded.mark(
        session,
        insights.item_pairs(
            session, period, date_from, date_to, item, category, min_orders, sort_by, limit
        ),
    )


@router.get("/labor")
def labor(
    session: SessionDep, period: Period = None, date_from: DateFrom = None, date_to: DateTo = None
) -> dict[str, Any]:
    return recorded.mark(session, insights.labor_report(session, period, date_from, date_to))


@router.get("/inventory")
def inventory(
    session: SessionDep,
    period: Period = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    ingredient: str | None = None,
) -> dict[str, Any]:
    return recorded.mark(
        session, insights.inventory_report(session, period, date_from, date_to, ingredient)
    )


@router.get("/service")
def service(
    session: SessionDep, period: Period = None, date_from: DateFrom = None, date_to: DateTo = None
) -> dict[str, Any]:
    return recorded.mark(session, insights.service_report(session, period, date_from, date_to))
