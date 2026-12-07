"""The analytics layer: analytic tables, the aggregation engine, read-only SQL, dashboards."""

from datetime import date, timedelta

import pytest
from sqlmodel import func, select

from pos_api.db.models import Category, MenuItem, Order, OrderSource, OrderStatus
from pos_api.errors import Invalid
from pos_api.services import analytics, sqlquery
from pos_api.timeutil import today
from tests.helpers import find_item, free_table, modifier_id


def query(client, **body):
    return client.post("/analytics/query", json=body)


def sql(client, text, **body):
    return client.post("/analytics/sql", json={"sql": text, **body})


# --------------------------------------------------------------------------- #
# Data dictionary and tables
# --------------------------------------------------------------------------- #


def test_every_table_has_exactly_the_columns_the_dictionary_promises(session):
    data = analytics.Data(session)
    for name, (_, columns) in analytics.TABLES.items():
        rows = data.table(name)
        assert rows, f"{name} is empty in the demo data"
        assert list(rows[0]) == [c.name for c in columns], name


def test_schema_lists_tables_and_explains_one(client):
    overview = client.get("/analytics/schema").json()
    assert {"orders", "order_items", "customers", "shifts"} <= set(overview["tables"])
    assert "revenue" in overview["tables"]["orders"]["metrics"]
    assert set(overview["sql_views"]) == {"sales", "sold_items"}

    one = client.get("/analytics/schema", params={"table": "orders"}).json()["tables"]["orders"]
    assert one["columns"]["channel"].startswith("text:")
    assert "after discounts" in one["metrics"]["revenue"]

    unknown = client.get("/analytics/schema", params={"table": "invoices"})
    assert unknown.status_code == 422 and "orders" in unknown.json()["detail"]


def test_money_in_the_seed_adds_up(session):
    """What the reports rely on: VAT is inside the total, only marketplaces take a
    commission, and every line knows what it cost to make."""
    orders = analytics.Data(session).orders
    paid = [o for o in orders if o["status"] == "paid"]
    marketplaces = {"yemeksepeti", "getir", "trendyol"}
    assert all(abs(o["tax"] - o["total"] / 11) < 0.02 for o in paid)
    assert all((o["commission"] > 0) == (o["source"] in marketplaces) for o in paid if o["total"])
    assert all(o["cost"] > 0 for o in paid)
    assert all(o["table_name"] and o["guest_count"] for o in paid if o["channel"] == "dineIn")
    assert all(o["delivery_minutes"] for o in paid if o["channel"] == "delivery")


# --------------------------------------------------------------------------- #
# Periods
# --------------------------------------------------------------------------- #


def test_periods_resolve_to_local_days():
    t = today()
    monday = t - timedelta(days=t.weekday())
    assert analytics.resolve_period("today", None, None)[:2] == (t, t)
    assert analytics.resolve_period("last_week", None, None)[:2] == (
        monday - timedelta(days=7),
        monday - timedelta(days=1),
    )
    assert analytics.resolve_period("last 7 days", None, None)[:2] == (t - timedelta(days=6), t)
    assert analytics.resolve_period("last_14_days", None, None)[0] == t - timedelta(days=13)
    last_month = analytics.resolve_period("last_month", None, None)
    assert last_month[0].day == 1 and last_month[1] == t.replace(day=1) - timedelta(days=1)
    # explicit dates win; one date is that day; nothing at all is the last 30 days, and says so
    assert analytics.resolve_period("today", t - timedelta(days=3), None)[:2] == (
        t - timedelta(days=3),
        t - timedelta(days=3),
    )
    start, end, label = analytics.resolve_period(None, None, None)
    assert (start, end) == (t - timedelta(days=29), t) and "default" in label
    assert analytics.resolve_period("all_time", None, None)[:2] == (None, None)


@pytest.mark.parametrize("period", ["last_quarter", "last_0_days", "soon"])
def test_unknown_period_lists_the_valid_ones(period):
    with pytest.raises(Invalid, match="last_week|between 1 and"):
        analytics.resolve_period(period, None, None)


def test_reversed_dates_are_refused(client):
    r = query(
        client, dataset="orders", metrics=["revenue"], date_from="2026-05-02", date_to="2026-05-01"
    )
    assert r.status_code == 422 and "Swap" in r.json()["detail"]


# --------------------------------------------------------------------------- #
# The aggregation engine
# --------------------------------------------------------------------------- #


