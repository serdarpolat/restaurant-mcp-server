"""A restaurant's own menu and orders, from three CSV files.

Every problem is reported with its file, row and column, all of them at once, and nothing is
saved while there is one: a half-right import would give wrong figures without a sign of it.
For the same reason a value that can be read in two ways (1,234 or 03/04/2026) is refused.
"""

import csv
import io
import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import insert
from sqlalchemy.engine import Engine
from sqlmodel import Session

from pos_api.db import models as m
from pos_api.db.database import RESTAURANT_TZ, create_db_and_tables
from pos_api.schemas import ImportProblem, ImportReport
from pos_api.services.recorded import GAPS
from pos_api.timeutil import now, to_local

MAX_PROBLEMS = 50
MAX_AMOUNT = Decimal("99999999.99")  # what the database columns hold
MAX_ID = 2**53  # beyond this, JSON readers round

FILES = {
    "menu": {"required": ["item", "category", "price"], "optional": ["active"]},
    "orders": {
        "required": ["order_id", "opened_at", "channel"],
        "optional": [
            "status",
            "closed_at",
            "table",
            "staff",
            "customer",
            "payment_method",
            "source",
            "discount",
            "discount_reason",
            "tip",
            "guest_count",
            "total",
        ],
    },
    "order_lines": {
        "required": ["order_id", "item", "quantity", "unit_price"],
        "optional": ["options", "voided", "void_reason"],
    },
}
# An optional column that is not there leaves a gap; the other gaps are in every import.
GAP_OF = {
    ("orders", "status"): "cancellations",
    ("orders", "closed_at"): "closing_times",
    ("orders", "table"): "tables",
    ("orders", "staff"): "staff",
    ("orders", "customer"): "customers",
    ("orders", "payment_method"): "payments",
    ("orders", "source"): "source",
    ("orders", "discount"): "discounts",
    ("orders", "tip"): "tips",
    ("orders", "guest_count"): "guests",
    ("order_lines", "options"): "options",
    ("order_lines", "voided"): "voids",
}
ALWAYS_MISSING = [name for name in GAPS if name not in GAP_OF.values()]

CHANNELS = {
    "dinein": m.OrderChannel.dineIn,
    "pickup": m.OrderChannel.pickup,
    "takeaway": m.OrderChannel.pickup,
    "delivery": m.OrderChannel.delivery,
}
STATUSES = {
    "paid": m.OrderStatus.paid,
    "cancelled": m.OrderStatus.cancelled,
    "canceled": m.OrderStatus.cancelled,
}
METHODS = {
    **{x.value.replace("_", ""): x for x in m.PaymentMethod},
    "card": m.PaymentMethod.credit_card,
    "debitcard": m.PaymentMethod.credit_card,
}
SOURCES = {x.value.replace("_", ""): x for x in m.OrderSource}
YES_NO = {"yes": True, "true": True, "1": True, "no": False, "false": False, "0": False}


class Unclear(ValueError):
    """A cell that cannot be read. The message is for the user."""


# --------------------------------------------------------------------------- #
# Reading cells
# --------------------------------------------------------------------------- #


def number(text: str) -> Decimal:
    """1234.5, 1,234.50, 1.234,50 or 12,5; a currency sign is ignored."""
    raw = re.sub(r"[\s\u00a0₺$€£]|TRY|TL", "", text, flags=re.IGNORECASE)
    dot, comma = raw.rfind("."), raw.rfind(",")
    if dot >= 0 and comma >= 0:
        thousands = "," if dot > comma else "."
        whole = raw[: max(dot, comma)]
        if not re.fullmatch(rf"-?\d{{1,3}}(\{thousands}\d{{3}})+", whole):
            raise Unclear(f"'{text}' is not a number.")
        raw = raw.replace(thousands, "").replace(",", ".")
    elif sep := ("." if dot >= 0 else "," if comma >= 0 else ""):
        groups = re.fullmatch(rf"-?[1-9]\d{{0,2}}(\{sep}\d{{3}})+", raw)
        if groups and raw.count(sep) == 1:
            raise Unclear(
                f"'{text}' can be read in two ways. Write {raw.replace(sep, '')} or "
                f"{raw.replace(sep, '.')[:-1]}."
            )
        raw = raw.replace(sep, "") if groups else raw.replace(sep, ".")
    if not re.fullmatch(r"-?\d+(\.\d*)?|-?\.\d+", raw, flags=re.ASCII):
        raise Unclear(f"'{text}' is not a number.")
    try:
        return Decimal(raw)
    except InvalidOperation:
        raise Unclear(f"'{text}' is not a number.") from None


