"""Ready-made dashboards: the mixed reports an owner opens every morning.

Each one reads several analytic tables (services/analytics.py) for a period and returns
the figures already combined - sales next to costs, items next to margins, staff next to
the revenue they brought - so a small model can answer "how are we doing?" with one call
instead of five. Anything these do not cover is one `aggregate` or SQL query away.

Percentages are of revenue as sold (VAT included), the same base `aggregate` uses, so a
number here never disagrees with one from there.
"""

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from itertools import combinations
from typing import Any

from sqlmodel import Session

from pos_api.errors import Invalid
from pos_api.services.analytics import (
    WEEKDAYS,
    Data,
    aggregate,
    previous_period,
    window,
)
from pos_api.text import matches, normalize
from pos_api.timeutil import now as local_now

Row = dict[str, Any]


def _r(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def _pct(part: float, whole: float) -> float | None:
    return round(part / whole * 100, 1) if whole else None


def _div(top: float, bottom: float, digits: int = 2) -> float | None:
    return round(top / bottom, digits) if bottom else None


def _mean(values: list[float], digits: int = 1) -> float | None:
    return round(sum(values) / len(values), digits) if values else None


def _rows(data: Data, dataset: str, metrics: list[str], group_by: list[str], **kwargs) -> list:
    return _agg(data, dataset, metrics, group_by, **kwargs)["rows"]


def _agg(data: Data, dataset: str, metrics: list[str], group_by=None, **kwargs) -> dict:
    """aggregate() for our own filters: a value with no rows is an empty result."""
    return aggregate(data, dataset, metrics, group_by, strict=False, **kwargs)


def _paid(data: Data) -> list[Row]:
    return [o for o in data.orders if o["status"] == "paid"]


def _sold(data: Data) -> list[Row]:
    return [i for i in data.order_items if i["order_status"] == "paid" and i["status"] == "active"]


def _pick(kind: str, wanted: str, names: list[str]) -> list[str]:
    """Names matching what was asked, exact first ('drinks' -> Cold Drinks, Hot Drinks)."""
    exact = [n for n in names if normalize(n) == normalize(wanted)]
    found = exact or [n for n in names if matches(wanted, n)]
    if not found:
        raise Invalid(f"No {kind} matches '{wanted}'. Valid: {', '.join(sorted(names))}.")
    return found


# --------------------------------------------------------------------------- #
# Overview: sales, costs, profit, operations
# --------------------------------------------------------------------------- #

_COMPARED = [
    "revenue",
    "orders",
    "avg_ticket",
    "guests",
    "items_sold",
    "discounts",
    "tips",
    "food_cost",
    "food_cost_pct",
    "labor_cost",
    "labor_cost_pct",
    "expenses",
    "operating_profit",
    "operating_margin_pct",
    "active_customers",
    "new_customers",
    "avg_rating",
    "avg_kitchen_minutes",
    "avg_delivery_minutes",
    "late_delivery_pct",
    "cancelled_orders",
    "voided_value",
    "refunds",
    "waste",
]


def _kpis(data: Data, days: int) -> dict[str, float | None]:
    paid = _paid(data)
    lines = data.order_items
    revenue = sum(o["total"] for o in paid)
    tax = sum(o["tax"] for o in paid)
    food_cost = sum(o["cost"] for o in paid)
    commission = sum(o["commission"] for o in paid)
    labor = sum(s["labor_cost"] for s in data.shifts)
    hours = sum(s["hours"] for s in data.shifts)
    expenses = sum(e["amount"] for e in data.expenses)
    refunds = sum(r["amount"] for r in data.refunds)
    waste = sum(m["value"] for m in data.stock_movements if m["reason"] == "waste")
    profit = revenue - tax - food_cost - commission - labor - expenses - refunds - waste

    dine_in = [o for o in paid if o["channel"] == "dineIn"]
    guests = sum(o["guest_count"] or 0 for o in dine_in)
    seats = sum(t["capacity"] for t in data.dining_tables)
    open_hours = len({(o["date"], o["hour"]) for o in paid})
    deliveries = [o["delivery_minutes"] for o in paid if o["delivery_minutes"] is not None]
    kitchen = [o["kitchen_minutes"] for o in paid if o["kitchen_minutes"] is not None]
    ratings = [r["rating"] for r in data.reviews]
    voided = [i for i in lines if i["status"] == "void" and i["order_status"] != "cancelled"]
    arrived = [r for r in data.reservations if r["status"] != "booked"]
    registered = {o["customer_id"] for o in paid if o["customer_type"] == "registered"}
    first_day, last_day = data.start.isoformat(), data.end.isoformat()
    new = [
        c
        for c in data.customers
        if c["type"] == "registered"
        and c["first_order"]
        and first_day <= c["first_order"] <= last_day
    ]

    return {
        "revenue": _r(revenue),
        "orders": len(paid),
        "avg_ticket": _div(revenue, len(paid)),
        "gross_sales": _r(sum(o["subtotal"] for o in paid)),
        "discounts": _r(sum(o["discount"] for o in paid)),
        "items_sold": sum(o["items"] for o in paid),
        "guests": guests,
        "revenue_per_guest": _div(sum(o["total"] for o in dine_in), guests),
        "tips": _r(sum(o["tip"] for o in paid)),
        "delivery_fees": _r(sum(o["delivery_fee"] for o in paid)),
        "revenue_per_day": _div(revenue, days),
        "orders_per_day": _div(len(paid), days, 1),
        # profit and loss
        "tax": _r(tax),
        "revenue_ex_tax": _r(revenue - tax),
        "food_cost": _r(food_cost),
        "food_cost_pct": _pct(food_cost, revenue),
        "all_marketplaces_commission": _r(commission),
        "labor_cost": _r(labor),
        "labor_cost_pct": _pct(labor, revenue),
        "labor_hours": _r(hours, 1),
        "revenue_per_labor_hour": _div(revenue, hours),
        "prime_cost": _r(food_cost + labor),
        "prime_cost_pct": _pct(food_cost + labor, revenue),
        "expenses": _r(expenses),
        "waste": _r(waste),
        "refunds": _r(refunds),
        "operating_profit": _r(profit),
        "operating_margin_pct": _pct(profit, revenue),
        # operations
        "dine_in_orders": len(dine_in),
        "table_turns_per_day": _div(len(dine_in), len(data.dining_tables) * days, 2),
        "revenue_per_seat_hour": _div(sum(o["total"] for o in dine_in), seats * open_hours),
        "avg_kitchen_minutes": _mean(kitchen),
        "avg_delivery_minutes": _mean(deliveries),
        "late_delivery_pct": _pct(sum(1 for o in paid if o["is_late"]), len(deliveries)),
        "cancelled_orders": sum(1 for o in data.orders if o["status"] == "cancelled"),
        "voided_lines": len(voided),
        "voided_value": _r(sum(i["line_total"] for i in voided)),
        "reviews": len(ratings),
        "avg_rating": _mean(ratings, 2),
        "reservations": len(arrived),
        "reservation_no_show_pct": _pct(
            sum(1 for r in arrived if r["status"] == "no_show"), len(arrived)
        ),
        # customers
        "active_customers": len(registered),
        "new_customers": len(new),
        "registered_revenue_pct": _pct(
            sum(o["total"] for o in paid if o["customer_type"] == "registered"), revenue
        ),
    }


def _section(k: dict, names: list[str]) -> dict:
    return {name: k[name] for name in names}


def overview(
    session: Session, period: str | None, date_from: date | None, date_to: date | None
) -> dict[str, Any]:
    start, end, info = window(session, period, date_from, date_to)
    days = info["days"]
    data = Data(session, start, end)
    k = _kpis(data, days)

    out: dict[str, Any] = {
        **info,
        "sales": _section(
            k,
            [
                "revenue",
                "orders",
                "avg_ticket",
                "gross_sales",
                "discounts",
                "items_sold",
                "guests",
                "revenue_per_guest",
                "tips",
                "delivery_fees",
                "revenue_per_day",
                "orders_per_day",
            ],
        ),
        "profit_and_loss": _section(
            k,
            [
                "revenue",
                "tax",
                "revenue_ex_tax",
                "food_cost",
                "food_cost_pct",
                "all_marketplaces_commission",
                "labor_cost",
                "labor_cost_pct",
                "prime_cost",
                "prime_cost_pct",
                "expenses",
                "waste",
                "refunds",
                "operating_profit",
                "operating_margin_pct",
            ],
        ),
        "operations": _section(
            k,
            [
                "dine_in_orders",
                "table_turns_per_day",
                "revenue_per_seat_hour",
                "labor_hours",
                "revenue_per_labor_hour",
                "avg_kitchen_minutes",
                "avg_delivery_minutes",
                "late_delivery_pct",
                "cancelled_orders",
                "voided_lines",
                "voided_value",
                "reviews",
                "avg_rating",
                "reservations",
                "reservation_no_show_pct",
            ],
        ),
        "customers": _section(k, ["active_customers", "new_customers", "registered_revenue_pct"]),
    }

    if not info["period"].startswith("all_time"):
        before = previous_period(start, end)
        old = _kpis(Data(session, *before), days)
        out["vs_previous_period"] = {
            "date_from": before[0].isoformat(),
            "date_to": before[1].isoformat(),
            **{
                name: {
                    "previous": old[name],
                    "change": _r(k[name] - old[name]) if None not in (k[name], old[name]) else None,
                    "change_pct": (
                        _pct(k[name] - old[name], abs(old[name]))
                        if None not in (k[name], old[name])
                        else None
                    ),
                }
                for name in _COMPARED
            },
        }

    share = ["orders", "revenue", "revenue_share_pct", "avg_ticket"]
    out["by_channel"] = _rows(data, "orders", [*share, "margin_pct"], ["channel"])
    out["by_source"] = _rows(data, "orders", [*share, "commission"], ["source"])
    out["by_payment_method"] = _rows(data, "payments", ["payments", "amount"], ["method"])
    out["by_daypart"] = _rows(data, "orders", share, ["daypart"], sort_by="revenue")
    out["by_weekday"] = _rows(data, "orders", ["orders", "revenue", "avg_ticket"], ["weekday"])
    unit = "date" if days <= 31 else "week" if days <= 183 else "month"
    trend = _rows(data, "orders", ["orders", "revenue"], [unit], limit=400)
    out["trend_by"] = unit
    out["trend"] = trend
    if unit == "date" and trend:
        out["best_day"] = max(trend, key=lambda r: r["revenue"])
        out["worst_day"] = min(trend, key=lambda r: r["revenue"])
    out["top_items"] = _rows(
        data, "order_items", ["quantity", "revenue", "profit"], ["item"], limit=5
    )
    out["expenses_by_category"] = _rows(data, "expenses", ["amount"], ["category"])
    # sales.discounts says how much; asked "and why", a model looked in the void report.
    out["discounts_by_reason"] = _rows(
        data,
        "orders",
        ["orders", "discounts"],
        ["discount_reason"],
        filters={"discount": {"min": 0.01}},
    )
    out["notes"] = [
        "Percentages are of revenue (VAT included).",
        (
            "operating_profit = revenue - tax - food_cost - all_marketplaces_commission - labor_cost "
            "- expenses - waste - refunds."
        ),
        "prime_cost = food_cost + labor_cost.",
        (
            "Expenses count on the day they were booked: rent is one entry a month, so a short "
            "period may contain none."
        ),
    ]
    return out


# --------------------------------------------------------------------------- #
# Menu engineering
# --------------------------------------------------------------------------- #

MENU_SORTS = [
    "quantity",
    "revenue",
    "profit",
    "margin_pct",
    "unit_margin",
    "orders",
    "avg_prep_minutes",
    "voided",
]
POPULARITY_RULE = 0.7  # an item is popular if it sells at least 70% of the average item


def menu_performance(
    session: Session,
    period: str | None,
    date_from: date | None,
    date_to: date | None,
    category: str | None = None,
    sort_by: str = "revenue",
    order: str = "desc",
    limit: int = 50,
) -> dict[str, Any]:
    """Every menu item with what it sold and earned - also the ones that sold nothing -
    and its menu-engineering class."""
    if sort_by not in MENU_SORTS:
        raise Invalid(f"sort_by must be one of: {', '.join(MENU_SORTS)}.")
    start, end, info = window(session, period, date_from, date_to)
    data = Data(session, start, end)

    sold: dict[str, Row] = defaultdict(
        lambda: {"quantity": 0, "revenue": 0.0, "cost": 0.0, "orders": set(), "prep": []}
    )
    voided: Counter = Counter()
    for line in data.order_items:
        if line["status"] == "void":
            if line["order_status"] != "cancelled":
                voided[line["item"]] += line["quantity"]
            continue
        if line["order_status"] != "paid":
            continue
        s = sold[line["item"]]
        s["quantity"] += line["quantity"]
        s["revenue"] += line["line_total"]
        s["cost"] += line["line_cost"]
        s["orders"].add(line["order_id"])
        if line["prep_minutes"] is not None:
            s["prep"].append(line["prep_minutes"])

    menu = [m for m in data.menu if m["is_active"] or m["item"] in sold]
    total_quantity = sum(s["quantity"] for s in sold.values())
    total_revenue = sum(s["revenue"] for s in sold.values())
    total_profit = total_revenue - sum(s["cost"] for s in sold.values())
    popular_from = POPULARITY_RULE * total_quantity / len(menu) if menu else 0
    average_margin = total_profit / total_quantity if total_quantity else 0

    items = []
    for m in menu:
        s = sold.get(m["item"])
        quantity = s["quantity"] if s else 0
        revenue = s["revenue"] if s else 0.0
        profit = revenue - s["cost"] if s else 0.0
        unit_margin = profit / quantity if quantity else m["margin"]
        if not quantity:
            group = "not_sold"
        elif quantity >= popular_from:
            group = "star" if unit_margin >= average_margin else "plowhorse"
        else:
            group = "puzzle" if unit_margin >= average_margin else "dog"
        items.append(
            {
                "item": m["item"],
                "category": m["category"],
                "price": m["price"],
                "quantity": quantity,
                "orders": len(s["orders"]) if s else 0,
                "revenue": _r(revenue),
                "revenue_share_pct": _pct(revenue, total_revenue),
                "profit": _r(profit),
                "unit_margin": _r(unit_margin),
                "margin_pct": _pct(profit, revenue) if quantity else m["margin_pct"],
                "avg_prep_minutes": _mean(s["prep"]) if s else None,
                "voided": voided.get(m["item"], 0),
                "class": group,
                "on_menu": m["is_active"],
            }
        )

    categories: dict[str, Row] = {}
    for row in items:
        c = categories.setdefault(
            row["category"],
            {"category": row["category"], "items": 0, "quantity": 0, "revenue": 0.0, "profit": 0.0},
        )
        c["items"] += 1
        c["quantity"] += row["quantity"]
        c["revenue"] += row["revenue"]
        c["profit"] += row["profit"]
    by_category = sorted(categories.values(), key=lambda c: c["revenue"], reverse=True)
    for c in by_category:
        c["revenue_share_pct"] = _pct(c["revenue"], total_revenue)
        c["margin_pct"] = _pct(c["profit"], c["revenue"])
        c["revenue"], c["profit"] = _r(c["revenue"]), _r(c["profit"])

    if category:
        wanted = set(_pick("category", category, list(categories)))
        items = [row for row in items if row["category"] in wanted]
    known = [row for row in items if row[sort_by] is not None]
    known.sort(key=lambda row: (row[sort_by], row["item"]), reverse=order != "asc")
    ranked = known + [row for row in items if row[sort_by] is None]
    limit = max(1, min(limit, 200))
    return {
        **info,
        "sorted_by": f"{sort_by} {'asc' if order == 'asc' else 'desc'}",
        "items": ranked[:limit],
        "item_count": len(ranked),
        "truncated": len(ranked) > limit,
        "not_sold": [row["item"] for row in items if row["quantity"] == 0],
        "by_category": by_category,
        "by_class": dict(Counter(row["class"] for row in items)),
        "totals": {
            "quantity": total_quantity,
            "revenue": _r(total_revenue),
            "profit": _r(total_profit),
            "margin_pct": _pct(total_profit, total_revenue),
        },
        "classes": {
            "star": "popular and high margin: keep, feature",
            "plowhorse": "popular but low margin: raise the price or cut its cost",
            "puzzle": "high margin but sells little: promote it",
            "dog": "sells little and earns little: rework or remove",
            "not_sold": "sold nothing in this period",
            "rule": (
                f"popular = at least {POPULARITY_RULE:.0%} of the average item's units "
                f"({popular_from:.0f}); high margin = unit margin at or above the average "
                f"unit sold ({average_margin:.2f}). Classes compare against the whole menu."
            ),
        },
        "notes": ["Revenue is before order-level discounts; profit = revenue - ingredient cost."],
    }


# --------------------------------------------------------------------------- #
# Customers
# --------------------------------------------------------------------------- #

CUSTOMER_SORTS = ["total_spent", "orders", "avg_ticket", "last_order"]


def _find_customer(data: Data, wanted: str) -> Row:
    people = data.customers
    if stated := re.fullmatch(r".*\bid\s*[:=#]?\s*(\d+)\W*", wanted, re.IGNORECASE):
        wanted = stated[1]  # "Jennifer Lee, id 238"
    if wanted.strip().isdigit():
        found = [c for c in people if c["customer_id"] == int(wanted)]
        if not found:
            raise Invalid(f"No customer with id {wanted}.")
        return found[0]
    exact = [c for c in people if normalize(c["customer"]) == normalize(wanted)]
    found = exact or [c for c in people if matches(wanted, c["customer"])]
    registered = [c for c in found if c["type"] == "registered"]
    found = registered or found
    if not found:
        raise Invalid(
            f"No customer matches '{wanted}'. Call this tool without `customer` to list the "
            "top customers, or search by a part of the name."
        )
    if len(found) > 1:
        found.sort(key=lambda c: c["orders"], reverse=True)
        names = ", ".join(
            f"{c['customer']} (id {c['customer_id']}, {c['orders']} orders)" for c in found[:12]
        )
        more = f" and {len(found) - 12} more" if len(found) > 12 else ""
        raise Invalid(
            f"{len(found)} customers match '{wanted}': {names}{more}. They are "
            "different people: do not pick one yourself. Ask the user which one (tell them how "
            "many there are), then pass customer='<id>'."
        )
    return found[0]


SIGNATURE_MIN_UNITS = 3


def _signature(mine: Counter, everyone: Counter) -> tuple[str, int, float] | None:
    """The item a customer orders unusually often: their share of units against everybody's.
    Tea tops most lists by units; this finds 'always the Lahmacun'."""
    units, total = sum(mine.values()), sum(everyone.values())
    best = None
    for item, n in mine.items():
        if n < SIGNATURE_MIN_UNITS or not everyone[item]:
            continue
        index = (n / units) / (everyone[item] / total)
        if best is None or index > best[2]:
            best = (item, n, round(index, 1))
    return best


def _top(counter: Counter, total: int | None = None, limit: int = 10) -> list[Row]:
    whole = total if total is not None else sum(counter.values())
    return [
        {"name": name, "orders": n, "share_pct": _pct(n, whole)}
        for name, n in counter.most_common(limit)
    ]


def _profile(data: Data, customer: Row, info: dict) -> dict[str, Any]:
    cid = customer["customer_id"]
    orders = [o for o in _paid(data) if o["customer_id"] == cid]
    lines = [i for i in _sold(data) if i["customer_id"] == cid]
    spent = sum(o["total"] for o in orders)

    quantity: Counter = Counter()
    in_orders: dict[str, set] = defaultdict(set)
    options: dict[str, Counter] = defaultdict(Counter)
    amount: Counter = Counter()
    per_order: dict[int, list[str]] = defaultdict(list)
    for line in lines:
        item = line["item"]
        quantity[item] += line["quantity"]
        amount[item] += line["line_total"]
        in_orders[item].add(line["order_id"])
        if line["options"]:
            options[item][line["options"]] += line["quantity"]
        per_order[line["order_id"]].append(f"{line['quantity']}x {item}")
    units = sum(quantity.values())
    everyone: Counter = Counter()
    for line in _sold(data):
        everyone[line["item"]] += line["quantity"]
    everything = sum(everyone.values())
    signature = _signature(quantity, everyone)
    items = [
        {
            "item": item,
            "quantity": n,
            "share_of_their_units_pct": _pct(n, units),
            "times_the_average_guest": _div(n / units, everyone[item] / everything, 1),
            "in_pct_of_their_orders": _pct(len(in_orders[item]), len(orders)),
            "spent": _r(amount[item]),
            "usual_options": options[item].most_common(1)[0][0] if options[item] else None,
        }
        for item, n in quantity.most_common(10)
    ]
    ratings = [o["rating"] for o in orders if o["rating"] is not None]
    recent = sorted(orders, key=lambda o: o["opened_at"], reverse=True)[:5]
    return {
        **info,
        "customer": {k: v for k, v in customer.items() if k != "email"},
        "lifetime_note": "The `customer` block is lifetime; everything below is the period.",
        "in_period": {
            "orders": len(orders),
            "total_spent": _r(spent),
            "avg_ticket": _div(spent, len(orders)),
            "items_per_order": _div(units, len(orders), 1),
            "orders_per_week": _div(len(orders) * 7, info["days"], 1),
            "tips": _r(sum(o["tip"] for o in orders)),
            "discounts": _r(sum(o["discount"] for o in orders)),
            "avg_rating_given": _mean(ratings, 2),
            "ratings_given": len(ratings),
            "refunded": _r(sum(o["refunded"] for o in orders)),
        },
        "signature_item": (
            {
                "item": signature[0],
                "quantity": signature[1],
                "times_the_average_guest": signature[2],
                "meaning": "what this customer orders far more often than other guests",
            }
            if signature
            else None
        ),
        "usual_items": items,
        "by_channel": _top(Counter(o["channel"] for o in orders)),
        "by_source": _top(Counter(o["source"] for o in orders)),
        "by_daypart": _top(Counter(o["daypart"] for o in orders)),
        "by_weekday": _top(Counter(o["weekday"] for o in orders)),
        "by_payment_method": _top(Counter(o["payment_method"] for o in orders)),
        "recent_orders": [
            {
                "order_id": o["order_id"],
                "opened_at": o["opened_at"],
                "channel": o["channel"],
                "total": o["total"],
                "items": ", ".join(per_order[o["order_id"]]),
            }
            for o in recent
        ],
    }


def customer_insights(
    session: Session,
    period: str | None,
    date_from: date | None,
    date_to: date | None,
    customer: str | None = None,
    segment: str | None = None,
    sort_by: str = "total_spent",
    limit: int = 20,
) -> dict[str, Any]:
    """Without `customer`: the customer base and its best customers. With it: one
    customer's habits."""
    start, end, info = window(session, period, date_from, date_to)
    data = Data(session, start, end)
    if customer:
        return _profile(data, _find_customer(data, customer), info)
    if sort_by not in CUSTOMER_SORTS:
        raise Invalid(f"sort_by must be one of: {', '.join(CUSTOMER_SORTS)}.")

    people = {c["customer_id"]: c for c in data.customers}
    segments = Counter(c["segment"] for c in people.values())
    if segment and segment not in segments:
        raise Invalid(f"Unknown segment '{segment}'. Segments: {', '.join(sorted(segments))}.")

    paid = _paid(data)
    stats: dict[int, Row] = {}
    for o in paid:
        if o["customer_type"] != "registered":
            continue
        s = stats.setdefault(o["customer_id"], {"orders": 0, "spent": 0.0, "last": ""})
        s["orders"] += 1
        s["spent"] += o["total"]
        s["last"] = max(s["last"], o["date"])
    bought: dict[int, Counter] = defaultdict(Counter)
    everyone: Counter = Counter()
    for line in _sold(data):
        everyone[line["item"]] += line["quantity"]
        if line["customer_id"] in stats:
            bought[line["customer_id"]][line["item"]] += line["quantity"]

    rows = []
    for cid, s in stats.items():
        c = people[cid]
        if segment and c["segment"] != segment:
            continue
        usual = bought[cid].most_common(1)
        signature = _signature(bought[cid], everyone)
        rows.append(
            {
                "customer": c["customer"],
                "customer_id": cid,
                "segment": c["segment"],
                "district": c["district"],
                "orders": s["orders"],
                "total_spent": _r(s["spent"]),
                "avg_ticket": _div(s["spent"], s["orders"]),
                "last_order": s["last"],
                "usual_item": usual[0][0] if usual else None,
                "usual_item_quantity": usual[0][1] if usual else None,
                "signature_item": signature[0] if signature else None,
                "signature_item_quantity": signature[1] if signature else None,
                "signature_times_the_average": signature[2] if signature else None,
                "favourite_channel": c["favourite_channel"],
            }
        )
    rows.sort(key=lambda r: (r[sort_by], r["customer"]), reverse=True)
    limit = max(1, min(limit, 200))

    revenue = sum(o["total"] for o in paid)
    registered_revenue = sum(s["spent"] for s in stats.values())
    guest_orders = sum(1 for o in paid if o["customer_type"] != "registered")
    repeat = sum(1 for s in stats.values() if s["orders"] > 1)
    first_day, last_day = start.isoformat(), end.isoformat()
    registered = [c for c in people.values() if c["type"] == "registered"]
    return {
        **info,
        "summary": {
            "registered_customers": len(registered),
            "active_in_period": len(stats),
            "new_in_period": sum(
                1
                for c in registered
                if c["first_order"] and first_day <= c["first_order"] <= last_day
            ),
            "repeat_customers": repeat,
            "repeat_rate_pct": _pct(repeat, len(stats)),
            "orders_per_active_customer": _div(
                sum(s["orders"] for s in stats.values()), len(stats), 1
            ),
            "registered_revenue": _r(registered_revenue),
            "registered_revenue_pct": _pct(registered_revenue, revenue),
            "guest_orders": guest_orders,
            "guest_revenue": _r(revenue - registered_revenue),
            "avg_ticket_registered": _div(
                registered_revenue, sum(s["orders"] for s in stats.values())
            ),
            "avg_ticket_guest": _div(revenue - registered_revenue, guest_orders),
            "marketing_opt_in": sum(1 for c in registered if c["marketing_opt_in"]),
        },
        "segments": {
            "counts": {k: v for k, v in sorted(segments.items()) if k != "guest"},
            "meaning": (
                "Lifetime, as of today: new = first order in the last 30 days; loyal = 12+ "
                "orders; at_risk = no order for 30+ days; lapsed = 60+ days; inactive = never "
                "ordered. Guests are one-off checkouts and have no history."
            ),
        },
        "sorted_by": sort_by,
        "columns": {
            "usual_item": "the item they bought most units of (often a drink everybody orders)",
            "signature_item": "the item they order far more than other guests do - their own "
            "habit; signature_times_the_average says how many times more",
        },
        "customers": rows[:limit],
        "customer_count": len(rows),
        "truncated": len(rows) > limit,
        "by_district": _rows(
            data,
            "orders",
            ["orders", "revenue", "customers", "avg_ticket"],
            ["district"],
            filters={"customer_type": "registered"},
            limit=20,
        ),
    }


# --------------------------------------------------------------------------- #
# What sells together
# --------------------------------------------------------------------------- #


def item_pairs(
    session: Session,
    period: str | None,
    date_from: date | None,
    date_to: date | None,
    item: str | None = None,
    category: str | None = None,
    min_orders: int = 5,
    sort_by: str = "orders",
    limit: int = 20,
) -> dict[str, Any]:
    """Items bought in the same order. With `item`: what goes with that item. `category`
    keeps only partners of that category ("which dessert goes with Adana?")."""
    if sort_by not in ("orders", "lift"):
        raise Invalid("sort_by must be 'orders' or 'lift'.")
    start, end, info = window(session, period, date_from, date_to)
    data = Data(session, start, end)

    baskets: dict[int, set[str]] = defaultdict(set)
    for line in _sold(data):
        baskets[line["order_id"]].add(line["item"])
    total = len(baskets)
    alone: Counter = Counter()
    together: Counter = Counter()
    for basket in baskets.values():
        alone.update(basket)
        together.update(combinations(sorted(basket), 2))

    categories = {m["item"]: m["category"] for m in data.menu}
    partners = None
    if category:
        wanted = set(_pick("category", category, sorted(set(categories.values()))))
        partners = {name for name, c in categories.items() if c in wanted}
    focus = None
    if item:
        names = _pick("item", item, list(categories))
        if len(names) > 1:
            raise Invalid(f"'{item}' matches several items: {', '.join(names)}. Pass one.")
        focus = names[0]

    rows = []
    for (a, b), n in together.items():
        if n < min_orders:
            continue
        lift = _r(n * total / (alone[a] * alone[b]), 2)
        if focus:
            if focus not in (a, b):
                continue
            other = b if a == focus else a
            if partners is not None and other not in partners:
                continue
            rows.append(
                {
                    "item": other,
                    "category": categories.get(other),
                    "orders_together": n,
                    "pct_of_item_orders": _pct(n, alone[focus]),
                    "pct_of_partner_orders": _pct(n, alone[other]),
                    "lift": lift,
                }
            )
        else:
            if partners is not None and a not in partners and b not in partners:
                continue
            rows.append(
                {
                    "item_a": a,
                    "item_b": b,
                    "orders_together": n,
                    "pct_of_all_orders": _pct(n, total),
                    "pct_of_a_orders": _pct(n, alone[a]),
                    "pct_of_b_orders": _pct(n, alone[b]),
                    "lift": lift,
                }
            )
    key = "orders_together" if sort_by == "orders" else "lift"
    rows.sort(key=lambda r: (r[key], r["orders_together"]), reverse=True)
    limit = max(1, min(limit, 100))
    out = {
        **info,
        "orders_analyzed": total,
        "sorted_by": sort_by,
        "pairs": rows[:limit],
        "pair_count": len(rows),
        "truncated": len(rows) > limit,
        "notes": [
            "lift > 1: bought together more often than chance; 1 = no link; < 1 = rarely together.",
            f"Pairs in fewer than {min_orders} orders are left out (min_orders).",
        ],
    }
    if focus:
        out["item"] = focus
        out["orders_with_item"] = alone[focus]
    return out


# --------------------------------------------------------------------------- #
# Labor
# --------------------------------------------------------------------------- #


def _clock(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M")


def _best_waiters(rows: list[Row]) -> dict[str, Row]:
    """The waiter who leads each figure. `staff` lists 16 people by role with empty values
    for those who take no orders; asked "who collected the most tips", a model picked the
    last waiter in the list, with half of the leader's tips."""
    waiters = [r for r in rows if r["role"] == "waiter"]
    best = {}
    for name, column in (
        ("most_revenue", "revenue"),
        ("most_orders", "orders"),
        ("most_tips", "tips"),
        ("highest_avg_ticket", "avg_ticket"),
        ("best_rating", "avg_rating"),
        ("most_voided_lines", "voided_lines"),
    ):
        ranked = [r for r in waiters if r.get(column)]
        if ranked:
            top = max(ranked, key=lambda r: (r[column], r["staff"]))
            best[name] = {"staff": top["staff"], column: top[column]}
    return best


def labor_report(
    session: Session, period: str | None, date_from: date | None, date_to: date | None
) -> dict[str, Any]:
    start, end, info = window(session, period, date_from, date_to)
    data = Data(session, start, end)
    paid = _paid(data)
    revenue = sum(o["total"] for o in paid)
    shifts = data.shifts
    labor = sum(s["labor_cost"] for s in shifts)
    hours = sum(s["hours"] for s in shifts)

    people: dict[str, Row] = {}
    for member in data.staff:
        people[member["staff"]] = {
            "staff": member["staff"],
            "role": member["role"],
            "hourly_wage": member["hourly_wage"],
            "shifts": 0,
            "hours": 0.0,
            "labor_cost": 0.0,
        }
    for s in shifts:
        p = people[s["staff"]]
        p["shifts"] += 1
        p["hours"] += s["hours"]
        p["labor_cost"] += s["labor_cost"]

    sales: dict[str, list[Row]] = defaultdict(list)
    rides: dict[str, list[Row]] = defaultdict(list)
    for o in paid:
        if o["staff"]:
            sales[o["staff"]].append(o)
        if o["courier"]:
            rides[o["courier"]].append(o)
    voids: Counter = Counter()
    for line in data.order_items:
        if line["status"] == "void" and line["order_status"] != "cancelled" and line["staff"]:
            voids[line["staff"]] += 1

    rows = []
    for name, p in people.items():
        if not p["shifts"] and name not in sales and name not in rides:
            continue
        row = {**p, "hours": _r(p["hours"], 1), "labor_cost": _r(p["labor_cost"])}
        if name in sales:
            mine = sales[name]
            took = sum(o["total"] for o in mine)
            ratings = [o["rating"] for o in mine if o["rating"] is not None]
            row.update(
                orders=len(mine),
                revenue=_r(took),
                avg_ticket=_div(took, len(mine)),
                revenue_per_hour=_div(took, p["hours"]),
                tips=_r(sum(o["tip"] for o in mine)),
                voided_lines=voids.get(name, 0),
                avg_rating=_mean(ratings, 2),
            )
        if name in rides:
            mine = rides[name]
            minutes = [o["delivery_minutes"] for o in mine if o["delivery_minutes"] is not None]
            ratings = [o["rating"] for o in mine if o["rating"] is not None]
            row.update(
                deliveries=len(mine),
                avg_delivery_minutes=_mean(minutes),
                late_delivery_pct=_pct(sum(1 for o in mine if o["is_late"]), len(minutes)),
                deliveries_per_hour=_div(len(mine), p["hours"]),
                avg_rating=_mean(ratings, 2),
            )
        rows.append(row)
    rows.sort(key=lambda r: (r["role"], -r["labor_cost"]))

    roles: dict[str, Row] = {}
    for row in rows:
        r = roles.setdefault(
            row["role"], {"role": row["role"], "staff": 0, "hours": 0.0, "labor_cost": 0.0}
        )
        r["staff"] += 1
        r["hours"] += row["hours"]
        r["labor_cost"] += row["labor_cost"]
    by_role = sorted(roles.values(), key=lambda r: r["labor_cost"], reverse=True)
    for r in by_role:
        r["hours"], r["labor_cost"] = _r(r["hours"], 1), _r(r["labor_cost"])
        r["share_pct"] = _pct(r["labor_cost"], labor)

    day_revenue: Counter = Counter()
    for o in paid:
        day_revenue[o["weekday"]] += o["total"]
    day_labor: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for s in shifts:
        day_labor[s["weekday"]][0] += s["hours"]
        day_labor[s["weekday"]][1] += s["labor_cost"]
    by_weekday = [
        {
            "weekday": day,
            "hours": _r(day_labor[day][0], 1),
            "labor_cost": _r(day_labor[day][1]),
            "revenue": _r(day_revenue[day]),
            "labor_cost_pct": _pct(day_labor[day][1], day_revenue[day]),
            "revenue_per_labor_hour": _div(day_revenue[day], day_labor[day][0]),
        }
        for day in WEEKDAYS
        if day in day_labor or day in day_revenue
    ]

    # People on shift against orders, hour by hour: where the rota is thin or heavy.
    now = local_now().replace(tzinfo=None)
    on_shift: Counter = Counter()
    for s in shifts:
        begin = _clock(s["clock_in"])
        finish = _clock(s["clock_out"]) if s["clock_out"] else now
        for hour in range(begin.hour, 24 if finish.date() > begin.date() else finish.hour + 1):
            slot = begin.replace(hour=hour, minute=0)
            overlap = min(finish, slot + timedelta(hours=1)) - max(begin, slot)
            on_shift[hour] += max(overlap.total_seconds(), 0) / 3600
    hourly_orders = Counter(o["hour"] for o in paid)
    days = info["days"]
    by_hour = [
        {
            "hour": hour,
            "avg_staff_on_shift": _r(on_shift[hour] / days, 1),
            "avg_orders": _r(hourly_orders[hour] / days, 1),
            "orders_per_staff_hour": _div(hourly_orders[hour], on_shift[hour]),
        }
        for hour in sorted(set(on_shift) | set(hourly_orders))
    ]

    return {
        **info,
        "summary": {
            "labor_cost": _r(labor),
            "labor_hours": _r(hours, 1),
            "revenue": _r(revenue),
            "labor_cost_pct": _pct(labor, revenue),
            "revenue_per_labor_hour": _div(revenue, hours),
            "orders_per_labor_hour": _div(len(paid), hours),
            "avg_hourly_wage": _div(labor, hours),
            "staff_worked": sum(1 for r in rows if r["shifts"]),
        },
        "by_role": by_role,
        "best_waiters": _best_waiters(rows),
        "staff": rows,
        "by_weekday": by_weekday,
        "by_hour": by_hour,
        "notes": [
            "labor_cost = hours worked x the hourly wage of that shift.",
            "Dishes are recorded per kitchen station, not per cook: nobody's cooking is counted.",
            (
                "Waiters and cashiers show the orders they took; couriers their deliveries. "
                "Marketplace couriers are not staff and are not listed."
            ),
        ],
    }


# --------------------------------------------------------------------------- #
# Stock: usage, days left, waste, purchases
# --------------------------------------------------------------------------- #


def inventory_report(
    session: Session,
    period: str | None,
    date_from: date | None,
    date_to: date | None,
    ingredient: str | None = None,
) -> dict[str, Any]:
    start, end, info = window(session, period, date_from, date_to)
    data = Data(session, start, end)
    days = info["days"]
    lead = {s["supplier"]: s["lead_time_days"] for s in data.suppliers}

    moved: dict[str, Row] = defaultdict(
        lambda: {
            "used": 0.0,
            "waste": 0.0,
            "waste_value": 0.0,
            "bought": 0.0,
            "bought_value": 0.0,
            "emergency": 0,
        }
    )
    for m in data.stock_movements:
        s = moved[m["ingredient"]]
        if m["reason"] in ("sale", "returned"):
            s["used"] -= m["quantity"]
        elif m["reason"] == "waste":
            s["waste"] -= m["quantity"]
            s["waste_value"] += m["value"]
        elif m["reason"] == "purchase":
            s["bought"] += m["quantity"]
            s["bought_value"] += m["value"]
            if "emergency" in (m["note"] or "").lower():
                s["emergency"] += 1

    stock = data.ingredients
    used_in: dict[str, set[str]] = defaultdict(set)
    if ingredient:
        names = set(_pick("ingredient", ingredient, [i["ingredient"] for i in stock]))
        stock = [i for i in stock if i["ingredient"] in names]
        for recipe in data.recipes:
            used_in[recipe["ingredient"]].add(recipe["item"])
    rows = []
    for i in stock:
        s = moved.get(i["ingredient"]) or moved.default_factory()
        per_day = s["used"] / days
        days_left = i["stock_qty"] / per_day if per_day > 0 else None
        wait = lead.get(i["supplier"], 1)
        if days_left is not None and days_left <= wait:
            advice = "order now: runs out before a delivery can arrive"
        elif i["below_reorder"]:
            advice = "order: below the reorder level"
        else:
            advice = "ok"
        rows.append(
            {
                "ingredient": i["ingredient"],
                "unit": i["unit"],
                "stock_qty": i["stock_qty"],
                "reorder_level": i["reorder_level"],
                "used": _r(s["used"], 3),
                "used_per_day": _r(per_day, 3),
                "days_of_stock_left": _r(days_left, 1),
                "advice": advice,
                "supplier": i["supplier"],
                "supplier_lead_time_days": wait,
                "stock_value": i["stock_value"],
                "wasted": _r(s["waste"], 3),
                "waste_value": _r(s["waste_value"]),
                "waste_pct_of_usage": _pct(s["waste"], s["used"] + s["waste"]),
                "purchased": _r(s["bought"], 3),
                "purchase_value": _r(s["bought_value"]),
                "avg_purchase_price": _div(s["bought_value"], s["bought"]),
                "emergency_purchases": s["emergency"],
            }
        )
        if ingredient:  # "if we run out of flatbread, what can we not sell?"
            rows[-1]["used_in_menu_items"] = sorted(used_in[i["ingredient"]])
    rows.sort(key=lambda r: (r["days_of_stock_left"] is None, r["days_of_stock_left"] or 0))

    suppliers: dict[str, Row] = {}
    for row in rows:
        s = suppliers.setdefault(
            row["supplier"] or "none",
            {
                "supplier": row["supplier"] or "none",
                "ingredients": 0,
                "purchase_value": 0.0,
                "emergency_purchases": 0,
            },
        )
        s["ingredients"] += 1
        s["purchase_value"] = _r(s["purchase_value"] + row["purchase_value"])
        s["emergency_purchases"] += row["emergency_purchases"]
    return {
        **info,
        "summary": {
            "stock_value": _r(sum(r["stock_value"] for r in rows)),
            "below_reorder_level": [i["ingredient"] for i in stock if i["below_reorder"]],
            "to_order": [r["ingredient"] for r in rows if r["advice"] != "ok"],
            "purchase_value": _r(sum(r["purchase_value"] for r in rows)),
            "waste_value": _r(sum(r["waste_value"] for r in rows)),
            "emergency_purchases": sum(r["emergency_purchases"] for r in rows),
        },
        "ingredients": rows,
        "by_supplier": sorted(suppliers.values(), key=lambda s: s["purchase_value"], reverse=True),
        "notes": [
            "Stock is today's; used, wasted and purchased are for the period.",
            "days_of_stock_left = stock / average daily usage in the period (empty = not used).",
            "Emergency purchases cost about 25% more than the normal price.",
        ],
    }


# --------------------------------------------------------------------------- #
# Service quality: kitchen, delivery, ratings, things that went wrong
# --------------------------------------------------------------------------- #


def service_report(
    session: Session, period: str | None, date_from: date | None, date_to: date | None
) -> dict[str, Any]:
    start, end, info = window(session, period, date_from, date_to)
    data = Data(session, start, end)
    prep = ["quantity", "avg_prep_minutes", "max_prep_minutes", "avg_wait_minutes"]
    ride = ["orders", "avg_delivery_minutes", "late_delivery_pct", "avg_rating"]
    delivery = {"channel": "delivery"}
    low = sorted(
        (r for r in data.reviews if r["rating"] <= 2), key=lambda r: r["date"], reverse=True
    )
    void_reasons = Counter(
        i["void_reason"] or "no reason"
        for i in data.order_items
        if i["status"] == "void" and i["order_status"] != "cancelled"
    )
    return {
        **info,
        "kitchen": {
            "by_station": _rows(data, "order_items", prep, ["station"], sort_by="avg_prep_minutes"),
            "by_hour": _rows(data, "order_items", ["quantity", "avg_prep_minutes"], ["hour"]),
            "slowest_items": _rows(
                data, "order_items", prep[:3], ["item"], sort_by="avg_prep_minutes", limit=8
            ),
        },
        "delivery": {
            "overall": _agg(data, "orders", [*ride, "max_delivery_minutes"], filters=delivery)[
                "totals"
            ],
            "by_zone": _rows(data, "orders", ride, ["delivery_zone"], filters=delivery),
            "by_courier": _rows(data, "orders", ride, ["courier"], filters=delivery),
            "by_source": _rows(data, "orders", ride, ["source"], filters=delivery),
            "by_hour": _rows(
                data, "orders", ["orders", "avg_delivery_minutes"], ["hour"], filters=delivery
            ),
            "note": "Late = over 50 minutes. An empty courier is the marketplace's own courier.",
        },
        "ratings": {
            "overall": _agg(
                data, "reviews", ["reviews", "avg_rating", "low_rating_pct", "five_star_pct"]
            )["totals"],
            "distribution": _rows(data, "reviews", ["reviews"], ["rating"], sort_by="rating"),
            "by_channel": _rows(data, "reviews", ["reviews", "avg_rating"], ["channel"]),
            "late_vs_on_time": _rows(
                data, "reviews", ["reviews", "avg_rating"], ["is_late"], filters=delivery
            ),
            "latest_low_ratings": [
                {k: r[k] for k in ("date", "rating", "comment", "channel", "courier", "order_id")}
                for r in low[:8]
            ],
        },
        "problems": {
            "refunds": _agg(data, "refunds", ["refunds", "amount"])["totals"],
            "refunds_by_reason": _rows(data, "refunds", ["refunds", "amount"], ["reason"]),
            "voided_lines_by_reason": [
                {"reason": reason, "lines": n} for reason, n in void_reasons.most_common(10)
            ],
            "cancelled_orders": sum(1 for o in data.orders if o["status"] == "cancelled"),
            "discounts_by_reason": _rows(
                data,
                "orders",
                ["orders", "discounts"],
                ["discount_reason"],
                filters={"discount": {"min": 0.01}},
            ),
        },
        "reservations": {
            "overall": _agg(
                data,
                "reservations",
                ["reservations", "guests", "avg_party_size", "no_show_pct", "cancelled_pct"],
                filters={"status": {"not": "booked"}},
            )["totals"],
            "by_status": _rows(data, "reservations", ["reservations", "guests"], ["status"]),
            "by_weekday": _rows(
                data,
                "reservations",
                ["reservations", "no_show_pct"],
                ["weekday"],
                filters={"status": {"not": "booked"}},
            ),
        },
    }
