"""Files as tables of text: a header and rows, whatever wrote the file."""

import csv
import io
import json
import re
import unicodedata
import zipfile
from collections.abc import Callable, Iterator
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import openpyxl
import xlrd

# What a cell can hold. Excel and JSON know numbers and dates; in a CSV all is text.
Cell = str | Decimal | datetime | date
Row = tuple[int, list[Cell]]  # with its line in the file; in JSON, its place in the list

MAX_UNPACKED = 1024 * 1024 * 1024  # an .xlsx is a zip: 48 MB can unpack to anything
SAVE_AS = "Open it in Excel and save it as .xlsx or CSV."


class Unreadable(ValueError):
    """The file cannot be read as a table. The message is for the user."""

    def __init__(self, message: str, row: int | None = None):
        super().__init__(message)
        self.row = row


def key(text: str) -> str:
    """What two spellings have in common: 'Ödeme Türü' and 'odeme_turu' are the same."""
    plain = unicodedata.normalize("NFKD", text.replace("ı", "i").replace("İ", "i"))
    return "".join(c for c in plain.lower() if c.isalnum()) or " ".join(text.lower().split())


def _decode(content: bytes) -> str:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1254")  # what Excel writes on a Turkish Windows


def shown(cell: Cell) -> str:
    """The cell as the user would write it."""
    if isinstance(cell, Decimal):
        if abs(cell.adjusted()) > 30:
            return str(cell)
        text = f"{cell:f}"
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(cell, datetime):
        return cell.isoformat(" ", "seconds" if cell.second else "minutes")
    return cell.strip() if isinstance(cell, str) else cell.isoformat()


def _names(header: list[Cell]) -> list[str]:
    """The column names, each one once: a second 'Name' becomes 'Name (2)'."""
    names: list[str] = []
    for cell in header:
        name = first = re.sub(r"\s+", " ", shown(cell)).strip()[:80]
        n = 2
        while name and name in names:
            name, n = f"{first} ({n})", n + 1
        names.append(name)
    return names


def _csv(text: str) -> Iterator[Row]:
    first = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        for cells in reader:
            yield reader.line_num, cells
    except csv.Error as exc:
        raise Unreadable(f"The CSV cannot be read: {exc}.", reader.line_num) from None


# --------------------------------------------------------------------------- #
# JSON
# --------------------------------------------------------------------------- #

FLAT = 'It must be a list of rows like [{"item": "Tea", "price": 20}].'


def _json(text: str) -> Iterator[Row]:
    def no_constant(name: str) -> None:
        raise Unreadable(f"The JSON holds {name}, which is not a number.")

    def once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        found = dict(pairs)
        if len(found) < len(pairs):
            raise Unreadable("A row of the JSON has the same name twice.")
        return found

    try:
        rows = json.loads(
            text,
            parse_float=Decimal,
            parse_int=Decimal,
            parse_constant=no_constant,
            object_pairs_hook=once,
        )
    except json.JSONDecodeError as exc:
        raise Unreadable(f"The JSON cannot be read: {exc.msg}.", exc.lineno) from None
    except RecursionError:
        raise Unreadable(f"The JSON is nested too deeply. {FLAT}") from None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise Unreadable(f"The JSON has another shape. {FLAT}")
    names = list(dict.fromkeys(name for row in rows for name in row))
    yield 0, names
    for n, row in enumerate(rows, 1):
        cells: list[Cell] = []
        for name in names:
            value = row.get(name)
            if isinstance(value, dict | list):
                raise Unreadable(
                    f"'{name[:40]}' holds a list or an object. Rows inside rows cannot be read "
                    "yet: export the orders and their lines as two flat lists.",
                    n,
                )
            cells.append(_plain(value))
        yield n, cells


def _plain(value: Any) -> Cell:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return value


# --------------------------------------------------------------------------- #
# Excel
# --------------------------------------------------------------------------- #

