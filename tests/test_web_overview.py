from datetime import date, timedelta

import pytest

from pos_web.overview import last_week

TUESDAY = "2026-12-22"


def restaurant(first: str | None, last: str | None, paid: dict[str, int]):
    """A POS API whose paid orders are `paid`: day -> revenue, one order a day."""

    async def get(path: str):
        if path == "/data":
            return {"first_order": first, "last_order": last}
        if path == "/reports/sales":
            return {"date_from": TUESDAY}
        query = dict(pair.split("=") for pair in path.split("?")[1].split("&"))
        if path.startswith("/reports/top-items"):
            return [{"name": "Tea", "quantity": 3, "revenue": 60}]
        days = {d: r for d, r in paid.items() if query["date_from"] <= d <= query["date_to"]}
        total = sum(days.values())
        return {
            "rows": [{"key": d, "orders": 1, "revenue": r} for d, r in days.items()],
            "total_orders": len(days),
            "total_revenue": total,
            "avg_ticket": total / len(days) if days else 0,
        }

    return get


async def test_last_week_is_monday_to_sunday_with_closed_days():
    paid = {"2026-12-07": 50, "2026-12-14": 100, "2026-12-20": 20, "2026-12-21": 999}
    get = restaurant("2026-12-01T10:00:00+03:00", "2026-12-21T22:00:00+03:00", paid)
    week = (await last_week(get))["week"]
    assert week["is_last_week"]
    assert [d["date"] for d in week["days"]] == [f"2026-12-{n}" for n in range(14, 21)]
    assert [d["revenue"] for d in week["days"]] == [100, 0, 0, 0, 0, 0, 20]
    assert (week["revenue"], week["orders"], week["previous_revenue"]) == (120, 2, 50)


async def test_old_files_show_their_last_week():
    get = restaurant("2026-01-05T12:00:00+03:00", "2026-01-06T19:30:00+03:00", {"2026-01-06": 240})
    week = (await last_week(get))["week"]
    assert not week["is_last_week"]
    assert week["days"][0]["date"] == "2026-01-05"
    assert week["previous_revenue"] is None  # the data starts in this week


@pytest.mark.parametrize("first, last", [(None, None), (TUESDAY, TUESDAY)])
async def test_no_paid_orders_no_figures(first, last):
    assert await last_week(restaurant(first, last, {})) == {"week": None}


async def test_the_page_gets_the_figures_of_the_reports(pos_api):
    import httpx

    from pos_web.app import create_app

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        response = await http.get("/api/overview")
    assert response.status_code == 200
    week = response.json()["week"]
    if week:  # the test data is a week long: it may hold no complete one
        assert sum(d["orders"] for d in week["days"]) == week["orders"]
        monday = date.fromisoformat(week["days"][0]["date"])
        assert monday.weekday() == 0
        assert week["days"][6]["date"] == str(monday + timedelta(days=6))