def amount(text: str) -> Decimal:
    value = number(text)
    if value < 0:
        raise Unclear(f"'{text}' is negative.")
    if value > MAX_AMOUNT:
        raise Unclear(f"'{text}' is too large.")
    return value.quantize(Decimal("0.01"))


def count(text: str) -> int:
    value = number(text)
    if value != value.to_integral_value() or not 1 <= value <= 100_000:
        raise Unclear(f"'{text}' must be a whole number from 1.")
    return int(value)


def moment(text: str) -> datetime:
    """Local time of the restaurant, unless the text carries its own offset."""
    raw = text.strip()
    if "/" in raw:
        raise Unclear(f"'{text}': day and month could be swapped. Write YYYY-MM-DD HH:MM.")
    value = None
    if re.match(r"\d{4}-\d{2}-\d{2}[ T]\d{1,2}:\d{2}", raw):
        clock = re.sub(r"^(\S{10})[ T](\d):", r"\1 0\2:", raw)
        try:
            value = datetime.fromisoformat(clock)
        except ValueError:
            pass
    else:
        for pattern in ("%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S"):
            try:
                value = datetime.strptime(raw, pattern)
                break
            except ValueError:
                continue
    if value is None:
        raise Unclear(f"'{text}' is not a date with a time. Write YYYY-MM-DD HH:MM.")
    if value.tzinfo is None:
        value = value.replace(tzinfo=RESTAURANT_TZ)
    if value.year < 2000:
        raise Unclear(f"'{text}' is before the year 2000.")
    if value > now():
        raise Unclear(f"'{text}' is in the future.")
    return value.astimezone(UTC).replace(microsecond=0)


def choice(options: dict[str, Any]) -> Callable[[str], Any]:
    def read(text: str) -> Any:
        key = re.sub(r"[\s_-]", "", text).lower()
        if key not in options:
            names = dict.fromkeys(
                str(getattr(v, "value", k)).replace("dineIn", "dine_in") for k, v in options.items()
            )
            raise Unclear(f"'{text}' is not one of: {', '.join(names)}.")
        return options[key]

    return read


def words(text: str) -> str:
    return " ".join(text.split())[:200]


READERS: dict[str, Callable[[str], Any]] = {
    "price": amount,
    "active": choice(YES_NO),
    "opened_at": moment,
    "closed_at": moment,
    "channel": choice(CHANNELS),
    "status": choice(STATUSES),
    "payment_method": choice(METHODS),
    "source": choice(SOURCES),
    "discount": amount,
    "tip": amount,
    "total": amount,
    "guest_count": count,
    "quantity": count,
    "unit_price": amount,
    "voided": choice(YES_NO),
}


# --------------------------------------------------------------------------- #
# Reading files
# --------------------------------------------------------------------------- #


def _decode(content: bytes) -> str:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1254")  # what Excel writes on a Turkish Windows