Sheets = dict[str, Callable[[], Iterator[Row]]]


def _number(value: float, number_format: str) -> Cell:
    """A number has the 15 digits Excel shows, not the noise behind them."""
    exact = Decimal(value) if isinstance(value, int) else Decimal(f"{value:.15g}")
    # 0.1 shown as 10% is not an amount of 0.10: as text it is refused.
    return f"{shown(exact * 100)}%" if "%" in number_format else exact


def _moment(value: datetime, number_format: str) -> Cell:
    """A day without a time stays one: it is not midnight."""
    value = (value + timedelta(microseconds=500_000)).replace(microsecond=0)
    if value.time() == time() and "h" not in number_format.lower():
        return value.date()
    return value


# A formula without a saved result: no value, and not an empty text either.
_NO_RESULT = re.compile(
    rb"<c\b(?![^>]*\bt=\"str\")[^>]*>\s*<f\b(?:[^>]*/>|[^>]*>[^<]*</f>)\s*(?:<v\s*/>|<v>\s*</v>)?\s*</c>"
)


def _xlsx(content: bytes) -> Sheets:
    archive = zipfile.ZipFile(io.BytesIO(content))
    if "xl/workbook.xml" not in archive.namelist():
        raise Unreadable(f"This is not an .xlsx file. {SAVE_AS}")
    if sum(info.file_size for info in archive.infolist()) > MAX_UNPACKED:
        raise Unreadable("The workbook is too large. Split it into several files.")
    book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)

    def rows_of(sheet: Any) -> Callable[[], Iterator[Row]]:
        def rows() -> Iterator[Row]:
            path = sheet._worksheet_path.lstrip("/")
            if _NO_RESULT.search(archive.read(path)):
                raise Unreadable(
                    "The sheet has formulas without a result. Open it in Excel and save it again."
                )
            sheet.reset_dimensions()  # some programs write a wrong size
            for n, cells in enumerate(sheet.iter_rows(), 1):
                yield n, [_xlsx_cell(cell) for cell in cells]

        return rows

    return {sheet.title: rows_of(sheet) for sheet in book.worksheets}


def _xlsx_cell(cell: Any) -> Cell:
    value = cell.value
    if value is None or isinstance(value, str | bool):
        return _plain(value)
    if isinstance(value, int | float):
        return _number(value, cell.number_format or "")
    if isinstance(value, datetime):
        return _moment(value, cell.number_format or "")
    return str(value)  # a time or a duration


def _xls(content: bytes) -> Sheets:
    quiet = io.StringIO()
    try:
        book = xlrd.open_workbook(file_contents=content, formatting_info=True, logfile=quiet)
    except xlrd.XLRDError:
        if "EncryptedPackage".encode("utf-16-le") in content:
            raise Unreadable("The workbook has a password. Save it without one.") from None
        raise

    def format_of(cell: Any) -> str:
        return book.format_map[book.xf_list[cell.xf_index].format_key].format_str

    def read(cell: Any) -> Cell:
        if cell.ctype == xlrd.XL_CELL_NUMBER:
            return _number(cell.value, format_of(cell))
        if cell.ctype == xlrd.XL_CELL_DATE:
            if cell.value < 1:  # a time without a day
                return str(timedelta(seconds=round(cell.value * 86400)))
            return _moment(xlrd.xldate_as_datetime(cell.value, book.datemode), format_of(cell))
        if cell.ctype == xlrd.XL_CELL_BOOLEAN:
            return _plain(bool(cell.value))
        if cell.ctype == xlrd.XL_CELL_ERROR:
            return xlrd.error_text_from_code.get(cell.value, "#ERROR")
        return cell.value  # text, or '' for an empty cell

    def rows_of(sheet: Any) -> Callable[[], Iterator[Row]]:
        return lambda: ((n + 1, [read(c) for c in sheet.row(n)]) for n in range(sheet.nrows))

    return {sheet.name: rows_of(sheet) for sheet in book.sheets()}


