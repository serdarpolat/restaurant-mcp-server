"""The restaurant's data as flat analytic tables, and a small engine to aggregate them.

Every question a back office asks is a group-by over one of a dozen tables: orders, order
lines, stock movements, shifts, reservations, reviews, expenses... `Data` builds those
tables as plain rows (one dict per row), denormalized and in local time, so nothing has to
be joined or converted by whoever reads them:

- `aggregate()` answers "metric X by dimension Y, filtered by Z" (services behind
  POST /analytics/query);
- services/sqlquery.py loads the same rows into a scratch SQLite database for free-form
  SELECTs, so both paths read identical numbers;
- services/insights.py builds the ready-made dashboards on top of them.

Rows are aggregated in Python, not in SQL: grouping by local day, week or daypart, medians
and shares are then the same on every database, and a restaurant's data is small (a year
is a few hundred thousand order lines).
"""

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from difflib import get_close_matches
from functools import cached_property
from statistics import median
from typing import Any

from sqlalchemy.orm import aliased
from sqlmodel import Session, func, select

from pos_api.db.models import (
    Category,
    DiningTable,
    Expense,
    ImportInfo,
    Ingredient,
    MenuItem,
    Order,
    OrderItem,
    OrderItemStatus,
    OrderStatus,
    Payment,
    RecipeItem,
    Refund,
    Reservation,
    Review,
    Shift,
    Staff,
    StockMovement,
    Supplier,
    User,
)
from pos_api.errors import Invalid
from pos_api.text import names, normalize, query_words
from pos_api.timeutil import day_range, to_local, today
from pos_api.timeutil import now as local_now

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
LATE_DELIVERY_MINUTES = 50
SEGMENT_NEW_DAYS = 30  # first order this recently
SEGMENT_LOYAL_ORDERS = 12
SEGMENT_AT_RISK_DAYS = 30
SEGMENT_LAPSED_DAYS = 60

# --------------------------------------------------------------------------- #
# Periods
# --------------------------------------------------------------------------- #

PERIODS = [
    "today",
    "yesterday",
    "this_week",
    "last_week",
    "week_before_last",
    "this_month",
    "last_month",
    "month_before_last",
    "last_7_days",
    "last_30_days",
    "last_90_days",
    "this_year",
    "all_time",
]
DEFAULT_PERIOD = "last_30_days"


_WEEKLY = {"2_weeks_ago", "two_weeks_ago", "week_before_last"}
_MONTHLY = {"2_months_ago", "two_months_ago", "month_before_last"}


def resolve_period(
    period: str | None, date_from: date | None, date_to: date | None
) -> tuple[date | None, date | None, str]:
    """(first day, last day, label). Both None = all time. Weeks start on Monday.

    Explicit dates win over a period name; one date alone means that single day. With
    nothing given the period is the last 30 days, and the label says so."""
    if date_from or date_to:
        start, end = date_from or date_to, date_to or date_from
        if start > end:
            raise Invalid(f"date_from ({start}) is after date_to ({end}). Swap them.")
        return start, end, "custom"
    t = today()
    key = normalize(period or "").replace(" ", "_") or DEFAULT_PERIOD
    label = key if period else f"{DEFAULT_PERIOD} (default: no period was given)"
    monday = t - timedelta(days=t.weekday())
    first = t.replace(day=1)
    if key == "today":
        return t, t, label
    if key == "yesterday":
        return t - timedelta(days=1), t - timedelta(days=1), label
    if key == "this_week":
        return monday, t, label
    if key == "last_week":
        return monday - timedelta(days=7), monday - timedelta(days=1), label
    if key in _WEEKLY:
        return monday - timedelta(days=14), monday - timedelta(days=8), "week_before_last"
    if key in _MONTHLY:
        last = (first - timedelta(days=1)).replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last, "month_before_last"
    if key == "this_month":
        return first, t, label
    if key == "last_month":
        last = first - timedelta(days=1)
        return last.replace(day=1), last, label
    if key == "this_year":
        return t.replace(month=1, day=1), t, label
    if key == "all_time":
        return None, None, label
    if key.startswith("last_") and key.endswith("_days") and key[5:-5].isdigit():
        days = int(key[5:-5])
        if not 1 <= days <= 3660:
            raise Invalid("last_N_days: N must be between 1 and 3660.")
        if days == 1:  # sent for "yesterday", and an empty today was the answer
            raise Invalid("last_1_days is not clear: use 'yesterday' or 'today'.")
        return t - timedelta(days=days - 1), t, label
    raise Invalid(
        f"Unknown period '{period}'. Use one of: {', '.join(PERIODS)}, last_N_days (e.g. "
        "last_14_days), or date_from/date_to as YYYY-MM-DD."
    )


def window(
    session: Session, period: str | None, date_from: date | None, date_to: date | None
) -> tuple[date, date, dict[str, Any]]:
    """The days a question covers, and how to say so in the answer. 'all_time' becomes the
    days the data really spans, so every report can name its exact range."""
    start, end, label = resolve_period(period, date_from, date_to)
    if start is None:
        first = session.exec(select(func.min(Order.opened_at))).one()
        end = today()
        start = to_local(first).date() if first else end
    info = {
        "period": label,
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "days": (end - start).days + 1,
    }
    if session.exec(select(ImportInfo)).first():
        # Imported data often ends days or weeks ago: an empty "last 30 days" is no bad month.
        opened = Order.opened_at
        first, last = session.exec(select(func.min(opened), func.max(opened))).one()
        if first and (start < to_local(first).date() or end > to_local(last).date()):
            info["data_covers"] = (
                f"{to_local(first).date()} to {to_local(last).date()}: there is no data for the "
                "other days of this period. Tell the user which days the figures cover."
            )
    return start, end, info


def previous_period(start: date, end: date) -> tuple[date, date]:
    """The period of the same length right before this one."""
    days = (end - start).days + 1
    return start - timedelta(days=days), start - timedelta(days=1)


# --------------------------------------------------------------------------- #
# Row helpers
# --------------------------------------------------------------------------- #


def _money(value: Any) -> float:
    return round(float(value or 0), 2)


def _daypart(hour: int) -> str:
    if hour < 12:
        return "morning"
    if hour < 15:
        return "lunch"
    if hour < 18:
        return "afternoon"
    if hour < 22:
        return "dinner"
    return "late"


def _when(dt: datetime) -> dict[str, Any]:
    """The local calendar columns every dated table carries."""
    local = to_local(dt)
    iso = local.isocalendar()
    return {
        "date": local.date().isoformat(),
        "month": f"{local.year}-{local.month:02d}",
        "week": f"{iso.year}-W{iso.week:02d}",
        "weekday": WEEKDAYS[local.weekday()],
        "hour": local.hour,
        "daypart": _daypart(local.hour),
    }


def _stamp(dt: datetime | None) -> str | None:
    return to_local(dt).strftime("%Y-%m-%d %H:%M") if dt else None


