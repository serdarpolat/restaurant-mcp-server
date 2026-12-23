"""A restaurant's own menu and orders, from Excel, CSV or JSON files.

Every problem is reported with its file, row and column, all of them at once, and nothing is
saved while there is one: a half-right import would give wrong figures without a sign of it.
For the same reason a value that can be read in two ways (1,234 or 03/04/2026) is refused, and
so is an order that is in two files.

Files may use their own column names and words; the owner says what they mean (`matching`
proposes it).
"""

import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import insert
from sqlalchemy.engine import Engine
from sqlmodel import Session

from pos_api.db import models as m
from pos_api.db.database import RESTAURANT_TZ, create_db_and_tables
from pos_api.errors import Invalid
from pos_api.schemas import ImportProblem, ImportReport, ImportRequest, ImportSource
from pos_api.services.recorded import GAPS
from pos_api.services.tables import Cell, Unreadable, key, open_table, shown
from pos_api.timeutil import now, to_local

MAX_PROBLEMS = 50
MAX_AMOUNT = Decimal("99999999.99")  # what the database columns hold
LONGEST = timedelta(hours=12)  # an order that closed "the next day" is not open for longer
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
ACCEPTED: dict[str, dict[str, Any]] = {  # by tables.key
    "active": YES_NO,
    "channel": CHANNELS,
    "status": STATUSES,
    "payment_method": METHODS,
    "source": SOURCES,
    "voided": YES_NO,
}
CAN_BE_EMPTY = "payment_method"  # an empty one is reported as not known, not as something else
EMPTY_MEANS = {
    "status": "Its orders are read as paid.",
    "discount": "Its orders are read as having no discount.",
    "source": "Its orders are read as in_store.",
    "voided": "Its lines are read as sold.",
}


def _named(field: str) -> dict[str, Any]:
    """The values of a column by the name the user sees."""
    if ACCEPTED[field] is YES_NO:
        return {"yes": True, "no": False}
    return {str(v.value).replace("dineIn", "dine_in"): v for v in ACCEPTED[field].values()}


def choices(field: str) -> list[str] | None:
    return list(_named(field)) if field in ACCEPTED else None


class Unclear(ValueError):
    """A cell that cannot be read. The message is for the user."""


# --------------------------------------------------------------------------- #
# Reading cells
# --------------------------------------------------------------------------- #


def number(text: Cell) -> Decimal:
    """1234.5, 1,234.50, 1.234,50 or 12,5; a currency sign is ignored."""
    if isinstance(text, Decimal):
        return text
    if isinstance(text, date):
        raise Unclear(f"'{shown(text)}' is a date, not a number.")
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


def amount(text: Cell) -> Decimal:
    value = number(text)
    if value < 0:
        raise Unclear(f"'{shown(text)}' is negative.")
    if value > MAX_AMOUNT:
        raise Unclear(f"'{shown(text)}' is too large.")
    return value.quantize(Decimal("0.01"))


def count(text: Cell) -> int:
    value = number(text)
    if value != value.to_integral_value() or not 1 <= value <= 100_000:
        raise Unclear(f"'{shown(text)}' must be a whole number from 1.")
    return int(value)


def moment(cell: Cell) -> datetime:
    """Local time of the restaurant, unless the text carries its own offset."""
    text = raw = shown(cell)
    if isinstance(cell, datetime):
        return _checked(cell, text)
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
        if holds(cell) == "date":
            raise Unclear(f"'{text}' has no time. Write YYYY-MM-DD HH:MM.")
        raise Unclear(f"'{text}' is not a date with a time. Write YYYY-MM-DD HH:MM.")
    return _checked(value, text)


def _checked(value: datetime, text: str) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=RESTAURANT_TZ)
    if value.year < 2000:
        raise Unclear(f"'{text}' is before the year 2000.")
    if value > now():
        raise Unclear(f"'{text}' is in the future.")
    return value.astimezone(UTC).replace(microsecond=0)


_DAY = r"(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})"
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:\s*([ap])\.?m\.?)?", re.IGNORECASE)