def test_revenue_agrees_with_the_classic_reports(client):
    yesterday = (today() - timedelta(days=1)).isoformat()
    z_report = client.get("/reports/daily-summary", params={"day": yesterday}).json()
    result = query(
        client, dataset="orders", metrics=["revenue", "orders", "discounts"], period="yesterday"
    ).json()
    assert result["date_from"] == result["date_to"] == yesterday
    assert result["totals"]["revenue"] == pytest.approx(z_report["net_sales"])
    assert result["totals"]["orders"] == z_report["orders_paid"]
    assert result["totals"]["discounts"] == pytest.approx(z_report["discounts"])
    assert result["filters"] == {"status": "paid"}  # the default is said, not hidden


def test_group_by_shares_and_sorting(client):
    body = {
        "dataset": "orders",
        "metrics": ["revenue", "revenue_share_pct"],
        "period": "last_7_days",
    }
    by_channel = query(client, **body, group_by=["channel"]).json()
    rows = by_channel["rows"]
    assert {r["channel"] for r in rows} == {"dineIn", "pickup", "delivery"}
    assert [r["revenue"] for r in rows] == sorted((r["revenue"] for r in rows), reverse=True)
    assert sum(r["revenue_share_pct"] for r in rows) == pytest.approx(100, abs=0.3)
    assert sum(r["revenue"] for r in rows) == pytest.approx(by_channel["totals"]["revenue"])

    by_day = query(client, **body, group_by=["date"]).json()["rows"]
    assert [r["date"] for r in by_day] == sorted(r["date"] for r in by_day)  # time runs forward

    by_weekday = query(client, **body, group_by=["weekday"]).json()["rows"]
    order = [analytics.WEEKDAYS.index(r["weekday"]) for r in by_weekday]
    assert order == sorted(order)

    worst = query(client, **body, group_by=["channel"], order="asc", limit=1).json()
    assert worst["rows"][0]["channel"] == rows[-1]["channel"]
    assert worst["truncated"] and worst["row_count"] == 3
    assert worst["totals"] == by_channel["totals"]  # totals ignore the limit


def test_filters_match_names_loosely_and_combine(client):
    base = {"dataset": "order_items", "metrics": ["quantity"], "period": "last_7_days"}
    adana = query(client, **base, group_by=["item"], filters={"item": "adana"}).json()
    assert [r["item"] for r in adana["rows"]] == ["Adana Kebab"]

    two = query(client, **base, group_by=["item"], filters={"item": ["Tea", "Ayran"]}).json()
    assert {r["item"] for r in two["rows"]} == {"Tea", "Ayran"}

    everything = query(client, **base).json()["totals"]["quantity"]
    without = query(client, **base, filters={"item": {"not": "Tea"}}).json()["totals"]["quantity"]
    tea = query(client, **base, filters={"item": "Tea"}).json()["totals"]["quantity"]
    assert everything == without + tea

    big = query(
        client,
        dataset="orders",
        metrics=["orders", "min_ticket"],
        period="last_7_days",
        filters={"total": {"min": 3000}, "channel": "dineIn"},
    ).json()
    assert big["totals"]["orders"] > 0 and big["totals"]["min_ticket"] >= 3000


def test_voided_and_cancelled_rows_are_reachable_by_filtering_status(client):
    base = {"dataset": "orders", "metrics": ["orders"], "period": "last_7_days"}
    paid = query(client, **base).json()["totals"]["orders"]
    cancelled = query(client, **base, filters={"status": "cancelled"}).json()["totals"]["orders"]
    by_status = query(
        client, **base, group_by=["status"], filters={"status": ["paid", "cancelled"]}
    )
    assert {r["status"]: r["orders"] for r in by_status.json()["rows"]} == {
        "paid": paid,
        "cancelled": cancelled,
    }


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"dataset": "sales", "metrics": ["revenue"]}, "Unknown dataset 'sales'"),
        ({"dataset": "orders", "metrics": ["revenu"]}, "Did you mean revenue"),
        ({"dataset": "orders", "metrics": []}, "at least one metric"),
        (
            {"dataset": "orders", "metrics": ["revenue"], "group_by": ["chanel"]},
            "Did you mean channel",
        ),
        (
            {"dataset": "orders", "metrics": ["revenue"], "filters": {"channel": "drone"}},
            "Values present: delivery, dineIn, pickup",
        ),
        (
            {"dataset": "orders", "metrics": ["revenue"], "filters": {"total": "a lot"}},
            "needs a number",
        ),
        (
            {
                "dataset": "orders",
                "metrics": ["revenue"],
                "group_by": ["channel"],
                "sort_by": "tips",
            },
            "sort_by must be one of",
        ),
        (
            {
                "dataset": "orders",
                "metrics": ["revenue"],
                "group_by": ["date", "hour", "area", "staff"],
            },
            "At most 3",
        ),
    ],
)
def test_a_wrong_name_is_answered_with_the_valid_ones(client, body, expected):
    r = query(client, **body)
    assert r.status_code == 422
    assert expected.lower() in r.json()["detail"].lower()


