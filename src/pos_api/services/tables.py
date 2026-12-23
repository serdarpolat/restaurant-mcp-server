"""Files as tables of text: a header and rows, whatever wrote the file."""

import csv
import io
import re
import unicodedata
from collections.abc import Iterator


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


def _names(header: list[str]) -> list[str]:
    """The column names, each one once: a second 'Name' becomes 'Name (2)'."""
    names: list[str] = []
    for cell in header:
        name = first = re.sub(r"\s+", " ", cell).strip()[:80]
        n = 2
        while name and name in names:
            name, n = f"{first} ({n})", n + 1
        names.append(name)
    return names


def open_table(content: bytes) -> tuple[list[str], Iterator[tuple[int, list[str]]]]:
    """The column names, and (line in the file, cells) per row that is not empty.

    Raises Unreadable, also while the rows are read.
    """
    try:
        text = _decode(content)
    except UnicodeDecodeError:
        raise Unreadable("This is not a text file. Save it as CSV (UTF-8).") from None
    if "\0" in text or text.startswith("PK\x03\x04"):
        raise Unreadable("This is not a CSV file. Save it as CSV (UTF-8).")
    first = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)

    def rows() -> Iterator[tuple[int, list[str]]]:
        try:
            for cells in reader:
                if any(c.strip() for c in cells):
                    yield reader.line_num, cells
        except csv.Error as exc:
            raise Unreadable(f"The CSV cannot be read: {exc}.", reader.line_num) from None

    try:
        header = next(reader, [])
    except csv.Error as exc:
        raise Unreadable(f"The CSV cannot be read: {exc}.", reader.line_num) from None
    return _names(header), rows()