def _minutes(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return round((end - start).total_seconds() / 60, 1)


def _enum(value: Any) -> Any:
    return getattr(value, "value", value)


@dataclass(frozen=True)
class Column:
    name: str
    kind: str  # text, int, number, bool
    description: str


def _cols(spec: str) -> list[Column]:
    """'name:kind:description' per line."""
    out = []
    for line in filter(str.strip, spec.splitlines()):
        name, kind, description = (part.strip() for part in line.split(":", 2))
        out.append(Column(name, kind, description))
    return out


WHEN = """
date:text:local day, YYYY-MM-DD
month:text:YYYY-MM
week:text:ISO week, YYYY-Www (weeks start on Monday)
weekday:text:Monday .. Sunday
hour:int:local hour of day, 0-23
daypart:text:morning (<12), lunch (12-14), afternoon (15-17), dinner (18-21), late (22+)
"""

# The data dictionary. Order of columns = order of the dict keys the loaders build.
TABLES: dict[str, tuple[str, list[Column]]] = {
    "orders": (
        (
            "One row per order, every status. For sales use status = 'paid'. total = subtotal "
            "- discount, VAT included; tip and delivery_fee are on top of it."
        ),
        _cols(
            "order_id:int:order number\n"
            + WHEN
            + """
opened_at:text:local time the order was opened, YYYY-MM-DD HH:MM
closed_at:text:local time it was paid or cancelled
channel:text:how the guest gets the food: dineIn, pickup, delivery
source:text:who took the order: in_store, phone, website, mobile_app, yemeksepeti, getir, trendyol
status:text:open, paid, cancelled
table_name:text:dining table (dine-in only)
area:text:Hall, Garden, Terrace
staff_id:int:staff.staff_id of who took the order
staff:text:waiter or cashier who took the order
courier:text:own courier who delivered it (empty = the marketplace's courier)
customer_id:int:customers.customer_id
customer:text:customer name ('Guest N' = one-off guest checkout); two customers can share a name, customer_id tells them apart
customer_type:text:registered or guest
district:text:where the customer lives
guest_count:int:covers at the table (dine-in only)
items:int:units ordered (voided lines excluded)
subtotal:number:before discount
discount:number:discount amount
discount_reason:text:why a discount was given
total:number:revenue: subtotal - discount, VAT included
tip:number:tip, on top of total
tax:number:VAT contained in total
delivery_fee:number:charged to the guest on top of total
commission:number:kept by the marketplace the order came from
cost:number:ingredient cost of the food (COGS)
profit:number:total - cost - commission
payment_method:text:cash, credit_card, meal_voucher, apple_pay, google_pay, or split
duration_minutes:number:opened to closed
kitchen_minutes:number:longest wait of any line from ordered to ready
delivery_zone:text:delivery area
delivery_minutes:number:opened to delivered
is_late:bool:delivery took more than 50 minutes
rating:int:the guest's rating of this order, 1-5 (empty = not rated)
refunded:number:money given back after payment
"""
        ),
    ),
    "order_items": (
        "One row per order line. For items sold use order_status = 'paid' AND status = 'active'.",
        _cols(
            "line_id:int:order line id\norder_id:int:orders.order_id\n"
            + WHEN
            + """
channel:text:dineIn, pickup, delivery
source:text:who took the order
order_status:text:open, paid, cancelled
table_name:text:dining table
area:text:Hall, Garden, Terrace
staff:text:who took the order
customer_id:int:customers.customer_id
customer:text:customer name; two customers can share a name, customer_id tells them apart
customer_type:text:registered or guest
item_id:int:menu.item_id
item:text:menu item
category:text:menu category
station:text:kitchen station: grill, oven, hot, cold, dessert, bar
options:text:chosen options, comma-separated, e.g. 'Spicy, 1.5 Portion' (a filter value selects lines listing it)
note:text:kitchen note
quantity:int:units
unit_price:number:price of one unit, options included
line_total:number:quantity x unit_price
unit_cost:number:ingredient cost of one unit
line_cost:number:quantity x unit_cost
line_profit:number:line_total - line_cost
status:text:active or void
void_reason:text:why the line was voided
prep_minutes:number:ordered to ready (kitchen time)
wait_minutes:number:ready to served
kitchen_status:text:preparing, ready, served or void
is_vegetarian:bool:vegetarian item
"""
        ),
    ),
    "customers": (
        (
            "One row per customer with lifetime figures (paid orders only). Guests are one-off "
            "checkouts: for loyalty questions use type = 'registered'."
        ),
        _cols(
            """
customer_id:int:customer id
customer:text:name; two customers can share a name, customer_id tells them apart
type:text:registered or guest
email:text:email
district:text:where they live
marketing_opt_in:bool:agreed to marketing messages
joined:text:day the account was created
orders:int:paid orders
total_spent:number:sum of order totals
avg_ticket:number:total_spent / orders
first_order:text:day of the first paid order
last_order:text:day of the latest paid order
days_since_last_order:int:days from last_order to today
favourite_item:text:the menu item they bought most (units)
favourite_item_quantity:int:units of it
favourite_channel:text:the channel they used most
segment:text:new (first order in the last 30 days), loyal (12+ orders), regular, at_risk (no order for 30+ days), lapsed (60+ days), inactive (never ordered), guest
"""
        ),
    ),
    "menu": (
        "One row per menu item with its price, ingredient cost and margin today.",
        _cols(
            """
item_id:int:menu item id
item:text:name
category:text:menu category
price:number:menu price
cost:number:ingredient cost of one portion
margin:number:price - cost
margin_pct:number:margin / price x 100
station:text:kitchen station
prep_minutes:int:target preparation time
is_vegetarian:bool:vegetarian
allergens:text:comma-separated: gluten, dairy, egg, nuts
is_active:bool:on the menu now
has_options:bool:has options such as spice level
"""
        ),
    ),
    "recipes": (
        "Ingredients of one portion of each menu item: which dishes use an ingredient.",
        _cols(
            """
item_id:int:menu.item_id
item:text:menu item
category:text:menu category
ingredient_id:int:ingredients.ingredient_id
ingredient:text:ingredient
quantity:number:amount per portion
unit:text:kg, piece, bunch
cost:number:quantity x ingredient unit cost
"""
        ),
    ),
    "ingredients": (
        "Current stock per ingredient.",
        _cols(
            """
ingredient_id:int:ingredient id
ingredient:text:name
unit:text:kg, piece, bunch
stock_qty:number:on hand now
reorder_level:number:order more below this
below_reorder:bool:stock_qty < reorder_level
unit_cost:number:cost per unit
stock_value:number:stock_qty x unit_cost
supplier:text:who supplies it
"""
        ),
    ),
    "stock_movements": (
        (
            "Stock ledger: every change of an ingredient's stock. quantity is positive for "
            "stock in (purchase, returned) and negative for stock out (sale, waste)."
        ),
        _cols(
            "movement_id:int:ledger row\n"
            + WHEN
            + """
ingredient_id:int:ingredients.ingredient_id
ingredient:text:ingredient
unit:text:kg, piece, bunch
reason:text:sale, purchase, waste, adjustment, returned
quantity:number:signed change
unit_cost:number:cost per unit when it happened (the price paid, for a purchase)
value:number:absolute quantity x unit_cost
supplier:text:the ingredient's supplier
note:text:e.g. 'Emergency purchase (supplier delay)'
"""
        ),
    ),
    "shifts": (
        "One row per worked shift: labor hours and cost.",
        _cols(
            "shift_id:int:shift id\n"
            + WHEN
            + """
staff_id:int:staff.staff_id
staff:text:staff member
role:text:waiter, cashier, manager, chef, courier
clock_in:text:local time
clock_out:text:local time (empty = still on shift)
hours:number:hours worked (until now, if still on shift)
hourly_wage:number:wage per hour for this shift
labor_cost:number:hours x hourly_wage
"""
        ),
    ),
    "reservations": (
        "Table bookings. The date columns are the day and time the table is reserved for.",
        _cols(
            "reservation_id:int:reservation id\n"
            + WHEN
            + """
reserved_for:text:local time the table is booked for
table_name:text:dining table
area:text:Hall, Garden, Terrace
guest_name:text:name on the booking
party_size:int:guests
status:text:booked (upcoming), seated, completed, cancelled, no_show
source:text:phone or online
lead_hours:number:hours between booking and arrival
order_id:int:the order once seated
"""
        ),
    ),
    "reviews": (
        "Guest ratings of orders, 1 (bad) to 5 (great).",
        _cols(
            "review_id:int:review id\norder_id:int:orders.order_id\n"
            + WHEN
            + """
rating:int:1-5
comment:text:what the guest wrote
channel:text:dineIn, pickup, delivery
source:text:who took the order
staff:text:who took the order
courier:text:who delivered it
delivery_zone:text:delivery area
delivery_minutes:number:opened to delivered
is_late:bool:delivery took more than 50 minutes
order_total:number:total of the rated order
"""
        ),
    ),
    "expenses": (
        "Running costs other than ingredients and wages.",
        _cols(
            """
expense_id:int:expense id
date:text:day, YYYY-MM-DD
month:text:YYYY-MM
week:text:ISO week
weekday:text:Monday .. Sunday
category:text:rent, utilities, marketing, maintenance, supplies, other
amount:number:amount
note:text:what it was for
"""
        ),
    ),
    "refunds": (
        "Money given back after an order was paid.",
        _cols(
            "refund_id:int:refund id\norder_id:int:orders.order_id\n"
            + WHEN
            + """
amount:number:amount given back
reason:text:why
channel:text:dineIn, pickup, delivery
source:text:who took the order
"""
        ),
    ),
    "payments": (
        (
            "One row per payment by a guest (an order paid half cash, half card has two). What the "
            "restaurant paid its suppliers: stock_movements with reason = 'purchase', column value."
        ),
        _cols(
            "payment_id:int:payment id\norder_id:int:orders.order_id\n"
            + WHEN
            + """
method:text:cash, credit_card, meal_voucher, apple_pay, google_pay
amount:number:amount paid
channel:text:dineIn, pickup, delivery
"""
        ),
    ),
    "staff": (
        "Staff members.",
        _cols(
            """
staff_id:int:staff id
staff:text:name
role:text:waiter, cashier, manager, chef, courier
hourly_wage:number:wage per hour
is_active:bool:works here now
"""
        ),
    ),
    "dining_tables": (
        "The restaurant's tables.",
        _cols(
            """
table_id:int:table id
table_name:text:name, e.g. 'Hall 3'
area:text:Hall, Garden, Terrace
capacity:int:seats
status:text:free, occupied, reserved
"""
        ),
    ),
    "suppliers": (
        "Suppliers.",
        _cols(
            """
supplier:text:name
category:text:what they supply
lead_time_days:int:days from order to delivery
ingredients:int:ingredients they supply
"""
        ),
    ),
}

# Tables without a date: the period never filters them.
UNDATED = {"customers", "menu", "recipes", "ingredients", "staff", "dining_tables", "suppliers"}


# --------------------------------------------------------------------------- #
# Loading the tables
# --------------------------------------------------------------------------- #


class Data:
    """The analytic tables for one period (None, None = all time), built on first use."""

    def __init__(self, session: Session, start: date | None = None, end: date | None = None):
        self.session, self.start, self.end = session, start, end
        self._range = day_range(start, end) if start and end else None

    def table(self, name: str) -> list[dict[str, Any]]:
        if name not in TABLES:
            raise Invalid(f"Unknown table '{name}'. Tables: {', '.join(TABLES)}.")
        return getattr(self, name)

    def _dated(self, stmt, column):
        if self._range:
            stmt = stmt.where(column >= self._range[0], column < self._range[1])
        return stmt

    # ---- shared lookups

    @cached_property
    def _staff_names(self) -> dict[int, str]:
        return dict(self.session.exec(select(Staff.id, Staff.name)).all())

    @cached_property
    def _tables(self) -> dict[int, tuple[str, str]]:
        rows = self.session.exec(select(DiningTable.id, DiningTable.name, DiningTable.area)).all()
        return {i: (name, area) for i, name, area in rows}

    @cached_property
    def _menu(self) -> dict[int, dict[str, Any]]:
        rows = self.session.exec(
            select(
                MenuItem.id,
                MenuItem.name,
                Category.name,
                MenuItem.station,
                MenuItem.is_vegetarian,
            ).join(Category, Category.id == MenuItem.category_id)
        ).all()
        return {
            i: {"item": n, "category": c, "station": s, "is_vegetarian": bool(v)}
            for i, n, c, s, v in rows
        }

    @cached_property
    def _order_rows(self) -> list[Any]:
        stmt = (
            select(Order, User.name, User.type, User.district)
            .join(User, User.id == Order.user_id, isouter=True)
            .order_by(Order.opened_at)
        )
        return self.session.exec(self._dated(stmt, Order.opened_at)).all()

    @cached_property
    def _item_rows(self) -> list[Any]:
        stmt = select(
            OrderItem.id,
            OrderItem.order_id,
            OrderItem.menu_item_id,
            OrderItem.quantity,
            OrderItem.unit_price,
            OrderItem.unit_cost,
            OrderItem.modifiers,
            OrderItem.note,
            OrderItem.status,
            OrderItem.void_reason,
            OrderItem.ordered_at,
            OrderItem.ready_at,
            OrderItem.served_at,
        ).join(Order, Order.id == OrderItem.order_id)
        return self.session.exec(self._dated(stmt, Order.opened_at)).all()

    def _per_order(self, model, value) -> dict[int, list[Any]]:
        stmt = select(model.order_id, value).join(Order, Order.id == model.order_id)
        out: dict[int, list[Any]] = defaultdict(list)
        for order_id, v in self.session.exec(self._dated(stmt, Order.opened_at)).all():
            out[order_id].append(v)
        return out

    # ---- tables

    @cached_property
    def orders(self) -> list[dict[str, Any]]:
        items: dict[int, list[float]] = defaultdict(lambda: [0, 0.0, None])
        for r in self._item_rows:
            if _enum(r.status) != "active":
                continue
            agg = items[r.order_id]
            agg[0] += r.quantity
            agg[1] += r.quantity * float(r.unit_cost)
            wait = _minutes(r.ordered_at, r.ready_at)
            if wait is not None and (agg[2] is None or wait > agg[2]):
                agg[2] = wait
        methods = self._per_order(Payment, Payment.method)
        ratings = self._per_order(Review, Review.rating)
        refunds = self._per_order(Refund, Refund.amount)

        out = []
        for o, customer, customer_type, district in self._order_rows:
            table, area = self._tables.get(o.table_id, (None, None))
            units, cost, kitchen = items.get(o.id, (0, 0.0, None))
            paid_by = sorted({_enum(m) for m in methods.get(o.id, [])})
            delivery = _minutes(o.opened_at, o.delivered_at)
            total, commission = _money(o.total), _money(o.commission)
            out.append(
                {
                    "order_id": o.id,
                    **_when(o.opened_at),
                    "opened_at": _stamp(o.opened_at),
                    "closed_at": _stamp(o.closed_at),
                    "channel": _enum(o.channel),
                    "source": _enum(o.source),
                    "status": _enum(o.status),
                    "table_name": table,
                    "area": area,
                    "staff_id": o.staff_id,
                    "staff": self._staff_names.get(o.staff_id),
                    "courier": self._staff_names.get(o.courier_id),
                    "customer_id": o.user_id,
                    "customer": customer,
                    "customer_type": _enum(customer_type),
                    "district": district,
                    "guest_count": o.guest_count,
                    "items": units,
                    "subtotal": _money(o.subtotal),
                    "discount": _money(o.discount),
                    "discount_reason": o.discount_reason,
                    "total": total,
                    "tip": _money(o.tip),
                    "tax": _money(o.tax),
                    "delivery_fee": _money(o.delivery_fee),
                    "commission": commission,
                    "cost": round(cost, 2),
                    "profit": round(total - cost - commission, 2),
                    "payment_method": "split" if len(paid_by) > 1 else (paid_by or [None])[0],
                    "duration_minutes": _minutes(o.opened_at, o.closed_at),
                    "kitchen_minutes": kitchen,
                    "delivery_zone": o.delivery_zone,
                    "delivery_minutes": delivery,
                    "is_late": None if delivery is None else delivery > LATE_DELIVERY_MINUTES,
                    "rating": (ratings.get(o.id) or [None])[0],
                    "refunded": _money(sum(refunds.get(o.id, []))),
                }
            )
        return out

    @cached_property
    def order_items(self) -> list[dict[str, Any]]:
        orders = {o["order_id"]: o for o in self.orders}
        shared = ("date", "month", "week", "weekday", "hour", "daypart", "channel", "source")
        people = ("table_name", "area", "staff", "customer_id", "customer", "customer_type")
        out = []
        for r in self._item_rows:
            o = orders[r.order_id]
            m = self._menu[r.menu_item_id]
            status = _enum(r.status)
            price, cost = float(r.unit_price), float(r.unit_cost)
            if status != "active":
                kitchen = "void"
            elif r.served_at:
                kitchen = "served"
            else:
                kitchen = "ready" if r.ready_at else "preparing"
            out.append(
                {
                    "line_id": r.id,
                    "order_id": r.order_id,
                    **{k: o[k] for k in shared},
                    "order_status": o["status"],
                    **{k: o[k] for k in people},
                    "item_id": r.menu_item_id,
                    "item": m["item"],
                    "category": m["category"],
                    "station": m["station"],
                    "options": r.modifiers,
                    "note": r.note,
                    "quantity": r.quantity,
                    "unit_price": round(price, 2),
                    "line_total": round(price * r.quantity, 2),
                    "unit_cost": round(cost, 2),
                    "line_cost": round(cost * r.quantity, 2),
                    "line_profit": round((price - cost) * r.quantity, 2),
                    "status": status,
                    "void_reason": r.void_reason,
                    "prep_minutes": _minutes(r.ordered_at, r.ready_at),
                    "wait_minutes": _minutes(r.ready_at, r.served_at),
                    "kitchen_status": kitchen,
                    "is_vegetarian": m["is_vegetarian"],
                }
            )
        return out

    @cached_property
    def customers(self) -> list[dict[str, Any]]:
        """Lifetime figures: always from all orders, whatever the period."""
        paid = Order.status == OrderStatus.paid
        stats: dict[int, dict[str, Any]] = {}
        for user_id, orders, spent, first, last in self.session.exec(
            select(
                Order.user_id,
                func.count(),
                func.sum(Order.total),
                func.min(Order.opened_at),
                func.max(Order.opened_at),
            )
            .where(paid, Order.user_id.is_not(None))
            .group_by(Order.user_id)
        ).all():
            stats[user_id] = {
                "orders": orders,
                "spent": float(spent or 0),
                "first": to_local(first).date().isoformat(),
                "last": to_local(last).date().isoformat(),
                "channels": {},
            }
        for user_id, channel, n in self.session.exec(
            select(Order.user_id, Order.channel, func.count())
            .where(paid, Order.user_id.is_not(None))
            .group_by(Order.user_id, Order.channel)
        ).all():
            stats[user_id]["channels"][_enum(channel)] = n
        bought: dict[int, dict[str, int]] = defaultdict(dict)
        for user_id, item_id, quantity in self.session.exec(
            select(Order.user_id, OrderItem.menu_item_id, func.sum(OrderItem.quantity))
            .join(Order, Order.id == OrderItem.order_id)
            .where(paid, Order.user_id.is_not(None), OrderItem.status == OrderItemStatus.active)
            .group_by(Order.user_id, OrderItem.menu_item_id)
        ).all():
            bought[user_id][self._menu[item_id]["item"]] = int(quantity)

        t = today()
        out = []
        for u in self.session.exec(select(User).order_by(User.id)).all():
            s = stats.get(u.id)
            favourite = (
                max(bought[u.id].items(), key=lambda kv: kv[1]) if bought.get(u.id) else None
            )
            away = (t - date.fromisoformat(s["last"])).days if s else None
            joined = to_local(u.created_at).date()
            if _enum(u.type) == "guest":
                segment = "guest"
            elif not s:
                segment = "inactive"
            elif away >= SEGMENT_LAPSED_DAYS:
                segment = "lapsed"
            elif away >= SEGMENT_AT_RISK_DAYS:
                segment = "at_risk"
            elif (t - date.fromisoformat(s["first"])).days < SEGMENT_NEW_DAYS:
                segment = "new"
            elif s["orders"] >= SEGMENT_LOYAL_ORDERS:
                segment = "loyal"
            else:
                segment = "regular"
            out.append(
                {
                    "customer_id": u.id,
                    "customer": u.name,
                    "type": _enum(u.type),
                    "email": u.email,
                    "district": u.district,
                    "marketing_opt_in": bool(u.marketing_opt_in),
                    "joined": joined.isoformat(),
                    "orders": s["orders"] if s else 0,
                    "total_spent": round(s["spent"], 2) if s else 0.0,
                    "avg_ticket": round(s["spent"] / s["orders"], 2) if s else None,
                    "first_order": s["first"] if s else None,
                    "last_order": s["last"] if s else None,
                    "days_since_last_order": away,
                    "favourite_item": favourite[0] if favourite else None,
                    "favourite_item_quantity": favourite[1] if favourite else None,
                    "favourite_channel": (
                        max(s["channels"].items(), key=lambda kv: kv[1])[0] if s else None
                    ),
                    "segment": segment,
                }
            )
        return out

    @cached_property
    def recipes(self) -> list[dict[str, Any]]:
        rows = self.session.exec(
            select(
                MenuItem.id,
                Ingredient.id,
                Ingredient.name,
                RecipeItem.quantity,
                Ingredient.unit,
                Ingredient.unit_cost,
            )
            .join(RecipeItem, RecipeItem.menu_item_id == MenuItem.id)
            .join(Ingredient, Ingredient.id == RecipeItem.ingredient_id)
            .order_by(MenuItem.id)
        ).all()
        return [
            {
                "item_id": item_id,
                "item": self._menu[item_id]["item"],
                "category": self._menu[item_id]["category"],
                "ingredient_id": ingredient_id,
                "ingredient": ingredient,
                "quantity": float(qty),
                "unit": unit,
                "cost": round(float(qty) * float(cost), 2),
            }
            for item_id, ingredient_id, ingredient, qty, unit, cost in rows
        ]

    @cached_property
    def menu(self) -> list[dict[str, Any]]:
        costs: dict[str, float] = defaultdict(float)
        for r in self.recipes:
            costs[r["item"]] += r["cost"]
        out = []
        for item in self.session.exec(select(MenuItem).order_by(MenuItem.id)).all():
            price, cost = float(item.price), round(costs[item.name], 2)
            out.append(
                {
                    "item_id": item.id,
                    "item": item.name,
                    "category": self._menu[item.id]["category"],
                    "price": price,
                    "cost": cost,
                    "margin": round(price - cost, 2),
                    "margin_pct": round((price - cost) / price * 100, 1) if price else None,
                    "station": item.station,
                    "prep_minutes": item.prep_minutes,
                    "is_vegetarian": bool(item.is_vegetarian),
                    "allergens": item.allergens,
                    "is_active": bool(item.is_active),
                    "has_options": bool(item.modifier_groups),
                }
            )
        return out

    @cached_property
    def _supplier_names(self) -> dict[int, str]:
        return dict(self.session.exec(select(Supplier.id, Supplier.name)).all())

    @cached_property
    def ingredients(self) -> list[dict[str, Any]]:
        out = []
        for i in self.session.exec(select(Ingredient).order_by(Ingredient.name)).all():
            stock, cost = float(i.stock_qty), float(i.unit_cost)
            out.append(
                {
                    "ingredient_id": i.id,
                    "ingredient": i.name,
                    "unit": i.unit,
                    "stock_qty": stock,
                    "reorder_level": float(i.reorder_level),
                    "below_reorder": i.stock_qty < i.reorder_level,
                    "unit_cost": cost,
                    "stock_value": round(stock * cost, 2),
                    "supplier": self._supplier_names.get(i.supplier_id),
                }
            )
        return out

    @cached_property
    def stock_movements(self) -> list[dict[str, Any]]:
        stmt = (
            select(StockMovement, Ingredient.name, Ingredient.unit, Ingredient.supplier_id)
            .join(Ingredient, Ingredient.id == StockMovement.ingredient_id)
            .order_by(StockMovement.created_at)
        )
        out = []
        for m, ingredient, unit, supplier_id in self.session.exec(
            self._dated(stmt, StockMovement.created_at)
        ).all():
            qty, cost = float(m.change), float(m.unit_cost)
            out.append(
                {
                    "movement_id": m.id,
                    **_when(m.created_at),
                    "ingredient_id": m.ingredient_id,
                    "ingredient": ingredient,
                    "unit": unit,
                    "reason": _enum(m.reason),
                    "quantity": qty,
                    "unit_cost": cost,
                    "value": round(abs(qty) * cost, 2),
                    "supplier": self._supplier_names.get(supplier_id),
                    "note": m.note,
                }
            )
        return out

    @cached_property
    def shifts(self) -> list[dict[str, Any]]:
        stmt = (
            select(Shift, Staff.name, Staff.role)
            .join(Staff, Staff.id == Shift.staff_id)
            .order_by(Shift.clock_in)
        )
        now = local_now()
        out = []
        for s, name, role in self.session.exec(self._dated(stmt, Shift.clock_in)).all():
            end = to_local(s.clock_out) if s.clock_out else now
            hours = round(max((end - to_local(s.clock_in)).total_seconds(), 0) / 3600, 2)
            wage = float(s.hourly_wage)
            out.append(
                {
                    "shift_id": s.id,
                    **_when(s.clock_in),
                    "staff_id": s.staff_id,
                    "staff": name,
                    "role": _enum(role),
                    "clock_in": _stamp(s.clock_in),
                    "clock_out": _stamp(s.clock_out),
                    "hours": hours,
                    "hourly_wage": wage,
                    "labor_cost": round(hours * wage, 2),
                }
            )
        return out

    @cached_property
    def reservations(self) -> list[dict[str, Any]]:
        stmt = select(Reservation).order_by(Reservation.reserved_for)
        out = []
        for r in self.session.exec(self._dated(stmt, Reservation.reserved_for)).all():
            table, area = self._tables.get(r.table_id, (None, None))
            lead = _minutes(r.created_at, r.reserved_for)
            out.append(
                {
                    "reservation_id": r.id,
                    **_when(r.reserved_for),
                    "reserved_for": _stamp(r.reserved_for),
                    "table_name": table,
                    "area": area,
                    "guest_name": r.guest_name,
                    "party_size": r.party_size,
                    "status": _enum(r.status),
                    "source": r.source,
                    "lead_hours": None if lead is None else round(lead / 60, 1),
                    "order_id": r.order_id,
                }
            )
        return out

    @cached_property
    def reviews(self) -> list[dict[str, Any]]:
        courier = aliased(Staff)
        stmt = (
            select(Review, Order, courier.name)
            .join(Order, Order.id == Review.order_id)
            .join(courier, courier.id == Order.courier_id, isouter=True)
            .order_by(Review.created_at)
        )
        out = []
        for r, o, courier_name in self.session.exec(self._dated(stmt, Review.created_at)).all():
            delivery = _minutes(o.opened_at, o.delivered_at)
            out.append(
                {
                    "review_id": r.id,
                    "order_id": r.order_id,
                    **_when(r.created_at),
                    "rating": r.rating,
                    "comment": r.comment,
                    "channel": _enum(o.channel),
                    "source": _enum(o.source),
                    "staff": self._staff_names.get(o.staff_id),
                    "courier": courier_name,
                    "delivery_zone": o.delivery_zone,
                    "delivery_minutes": delivery,
                    "is_late": None if delivery is None else delivery > LATE_DELIVERY_MINUTES,
                    "order_total": _money(o.total),
                }
            )
        return out

    @cached_property
    def expenses(self) -> list[dict[str, Any]]:
        stmt = select(Expense).order_by(Expense.day)
        if self.start and self.end:
            stmt = stmt.where(Expense.day >= self.start, Expense.day <= self.end)
        out = []
        for e in self.session.exec(stmt).all():
            iso = e.day.isocalendar()
            out.append(
                {
                    "expense_id": e.id,
                    "date": e.day.isoformat(),
                    "month": f"{e.day.year}-{e.day.month:02d}",
                    "week": f"{iso.year}-W{iso.week:02d}",
                    "weekday": WEEKDAYS[e.day.weekday()],
                    "category": _enum(e.category),
                    "amount": _money(e.amount),
                    "note": e.note,
                }
            )
        return out

    @cached_property
    def refunds(self) -> list[dict[str, Any]]:
        stmt = (
            select(Refund, Order.channel, Order.source)
            .join(Order, Order.id == Refund.order_id)
            .order_by(Refund.created_at)
        )
        return [
            {
                "refund_id": r.id,
                "order_id": r.order_id,
                **_when(r.created_at),
                "amount": _money(r.amount),
                "reason": r.reason,
                "channel": _enum(channel),
                "source": _enum(source),
            }
            for r, channel, source in self.session.exec(self._dated(stmt, Refund.created_at)).all()
        ]

    @cached_property
    def payments(self) -> list[dict[str, Any]]:
        stmt = (
            select(Payment, Order.channel)
            .join(Order, Order.id == Payment.order_id)
            .order_by(Payment.paid_at)
        )
        return [
            {
                "payment_id": p.id,
                "order_id": p.order_id,
                **_when(p.paid_at),
                "method": _enum(p.method),
                "amount": _money(p.amount),
                "channel": _enum(channel),
            }
            for p, channel in self.session.exec(self._dated(stmt, Payment.paid_at)).all()
        ]

    @cached_property
    def staff(self) -> list[dict[str, Any]]:
        return [
            {
                "staff_id": s.id,
                "staff": s.name,
                "role": _enum(s.role),
                "hourly_wage": float(s.hourly_wage),
                "is_active": bool(s.is_active),
            }
            for s in self.session.exec(select(Staff).order_by(Staff.id)).all()
        ]

    @cached_property
    def dining_tables(self) -> list[dict[str, Any]]:
        return [
            {
                "table_id": t.id,
                "table_name": t.name,
                "area": t.area,
                "capacity": t.capacity,
                "status": _enum(t.status),
            }
            for t in self.session.exec(select(DiningTable).order_by(DiningTable.id)).all()
        ]

    @cached_property
    def suppliers(self) -> list[dict[str, Any]]:
        counts: dict[str, int] = defaultdict(int)
        for i in self.ingredients:
            counts[i["supplier"]] += 1
        return [
            {
                "supplier": s.name,
                "category": s.category,
                "lead_time_days": s.lead_time_days,
                "ingredients": counts[s.name],
            }
            for s in self.session.exec(select(Supplier).order_by(Supplier.name)).all()
        ]


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #

Rows = list[dict[str, Any]]


@dataclass(frozen=True)
class Metric:
    description: str
    fn: Callable[[Rows], float | int | None]
    digits: int = 2


def _sum(column: str) -> Callable[[Rows], float]:
    return lambda rows: sum(r[column] or 0 for r in rows)


def _values(rows: Rows, column: str) -> list[float]:
    return [r[column] for r in rows if r[column] is not None]


def _avg(column: str) -> Callable[[Rows], float | None]:
    def fn(rows: Rows) -> float | None:
        values = _values(rows, column)
        return sum(values) / len(values) if values else None

    return fn


def _stat(column: str, how: Callable[[list[float]], float]) -> Callable[[Rows], float | None]:
    def fn(rows: Rows) -> float | None:
        values = _values(rows, column)
        return how(values) if values else None

    return fn


def _ratio(
    top: Callable[[Rows], float], bottom: Callable[[Rows], float], scale: float = 1
) -> Callable[[Rows], float | None]:
    def fn(rows: Rows) -> float | None:
        below = bottom(rows)
        return top(rows) / below * scale if below else None

    return fn


def _count_where(test: Callable[[dict[str, Any]], bool]) -> Callable[[Rows], int]:
    return lambda rows: sum(1 for r in rows if test(r))


def _distinct(column: str) -> Callable[[Rows], int]:
    return lambda rows: len({r[column] for r in rows if r[column] is not None})


def _weighted_avg(column: str, weight: str) -> Callable[[Rows], float | None]:
    def fn(rows: Rows) -> float | None:
        pairs = [(r[column], r[weight]) for r in rows if r[column] is not None]
        total = sum(w for _, w in pairs)
        return sum(v * w for v, w in pairs) / total if total else None

    return fn


_revenue, _cost = _sum("total"), _sum("cost")


def _guest_revenue(rows: Rows) -> float:
    return sum(r["total"] for r in rows if r["guest_count"])


_rated = _count_where(lambda r: r["rating"] is not None)
_delivered = _count_where(lambda r: r["delivery_minutes"] is not None)

METRICS: dict[str, dict[str, Metric]] = {
    "orders": {
        "orders": Metric("number of orders", len, 0),
        "revenue": Metric("sum of order totals (after discounts, VAT included)", _revenue),
        "gross_sales": Metric("sum before discounts", _sum("subtotal")),
        "discounts": Metric("discount amount given", _sum("discount")),
        "discounted_orders": Metric("orders with a discount", _count_where(lambda r: r["discount"] > 0), 0),
        "avg_ticket": Metric("revenue / orders", _ratio(_revenue, len)),
        "median_ticket": Metric("median order total", _stat("total", median)),
        "min_ticket": Metric("smallest order total", _stat("total", min)),
        "max_ticket": Metric("largest order total", _stat("total", max)),
        "guests": Metric("covers at dine-in tables", _sum("guest_count"), 0),
        "revenue_per_guest": Metric("dine-in revenue / covers", _ratio(_guest_revenue, _sum("guest_count"))),
        "items": Metric("units sold", _sum("items"), 0),
        "items_per_order": Metric("units / orders", _ratio(_sum("items"), len)),
        "tips": Metric("tips", _sum("tip")),
        "tip_pct": Metric("tips / revenue x 100", _ratio(_sum("tip"), _revenue, 100), 1),
        "tax": Metric("VAT contained in revenue", _sum("tax")),
        "revenue_ex_tax": Metric("revenue - VAT", lambda rows: _revenue(rows) - _sum("tax")(rows)),
        "delivery_fees": Metric("delivery fees charged", _sum("delivery_fee")),
        "commission": Metric("kept by marketplaces", _sum("commission")),
        "commission_pct": Metric("commission / revenue x 100", _ratio(_sum("commission"), _revenue, 100), 1),
        "cost": Metric("ingredient cost of what was sold (COGS)", _cost),
        "food_cost_pct": Metric("cost / revenue x 100", _ratio(_cost, _revenue, 100), 1),
        "gross_profit": Metric("revenue - cost", lambda rows: _revenue(rows) - _cost(rows)),
        "profit": Metric("revenue - cost - commission", _sum("profit")),
        "margin_pct": Metric("profit / revenue x 100", _ratio(_sum("profit"), _revenue, 100), 1),
        "customers": Metric("distinct customers", _distinct("customer_id"), 0),
        "avg_duration_minutes": Metric("opened to closed, average", _avg("duration_minutes"), 1),
        "avg_kitchen_minutes": Metric("longest line wait per order, average", _avg("kitchen_minutes"), 1),
        "avg_delivery_minutes": Metric("opened to delivered, average", _avg("delivery_minutes"), 1),
        "max_delivery_minutes": Metric("slowest delivery", _stat("delivery_minutes", max), 1),
        "late_deliveries": Metric("deliveries over 50 minutes", _count_where(lambda r: bool(r["is_late"])), 0),
        "late_delivery_pct": Metric(
            "late deliveries / deliveries x 100",
            _ratio(_count_where(lambda r: bool(r["is_late"])), _delivered, 100),
            1,
        ),
        "avg_rating": Metric("average guest rating (1-5)", _avg("rating")),
        "reviews": Metric("orders that were rated", _rated, 0),
        "refunds": Metric("money given back after payment", _sum("refunded")),
        "refunded_orders": Metric("orders with a refund", _count_where(lambda r: r["refunded"] > 0), 0),
    },
    "order_items": {
        "quantity": Metric("units", _sum("quantity"), 0),
        "revenue": Metric("quantity x unit price (before order discounts)", _sum("line_total")),
        "cost": Metric("ingredient cost", _sum("line_cost")),
        "profit": Metric("revenue - cost", _sum("line_profit")),
        "margin_pct": Metric("profit / revenue x 100", _ratio(_sum("line_profit"), _sum("line_total"), 100), 1),
        "food_cost_pct": Metric("cost / revenue x 100", _ratio(_sum("line_cost"), _sum("line_total"), 100), 1),
        "avg_price": Metric("revenue / quantity", _ratio(_sum("line_total"), _sum("quantity"))),
        "orders": Metric("orders containing these lines", _distinct("order_id"), 0),
        "customers": Metric("distinct customers", _distinct("customer_id"), 0),
        "lines": Metric("order lines", len, 0),
        "avg_prep_minutes": Metric("ordered to ready, average", _avg("prep_minutes"), 1),
        "max_prep_minutes": Metric("slowest line", _stat("prep_minutes", max), 1),
        "avg_wait_minutes": Metric("ready to served, average", _avg("wait_minutes"), 1),
    },
    "stock_movements": {
        "movements": Metric("ledger rows", len, 0),
        "quantity": Metric("net change (in minus out)", _sum("quantity"), 3),
        "quantity_in": Metric("stock in", lambda rows: sum(r["quantity"] for r in rows if r["quantity"] > 0), 3),
        "quantity_out": Metric("stock out", lambda rows: -sum(r["quantity"] for r in rows if r["quantity"] < 0), 3),
        "value": Metric("absolute quantity x unit cost", _sum("value")),
        "avg_unit_cost": Metric("average price per unit, weighted", _ratio(_sum("value"), lambda rows: sum(abs(r["quantity"]) for r in rows))),
    },
    "shifts": {
        "shifts": Metric("shifts worked", len, 0),
        "hours": Metric("hours worked", _sum("hours"), 1),
        "labor_cost": Metric("hours x wage", _sum("labor_cost")),
        "avg_hourly_wage": Metric("labor cost / hours", _ratio(_sum("labor_cost"), _sum("hours"))),
        "staff": Metric("distinct staff members", _distinct("staff"), 0),
    },
    "reservations": {
        "reservations": Metric("bookings", len, 0),
        "guests": Metric("sum of party sizes", _sum("party_size"), 0),
        "avg_party_size": Metric("average party size", _avg("party_size"), 1),
        "no_shows": Metric("bookings that never arrived", _count_where(lambda r: r["status"] == "no_show"), 0),
        "no_show_pct": Metric("no-shows / bookings x 100", _ratio(_count_where(lambda r: r["status"] == "no_show"), len, 100), 1),
        "cancelled": Metric("cancelled bookings", _count_where(lambda r: r["status"] == "cancelled"), 0),
        "cancelled_pct": Metric("cancelled / bookings x 100", _ratio(_count_where(lambda r: r["status"] == "cancelled"), len, 100), 1),
        "avg_lead_hours": Metric("hours booked ahead, average", _avg("lead_hours"), 1),
    },
    "reviews": {
        "reviews": Metric("ratings", len, 0),
        "avg_rating": Metric("average rating (1-5)", _avg("rating")),
        "low_ratings": Metric("ratings of 1 or 2", _count_where(lambda r: r["rating"] <= 2), 0),
        "low_rating_pct": Metric("ratings of 1 or 2, share x 100", _ratio(_count_where(lambda r: r["rating"] <= 2), len, 100), 1),
        "five_star_pct": Metric("ratings of 5, share x 100", _ratio(_count_where(lambda r: r["rating"] == 5), len, 100), 1),
    },
    "expenses": {
        "amount": Metric("sum of expenses", _sum("amount")),
        "entries": Metric("expense entries", len, 0),
        "avg_amount": Metric("average entry", _avg("amount")),
    },
    "refunds": {
        "refunds": Metric("number of refunds", len, 0),
        "amount": Metric("money given back", _sum("amount")),
        "avg_amount": Metric("average refund", _avg("amount")),
    },
    "payments": {
        "payments": Metric("number of payments", len, 0),
        "amount": Metric("money received", _sum("amount")),
        "avg_amount": Metric("average payment", _avg("amount")),
    },
    "customers": {
        "customers": Metric("number of customers", len, 0),
        "orders": Metric("their paid orders", _sum("orders"), 0),
        "total_spent": Metric("their lifetime spend", _sum("total_spent")),
        "avg_spent": Metric("lifetime spend per customer", _avg("total_spent")),
        "avg_orders": Metric("orders per customer", _avg("orders"), 1),
        "avg_ticket": Metric("spend / orders", _ratio(_sum("total_spent"), _sum("orders"))),
        "avg_days_since_last_order": Metric("average days since the last order", _avg("days_since_last_order"), 1),
    },
    "menu": {
        "items": Metric("menu items", len, 0),
        "avg_price": Metric("average price", _avg("price")),
        "avg_cost": Metric("average ingredient cost", _avg("cost")),
        "avg_margin_pct": Metric("average margin %", _avg("margin_pct"), 1),
    },
    "ingredients": {
        "ingredients": Metric("ingredients", len, 0),
        "stock_value": Metric("value of stock on hand", _sum("stock_value")),
        "below_reorder": Metric("ingredients below their reorder level", _count_where(lambda r: r["below_reorder"]), 0),
    },
}  # fmt: skip

# Rows a dataset counts unless the caller filters that column themself: sales mean paid
# orders and lines that were not voided.
DEFAULT_FILTERS: dict[str, dict[str, str]] = {
    "orders": {"status": "paid"},
    "order_items": {"order_status": "paid", "status": "active"},
}
_TIME_ORDER = {"date", "month", "week", "hour"}
MAX_GROUP_BY = 3
MAX_ROWS = 1000


# What each table calls the thing it is about: the `name` a query asks it for.
NAME_COLUMN = {
    "customers": "customer",
    "menu": "item",
    "order_items": "item",
    "ingredients": "ingredient",
    "staff": "staff",
    "dining_tables": "table_name",
    "suppliers": "supplier",
    "reservations": "guest_name",
}
# Column names models expect, and what they are called here, in order of preference.
_SYNONYMS = {
    "item": ("menu_item", "menu_item_name", "item_name", "product", "product_name", "dish"),
    "item_id": ("menu_item_id", "menu_id", "product_id", "dish_id"),
    "ingredient": ("ingredient_name",),
    "customer": ("customer_name", "guest", "client"),
    "customer_id": ("user_id", "client_id"),
    "staff": ("staff_name", "waiter", "waiter_name", "server", "employee", "employee_name"),
    "courier": ("courier_name", "driver"),
    "supplier": ("supplier_name",),
    "table_name": ("table", "dining_table"),
    "category": ("category_name", "menu_category", "item_category"),
    "options": ("modifiers", "modifier"),
    "total": ("total_amount", "order_total", "grand_total", "revenue", "amount", "total_price"),
    "line_total": ("total", "total_price", "revenue", "subtotal", "amount", "line_amount"),
    "line_profit": ("profit",),
    "line_cost": ("cost",),
    "unit_price": ("price", "item_price"),
    "price": ("unit_price", "sale_price"),
    "total_spent": ("spent", "total_spend", "revenue", "lifetime_value", "total_revenue"),
    "orders": ("order_count", "total_orders", "orders_count"),
    "quantity": ("qty", "amount", "units", "count"),
    "stock_qty": ("stock", "quantity", "current_stock", "stock_quantity", "qty", "on_hand"),
    "reorder_level": ("reorder_point", "min_stock", "minimum_stock"),
    "unit_cost": ("cost", "price", "cost_per_unit", "unit_price"),
    "party_size": ("guests", "guest_count", "people"),
    "guest_count": ("guests", "covers", "party_size"),
    "opened_at": ("created_at", "ordered_at", "order_time", "timestamp"),
    "date": ("order_date", "day", "created_at", "datetime", "reservation_date"),
    "void_reason": ("reason",),
    "hours": ("hours_worked",),
    "method": ("payment_method",),
    "payment_method": ("method", "payment_type"),
    "rating": ("score", "stars"),
    "hourly_wage": ("wage", "hourly_rate", "salary"),
    "labor_cost": ("wages", "cost"),
}


def column_for(table: str, name: str) -> str | None:
    """The column of `table` that a wrong name means, or None if that would be a guess."""
    columns = [c.name for c in TABLES[table][1]]
    low = name.lower()
    if low in columns:
        return low
    if low == "name":
        return NAME_COLUMN.get(table)
    if low == "id":
        return columns[0] if columns[0].endswith("_id") else None
    for column, others in _SYNONYMS.items():
        if low in others and column in columns:
            return column
    if low.endswith("_id"):  # never an id for a name, nor one id for another
        return None
    near = get_close_matches(low, [c for c in columns if not c.endswith("_id")], n=2, cutoff=0.8)
    return near[0] if len(near) == 1 else None


def tables_with(name: str) -> list[str]:
    """Tables that have a column of this name (or of a name it stands for)."""
    low = name.lower()
    exact = [t for t, (_, cols) in TABLES.items() if any(c.name == low for c in cols)]
    if exact or low in ("id", "name"):
        return exact
    wanted = next((c for c, others in _SYNONYMS.items() if low in others), None)
    return tables_with(wanted) if wanted else []


TABLE_ALIASES = {"sales": "orders", "sold_items": "order_items"}  # the SQL views
# Table names models expect, and the table that holds the data here.
_TABLE_SYNONYMS = {
    "menu": ("menu_items", "menu_item", "items", "products", "dishes"),
    "order_items": ("order_lines", "order_item", "order_details", "orderitems"),
    "orders": ("order",),
    "recipes": ("recipe_items", "recipe", "recipe_ingredients", "menu_item_ingredients"),
    "ingredients": ("inventory", "stock", "ingredient"),
    "customers": ("users", "customer", "guests"),
    "staff": ("employees", "waiters", "staff_members"),
    "dining_tables": ("tables", "restaurant_tables", "dining_table"),
    "reservations": ("bookings", "reservation"),
    "reviews": ("ratings", "feedback"),
    "shifts": ("shift", "work_shifts"),
    "stock_movements": ("inventory_movements", "stock_movement", "movements"),
    "payments": ("payment",),
    "expenses": ("expense", "costs"),
    "refunds": ("refund",),
    "suppliers": ("supplier", "vendors"),
}


def table_for(name: str) -> str | None:
    """The table a name stands for, in any case: 'Orders', 'menu_items', 'sales'."""
    low = name.strip().lower()
    if low in TABLES:
        return low
    if low in TABLE_ALIASES:
        return TABLE_ALIASES[low]
    return next((t for t, others in _TABLE_SYNONYMS.items() if low in others), None)


def describe(table: str | None = None) -> dict[str, Any]:
    """The data dictionary: tables, their columns and (for analyze) their metrics."""
    if table is not None:
        table = table_for(table) or table
    if table is not None and table not in TABLES:
        raise Invalid(f"Unknown table '{table}'. Tables: {', '.join(TABLES)}.")
    names = [table] if table else list(TABLES)
    out = {}
    for name in names:
        text, columns = TABLES[name]
        entry: dict[str, Any] = {"description": text}
        if table:
            entry["columns"] = {c.name: f"{c.kind}: {c.description}" for c in columns}
        else:
            entry["columns"] = ", ".join(c.name for c in columns)
        if name in METRICS:
            metrics = METRICS[name]
            entry["metrics"] = (
                {k: m.description for k, m in metrics.items()} if table else ", ".join(metrics)
            )
        if name in DEFAULT_FILTERS:
            entry["analyze_counts_only"] = DEFAULT_FILTERS[name]
        out[name] = entry
    return out


# --------------------------------------------------------------------------- #
# The engine
# --------------------------------------------------------------------------- #


def _key(value: Any) -> str:
    return normalize(str(value)).strip()


LIST_COLUMNS = {"options", "allergens"}  # comma-separated lists


def _parts(value: Any) -> set[str]:
    return {_key(part) for part in str(value or "").split(",") if part.strip()}


def _suggest(kind: str, value: str, valid: Iterable[str]) -> Invalid:
    valid = list(valid)
    near = [v for v in valid if _key(value) in _key(v) or _key(v) in _key(value)]
    near += [v for v in get_close_matches(value, valid, n=3, cutoff=0.7) if v not in near]
    hint = f" Did you mean {', '.join(near)}?" if near and len(near) <= 5 else ""
    return Invalid(f"Unknown {kind} '{value}'.{hint} Valid: {', '.join(valid)}.")


def _bound(column: Column, value: Any) -> Any:
    """A min or max as the column's own type: '18' for an hour is 18."""
    if value is None:
        return None
    if column.kind == "text":
        return str(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        raise Invalid(f"Filter on '{column.name}' needs a number, got {value!r}.") from None


# Shares of these mean nothing: an average of one group is not a part of the whole ("dine-in
# is 115.9% of the average ticket").
_NO_SHARE = ("avg_", "median_", "min_", "max_", "revenue_per_", "items_per_")


def _matcher(column: Column, wanted: Any, rows: Rows, strict: bool = True) -> Callable[[Any], bool]:
    """How one filter value selects rows; text is matched by name, loosely ('adana' finds
    'Adana Kebab'), and a value that matches nothing is an error that lists what exists."""
    if isinstance(wanted, dict):
        unknown = set(wanted) - {"min", "max", "above", "below", "not"}
        if unknown:
            raise Invalid(
                f"Filter on '{column.name}': unknown key {sorted(unknown)}. Use a value, a list "
                "of values, {'min': x, 'max': y} (x and y included), {'above': x, 'below': y} "
                "(not included) or {'not': value}."
            )
        tests = []
        if "not" in wanted:
            inner = _matcher(column, wanted["not"], rows, strict=False)
            tests.append(lambda v: not inner(v))
        low, high, above, below = (
            _bound(column, wanted.get(end)) for end in ("min", "max", "above", "below")
        )
        floor = max((b for b in (low, above) if b is not None), default=None)
        ceiling = min((b for b in (high, below) if b is not None), default=None)
        if floor is not None and ceiling is not None and floor > ceiling:
            raise Invalid(
                f"Filter on '{column.name}': {floor} is above {ceiling}, so no row can match."
            )
        if floor is not None or ceiling is not None:
            tests.append(
                lambda v: (
                    v is not None
                    and (low is None or v >= low)
                    and (high is None or v <= high)
                    and (above is None or v > above)
                    and (below is None or v < below)
                )
            )
        return lambda v: all(t(v) for t in tests)

    values = wanted if isinstance(wanted, list) else [wanted]
    if not values:
        raise Invalid(f"Filter on '{column.name}' is an empty list. Leave the filter out for all.")
    if None in values:  # rows without a value: {'delivery_zone': null}
        if strict and rows and all(r[column.name] is not None for r in rows):
            raise Invalid(f"Every row has a {column.name}. Leave the filter out for all rows.")
        rest = [v for v in values if v is not None]
        inner = _matcher(column, rest, rows, strict) if rest else lambda v: False
        return lambda v: v is None or inner(v)
    if column.kind == "bool":
        unclear = [v for v in values if _key(v) not in ("true", "false", "1", "0", "yes", "no")]
        if unclear:
            raise Invalid(f"Filter on '{column.name}' is true or false, got {unclear[0]!r}.")
        truth = {_key(v) in ("true", "1", "yes") if not isinstance(v, bool) else v for v in values}
        return lambda v: bool(v) in truth
    if column.kind in ("int", "number"):
        try:
            numbers = {float(v) for v in values}
        except (TypeError, ValueError):
            raise Invalid(f"Filter on '{column.name}' needs a number, got {values!r}.") from None
        return lambda v: v is not None and float(v) in numbers

    if column.name in LIST_COLUMNS:  # 'Spicy, 1.5 Portion': a value selects rows that list it
        wanted = {_key(v) for v in values}
        listed = {part for r in rows for part in _parts(r[column.name])}
        unknown = sorted(wanted - listed)
        if unknown and strict:
            raise Invalid(
                f"No rows list '{unknown[0]}' in {column.name} in this period. Values present: "
                f"{', '.join(sorted(listed)) or 'none'}."
            )
        return lambda v: not wanted.isdisjoint(_parts(v))

    existing = {_key(r[column.name]): r[column.name] for r in rows if r[column.name] is not None}
    chosen: set[str] = set()
    for value in values:
        key = _key(value)
        if key in existing:
            chosen.add(key)
            continue
        # A part of the name ('1.5 Portion' in 'Spicy, 1.5 Portion'), else word by word
        # ('adana' finds 'Adana Kebab'). Never words alone that name nothing ('portion').
        loose = [k for k in existing if key and key in k]
        if not loose and query_words(str(value)):
            loose = [k for k, original in existing.items() if names(str(value), str(original))]
        if not loose and not strict:
            continue
        if not loose:
            sample = sorted(str(v) for v in existing.values())
            shown = ", ".join(sample[:40]) + (
                f" ... ({len(sample)} values)" if len(sample) > 40 else ""
            )
            raise Invalid(
                f"No rows have {column.name} = '{value}' in this period. Values present: "
                f"{shown or 'none'}. If '{value}' is right, there is no data for it here."
            )
        chosen.update(loose)
    return lambda v: v is not None and _key(v) in chosen


def _round(value: float | None, digits: int) -> float | int | None:
    if value is None:
        return None
    return round(value) if digits == 0 else round(value, digits)


_BOUND_WORDS = {
    "min": "min",
    "minimum": "min",
    "from": "min",
    "gte": "min",
    "max": "max",
    "maximum": "max",
    "lte": "max",
    "above": "above",
    "over": "above",
    "gt": "above",
    "below": "below",
    "under": "below",
    "lt": "below",
}


def _bounds_in_names(
    dataset: str, filters: dict[str, Any], columns: dict[str, Column]
) -> dict[str, Any]:
    """{'min_total': 5000} and {'total_above': 5000} as {'total': {'min': 5000}} and
    {'total': {'above': 5000}}. Refused as unknown columns, a model sent them four times
    over and gave up."""
    out: dict[str, Any] = {}
    for name, value in filters.items():
        words = name.lower().split("_")
        bound = None
        if name not in columns and len(words) > 1 and not isinstance(value, dict | list | bool):
            if words[0] in _BOUND_WORDS:
                bound, rest = _BOUND_WORDS[words[0]], "_".join(words[1:])
            elif words[-1] in _BOUND_WORDS:
                bound, rest = _BOUND_WORDS[words[-1]], "_".join(words[:-1])
        column = bound and (rest if rest in columns else column_for(dataset, rest))
        if column and columns[column].kind != "text":
            out[column] = {**(out.get(column) or {}), bound: value}
        else:
            out[name] = value
    return out


def _excludes(condition: Any) -> bool:
    return isinstance(condition, dict) and isinstance(condition.get("not"), str)


def aggregate(
    data: Data,
    dataset: str,
    metrics: list[str],
    group_by: list[str] | None = None,
    filters: dict[str, Any] | None = None,
    sort_by: str | None = None,
    order: str | None = None,
    limit: int = 100,
    strict: bool = True,
) -> dict[str, Any]:
    """Metrics of one dataset, grouped and filtered. Totals cover every filtered row,
    also those cut off by `limit`. A metric named '<metric>_share_pct' is the group's share
    of the total of <metric>."""
    dataset = table_for(dataset) or dataset
    if dataset in TABLES and dataset not in METRICS:
        raise Invalid(
            f"'{dataset}' has no metrics: read it with query_data, e.g. SELECT * FROM {dataset}. "
            f"Columns: {', '.join(c.name for c in TABLES[dataset][1])}."
        )
    if dataset not in METRICS:
        raise _suggest("dataset", dataset, METRICS)
    columns = {c.name: c for c in TABLES[dataset][1]}
    available = METRICS[dataset]
    counted = {"order_items": "orders", "expenses": "entries"}.get(dataset) or next(iter(available))
    metrics = [counted if m == "count" and m not in available else m for m in metrics]
    group_by, metrics = list(dict.fromkeys(group_by or [])), list(dict.fromkeys(metrics))
    filters = _bounds_in_names(dataset, dict(filters or {}), columns)

    if not metrics:
        raise Invalid(f"Pass at least one metric. Metrics of {dataset}: {', '.join(available)}.")
    if len(group_by) > MAX_GROUP_BY:
        raise Invalid(f"At most {MAX_GROUP_BY} group_by columns.")
    shares = {}
    for name in metrics:
        base = name.removesuffix("_share_pct")
        if base not in available:
            error = _suggest(f"metric for {dataset}", name, available)
            meant = column_for(dataset, name)
            if meant:
                raise Invalid(
                    f"{error.message} '{meant}' is a column, not a metric: put it in group_by "
                    "to break a metric down by it. To list rows, use query_data, e.g. "
                    f"SELECT {meant} FROM {dataset}."
                )
            if dataset == "orders" and re.search(r"without|(?:^|_)no_|with_|contain", name):
                raise Invalid(
                    f"{error.message} What an order contains is in order_items. Orders with "
                    "no line of a category or item: dataset='order_items', metrics=['orders'], "
                    "filters={'category': {'not': 'Beverages'}} and read orders_without."
                )
            raise error
        if name != base:
            if base.startswith(_NO_SHARE) or base.endswith("_pct"):
                raise Invalid(f"'{name}': {base} is an average, it has no shares. Use {base}.")
            shares[name] = base
    for name in [*group_by, *filters]:
        if name in ("not", "min", "max", "above", "below") and name not in columns:
            raise Invalid(
                f"'{name}' is not a column: it goes inside the value of the column it is "
                f"about, e.g. filters={{'category': {{'{name}': ...}}}}."
            )
        if name not in columns:
            error = _suggest(f"column of {dataset}", name, columns)
            others = [t for t in tables_with(name) if t != dataset]
            if others and not column_for(dataset, name):
                own = [t for t in others if t in METRICS]
                if "stock_movements" in own:  # what was bought, not what is on the shelf
                    own = ["stock_movements"]
                use = f"dataset='{own[0]}' if the question is about that, or " if own else ""
                raise Invalid(
                    f"{error.message} That is a column of {', '.join(others)}: {use}join it to "
                    f"{dataset} with query_data (describe_data shows the columns)."
                )
            if meant := column_for(dataset, name):
                raise Invalid(
                    f"Unknown column of {dataset} '{name}'. Did you mean {meant}? "
                    f"{dataset} calls it '{meant}': send that."
                )
            if dataset == "orders":
                # filters={'has_beverage': false} for "orders with no beverage in them"
                raise Invalid(
                    f"{error.message} What an order contains is in order_items. Orders with "
                    "no line of a category or item: dataset='order_items', metrics=['orders'], "
                    "filters={'category': {'not': 'Beverages'}} and read orders_without."
                )
            raise error

    everything = rows = data.table(dataset)
    applied = dict(filters)
    for column, value in DEFAULT_FILTERS.get(dataset, {}).items():
        applied.setdefault(column, value)
    for column, wanted in applied.items():
        # Only a value the caller wrote can be a mistake worth an error, and only against
        # the whole table: a quiet day, or an earlier filter, is an empty answer instead.
        checked = strict and column in filters and bool(everything)
        test = _matcher(columns[column], wanted, everything, checked)
        rows = [r for r in rows if test(r[column])]

    def measure(group: Rows) -> dict[str, Any]:
        out = {}
        for name in metrics:
            metric = available[shares.get(name, name)]
            out[name] = metric.fn(group)
        return out

    # One group per person, not per name: of 400 demo customers 57 share a name with
    # another, and "Jennifer Lee" led the best customers as the sum of two people.
    keys = list(group_by)
    if "customer" in keys and "customer_id" in columns and "customer_id" not in keys:
        keys.insert(keys.index("customer") + 1, "customer_id")

    totals = measure(rows)
    groups: dict[tuple, Rows] = defaultdict(list)
    for r in rows:
        groups[tuple(r[g] for g in keys)].append(r)

    result = []
    for key, group in groups.items():
        values = measure(group)
        for name in shares:
            whole = totals[name]
            values[name] = (
                values[name] / whole * 100 if whole and values[name] is not None else None
            )
        result.append({**dict(zip(keys, key, strict=True)), **values})
    for name in shares:
        totals[name] = 100.0 if totals[name] else None

    sort_by = sort_by or (group_by[0] if group_by and group_by[0] in _TIME_ORDER else None)
    if sort_by is None and group_by and group_by[0] == "weekday":
        result.sort(key=lambda r: WEEKDAYS.index(r["weekday"]))
        if order == "desc":
            result.reverse()
    else:
        sort_by = sort_by or metrics[0]
        if sort_by not in group_by and sort_by not in metrics:
            raise Invalid(
                f"sort_by must be one of the group_by columns or metrics you asked for: "
                f"{', '.join([*group_by, *metrics])}."
            )
        descending = (order or ("asc" if sort_by in group_by else "desc")) == "desc"
        present = [r for r in result if r[sort_by] is not None]
        missing = [r for r in result if r[sort_by] is None]
        present.sort(
            key=lambda r: (r[sort_by], *map(str, (r[g] for g in group_by))), reverse=descending
        )
        result = present + missing

    digits = {name: available[shares.get(name, name)].digits for name in metrics}
    digits.update(dict.fromkeys(shares, 1))
    limit = max(1, min(limit, MAX_ROWS))
    shown = [
        {k: (_round(v, digits[k]) if k in digits else v) for k, v in row.items()}
        for row in result[:limit]
    ]
    notes = {}
    if dataset in ("orders", "order_items") and "staff" in (*group_by, *filters):
        notes["note"] = (
            "staff = the waiter or cashier who took the order. Who cooked a dish is not recorded."
        )
    sliced = {*group_by, *filters}
    by_customer = any(c.startswith("customer") for c in sliced)
    whole_bill = not sliced & {"item", "item_id", "category", "station", "options", "note"}
    if (
        dataset == "order_items"
        and by_customer
        and whole_bill
        and {"quantity", "revenue"} & {*metrics}
    ):
        # "How many orders has Lisa Thomas placed, and how much did she spend?" was answered
        # with her 101 items, and with 21,035 of lines for the 20,794 she paid
        notes["note"] = (
            "These are items: quantity = units, not orders, and revenue = the lines before any "
            "discount on the bill. How many orders a customer placed and what they paid: "
            "dataset='orders', metrics=['orders', 'revenue']."
        )
    excluded = filters.get("category") or filters.get("item")
    if dataset == "order_items" and "orders" in metrics and _excludes(excluded):
        # "How many orders had no beverage?" was answered 754 of 756 (right: 50)
        column = "category" if filters.get("category") else "item"
        inner = _matcher(columns[column], excluded["not"], everything, strict=False)
        asked = column
        if column == "item" and not any(inner(r["item"]) for r in everything):
            # {'item': {'not': 'Beverage'}}: no item is called that, a category is
            as_category = _matcher(columns["category"], excluded["not"], everything, False)
            if any(as_category(r["category"]) for r in everything):
                column, inner = "category", as_category
        others = {k: v for k, v in applied.items() if k != asked}
        lines = everything
        for other, wanted in others.items():
            test = _matcher(columns[other], wanted, everything, False)
            lines = [r for r in lines if test(r[other])]
        named = sorted({str(r[column]) for r in lines if inner(r[column])})
        value = "', '".join(named) or str(excluded["not"])
        notes["note"] = (
            f"orders = orders with at least one line of another {column}; most of them have a "
            f"'{value}' line too."
        )
        if set(filters) == {asked} and named:
            # The note used to give SQL for it; written with 'Beverage' it matched no line,
            # and "755 of 755 orders had no beverage" was the answer.
            paid = {o["order_id"] for o in data.table("orders") if o["status"] == "paid"}
            with_it = {r["order_id"] for r in lines if inner(r[column])}
            notes["orders_without"] = {
                column: named,
                "orders": len(paid - with_it),
                "of_paid_orders": len(paid),
            }
            notes["note"] += (
                f" Paid orders with no '{value}' line at all: orders_without.orders = "
                f"{len(paid - with_it)} of {len(paid)}. That is the answer to 'how many "
                f"orders had no {value}'."
            )
        else:
            sql_value = (named[0] if named else str(excluded["not"])).replace("'", "''")
            notes["note"] += (
                " Orders without any: query_data with SELECT COUNT(*) FROM sales WHERE "
                f"order_id NOT IN (SELECT order_id FROM sold_items WHERE {column} = "
                f"'{sql_value}'), and the same period."
            )
    for column, wanted in filters.items():
        # "Orders above 5,000 TRY" sent as {'min': 5000} counted the two of exactly 5,000
        if not isinstance(wanted, dict) or columns[column].kind == "text":
            continue
        for end, strict_key in (("min", "above"), ("max", "below")):
            bound = _bound(columns[column], wanted.get(end))
            on_it = sum(1 for r in rows if r[column] is not None and float(r[column]) == bound)
            if bound is not None and on_it:
                notes["bounds"] = (
                    f"{on_it} of the rows counted have {column} = {bound:g} exactly: '{end}' "
                    f"includes it. If the user said '{strict_key}', 'over', 'under', 'more "
                    f"than' or 'less than' {bound:g}, those do not count: {len(rows) - on_it} "
                    f"rows are left ({{'{strict_key}': {bound:g}}} gives their figures)."
                )
    return {
        **notes,
        "dataset": dataset,
        "group_by": group_by,
        "filters": applied,
        "rows": shown,
        "row_count": len(result),
        "truncated": len(result) > limit,
        "totals": {k: _round(v, digits[k]) for k, v in totals.items()},
        "rows_counted": len(rows),
    }