def day(cell: Cell) -> date:
    """A date whose time is in another column. 00:00 is what some programs add to it."""
    text = shown(cell)
    if isinstance(cell, datetime):
        value, rest = cell.date(), cell.time() != time()
    elif isinstance(cell, date):
        return cell
    else:
        if "/" in text:
            raise Unclear(f"'{text}': day and month could be swapped. Write YYYY-MM-DD.")
        written, _, clock = text.replace("T", " ").partition(" ")
        value = None
        for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
            try:
                value = datetime.strptime(written, pattern).date()
            except ValueError:
                continue
        if value is None:
            raise Unclear(f"'{text}' is not a date. Write YYYY-MM-DD.")
        rest = bool(clock) and at_clock(clock) != time()
    if rest:
        raise Unclear(f"'{text}' has a time already, and there is a column for the time too.")
    return value


def at_clock(cell: Cell) -> time:
    """19:30, 19:30:15 or 7:30 PM."""
    text = shown(cell)
    if match := _CLOCK.fullmatch(text):
        hour, minute, second = (int(n or 0) for n in match.groups()[:3])
        if half := match[4]:
            hour = hour % 12 + (12 if half in "pP" else 0) if 1 <= hour <= 12 else 99
        if hour < 24 and minute < 60 and second < 60:
            return time(hour, minute, second)
    raise Unclear(f"'{text}' is not a time. Write HH:MM.")


def holds(cell: Cell) -> str | None:
    """ "date", "midnight" (a date with 00:00) or "time"; None for all else."""
    if isinstance(cell, datetime):
        return "midnight" if cell.time() == time() else None
    if isinstance(cell, date):
        return "date"
    if not isinstance(cell, str):
        return None
    text = cell.strip()
    if _CLOCK.fullmatch(text):
        return "time"
    if re.fullmatch(_DAY, text):
        return "date"
    return "midnight" if re.fullmatch(_DAY + r"[ T]0?0:00(:00(\.0+)?)?", text) else None


def choice(field: str) -> Callable[[Cell], Any]:
    def read(cell: Cell) -> Any:
        text = shown(cell)
        if key(text) not in ACCEPTED[field]:
            raise Unclear(f"'{text}' is not one of: {', '.join(_named(field))}.")
        return ACCEPTED[field][key(text)]

    return read


def words(cell: Cell) -> str:
    return " ".join(shown(cell).split())[:200]


READERS: dict[str, Callable[[Cell], Any]] = {
    "price": amount,
    "opened_at": moment,
    "closed_at": moment,
    "discount": amount,
    "tip": amount,
    "total": amount,
    "guest_count": count,
    "quantity": count,
    "unit_price": amount,
    **{field: choice(field) for field in ACCEPTED},
}


# --------------------------------------------------------------------------- #
# Reading files
# --------------------------------------------------------------------------- #


def _our_names(kind: str, names: list[str]) -> dict[str, list[str]]:
    """Our columns that the file has under our names: usually one of each."""
    found: dict[str, list[str]] = {}
    for name in names:
        ours = re.sub(r"[\s-]+", "_", re.sub(r" \(\d+\)$", "", name)).lower()
        if ours in FILES[kind]["required"] + FILES[kind]["optional"]:
            found.setdefault(ours, []).append(name)
    return found


def exact_columns(kind: str, names: list[str]) -> dict[str, str]:
    """Our column -> the file's, without those that are there twice."""
    return {ours: same[0] for ours, same in _our_names(kind, names).items() if len(same) == 1}


@dataclass(eq=False)
class Source:
    """One file, or one sheet of a workbook, in one of the three boxes."""

    kind: str
    name: str
    content: bytes
    columns: dict[str, str] = field(default_factory=dict)  # ours -> the file's; none: by name
    every: dict[str, str] = field(default_factory=dict)  # ours -> one value for all rows
    sheet: str | None = None
    times: dict[str, str] = field(default_factory=dict)  # ours -> the file's column with the time
    next_day: bool = False

    @property
    def one_day(self) -> bool:
        """The day of opening is also that of closing."""
        day_of = self.columns.get
        return "closed_at" in self.times and day_of("closed_at") == day_of("opened_at")