def test_a_quiet_period_and_a_narrow_filter_are_empty_answers(client, session):
    """Found asking live at five past midnight: 'today' had no orders yet, and the hidden
    status = paid filter answered "No rows have status = 'paid'" instead of zero."""
    for order in session.exec(select(Order)).all():
        order.opened_at -= timedelta(days=400)
    session.commit()
    quiet = query(client, dataset="orders", metrics=["orders", "revenue"], period="today")
    assert quiet.status_code == 200 and quiet.json()["totals"] == {"orders": 0, "revenue": 0}
    lines = query(
        client, dataset="order_items", metrics=["quantity"], group_by=["item"], period="today"
    )
    assert lines.status_code == 200 and lines.json()["rows"] == []


def test_a_filter_is_checked_against_the_table_not_the_rows_left(client):
    # No pickup order has a table: the second filter leaves nothing, and that is an answer.
    r = query(
        client,
        dataset="orders",
        metrics=["orders"],
        period="last_7_days",
        filters={"channel": "pickup", "area": "Garden"},
    )
    assert r.status_code == 200 and r.json()["totals"]["orders"] == 0


def test_words_that_name_nothing_do_not_match_everything(client):
    """'1.5 Portion' is all filler words for the menu search ('portion', a number): matched
    word by word it selected every row, so {'not': '1.5 Portion'} excluded everything."""
    base = {"dataset": "order_items", "metrics": ["quantity"], "period": "last_7_days"}
    adana = {"item": "Adana Kebab"}
    everything = query(client, **base, filters=adana).json()["totals"]["quantity"]
    large = query(client, **base, filters={**adana, "options": "1.5 Portion"}).json()
    rest = query(client, **base, filters={**adana, "options": {"not": "1.5 Portion"}}).json()
    assert 0 < large["totals"]["quantity"] < everything
    assert large["totals"]["quantity"] + rest["totals"]["quantity"] == everything


def test_tables_without_dates_ignore_the_period(client):
    r = query(client, dataset="customers", metrics=["customers"], group_by=["type"], period="today")
    result = r.json()
    assert "not applicable" in result["period"]
    counts = {row["type"]: row["customers"] for row in result["rows"]}
    assert counts["registered"] == 400 and counts["guest"] > 0


# --------------------------------------------------------------------------- #
# Read-only SQL
# --------------------------------------------------------------------------- #


def test_sql_answers_a_question_no_report_has(client):
    result = sql(
        client,
        """
        SELECT customer, item, SUM(quantity) AS qty
        FROM sold_items WHERE customer_type = 'registered'
        GROUP BY 1, 2 ORDER BY qty DESC LIMIT 5
        """,
    ).json()
    assert result["columns"] == ["customer", "item", "qty"]
    assert len(result["rows"]) == 5 and result["rows"][0]["qty"] >= result["rows"][4]["qty"]
    assert "all_time" in result["period"]


def test_sql_views_joins_and_periods(client, session):
    paid = session.exec(select(func.count()).where(Order.status == OrderStatus.paid)).one()
    assert sql(client, "SELECT COUNT(*) AS n FROM sales").json()["rows"] == [{"n": paid}]

    joined = sql(
        client,
        "SELECT s.role, COUNT(DISTINCT o.order_id) AS orders FROM sales o "
        "JOIN staff s ON s.staff = o.staff GROUP BY 1",
    ).json()
    assert {r["role"] for r in joined["rows"]} == {"waiter", "cashier"}

    yesterday = (today() - timedelta(days=1)).isoformat()
    cut = sql(
        client, "SELECT MIN(date) AS a, MAX(date) AS b FROM orders", period="yesterday"
    ).json()
    assert cut["rows"] == [{"a": yesterday, "b": yesterday}]
    assert cut["tables_read"] == {"orders": "this period"}

    local = sql(client, "SELECT today() AS d FROM menu LIMIT 1").json()
    assert local["rows"] == [{"d": today().isoformat()}]