@dataclass
class Import:
    """The files as read, with everything that is wrong with them."""

    problems: list[ImportProblem] = field(default_factory=list)
    problem_count: int = 0
    warnings: list[str] = field(default_factory=list)
    ignored: dict[str, list[str]] = field(default_factory=dict)
    columns: dict[str, set[str]] = field(default_factory=dict)
    menu: dict[str, dict[str, Any]] = field(default_factory=dict)  # by folded name
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)  # by the file's order_id
    line_count: int = 0

    def problem(self, file: str, row: int | None, column: str | None, message: str) -> None:
        self.problem_count += 1
        if len(self.problems) < MAX_PROBLEMS:
            self.problems.append(ImportProblem(file=file, row=row, column=column, message=message))

    def rows(self, file: str, content: bytes) -> Iterator[tuple[int, dict[str, Any] | None]]:
        """(line in the file, values) per row; None for a row with an unreadable cell."""
        try:
            text = _decode(content)
        except UnicodeDecodeError:
            self.problem(file, None, None, "This is not a text file. Save it as CSV (UTF-8).")
            return
        if "\0" in text or text.startswith("PK\x03\x04"):
            self.problem(file, None, None, "This is not a CSV file. Save it as CSV (UTF-8).")
            return
        first = text.split("\n", 1)[0]
        delimiter = max(",;\t", key=first.count)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
        try:
            header = [re.sub(r"[\s-]+", "_", h.strip()).lower() for h in next(reader, [])]
            if not self._header(file, header):
                return
            known = FILES[file]["required"] + FILES[file]["optional"]
            filled: Counter = Counter()
            total = 0
            for cells in reader:
                if not any(c.strip() for c in cells):
                    continue
                total += 1
                row, line = self._row(file, reader.line_num, header, cells, known), reader.line_num
                if row:
                    filled.update(k for k, v in row.items() if v is not None)
                yield line, row
        except csv.Error as exc:
            self.problem(file, reader.line_num, None, f"The CSV cannot be read: {exc}.")
            return
        if not total:
            self.problem(file, None, None, "The file has no rows.")
        for column in ("payment_method", "staff", "customer", "source", "status", "closed_at"):
            if column in header and column in known and filled[column] < total:
                empty = total - filled[column]
                if column == "status":
                    self.warnings.append(f"{empty} of {total} orders have no status: read as paid.")
                else:
                    self.warnings.append(f"{column} is empty in {empty} of {total} orders.")

    def _header(self, file: str, header: list[str]) -> bool:
        required, optional = FILES[file]["required"], FILES[file]["optional"]
        lost = [c for c in required if c not in header]
        double = [c for c, n in Counter(header).items() if n > 1 and c in required + optional]
        if lost:
            self.problem(
                file,
                1,
                None,
                f"Missing columns: {', '.join(lost)}. The first row must hold the column names.",
            )
        if double:
            self.problem(file, 1, None, f"Columns named twice: {', '.join(double)}.")
        self.ignored[file] = [h[:40] for h in header if h and h not in required + optional]
        self.columns[file] = set(header) & set(required + optional)
        return not lost and not double

    def _row(
        self, file: str, line: int, header: list[str], cells: list[str], known: list[str]
    ) -> dict[str, Any] | None:
        if len(cells) > len(header) and any(c.strip() for c in cells[len(header) :]):
            self.problem(
                file, line, None, "More values than columns. Put text with a separator in quotes."
            )
            return None
        raw = dict(zip(header, cells, strict=False))
        row: dict[str, Any] = {}
        good = True
        for column in known:
            text = (raw.get(column) or "").strip()
            row[column] = None
            if not text:
                if column in FILES[file]["required"]:
                    self.problem(file, line, column, "Empty.")
                    good = False
                continue
            try:
                row[column] = READERS.get(column, words)(text)
            except Unclear as exc:
                self.problem(file, line, column, str(exc))
                good = False
        return row if good else None


def _fold(name: str) -> str:
    return name.casefold()


def read(menu: bytes, orders: bytes, order_lines: bytes) -> Import:
    data = Import()
    bad_items: set[str] = set()
    for line, row in data.rows("menu", menu):
        if row is None:
            continue
        if _fold(row["item"]) in data.menu:
            data.problem("menu", line, "item", f"'{row['item']}' is in the menu twice.")
            continue
        data.menu[_fold(row["item"])] = row

    menu_ok = data.problem_count == 0
    before = data.problem_count
    for line, row in data.rows("orders", orders):
        if row is None:
            continue
        if row["order_id"] in data.orders:
            data.problem("orders", line, "order_id", f"'{row['order_id']}' is used twice.")
            continue
        if row["closed_at"] and row["closed_at"] < row["opened_at"]:
            data.problem("orders", line, "closed_at", "Closed before it was opened.")
        data.orders[row["order_id"]] = {**row, "row": line, "lines": []}

    # With an unreadable order every one of its lines would be a problem too.
    orders_ok = data.problem_count == before
    for line, row in data.rows("order_lines", order_lines):
        data.line_count += 1
        if row is None:
            continue
        item = data.menu.get(_fold(row["item"]))
        if item is None and menu_ok and _fold(row["item"]) not in bad_items:
            bad_items.add(_fold(row["item"]))
            data.problem("order_lines", line, "item", f"'{row['item']}' is not in the menu file.")
        order = data.orders.get(row["order_id"])
        if order is None:
            if orders_ok:
                data.problem(
                    "order_lines",
                    line,
                    "order_id",
                    f"'{row['order_id']}' is not in the orders file.",
                )
            continue
        order["lines"].append(row)
    if not data.problem_count:
        _add_up(data)
    return data


