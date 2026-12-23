"""The figures on the start page: the last complete week, straight from the POS reports."""

from collections.abc import Awaitable, Callable
from datetime import date, timedelta


async def last_week(get: Callable[[str], Awaitable]) -> dict:
    """Monday to Sunday of last week. When the data ends before it (imported files), the
    last week that has orders: `is_last_week` tells the page which of the two it is."""
    data = await get("/data")
    if not data["last_order"]:
        return {"week": None}
    # Without dates the report is about today, on the restaurant's clock.
    today = date.fromisoformat((await get("/reports/sales"))["date_from"])
    monday = today - timedelta(days=today.weekday() + 7)
    first, last = (date.fromisoformat(data[key][:10]) for key in ("first_order", "last_order"))
    is_last_week = last >= monday
    if not is_last_week:
        monday = last - timedelta(days=last.weekday())
    sunday, before = monday + timedelta(days=6), monday - timedelta(days=7)

    sales = await get(f"/reports/sales?date_from={monday}&date_to={sunday}")
    if not sales["total_orders"]:
        return {"week": None}
    previous = None
    if first <= before:  # half a week is nothing to compare with
        report = await get(
            f"/reports/sales?date_from={before}&date_to={monday - timedelta(days=1)}"
        )
        previous = float(report["total_revenue"])
    items = await get(f"/reports/top-items?date_from={monday}&date_to={sunday}&limit=10")
    by_day = {row["key"]: row for row in sales["rows"]}
    days = []
    for n in range(7):
        key = (monday + timedelta(days=n)).isoformat()
        row = by_day.get(key, {"orders": 0, "revenue": 0})
        days.append({"date": key, "orders": row["orders"], "revenue": float(row["revenue"])})
    return {
        "week": {
            "is_last_week": is_last_week,
            "days": days,
            "orders": sales["total_orders"],
            "revenue": float(sales["total_revenue"]),
            "average": float(sales["avg_ticket"]),
            "previous_revenue": previous,
            "top_items": [{"name": i["name"], "quantity": i["quantity"]} for i in items],
        }
    }