def test_sql_row_limit(client):
    result = sql(client, "SELECT order_id FROM orders", limit=7).json()
    assert result["row_count"] == 7 and result["truncated"] is True


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("DELETE FROM orders", "Only SELECT"),
        ("UPDATE orders SET total = 0", "Only SELECT"),
        ("DROP TABLE orders", "Only SELECT"),
        ("SELECT 1 FROM orders; DROP TABLE orders", "One statement only"),
        ("PRAGMA table_info(orders)", "Only SELECT"),
        ("ATTACH DATABASE 'x.db' AS x", "Only SELECT"),
        ("WITH gone AS (SELECT 1) DELETE FROM orders", "Only reading is allowed"),
        ("SELECT load_extension('evil') FROM orders", "Only reading is allowed"),
        ("SELECT 1", "reads none of the tables"),
        ("SELECT nope FROM orders", "no such column"),
        ("SELECT * FROM invoices JOIN orders", "no such table"),
        ("", "Empty query"),
    ],
)
def test_sql_refuses_everything_but_one_select(client, session, text, expected):
    before = session.exec(select(func.count()).select_from(Order)).one()
    r = sql(client, text)
    assert r.status_code == 422, r.text
    assert expected.lower() in r.json()["detail"].lower()
    assert session.exec(select(func.count()).select_from(Order)).one() == before


def test_sql_comments_and_semicolons_inside_text_are_fine(client):
    result = sql(
        client,
        "-- how many\nSELECT COUNT(*) AS n /* all */ FROM menu WHERE item <> 'a;b';",
    )
    assert result.status_code == 200 and result.json()["rows"][0]["n"] > 30


def test_a_runaway_query_is_stopped(client, monkeypatch):
    monkeypatch.setattr(sqlquery, "TIMEOUT_SECONDS", 0.05)
    r = sql(
        client,
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) "
        "SELECT COUNT(*) FROM n, menu",
    )
    assert r.status_code == 422 and "was stopped" in r.json()["detail"]


# --------------------------------------------------------------------------- #
# Dashboards
# --------------------------------------------------------------------------- #


def test_overview_is_one_consistent_profit_and_loss(client):
    o = client.get("/analytics/overview", params={"period": "last_7_days"}).json()
    assert o["days"] == 7 and o["date_to"] == today().isoformat()
    pl = o["profit_and_loss"]
    assert pl["revenue"] == o["sales"]["revenue"] > 0
    expected = (
        pl["revenue"]
        - pl["tax"]
        - pl["food_cost"]
        - pl["marketplace_commission"]
        - pl["labor_cost"]
        - pl["expenses"]
        - pl["waste"]
        - pl["refunds"]
    )
    assert pl["operating_profit"] == pytest.approx(expected, abs=0.05)
    assert pl["prime_cost"] == pytest.approx(pl["food_cost"] + pl["labor_cost"], abs=0.02)
    assert 10 < pl["food_cost_pct"] < 45 and 3 < pl["labor_cost_pct"] < 40

    engine = query(client, dataset="orders", metrics=["revenue", "cost"], period="last_7_days")
    assert engine.json()["totals"] == {
        "revenue": pl["revenue"],
        "cost": pytest.approx(pl["food_cost"], abs=0.05),
    }
    assert sum(r["revenue"] for r in o["by_channel"]) == pytest.approx(pl["revenue"])
    assert sum(r["amount"] for r in o["by_payment_method"]) == pytest.approx(pl["revenue"])
    assert o["trend_by"] == "date" and 6 <= len(o["trend"]) <= 7  # today may be empty yet
    assert o["best_day"]["revenue"] >= o["worst_day"]["revenue"]
    assert len(o["top_items"]) == 5
    assert o["operations"]["avg_kitchen_minutes"] > 0 and o["operations"]["avg_rating"] > 1


def test_overview_compares_with_the_period_before(client):
    o = client.get("/analytics/overview", params={"period": "yesterday"}).json()
    before = o["vs_previous_period"]
    day = (today() - timedelta(days=2)).isoformat()
    assert before["date_from"] == before["date_to"] == day
    previous = query(client, dataset="orders", metrics=["revenue"], date_from=day).json()
    assert before["revenue"]["previous"] == previous["totals"]["revenue"]
    assert before["revenue"]["change"] == pytest.approx(
        o["sales"]["revenue"] - previous["totals"]["revenue"], abs=0.02
    )

    everything = client.get("/analytics/overview", params={"period": "all_time"}).json()
    assert "vs_previous_period" not in everything and everything["days"] == 7