def _add_up(data: Import) -> None:
    different = []
    for key, order in data.orders.items():
        if not order["lines"]:
            data.problem("orders", order["row"], "order_id", f"'{key}' has no order lines.")
            continue
        subtotal = sum(
            (x["unit_price"] * x["quantity"] for x in order["lines"] if not x["voided"]),
            Decimal(0),
        )
        discount = order["discount"] or Decimal(0)
        if subtotal > MAX_AMOUNT:
            data.problem("orders", order["row"], None, "The order's lines add up to too much.")
        if discount > subtotal:
            data.problem(
                "orders",
                order["row"],
                "discount",
                f"{discount} is more than the lines: {subtotal}.",
            )
        order["subtotal"], order["sum"] = subtotal, subtotal - discount
        if order["total"] is not None and abs(order["total"] - order["sum"]) > Decimal("0.05"):
            different.append((key, order["total"], order["sum"]))
    if different:
        key, theirs, ours = different[0]
        data.warnings.append(
            f"{len(different)} of {len(data.orders)} orders have a total that differs from "
            f"their lines minus the discount, e.g. order {key}: {theirs} in the file, {ours} "
            "from the lines. The figure from the lines is used."
        )


# --------------------------------------------------------------------------- #
# Reporting and saving
# --------------------------------------------------------------------------- #


def not_recorded(data: Import) -> list[str]:
    lost = [gap for (file, column), gap in GAP_OF.items() if column not in data.columns[file]]
    return [name for name in GAPS if name in lost or name in ALWAYS_MISSING]


def report(data: Import) -> ImportReport:
    ok = not data.problem_count
    paid = [o for o in data.orders.values() if o["status"] != m.OrderStatus.cancelled]
    times = [o["opened_at"] for o in data.orders.values()]
    warnings = list(data.warnings)
    if ok and _order_ids(data) is None:
        warnings.append(
            "The order numbers are not all plain numbers, so orders are numbered 1, 2, 3... "
            "by time. Your own numbers are not kept."
        )
    return ImportReport(
        ok=ok,
        problems=data.problems,
        problem_count=data.problem_count,
        warnings=warnings,
        ignored_columns={k: v for k, v in data.ignored.items() if v},
        menu_items=len(data.menu),
        orders=len(data.orders),
        order_lines=data.line_count,
        first_order=to_local(min(times)) if times else None,
        last_order=to_local(max(times)) if times else None,
        revenue=sum((o["sum"] for o in paid), Decimal(0)) if ok else None,
        not_recorded=[GAPS[n].text for n in not_recorded(data)] if ok else [],
    )


def _order_ids(data: Import) -> dict[str, int] | None:
    """The file's own order numbers, if all of them can be kept."""
    if not all(re.fullmatch(r"\d{1,16}", key, flags=re.ASCII) for key in data.orders):
        return None
    ids = {key: int(key) for key in data.orders}
    return (
        ids
        if len({*ids.values()}) == len(ids) and 0 < min(ids.values()) and max(ids.values()) < MAX_ID
        else None
    )


def _numbered(names: Any) -> dict[str, int]:
    return {name: n for n, name in enumerate(dict.fromkeys(names), 1)}


