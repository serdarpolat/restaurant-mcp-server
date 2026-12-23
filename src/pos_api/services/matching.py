"""What a file from another POS probably means: which of its columns are ours, and which of
its words. These are proposals for the owner, who sees them next to examples from the file;
only `importer` decides what is read. What is not clear is left open, not guessed.
"""

from collections import Counter

from pos_api.schemas import FileColumn, FileField, FileLook, FileSheet, FileWord
from pos_api.services.importer import ACCEPTED, FILES, choices, exact_columns, holds
from pos_api.services.tables import Unreadable, key, open_table, sheets, shown

MAX_WORDS = 40  # a column with more different words is not a channel or a payment method
MAX_SPELLINGS = 400
EXAMPLES = 3

# Names other POS programs use, in English and Turkish, the surest first. A plain "price" or
# "amount" of an order line is not here: it can be for one or for the whole line.
_ORDER_ID = (
    "order id, order no, order number, order, check no, check number, check id, check, bill no, "
    "bill number, receipt no, receipt number, ticket no, ticket number, ticket id, invoice no, "
    "transaction id, adisyon no, adisyon numarası, adisyon, sipariş no, sipariş numarası, fiş no"
)
_ITEM = (
    "item name, product name, menu item, dish, dish name, product, name, article, "
    "ürün adı, ürün, yemek, yemek adı, stok adı"
)
COLUMNS: dict[str, dict[str, str]] = {
    "menu": {
        "item": _ITEM,
        "category": "category name, menu category, product category, group, group name, "
        "product group, menu group, section, kategori, kategori adı, grup, ürün grubu, ürün grup",
        "price": "sale price, sales price, selling price, unit price, list price, menu price, "
        "fiyat, fiyatı, satış fiyatı, birim fiyat, liste fiyatı",
        "active": "is active, enabled, available, on sale, aktif, aktif mi, satışta",
    },
    "orders": {
        "order_id": _ORDER_ID,
        "opened_at": "open time, opened, opening time, open date, order time, order date, "
        "order datetime, created at, created, date time, date, açılış, açılış zamanı, "
        "açılış saati, açılış tarihi, sipariş tarihi, sipariş zamanı, tarih saat, tarih, "
        "opening date, start time, start date, check date, time, sipariş saati, saat",
        "channel": "order type, service type, sales channel, dining option, order channel, "
        "sipariş tipi, sipariş türü, servis tipi, satış kanalı, kanal",
        "status": "order status, check status, state, durum, durumu, sipariş durumu",
        "closed_at": "close time, closed, closing time, close date, paid at, payment time, "
        "kapanış, kapanış zamanı, kapanış saati, kapanış tarihi, closing date, end time, "
        "end date, payment date, ödeme saati, ödeme tarihi",
        "table": "table no, table number, table name, masa, masa no, masa adı",
        "staff": "server, waiter, server name, waiter name, staff name, employee, employee name, "
        "garson, garson adı, personel, çalışan",
        "customer": "customer id, customer no, customer name, guest name, client, müşteri, "
        "müşteri no, müşteri adı",
        "payment_method": "payment, payment type, tender, tender type, pay type, paid by, "
        "ödeme, ödeme tipi, ödeme türü, ödeme şekli, ödeme yöntemi",
        "source": "order source, platform, kaynak, sipariş kaynağı",
        "discount": "discount amount, discount total, total discount, indirim, indirim tutarı, "
        "iskonto, iskonto tutarı",
        "discount_reason": "discount name, reason for discount, indirim nedeni, indirim sebebi",
        "tip": "tips, tip amount, gratuity, bahşiş",
        "guest_count": "guests, covers, number of guests, party size, pax, kişi sayısı, "
        "misafir sayısı, kuver",
        "total": "order total, grand total, total amount, check total, bill total, toplam, "
        "genel toplam, toplam tutar",
    },
    "order_lines": {
        "order_id": _ORDER_ID,
        "item": _ITEM,
        "quantity": "qty, count, units, item quantity, adet, miktar",
        "unit_price": "price per unit, price each, item price, birim fiyat, birim fiyatı",
        "options": "modifiers, modifier, extras, seçenekler, seçenek, ekstralar",
        "voided": "void, is void, is voided, iptal, iptal mi",
        "void_reason": "reason for void, iptal nedeni, iptal sebebi",
    },
}
WORDS: dict[str, dict[str, str]] = {
    "channel": {
        "dine_in": "table, table service, eat in, for here, in house, restaurant, masa, salon, "
        "masa servisi, içeride",
        "pickup": "to go, take out, take away, carry out, collection, pick up, gel al, paket al, "
        "al götür",
        "delivery": "home delivery, courier, kurye, paket servis, eve teslim, teslimat",
    },
    "status": {
        "paid": "closed, completed, complete, settled, ödendi, kapalı, kapandı, tamamlandı",
        "cancelled": "void, voided, iptal, iptal edildi",
    },
    "payment_method": {
        "cash": "nakit",
        "credit_card": "visa, mastercard, master card, amex, american express, bank card, "
        "kredi kartı, banka kartı, kart, troy",
        "meal_voucher": "meal card, voucher, sodexo, pluxee, multinet, edenred, ticket restaurant, "
        "setcard, metropol, metropolcard, yemek kartı, yemek çeki",
    },
    "source": {
        "in_store": "restaurant, pos, restoran, salon",
        "phone": "telephone, call, telefon",
        "website": "web, web site, online, internet",
        "mobile_app": "app, mobile, mobil, uygulama, mobil uygulama",
        "yemeksepeti": "yemek sepeti",
        "getir": "getir yemek",
        "trendyol": "trendyol yemek, trendyol go",
    },
    "active": {"yes": "y, active, evet, aktif, var", "no": "n, inactive, passive, hayır, pasif"},
    "voided": {"yes": "y, void, voided, evet, iptal", "no": "n, hayır"},
}