XLS_STARTS = (  # in a container, or bare as very old programs write it
    b"\xd0\xcf\x11\xe0",
    b"\x09\x08\x10\x00",
    b"\x09\x08\x08\x00",
    b"\x09\x04\x06\x00",
    b"\x09\x02\x06\x00",
    b"\x09\x00\x04\x00",
)


def _workbook(content: bytes) -> Sheets | None:
    """The sheets by name, or None if the file is not a workbook, whatever it is called."""
    if content.startswith(b"PK\x03\x04"):
        open_book = _xlsx
    elif content.startswith(XLS_STARTS):
        open_book = _xls
    else:
        return None
    return {name: _guarded(rows) for name, rows in _guard(lambda: open_book(content)).items()}


def _guard(read: Callable[[], Any]) -> Any:
    """Damaged workbooks fail in the readers in every possible way."""
    try:
        return read()
    except (Unreadable, StopIteration):
        raise
    except Exception as exc:
        if "encrypted" in str(exc).lower():
            raise Unreadable("The workbook has a password. Save it without one.") from None
        raise Unreadable(f"The workbook cannot be read. {SAVE_AS}") from exc


def _guarded(rows: Callable[[], Iterator[Row]]) -> Callable[[], Iterator[Row]]:
    def guarded() -> Iterator[Row]:
        reader = _guard(rows)
        while True:
            try:
                row = _guard(lambda: next(reader))
            except StopIteration:
                return
            yield row

    return guarded


# --------------------------------------------------------------------------- #
# Any file
# --------------------------------------------------------------------------- #


def _text(content: bytes) -> Iterator[Row]:
    not_a_table = "This is not an Excel, CSV or JSON file."
    try:
        text = _decode(content)
    except UnicodeDecodeError:
        raise Unreadable(not_a_table) from None
    if "\0" in text:
        raise Unreadable(not_a_table)
    start = text[:200].lstrip()
    if start.startswith("<"):  # what some POS programs call .xls
        raise Unreadable(f"This file holds a web page or XML, not a workbook. {SAVE_AS}")
    if re.match(r"\{|\[\s*(?![\sA-Za-z])", start) or start == "[":
        return _json(text)
    return _csv(text)


def _split(rows: Iterator[Row]) -> tuple[list[str], Iterator[Row]]:
    header = next(rows, (0, []))[1]
    return _names(header), (row for row in rows if any(shown(cell) for cell in row[1]))


def _from_first_filled(rows: Iterator[Row]) -> Iterator[Row]:
    filled = False
    for row in rows:
        filled = filled or any(shown(cell) for cell in row[1])
        if filled:
            yield row


def sheets(content: bytes) -> dict[str, tuple[list[str], int]]:
    """The sheets of a workbook that are not empty: column names and number of rows."""
    found = {}
    for name, rows in (_workbook(content) or {}).items():
        names, cells = _split(_from_first_filled(rows()))
        if names:
            found[name] = names, sum(1 for _ in cells)
    return found


def open_table(content: bytes, sheet: str | None = None) -> tuple[list[str], Iterator[Row]]:
    """The column names, and the rows that are not empty.

    A workbook with several filled sheets needs `sheet`. Raises Unreadable, also while the
    rows are read.
    """
    book = _workbook(content)
    if book is None:
        if sheet is not None:
            raise Unreadable("This file has no sheets.")
        return _split(_text(content))
    if sheet is None:
        filled = [name for name, rows in book.items() if any(_from_first_filled(rows()))]
        if len(filled) > 1:
            raise Unreadable(f"Choose one of the sheets: {', '.join(filled)}.")
        if not filled:
            return [], iter(())
        [sheet] = filled
    if sheet not in book:
        raise Unreadable(f"The workbook has no sheet '{sheet}'.")
    return _split(_from_first_filled(book[sheet]()))