def save(data: Import, engine: Engine) -> None:
    """Write a checked import to an empty database."""
    create_db_and_tables(engine)
    by_time = sorted(data.orders.items(), key=lambda kv: kv[1]["opened_at"])
    ids = _order_ids(data) or _numbered(key for key, _ in by_time)

    # One person written "anna" and "Anna" is one person: the first spelling is shown.
    people: dict[str, dict[str, tuple[str, datetime]]] = {"staff": {}, "customer": {}, "table": {}}
    for _, order in by_time:
        for kind, found in people.items():
            if order[kind]:
                found.setdefault(_fold(order[kind]), (order[kind], order["opened_at"]))
    number_of = {kind: _numbered(found) for kind, found in people.items()}

    def ref(kind: str, order: dict[str, Any]) -> int | None:
        return number_of[kind][_fold(order[kind])] if order[kind] else None

    categories = _numbered(_fold(i["category"]) for i in data.menu.values())
    shown = {}
    for item in data.menu.values():
        shown.setdefault(_fold(item["category"]), item["category"])
    items = _numbered(data.menu)

    order_rows, line_rows, payment_rows = [], [], []
    for key, order in by_time:
        cancelled = order["status"] == m.OrderStatus.cancelled
        order_rows.append(
            {
                "id": ids[key],
                "table_id": ref("table", order),
                "staff_id": ref("staff", order),
                "user_id": ref("customer", order),
                "channel": order["channel"],
                "status": order["status"] or m.OrderStatus.paid,
                "opened_at": order["opened_at"],
                "closed_at": order["closed_at"],
                "subtotal": order["subtotal"],
                "discount": order["discount"] or Decimal(0),
                "discount_reason": order["discount_reason"],
                "total": order["sum"],
                "source": order["source"] or m.OrderSource.in_store,
                "guest_count": order["guest_count"],
                "tip": order["tip"] or Decimal(0),
            }
        )
        for line in order["lines"]:
            line_rows.append(
                {
                    "order_id": ids[key],
                    "menu_item_id": items[_fold(line["item"])],
                    "quantity": line["quantity"],
                    "unit_price": line["unit_price"],
                    "modifiers": line["options"] or "",
                    "status": m.OrderItemStatus.void
                    if line["voided"]
                    else m.OrderItemStatus.active,
                    "void_reason": line["void_reason"] if line["voided"] else None,
                }
            )
        if order["payment_method"] and not cancelled:
            payment_rows.append(
                {
                    "order_id": ids[key],
                    "method": order["payment_method"],
                    "amount": order["sum"],
                    "paid_at": order["closed_at"] or order["opened_at"],
                }
            )

    tables: list[tuple[Any, list[dict[str, Any]]]] = [
        (m.Category, [{"id": n, "name": shown[k], "sort_order": n} for k, n in categories.items()]),
        (
            m.MenuItem,
            [
                {
                    "id": items[key],
                    "category_id": categories[_fold(item["category"])],
                    "name": item["item"],
                    "price": item["price"],
                    "is_active": item["active"] is not False,
                }
                for key, item in data.menu.items()
            ],
        ),
        (
            m.DiningTable,
            [
                {"id": n, "name": people["table"][k][0], "area": "", "capacity": 0}
                for k, n in number_of["table"].items()
            ],
        ),
        (
            m.Staff,
            [
                {"id": n, "name": people["staff"][k][0], "role": m.StaffRole.waiter}
                for k, n in number_of["staff"].items()
            ],
        ),
        (
            m.User,
            [
                {
                    "id": n,
                    "type": m.UserType.registered,
                    "name": people["customer"][k][0],
                    "created_at": people["customer"][k][1],
                }
                for k, n in number_of["customer"].items()
            ],
        ),
        (m.Order, order_rows),
        (m.OrderItem, line_rows),
        (m.Payment, payment_rows),
    ]
    with Session(engine) as session:
        for model, rows in tables:
            if rows:
                # Through the model, which knows the defaults of the columns left out.
                full = [model(**row).model_dump() for row in rows]
                session.connection().execute(insert(model.__table__), full)
        session.add(m.DataInfo(created_at=datetime.now(UTC)))
        session.add(m.ImportInfo(not_recorded=",".join(not_recorded(data))))
        session.commit()