def test_menu_performance_shows_the_item_nobody_ordered(client, session):
    category = session.exec(select(Category)).first()
    session.add(MenuItem(category_id=category.id, name="Quince Dessert", price=120))
    session.commit()

    menu = client.get(
        "/analytics/menu", params={"period": "last_7_days", "sort_by": "quantity", "order": "asc"}
    ).json()
    assert menu["items"][0]["item"] == "Quince Dessert"
    assert menu["items"][0]["quantity"] == 0 and menu["items"][0]["class"] == "not_sold"
    assert menu["not_sold"] == ["Quince Dessert"]
    assert set(menu["by_class"]) <= {"star", "plowhorse", "puzzle", "dog", "not_sold"}
    assert sum(c["revenue"] for c in menu["by_category"]) == pytest.approx(
        menu["totals"]["revenue"]
    )
    sold = [i for i in menu["items"] if i["quantity"]]
    assert all(i["profit"] < i["revenue"] and i["avg_prep_minutes"] > 0 for i in sold)

    # the classic report agrees: the least sold item is the one that sold nothing
    week = {"date_from": (today() - timedelta(days=6)).isoformat(), "date_to": today().isoformat()}
    least = client.get("/reports/top-items", params={**week, "order": "asc", "limit": 3}).json()
    assert least[0]["name"] == "Quince Dessert" and least[0]["quantity"] == 0
    best = client.get("/reports/top-items", params={**week, "limit": 3}).json()
    assert best[0]["quantity"] >= best[-1]["quantity"] > 0

    drinks = client.get(
        "/analytics/menu", params={"period": "last_7_days", "category": "beverages"}
    )
    assert {i["category"] for i in drinks.json()["items"]} == {"Beverages"}
    unknown = client.get("/analytics/menu", params={"category": "sushi"})
    assert unknown.status_code == 422 and "Kebabs" in unknown.json()["detail"]


def test_customers_the_base_and_one_profile(client):
    base = client.get("/analytics/customers", params={"period": "last_7_days", "limit": 5}).json()
    summary, top = base["summary"], base["customers"]
    assert summary["registered_customers"] == 400
    assert 0 < summary["repeat_customers"] <= summary["active_in_period"] <= 400
    assert len(top) == 5 and top[0]["total_spent"] >= top[4]["total_spent"]
    assert all(c["usual_item"] and c["usual_item_quantity"] > 0 for c in top)
    assert all(c["signature_times_the_average"] > 1 for c in top if c["signature_item"])
    assert sum(base["segments"]["counts"].values()) == 400

    best = top[0]
    profile = client.get(
        "/analytics/customers",
        params={"period": "last_7_days", "customer": str(best["customer_id"])},
    ).json()
    assert profile["customer"]["customer"] == best["customer"]
    assert "email" not in profile["customer"]
    assert profile["in_period"]["orders"] == best["orders"]
    assert profile["in_period"]["total_spent"] == best["total_spent"]
    assert profile["usual_items"][0]["item"] == best["usual_item"]
    assert profile["usual_items"][0]["quantity"] == best["usual_item_quantity"]
    assert profile["recent_orders"][0]["items"]
    assert sum(c["orders"] for c in profile["by_channel"]) == best["orders"]

    by_orders = client.get(
        "/analytics/customers", params={"period": "last_7_days", "sort_by": "orders"}
    )
    counts = [c["orders"] for c in by_orders.json()["customers"]]
    assert counts == sorted(counts, reverse=True)


def test_two_customers_with_one_name_are_two_rows(client):
    """Of 400 demo customers 57 share a name with another one. Grouped by name, 'Jennifer
    Lee' led the best customers as the sum of two people; the dashboard counted them apart."""
    args = {"dataset": "orders", "metrics": ["revenue"], "period": "all_time", "limit": 1000}
    by_name = query(client, **args, group_by=["customer"], filters={"customer_type": "registered"})
    rows = by_name.json()["rows"]
    assert all("customer_id" in row for row in rows)
    ids = [row["customer_id"] for row in rows]
    names = [row["customer"] for row in rows]
    assert len(ids) == len(set(ids)) and len(set(names)) < len(names)
    board = client.get("/analytics/customers", params={"period": "all_time", "limit": 5}).json()
    assert [r["customer_id"] for r in rows[:5]] == [c["customer_id"] for c in board["customers"]]
    # asked for explicitly, the id is not added a second time
    both = query(client, **args, group_by=["customer_id", "customer"]).json()
    assert list(both["rows"][0]) == ["customer_id", "customer", "revenue"]
    note = client.get("/analytics/schema", params={"table": "orders"}).json()
    assert "share a name" in note["tables"]["orders"]["columns"]["customer"]