def _keys(names: str) -> list[str]:
    return [key(n) for n in names.split(",")]


_COLUMN_KEYS = {
    kind: {ours: [key(ours), *_keys(names)] for ours, names in columns.items()}
    for kind, columns in COLUMNS.items()
}
_WORD_VALUES = {
    field: {word: value for value, names in values.items() for word in _keys(names)}
    for field, values in WORDS.items()
}


def _has_required(kind: str, columns: dict[str, str]) -> bool:
    return all(c in columns for c in FILES[kind]["required"])


def _proposals(kind: str, names: list[str]) -> dict[str, str]:
    """Our column -> the file's column. A file with our own names is taken at its word."""
    found = exact_columns(kind, names)
    if _has_required(kind, found):
        return found
    by_key: dict[str, list[str]] = {}
    for name in names:
        if name and name not in found.values():
            by_key.setdefault(key(name), []).append(name)
    for ours, keys in _COLUMN_KEYS[kind].items():
        if ours in found:
            continue
        for wanted in keys:
            if same := by_key.pop(wanted, None):
                if len(same) == 1:
                    found[ours] = same[0]
                break  # two columns with this name: the owner has to choose
    return found


def _with_times(
    names: list[str], found: dict[str, str], held: dict[str, str | None]
) -> tuple[dict[str, str], dict[str, str]]:
    """The columns, and the column with the time for a moment that is written in two."""
    found, times = dict(found), {}

    def unused(field: str, *kinds: str) -> str | None:
        taken = {*found.values(), *times.values()}
        for wanted in _COLUMN_KEYS["orders"][field]:
            same = [n for n in names if n and key(n) == wanted and held.get(n) in kinds]
            if len(same) == 1 and same[0] not in taken:
                return same[0]
        return None

    # First what is a time after all, so that it is not taken for the other field.
    clocks = {
        f: found.pop(f) for f in ("opened_at", "closed_at") if held.get(found.get(f)) == "time"
    }
    times.update(clocks)
    for field in ("opened_at", "closed_at"):
        if field not in found:
            if not (clock := clocks.get(field) or unused(field, "time")):
                continue
            on = unused(field, "date", "midnight")
            if field == "closed_at":
                on = on or found.get("opened_at")
            if on:
                found[field], times[field] = on, clock
            else:
                times.pop(field, None)
        elif held.get(found[field]) in ("date", "midnight") and (clock := unused(field, "time")):
            times[field] = clock
    return found, times