def sources(request: ImportRequest) -> list[Source]:
    def source(kind: str, s: ImportSource) -> Source:
        if s.file >= len(request.files):
            raise Invalid(f"{kind}: there is no file {s.file}.")
        file = request.files[s.file]
        name = file.name if s.sheet is None else f"{file.name} › {s.sheet}"
        return Source(kind, name, file.content, s.columns, s.every, s.sheet, s.times, s.next_day)

    return [source(kind, s) for kind in FILES for s in getattr(request, kind)]


@dataclass
class Import:
    """The files as read, with everything that is wrong with them."""

    problems: list[ImportProblem] = field(default_factory=list)
    problem_count: int = 0
    warnings: list[str] = field(default_factory=list)
    ignored: dict[str, list[str]] = field(default_factory=dict)
    columns: dict[str, set[str]] = field(default_factory=lambda: {kind: set() for kind in FILES})
    menu: dict[str, dict[str, Any]] = field(default_factory=dict)  # by folded name
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)  # by the file's order_id
    line_count: int = 0
    next_day: list[str] = field(default_factory=list)  # orders that closed after midnight
    words: dict[str, dict[str, Any]] = field(default_factory=dict)  # our column -> key -> value

    def problem(
        self,
        kind: str,
        message: str,
        file: str | None = None,
        row: int | None = None,
        column: str | None = None,
        their_column: str | None = None,
    ) -> None:
        self.problem_count += 1
        if len(self.problems) < MAX_PROBLEMS:
            self.problems.append(
                ImportProblem(
                    kind=kind,
                    file=file,
                    row=row,
                    column=column,
                    their_column=their_column if their_column != column else None,
                    message=message,
                )
            )

    def set_words(self, words: dict[str, dict[str, str]]) -> None:
        for column, meanings in words.items():
            if column not in ACCEPTED:
                raise Invalid(f"The words of {column} cannot be matched.")
            named = _named(column) | ({"": None} if column == CAN_BE_EMPTY else {})
            for word, value in meanings.items():
                if value not in named:
                    raise Invalid(f"'{value}' is not one of: {', '.join(_named(column))}.")
                self.words.setdefault(column, {})[key(word)] = named[value]

    def rows(self, kind: str, files: list[Source]) -> Iterator[tuple["Place", dict | None]]:
        """(where it is, values) per row of all files; None for a row with an unreadable cell."""
        if not files:
            self.problem(kind, "There is no file.")
        filled: Counter = Counter()
        rows_with: Counter = Counter()
        lacking: dict[str, list[str]] = {}
        for source in files:
            total = 0
            columns: dict[str, str] = {}
            try:
                names, cells_of = open_table(source.content, source.sheet)
                columns = self._match(source, names)
                if columns is None:
                    continue
                at = {ours: names.index(theirs) for ours, theirs in columns.items()}
                clock_at = {ours: names.index(theirs) for ours, theirs in source.times.items()}
                too_early: list[tuple[int, str]] = []
                every = {c: _named(c)[v] for c, v in source.every.items()}
                for line, cells in cells_of:
                    total += 1
                    place = Place(source, line, columns)
                    row = self._row(place, cells, len(names), at)
                    if clock_at and row is not None:
                        row = self._with_times(place, cells, at, clock_at, row, too_early)
                    if row:
                        row.update(every)
                        filled.update(k for k, v in row.items() if v is not None)
                    yield place, row
            except Unreadable as exc:
                self.problem(kind, str(exc), source.name, exc.row)
                continue
            if too_early:
                line, example = too_early[0]
                n = len(too_early)
                self.problem(
                    kind,
                    f"{n} {'order closes' if n == 1 else 'orders close'} before the opening time, "
                    f"e.g. {example}. If that was after midnight, say so at 'Closed at'.",
                    source.name,
                    line,
                    "closed_at",
                    source.times["closed_at"],
                )
            if not total:
                self.problem(kind, "The file has no rows.", source.name)
            rows_with.update(dict.fromkeys(columns, total))
            for column in FILES[kind]["optional"]:
                if column not in columns:
                    lacking.setdefault(column, []).append(source.name)
        for column in ("payment_method", "staff", "customer", "source", "status", "closed_at"):
            if empty := rows_with[column] - filled[column]:
                total = rows_with[column]
                if column == "status":
                    self.warnings.append(f"{empty} of {total} orders have no status: read as paid.")
                else:
                    self.warnings.append(f"{column} is empty in {empty} of {total} orders.")
        if self.next_day and kind == "orders":
            n = len(self.next_day)
            self.warnings.append(
                f"{n} {'order' if n == 1 else 'orders'} closed after midnight and "
                f"{'is' if n == 1 else 'are'} read as closed on the next day, "
                f"e.g. order {self.next_day[0]}."
            )
        for column, without in lacking.items():
            if column in self.columns[kind]:
                self.warnings.append(
                    f"{column} is in some files but not in {', '.join(without)}. "
                    + EMPTY_MEANS.get(column, "It is empty there.")
                )

    def _match(self, source: Source, names: list[str]) -> dict[str, str] | None:
        """Our column -> the file's, or None if the file cannot be used like this."""
        kind = source.kind
        required, known = FILES[kind]["required"], FILES[kind]["required"] + FILES[kind]["optional"]
        for column, value in source.every.items():
            if column != "channel" or value not in _named(column):
                raise Invalid(f"{column} cannot be '{value}' for every row.")
        before = self.problem_count
        columns = source.columns
        if not columns:
            columns = exact_columns(kind, names)
            double = [c for c, same in _our_names(kind, names).items() if len(same) > 1]
            if double:
                self.problem(kind, f"Columns named twice: {', '.join(double)}.", source.name, row=1)
        if unknown := [c for c in columns if c not in known]:
            raise Invalid(f"There is no column {', '.join(unknown)} to match.")
        if gone := [c for c in columns.values() if not c or c not in names]:
            self.problem(kind, f"The file has no column '{', '.join(gone)}'.", source.name, row=1)
        for column, theirs in source.times.items():
            if column not in ("opened_at", "closed_at") or column not in source.columns:
                raise Invalid(f"{column} cannot have a column for the time.")
            if theirs not in names or not theirs:
                self.problem(kind, f"The file has no column '{theirs}'.", source.name, row=1)
        used = [*columns.items(), *((f"the time of {c}", t) for c, t in source.times.items())]
        if source.one_day:
            used.remove(("closed_at", columns["closed_at"]))
        for theirs, n in Counter(t for _, t in used).items():
            if n > 1:
                same = " and ".join(c for c, t in used if t == theirs)
                self.problem(kind, f"'{theirs}' is used for {same}.", source.name, row=1)
        lost = [c for c in required if c not in columns and c not in source.every]
        if lost and self.problem_count == before:
            self.problem(
                kind,
                f"Missing columns: {', '.join(lost)}. The first row must hold the column names.",
                source.name,
                row=1,
            )
        ignored = self.ignored.setdefault(kind, [])
        taken = {*columns.values(), *source.times.values()}
        ignored += [n for n in names if n and n not in taken and n not in ignored]
        self.columns[kind] |= {*columns, *source.every}
        return columns if self.problem_count == before else None

    def _row(
        self, place: "Place", cells: list[Cell], width: int, at: dict[str, int]
    ) -> dict[str, Any] | None:
        kind = place.source.kind
        if any(shown(c) for c in cells[width:]):
            message = "More values than columns. Put text with a separator in quotes."
            self.problem(kind, message, place.source.name, place.line)
            return None
        row: dict[str, Any] = dict.fromkeys(FILES[kind]["required"] + FILES[kind]["optional"])
        good = True
        for column, index in at.items():
            if column in place.source.times:
                continue  # with its time, in _with_times
            cell = cells[index] if index < len(cells) else ""
            if not (text := shown(cell)):
                if column in FILES[kind]["required"]:
                    self.at(place, column, "Empty.")
                    good = False
                continue
            words_here = self.words.get(column)
            if words_here and (word := key(text)) in words_here:
                row[column] = words_here[word]
                continue
            try:
                row[column] = READERS.get(column, words)(cell)
            except Unclear as exc:
                self.at(place, column, str(exc))
                good = False
        return row if good else None

    def _with_times(
        self,
        place: "Place",
        cells: list[Cell],
        at: dict[str, int],
        clock_at: dict[str, int],
        row: dict[str, Any],
        too_early: list[tuple[int, str]],
    ) -> dict[str, Any] | None:
        """The row with the moments whose day and time are in two columns."""
        source = place.source

        def part(column: str, index: int, theirs: str, read: Callable[[Cell], Any]) -> Any:
            cell = cells[index] if index < len(cells) else ""
            try:
                if not shown(cell):
                    raise Unclear("Empty.")
                return read(cell)
            except Unclear as exc:
                self.at(place, column, str(exc), theirs)
                return None

        def empty(index: int) -> bool:
            return index >= len(cells) or not shown(cells[index])

        good = True
        for column in ("opened_at", "closed_at"):
            if column not in clock_at:
                continue
            one_day = column == "closed_at" and source.one_day
            no_day = one_day or empty(at[column])
            if column == "closed_at" and empty(clock_at[column]) and no_day:
                continue  # not closed, or not known
            clock = part(column, clock_at[column], source.times[column], at_clock)
            if one_day:
                opened = row["opened_at"]
                on = opened and to_local(opened).date()
            else:
                on = part(column, at[column], source.columns[column], day)
            if clock is None or on is None:
                good = False
                continue
            local = datetime.combine(on, clock)
            if one_day:
                start = to_local(opened).replace(tzinfo=None)
                if not local.second:  # 12:00 is not before 12:00:30
                    start = start.replace(second=0)
                if local < start:
                    times = f"{start:%H:%M} to {local:%H:%M}"
                    if not source.next_day:
                        too_early.append((place.line, times))
                        continue
                    local += timedelta(days=1)
                    if local - start > LONGEST:
                        message = f"{times} would be more than 12 hours, up to the next day."
                        self.at(place, column, message, source.times[column])
                        good = False
                        continue
                    self.next_day.append(row["order_id"])
                elif local == start:
                    local = to_local(opened).replace(tzinfo=None)
            try:
                row[column] = _checked(local, f"{local:%Y-%m-%d %H:%M}")
            except Unclear as exc:
                self.at(place, column, str(exc))
                good = False
        return row if good else None

    def at(
        self, place: "Place", column: str | None, message: str, theirs: str | None = None
    ) -> None:
        """A problem in one cell."""
        theirs = theirs or (place.columns.get(column) if column else None)
        self.problem(place.source.kind, message, place.source.name, place.line, column, theirs)

    def in_two_files(
        self, clashes: "Clashes", kind: str, one_is: str, many_are: str, then: str
    ) -> None:
        """The same thing in two files: one problem per pair, not one per row."""
        for (one, other), (count, name, line, first_line) in clashes.items():
            both = f"both {one.name} and {other.name}"
            if one.name == other.name:
                both = f"two files named {one.name}"
            what = one_is if count == 1 else many_are.format(count)
            rows = f"rows {first_line} and {line}"
            self.problem(kind, f"{what} in {both}, e.g. {name} ({rows}). {then}")