def test_an_ambiguous_customer_name_asks_which_one(client):
    r = client.get("/analytics/customers", params={"customer": "john"})
    assert r.status_code == 422
    assert "customers match 'john'" in r.json()["detail"] and "(id " in r.json()["detail"]
    nobody = client.get("/analytics/customers", params={"customer": "Zaphod Beeblebrox"})
    assert nobody.status_code == 422 and "No customer matches" in nobody.json()["detail"]


def test_item_pairs(client):
    pairs = client.get("/analytics/pairs", params={"period": "last_7_days", "limit": 10}).json()
    rows = pairs["pairs"]
    assert rows and rows[0]["orders_together"] >= rows[-1]["orders_together"]
    assert all(r["item_a"] < r["item_b"] and r["lift"] > 0 for r in rows)
    assert all(r["orders_together"] <= pairs["orders_analyzed"] for r in rows)

    desserts = client.get(
        "/analytics/pairs",
        params={"period": "last_7_days", "item": "adana", "category": "desserts"},
    ).json()
    assert desserts["item"] == "Adana Kebab"
    assert desserts["pairs"] and {p["category"] for p in desserts["pairs"]} == {"Desserts"}
    assert all(p["orders_together"] <= desserts["orders_with_item"] for p in desserts["pairs"])

    vague = client.get("/analytics/pairs", params={"item": "kebab"})
    assert vague.status_code == 422 and "several items" in vague.json()["detail"]


def test_labor_report_ties_wages_to_sales(client):
    labor = client.get("/analytics/labor", params={"period": "last_7_days"}).json()
    summary, staff = labor["summary"], labor["staff"]
    assert summary["labor_cost"] == pytest.approx(sum(s["labor_cost"] for s in staff), abs=0.5)
    assert sum(r["labor_cost"] for r in labor["by_role"]) == pytest.approx(
        summary["labor_cost"], abs=0.5
    )
    assert {r["role"] for r in labor["by_role"]} == {
        "waiter",
        "cashier",
        "manager",
        "chef",
        "courier",
    }
    waiters = [s for s in staff if s["role"] == "waiter"]
    couriers = [s for s in staff if s["role"] == "courier"]
    assert all(s["orders"] > 0 and s["revenue_per_hour"] > 0 for s in waiters)
    assert all(s["deliveries"] > 0 and s["avg_delivery_minutes"] > 10 for s in couriers)
    overview = client.get("/analytics/overview", params={"period": "last_7_days"}).json()
    assert overview["profit_and_loss"]["labor_cost"] == pytest.approx(
        summary["labor_cost"], abs=0.05
    )
    assert len(labor["by_weekday"]) >= 6 and labor["by_hour"]


def test_inventory_report_says_what_to_order(client):
    stock = client.get("/analytics/inventory", params={"period": "last_7_days"}).json()
    rows = stock["ingredients"]
    assert len(rows) == 30
    low = stock["summary"]["below_reorder_level"]
    assert low and set(low) <= set(stock["summary"]["to_order"])
    used = [r for r in rows if r["used_per_day"] > 0]
    assert used and all(r["days_of_stock_left"] is not None for r in used)
    assert [r["days_of_stock_left"] for r in used] == sorted(r["days_of_stock_left"] for r in used)
    assert stock["summary"]["purchase_value"] == pytest.approx(
        sum(s["purchase_value"] for s in stock["by_supplier"]), abs=0.5
    )

    beef = client.get("/analytics/inventory", params={"ingredient": "ground beef"}).json()
    assert [r["ingredient"] for r in beef["ingredients"]] == ["Ground Beef"]