def _looks_like(names: list[str]) -> tuple[float, str | None]:
    """The kind whose required columns are there, and which part of them."""
    parts = []
    for kind, columns in FILES.items():
        found = _proposals(kind, names)
        required = columns["required"]
        parts.append((sum(c in found for c in required) / len(required), kind))
    parts.sort(reverse=True)
    (best, kind), (second, _) = parts[:2]
    return (best, kind) if best > 0.6 and best > second else (0, None)


def _sheets(found: dict[str, tuple[list[str], int]]) -> list[FileSheet]:
    """What each sheet probably holds. A half-fitting one gives way to one that fits."""
    likely = {name: _looks_like(names) for name, (names, _) in found.items()}
    complete = {kind for part, kind in likely.values() if part == 1}
    ours = any(
        _has_required(kind, exact_columns(kind, names))
        for names, _ in found.values()
        for kind in FILES
    )
    result = []
    for name, (_, rows) in found.items():
        part, kind = likely[name]
        if part < 1 and kind in complete:
            kind = None
        result.append(FileSheet(name=name, rows=rows, kind=kind or ("none" if ours else None)))
    return result


def look(kind: str, content: bytes, sheet: str | None = None) -> FileLook:
    """The columns of one file with examples, and how they probably match ours."""
    fields = [
        FileField(name=c, required=c in FILES[kind]["required"], choices=choices(c))
        for c in FILES[kind]["required"] + FILES[kind]["optional"]
    ]
    try:
        if sheet is None and len(found := sheets(content)) > 1:
            return FileLook(
                error=None,
                sheets=_sheets(found),
                rows=0,
                fields=fields,
                columns=[],
                matches={},
                our_names=False,
            )
        names, rows = open_table(content, sheet)
        examples: list[list[str]] = [[] for _ in names]
        spellings: list[Counter[str] | None] = [Counter() for _ in names]
        kinds: list[set[str | None]] = [set() for _ in names]
        total = 0
        for _, cells in rows:
            total += 1
            for i, cell in enumerate(cells[: len(names)]):
                text = " ".join(shown(cell).split())
                if not text:
                    continue
                if kind == "orders" and None not in kinds[i]:
                    kinds[i].add(holds(cell))
                if len(examples[i]) < EXAMPLES and text[:60] not in examples[i]:
                    examples[i].append(text[:60])
                if (seen := spellings[i]) is not None:
                    seen[text] += 1
                    if len(seen) > MAX_SPELLINGS:
                        spellings[i] = None
    except Unreadable as exc:
        return FileLook(
            error=str(exc), rows=0, fields=fields, columns=[], matches={}, our_names=False
        )
    if not any(names):
        return FileLook(
            error="The first row must hold the column names.",
            rows=0,
            fields=fields,
            columns=[],
            matches={},
            our_names=False,
        )
    with_choices = [f.name for f in fields if f.choices]
    held = {name: _held(kinds[i]) for i, name in enumerate(names) if name}
    matches, times = _proposals(kind, names), {}
    if kind == "orders":
        matches, times = _with_times(names, matches, held)
    return FileLook(
        error=None,
        rows=total,
        fields=fields,
        columns=[
            FileColumn(
                name=name,
                examples=examples[i],
                words=_words(spellings[i], with_choices),
                holds=held[name],
            )
            for i, name in enumerate(names)
            if name
        ],
        matches=matches,
        times=times,
        our_names=_has_required(kind, exact_columns(kind, names))
        and not times
        and held.get(matches.get("opened_at")) != "date",
    )


def _held(kinds: set[str | None]) -> str | None:
    """What all cells of a column hold."""
    if kinds == {"date", "midnight"}:
        return "date"
    return next(iter(kinds)) if len(kinds) == 1 else None


def _words(spellings: Counter[str] | None, fields: list[str]) -> list[FileWord] | None:
    if spellings is None:
        return None
    words: dict[str, FileWord] = {}
    for text, count in spellings.items():
        word = words.setdefault(key(text), FileWord(key=key(text), text=text, count=0, unknown={}))
        word.count += count
    if len(words) > MAX_WORDS:
        return None
    for word in words.values():
        word.unknown = {
            f: _WORD_VALUES[f].get(word.key) for f in fields if word.key not in ACCEPTED[f]
        }
    return sorted(words.values(), key=lambda w: -w.count)
