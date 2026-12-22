"""What imported data does not contain, so that no report shows a missing figure as zero.

The demo data records everything. A restaurant's own files rarely hold recipes, wages or
delivery times, and a dashboard over such data would say "food cost 0, margin 100%". So the
import stores which subjects are missing, and every analytics answer passes through here:
their figures become null, and `not_recorded` says why.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, select

from pos_api.db.models import ImportInfo


@dataclass(frozen=True)
class Gap:
    text: str
    keys: frozenset[str] = frozenset()  # figures and sections of an answer
    columns: frozenset[str] = frozenset()  # columns of the analytic tables
    tables: frozenset[str] = frozenset()  # analytic tables that are empty
    words: frozenset[str] = frozenset()  # values a query could look for and never find


def _gap(text: str, keys: str = "", columns: str = "", tables: str = "", words: str = "") -> Gap:
    return Gap(text, *(frozenset(part.split()) for part in (keys, columns, tables, words)))


GAPS: dict[str, Gap] = {
    # ---- never part of an import
    "costs": _gap(
        "What dishes cost to make is not in the data: no food cost, profit or margin.",
        "food_cost food_cost_pct cost profit margin margin_pct gross_profit unit_margin "
        "prime_cost prime_cost_pct operating_profit operating_margin_pct avg_cost "
        "avg_margin_pct class by_class classes",
        "cost profit unit_cost line_cost line_profit margin margin_pct",
        "recipes",
    ),
    "tax": _gap("VAT is not in the data.", "tax revenue_ex_tax", "tax"),
    "commission": _gap(
        "Marketplace commissions are not in the data.",
        "all_marketplaces_commission commission commission_pct",
        "commission",
    ),
    "labor": _gap(
        "Working hours and wages are not in the data.",
        "labor_cost labor_cost_pct labor_hours revenue_per_labor_hour orders_per_labor_hour "
        "avg_hourly_wage staff_worked shifts hours hourly_wage revenue_per_hour "
        "avg_staff_on_shift orders_per_staff_hour deliveries_per_hour",
        "hourly_wage",
        "shifts",
    ),
    "expenses": _gap(
        "Running costs such as rent are not in the data.",
        "expenses expenses_by_category",
        tables="expenses",
    ),
    "stock": _gap(
        "Stock, waste, purchases and suppliers are not in the data.",
        "waste stock_value below_reorder_level to_order purchase_value waste_value "
        "emergency_purchases ingredients by_supplier",
        tables="ingredients stock_movements suppliers",
    ),
    "kitchen": _gap(
        "Kitchen times are not in the data.",
        "kitchen avg_kitchen_minutes avg_prep_minutes max_prep_minutes avg_wait_minutes",
        "kitchen_minutes prep_minutes wait_minutes kitchen_status",
    ),
    "menu_details": _gap(
        "Kitchen stations, allergens and vegetarian dishes are not in the data.",
        columns="station allergens is_vegetarian has_options",
    ),
    "deliveries": _gap(
        "Delivery times, fees, zones and couriers are not in the data.",
        "delivery deliveries delivery_fees avg_delivery_minutes max_delivery_minutes "
        "late_deliveries late_delivery_pct late_vs_on_time",
        "delivery_fee courier delivery_zone delivery_minutes is_late",
    ),
    "reviews": _gap(
        "Guest ratings are not in the data.",
        "reviews avg_rating ratings avg_rating_given ratings_given",
        "rating",
        "reviews",
    ),
    "reservations": _gap(
        "Table bookings are not in the data.",
        "reservations reservation_no_show_pct",
        tables="reservations",
    ),
    "refunds": _gap(
        "Refunds are not in the data.",
        "refunds refunded refunded_orders refunds_by_reason",
        "refunded",
        "refunds",
    ),
    "seats": _gap(
        "Seats and areas of the tables are not in the data.",
        "revenue_per_seat_hour",
        "capacity area",
    ),
    "customer_details": _gap(
        "Where customers live, their email and marketing consent are not in the data.",
        "marketing_opt_in by_district district",
        "marketing_opt_in district email",
    ),
    # ---- missing when a column was left out
    "cancellations": _gap(
        "Cancelled orders are not in the data.", "cancelled_orders", words="cancelled"
    ),
    "voids": _gap(
        "Voided lines are not in the data.",
        "voided voided_lines voided_value voided_lines_by_reason",
        "void_reason",
        words="void",
    ),
    "closing_times": _gap(
        "When orders were closed is not in the data.",
        "avg_duration_minutes",
        "closed_at duration_minutes",
    ),
    "tables": _gap(
        "Which table an order was for is not in the data.",
        "table_turns_per_day",
        "table_name",
        "dining_tables",
    ),
    "staff": _gap(
        "Who took an order is not in the data.", "best_waiters staff", "staff staff_id", "staff"
    ),
    "customers": _gap(
        "Who ordered is not in the data: nothing is known about customers.",
        "customers active_customers new_customers registered_revenue_pct registered_customers "
        "active_in_period new_in_period repeat_customers repeat_rate_pct "
        "orders_per_active_customer registered_revenue guest_orders guest_revenue "
        "avg_ticket_registered avg_ticket_guest segments customer_count",
        "customer customer_id customer_type",
        "customers",
    ),
    "payments": _gap(
        "Payment methods are not in the data.",
        "by_payment_method payment_method",
        "payment_method",
        "payments",
    ),
    "source": _gap(
        "Where orders came from (phone, website, marketplace) is not in the data.",
        "by_source source",
        "source",
    ),
    "discounts": _gap(
        "Discounts are not in the data.",
        "discounts discounted_orders discounts_by_reason",
        "discount discount_reason",
    ),
    "tips": _gap("Tips are not in the data.", "tips tip_pct", "tip"),
    "guests": _gap(
        "How many guests an order was for is not in the data.",
        "guests revenue_per_guest",
        "guest_count",
    ),
    "options": _gap("Options of a dish are not in the data.", columns="options"),
}


def missing(session: Session) -> dict[str, Gap]:
    """The subjects this database lacks. Empty for the demo data."""
    info = session.exec(select(ImportInfo)).first()
    return {n: GAPS[n] for n in info.not_recorded.split(",") if n in GAPS} if info else {}


def texts(gaps: dict[str, Gap], names: Iterable[str] | None = None) -> dict[str, str]:
    wanted = gaps if names is None else [n for n in gaps if n in set(names)]
    return {name: gaps[name].text for name in wanted}


def mark(session: Session, answer: dict[str, Any]) -> dict[str, Any]:
    """A dashboard with null for every figure that is not recorded, and the reasons."""
    gaps = missing(session)
    if not gaps:
        return answer
    owner = {key: name for name, gap in gaps.items() for key in gap.keys}
    hit: set[str] = set()
    answer = _blank(answer, owner, hit)
    return {"not_recorded": texts(gaps, hit), **answer} if hit else answer


def mark_query(session: Session, answer: dict[str, Any]) -> dict[str, Any]:
    """The same for an aggregation, where the caller chose the table and the columns."""
    gaps = missing(session)
    if not gaps:
        return answer
    dataset = answer["dataset"]
    asked = {*answer["group_by"], *answer["filters"]}
    values = {str(v) for v in answer["filters"].values()}
    empty = {name for name, gap in gaps.items() if dataset in gap.tables}
    hit = empty | {name for name, gap in gaps.items() if asked & gap.columns or values & gap.words}
    if empty:
        answer = {**answer, "rows": [], "totals": dict.fromkeys(answer["totals"])}
    else:
        owner = {key: n for n, gap in gaps.items() for key in gap.keys | gap.columns}
        answer = {
            **answer,
            "rows": _blank(answer["rows"], owner, hit),
            "totals": _blank(answer["totals"], owner, hit),
        }
    return {"not_recorded": texts(gaps, hit), **answer} if hit else answer


def _blank(value: Any, owner: dict[str, str], hit: set[str]) -> Any:
    if isinstance(value, list):
        return [_blank(v, owner, hit) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for key, inner in value.items():
        name = owner.get(str(key).removesuffix("_share_pct"))
        if name:
            hit.add(name)
        out[key] = None if name else _blank(inner, owner, hit)
    return out


def blank_rows(gaps: dict[str, Gap], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows for a SQL query: SUM() of a column that is not recorded is then NULL, not 0."""
    lost = {c for gap in gaps.values() for c in gap.columns}
    if not rows or not lost & rows[0].keys():
        return rows
    return [{k: None if k in lost else v for k, v in row.items()} for row in rows]


def in_query(gaps: dict[str, Gap], tables: list[str], words: set[str]) -> dict[str, str]:
    return texts(
        gaps,
        [
            name
            for name, gap in gaps.items()
            if gap.tables & set(tables) or (gap.columns | gap.words) & words
        ],
    )