@pytest.mark.parametrize("period", ["last_7_days", "today", "all_time"])
def test_service_quality_report(client, period):
    report = client.get("/analytics/service", params={"period": period}).json()
    assert set(report) >= {"kitchen", "delivery", "ratings", "problems", "reservations"}
    if period != "today":  # a quiet morning has no deliveries or reviews yet; it still answers
        stations = {r["station"] for r in report["kitchen"]["by_station"]}
        assert stations == {"grill", "oven", "hot", "cold", "dessert", "bar"}
        assert report["delivery"]["overall"]["orders"] > 0
        assert {r["rating"] for r in report["ratings"]["distribution"]} <= {1, 2, 3, 4, 5}
        assert report["reservations"]["overall"]["reservations"] > 0


def test_a_period_with_no_data_is_an_empty_answer_not_an_error(client, session):
    for order in session.exec(select(Order)).all():
        order.opened_at -= timedelta(days=400)
    session.commit()
    for path in ("overview", "menu", "customers", "pairs", "labor", "inventory", "service"):
        r = client.get(f"/analytics/{path}", params={"period": "today"})
        assert r.status_code == 200, (path, r.text)
    assert (
        client.get("/analytics/overview", params={"period": "today"}).json()["sales"]["orders"] == 0
    )


# --------------------------------------------------------------------------- #
# Reservations and order progress
# --------------------------------------------------------------------------- #


def test_reservations_are_listed_by_day(client):
    day = (today() - timedelta(days=1)).isoformat()
    rows = client.get("/reservations", params={"date_from": day}).json()
    assert rows and all(r["reserved_for"].startswith(day) for r in rows)
    assert [r["reserved_for"] for r in rows] == sorted(r["reserved_for"] for r in rows)
    assert {r["status"] for r in rows} <= {"completed", "cancelled", "no_show"}

    one = client.get("/reservations", params={"date_from": day, "table": rows[0]["table"]}).json()
    assert one and {r["table"] for r in one} == {rows[0]["table"]}
    unknown = client.get("/reservations", params={"table": "Roof 9"})
    assert unknown.status_code == 422 and "Hall 1" in unknown.json()["detail"]

    ahead = client.get(
        "/reservations",
        params={
            "date_from": today().isoformat(),
            "date_to": (today() + timedelta(days=7)).isoformat(),
            "status": "booked",
        },
    ).json()
    assert ahead and all(r["status"] == "booked" for r in ahead)


def test_an_order_moves_from_the_kitchen_to_the_table(client):
    adana = find_item(client, "Adana Kebab")
    ayran = find_item(client, "Ayran")
    order = client.post(
        "/orders",
        json={
            "channel": "dineIn",
            "table_id": free_table(client)["id"],
            "guest_count": 2,
            "items": [
                {
                    "menu_item_id": adana["id"],
                    "quantity": 1,
                    "modifier_ids": [modifier_id(client, adana["id"], "Spicy")],
                },
                {"menu_item_id": ayran["id"], "quantity": 2},
            ],
        },
    ).json()
    assert order["guest_count"] == 2 and order["source"] == "in_store"
    assert [i["kitchen_status"] for i in order["items"]] == ["preparing", "preparing"]
    assert order["all_served"] is False

    drink = next(i for i in order["items"] if i["name"] == "Ayran")
    path = f"/orders/{order['id']}/progress"
    order = client.post(path, json={"stage": "served", "item_ids": [drink["id"]]}).json()
    assert {i["name"]: i["kitchen_status"] for i in order["items"]} == {
        "Adana Kebab": "preparing",
        "Ayran": "served",
    }
    order = client.post(path, json={"stage": "ready"}).json()  # never moves a line backwards
    assert {i["name"]: i["kitchen_status"] for i in order["items"]} == {
        "Adana Kebab": "ready",
        "Ayran": "served",
    }
    order = client.post(path, json={"stage": "served"}).json()
    assert order["all_served"] is True
    assert client.post(path, json={"stage": "served", "item_ids": [999999]}).status_code == 404

    waiting = sql(
        client,
        f"SELECT item, kitchen_status FROM order_items WHERE order_id = {order['id']} ORDER BY item",
    ).json()["rows"]
    assert waiting == [
        {"item": "Adana Kebab", "kitchen_status": "served"},
        {"item": "Ayran", "kitchen_status": "served"},
    ]