@dataclass(frozen=True)
class Place:
    source: Source
    line: int
    columns: dict[str, str]


# (first file, second file) -> how many, and an example with its two lines
Clashes = dict[tuple[Source, Source], tuple[int, str, int, int]]


def _clash(clashes: Clashes, first: Place, second: Place, name: str) -> None:
    pair = (first.source, second.source)
    count, *example = clashes.get(pair, (0, name, second.line, first.line))
    clashes[pair] = (count + 1, *example)


TWICE = "Remove a file that covers the same days twice."


def _fold(name: str) -> str:
    return name.casefold()


def read(files: list[Source], words: dict[str, dict[str, str]] | None = None) -> Import:
    data = Import()
    data.set_words(words or {})

    def rows(kind: str) -> Iterator[tuple[Place, dict | None]]:
        return data.rows(kind, [f for f in files if f.kind == kind])

    bad_items: set[str] = set()
    clashes: Clashes = {}
    for place, row in rows("menu"):
        if row is None:
            continue
        if known := data.menu.get(_fold(row["item"])):
            if known["place"].source is place.source:
                data.at(place, "item", f"'{row['item']}' is in the menu twice.")
            else:
                _clash(clashes, known["place"], place, row["item"])
            continue
        data.menu[_fold(row["item"])] = {**row, "place": place}
    data.in_two_files(
        clashes, "menu", "1 menu item is", "{} menu items are", "Each item may be there once."
    )

    menu_ok = data.problem_count == 0
    before = data.problem_count
    clashes = {}
    for place, row in rows("orders"):
        if row is None:
            continue
        if known := data.orders.get(row["order_id"]):
            if known["place"].source is place.source:
                data.at(place, "order_id", f"'{row['order_id']}' is used twice.")
            else:
                _clash(clashes, known["place"], place, row["order_id"])
            continue
        if row["closed_at"] and row["closed_at"] < row["opened_at"]:
            data.at(place, "closed_at", "Closed before it was opened.")
        data.orders[row["order_id"]] = {**row, "place": place, "lines": []}
    data.in_two_files(
        clashes,
        "orders",
        "1 order number is",
        "{} order numbers are",
        f"{TWICE} If your POS starts its numbers again, for example every month, the files "
        "cannot be joined.",
    )

    # With an unreadable order every one of its lines would be a problem too.
    orders_ok = data.problem_count == before
    clashes = {}
    lines_of: dict[str, Place] = {}  # the first line of each order
    counted: set[tuple[str, Source]] = set()
    for place, row in rows("order_lines"):
        data.line_count += 1
        if row is None:
            continue
        first = lines_of.setdefault(row["order_id"], place)
        if first.source is not place.source and (row["order_id"], place.source) not in counted:
            counted.add((row["order_id"], place.source))
            _clash(clashes, first, place, row["order_id"])
        item = data.menu.get(_fold(row["item"]))
        if item is None and menu_ok and _fold(row["item"]) not in bad_items:
            bad_items.add(_fold(row["item"]))
            data.at(place, "item", f"'{row['item']}' is not in the menu.")
        order = data.orders.get(row["order_id"])
        if order is None:
            if orders_ok:
                data.at(place, "order_id", f"'{row['order_id']}' is not in the orders.")
            continue
        order["lines"].append(row)
    data.in_two_files(
        clashes,
        "order_lines",
        "The lines of 1 order are",
        "The lines of {} orders are",
        f"{TWICE} All lines of an order must be in one file.",
    )
    if not data.problem_count:
        _add_up(data)
    return data


