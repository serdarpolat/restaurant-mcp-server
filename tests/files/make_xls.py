"""Makes pos.xls, which no package of this project can write:

uv run --no-project --with xlwt python tests/files/make_xls.py
"""

from datetime import date, datetime
from pathlib import Path

import xlwt

book = xlwt.Workbook()
styles = {
    datetime: xlwt.easyxf(num_format_str="DD/MM/YYYY HH:MM"),
    date: xlwt.easyxf(num_format_str="DD/MM/YYYY"),
}
percent = xlwt.easyxf(num_format_str="0%")
SHEETS = {
    "Products": [
        ["Product Name", "Group", "Sale Price"],
        ["Tea", "Drinks", 20],
        ["Soup", "Starters", 80.5],
    ],
    "Checks": [
        ["Check No", "Open Time", "Order Type", "Paid"],
        [1, datetime(2026, 4, 3, 12, 0), "To Go", True],
        [2, datetime(2026, 4, 3, 19, 30), "Table", False],
    ],
    "Check Items": [
        ["Check No", "Product", "Qty", "Unit Price"],
        [1, "Tea", 2, 20],
        [2, "Soup", 1, 80.5],
    ],
    "Odd": [["day", "share"], [date(2026, 4, 3), 0.1]],
    "Empty": [],
}
for name, rows in SHEETS.items():
    sheet = book.add_sheet(name)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            style = percent if value == 0.1 else styles.get(type(value), xlwt.Style.default_style)
            sheet.write(r, c, value, style)
book.save(Path(__file__).with_name("pos.xls"))