def test_payment_records_tip_tax_and_commission(client, session):
    ayran = find_item(client, "Ayran")
    order = client.post(
        "/orders",
        json={
            "channel": "delivery",
            "source": "getir",
            "items": [{"menu_item_id": ayran["id"], "quantity": 10}],
        },
    ).json()
    paid = client.post(
        f"/orders/{order['id']}/pay", json={"method": "credit_card", "tip": 25}
    ).json()
    total = 10 * ayran["price"]
    assert paid["total"] == total and paid["tip"] == 25
    assert paid["tax"] == pytest.approx(total / 11, abs=0.01)
    assert paid["commission"] == pytest.approx(total * 0.16, abs=0.01)
    assert paid["all_served"] is True
    row = session.get(Order, order["id"])
    assert row.source == OrderSource.getir

    line = sql(
        client,
        f"SELECT total, tip, commission, cost, profit FROM orders WHERE order_id = {order['id']}",
    ).json()["rows"][0]
    assert line["tip"] == 25 and 0 < line["cost"] < total
    assert line["profit"] == pytest.approx(total - line["cost"] - line["commission"], abs=0.02)


def test_a_database_from_an_older_version_is_rebuilt(tmp_path, monkeypatch):
    """The demo data has no migrations: a database without the newer columns (an order's
    source, tips, kitchen times...) used to fail on the first query after an update."""
    from sqlalchemy import text
    from sqlmodel import create_engine

    from pos_api.db.seed import ensure_demo_data, schema_outdated

    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    assert schema_outdated(eng) is False  # brand new: nothing to upgrade
    with eng.begin() as connection:
        connection.execute(text("CREATE TABLE orders (id INTEGER PRIMARY KEY, total NUMERIC)"))
        connection.execute(text("INSERT INTO orders (id, total) VALUES (1, 10)"))
    assert schema_outdated(eng) is True

    monkeypatch.setenv("POS_DEMO_REFRESH", "0")
    with pytest.raises(SystemExit, match="older version"):
        ensure_demo_data(eng, days=2)
    monkeypatch.delenv("POS_DEMO_REFRESH")
    assert ensure_demo_data(eng, days=2) == "upgraded"
    assert schema_outdated(eng) is False
    assert ensure_demo_data(eng, days=2) == "fresh"
    eng.dispose()


def test_the_labor_report_names_the_best_waiter_of_each_figure(client):
    """`staff` lists everybody by role, most of them without tips: asked who collected the
    most, a model named the last waiter in the list."""
    labor = client.get("/analytics/labor", params={"period": "last_7_days"}).json()
    waiters = [p for p in labor["staff"] if p["role"] == "waiter"]
    best = labor["best_waiters"]
    assert best["most_tips"]["tips"] == max(w["tips"] for w in waiters)
    assert best["most_revenue"]["revenue"] == max(w["revenue"] for w in waiters)
    assert best["most_tips"]["staff"] in {w["staff"] for w in waiters}
    assert any("not per cook" in note for note in labor["notes"])


def test_a_period_name_is_resolved_in_one_place(client):
    week = client.get("/analytics/period", params={"period": "last_week"}).json()
    start, end = date.fromisoformat(week["date_from"]), date.fromisoformat(week["date_to"])
    assert start.weekday() == 0 and (end - start).days == 6 and week["days"] == 7
    assert client.get("/analytics/period", params={"period": "next_week"}).status_code == 422


def test_sql_text_compares_without_case(client):
    """The model had found the right query at last, wrote 'flatbread' for 'Flatbread', got no
    rows and told the user it could not tell."""
    lower = sql(client, "SELECT item FROM recipes WHERE ingredient = 'flatbread'").json()
    exact = sql(client, "SELECT item FROM recipes WHERE ingredient = 'Flatbread'").json()
    assert lower["rows"] == exact["rows"] and len(exact["rows"]) > 1


def test_an_ingredient_says_which_menu_items_use_it(client):
    report = client.get("/analytics/inventory", params={"ingredient": "flatbread"}).json()
    [row] = report["ingredients"]
    used = sql(client, "SELECT DISTINCT item FROM recipes WHERE ingredient = 'Flatbread'").json()
    assert row["used_in_menu_items"] == sorted(r["item"] for r in used["rows"])
    everything = client.get("/analytics/inventory").json()
    assert "used_in_menu_items" not in everything["ingredients"][0]  # only when asked for one


def test_the_overview_says_why_discounts_were_given(client):
    overview = client.get("/analytics/overview", params={"period": "all_time"}).json()
    reasons = overview["discounts_by_reason"]
    assert reasons and {"discount_reason", "orders", "discounts"} <= set(reasons[0])
    assert round(sum(r["discounts"] for r in reasons), 2) == overview["sales"]["discounts"]