def _add_up(data: Import) -> None:
    different = []
    for number, order in data.orders.items():
        if not order["lines"]:
            data.at(order["place"], "order_id", f"'{number}' has no order lines.")
            continue
        subtotal = sum(
            (x["unit_price"] * x["quantity"] for x in order["lines"] if not x["voided"]),
            Decimal(0),
        )
        discount = order["discount"] or Decimal(0)
        if subtotal > MAX_AMOUNT:
            data.at(order["place"], None, "The order's lines add up to too much.")
        if discount > subtotal:
            data.at(order["place"], "discount", f"{discount} is more than the lines: {subtotal}.")
        order["subtotal"], order["sum"] = subtotal, subtotal - discount
        if order["total"] is not None and abs(order["total"] - order["sum"]) > Decimal("0.05"):
            different.append((number, order["total"], order["sum"]))
    if different:
        number, theirs, ours = different[0]
        data.warnings.append(
            f"{len(different)} of {len(data.orders)} orders have a total that differs from "
            f"their lines minus the discount, e.g. order {number}: {theirs} in the file, {ours} "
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
    if not all(re.fullmatch(r"\d{1,16}", k, flags=re.ASCII) for k in data.orders):
        return None
    ids = {k: int(k) for k in data.orders}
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
    ids = _order_ids(data) or _numbered(k for k, _ in by_time)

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
    for k, order in by_time:
        cancelled = order["status"] == m.OrderStatus.cancelled
        order_rows.append(
            {
                "id": ids[k],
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
                    "order_id": ids[k],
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
                    "order_id": ids[k],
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
                    "id": items[k],
                    "category_id": categories[_fold(item["category"])],
                    "name": item["item"],
                    "price": item["price"],
                    "is_active": item["active"] is not False,
                }
                for k, item in data.menu.items()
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
