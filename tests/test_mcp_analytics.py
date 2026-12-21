"""The analytics tools end to end: MCP client -> MCP server -> POS API -> SQLite."""

import json
from datetime import date, timedelta

import pytest
from mcp.types import ElicitResult

from pos_api.timeutil import today
from pos_mcp.server import ANALYTICS_TOOLS, WRITE_TOOLS, mcp, tools_left_out
from tests.test_mcp import Client, call, data

READ_ONLY = [
    "get_business_overview",
    "get_menu_performance",
    "get_customer_insights",
    "get_item_pairs",
    "get_labor_report",
    "get_inventory_report",
    "get_service_quality",
    "describe_data",
    "analyze",
    "query_data",
    "list_reservations",
]


async def test_analytics_tools_are_read_only_and_progress_is_a_write(pos_api):
    async with Client(mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert all(tools[name].annotations.read_only_hint is True for name in READ_ONLY)
    progress = tools["update_order_progress"].annotations
    assert progress.read_only_hint is False and progress.destructive_hint is False


async def test_toolsets_split_the_tools_by_job(pos_api):
    async with Client(mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert tools_left_out("all") == set()
    assert tools_left_out("analytics") == WRITE_TOOLS <= set(tools)
    assert tools_left_out("service") == ANALYTICS_TOOLS <= set(tools)
    # the analytics toolset is exactly the tools that cannot change anything
    assert {n for n, t in tools.items() if not t.annotations.read_only_hint} == WRITE_TOOLS
    with pytest.raises(SystemExit, match="Unknown toolset"):
        tools_left_out("everything")


@pytest.mark.parametrize("tool", READ_ONLY[:7])
async def test_every_dashboard_answers_with_the_days_it_covers(pos_api, tool):
    async with Client(mcp) as client:
        result = data(await client.call_tool(tool, {"period": "last_week"}))
        default = data(await client.call_tool(tool, {}))
    # the restaurant's own day, not the machine's: a CI runner in UTC is still in last
    # week while Istanbul is already on Monday
    monday = today() - timedelta(days=today().weekday())
    assert result["period"] == "last_week"
    assert date.fromisoformat(result["date_to"]) - date.fromisoformat(result["date_from"]) == (
        timedelta(days=6)
    )
    assert abs((date.fromisoformat(result["date_to"]) - (monday - timedelta(days=1))).days) <= 1
    assert "default" in default["period"] and default["days"] == 30


async def test_the_questions_the_project_exists_for(pos_api):
    """Best and least sold item last week, what a customer usually orders, revenue."""
    async with Client(mcp) as client:
        menu = data(
            await client.call_tool(
                "get_menu_performance", {"period": "last_7_days", "sort_by": "quantity"}
            )
        )
        worst = data(
            await client.call_tool(
                "get_menu_performance",
                {"period": "last_7_days", "sort_by": "quantity", "order": "asc", "limit": 1},
            )
        )
        customers = data(await client.call_tool("get_customer_insights", {"period": "last_7_days"}))
        best_customer = customers["customers"][0]
        profile = data(
            await client.call_tool(
                "get_customer_insights",
                {"period": "last_7_days", "customer": str(best_customer["customer_id"])},
            )
        )
        overview = data(await client.call_tool("get_business_overview", {"period": "last_7_days"}))
        sales = data(
            await client.call_tool(
                "get_sales_report", {"date_from": -6, "date_to": "today", "group_by": "channel"}
            )
        )

    assert menu["items"][0]["quantity"] >= menu["items"][-1]["quantity"]
    assert worst["items"][0]["item"] == menu["items"][-1]["item"]
    assert profile["usual_items"][0]["item"] == best_customer["usual_item"]
    # not only what everybody drinks: the item this customer orders far more than others
    assert profile["signature_item"]["item"] == best_customer["signature_item"]
    assert profile["signature_item"]["times_the_average_guest"] > 1
    # the dashboard and the classic report read the same money (and dates may be ints: -6)
    assert overview["sales"]["revenue"] == pytest.approx(sales["total_revenue"])


async def test_analyze_and_its_teaching_errors(pos_api):
    async with Client(mcp) as client:
        result = data(
            await client.call_tool(
                "analyze",
                {
                    "dataset": "order_items",
                    "metrics": ["quantity", "revenue"],
                    "group_by": ["customer"],
                    "filters": {"item": "Adana Kebab", "customer_type": "registered"},
                    "period": "last_7_days",
                    "limit": 3,
                    "user_message": "Adana'yı en çok kim sipariş ediyor?",
                },
            )
        )
        wrong, text = await call(
            client, "analyze", {"dataset": "orders", "metrics": ["revenu"], "period": "today"}
        )
        future, future_text = await call(
            client,
            "analyze",
            {"dataset": "orders", "metrics": ["revenue"], "date_from": "2031-01-01"},
        )

    assert (
        len(result["rows"]) == 3 and result["rows"][0]["quantity"] >= result["rows"][2]["quantity"]
    )
    assert result["answer_the_user_in"] == "Turkish"
    assert wrong.is_error and "Did you mean revenue" in text
    assert "NOT SAVED" not in text  # a failed read is not a failed write
    assert future.is_error and "in the future" in future_text


async def test_query_data_reads_and_only_reads(pos_api):
    async with Client(mcp) as client:
        tables = data(await client.call_tool("describe_data", {}))
        columns = data(await client.call_tool("describe_data", {"table": "order_items"}))
        result = data(
            await client.call_tool(
                "query_data",
                {
                    "sql": "SELECT weekday, COUNT(*) AS orders, ROUND(SUM(total)) AS revenue "
                    "FROM sales GROUP BY weekday ORDER BY revenue DESC",
                    "period": "last_7_days",
                },
            )
        )
        before = data(
            await client.call_tool("query_data", {"sql": "SELECT COUNT(*) AS n FROM orders"})
        )
        refused, text = await call(client, "query_data", {"sql": "DELETE FROM orders"})
        after = data(
            await client.call_tool("query_data", {"sql": "SELECT COUNT(*) AS n FROM orders"})
        )

    assert "orders" in tables["tables"] and "sales" in tables["sql_views"]
    assert "item" in columns["tables"]["order_items"]["columns"]
    assert result["columns"] == ["weekday", "orders", "revenue"] and 6 <= len(result["rows"]) <= 7
    assert refused.is_error and "Only SELECT" in text and "NOT SAVED" not in text
    assert before["rows"] == after["rows"]


async def test_least_sold_items_from_the_classic_tool(pos_api):
    async with Client(mcp) as client:
        args = {"date_from": "-6", "date_to": "today", "limit": 50}
        best = data(await client.call_tool("get_top_items", args))["items"]
        worst = data(await client.call_tool("get_top_items", args | {"order": "asc"}))["items"]
    assert [i["name"] for i in worst] == [i["name"] for i in reversed(best)] or (
        worst[0]["quantity"] <= best[-1]["quantity"]
    )
    assert worst[0]["quantity"] <= worst[-1]["quantity"]


async def test_reservations_including_the_days_ahead(pos_api):
    async with Client(mcp) as client:
        coming = data(
            await client.call_tool(
                "list_reservations", {"date_from": "today", "date_to": "+7", "status": "booked"}
            )
        )
        tomorrow = data(await client.call_tool("list_reservations", {"date_from": "tomorrow"}))
        past = data(await client.call_tool("list_reservations", {"date_from": "yesterday"}))
        bad, text = await call(client, "list_reservations", {"date_from": "next friday"})

    assert coming["count"] == len(coming["reservations"]) > 0
    assert coming["guests"] == sum(r["party_size"] for r in coming["reservations"])
    assert (
        tomorrow["period"]["date_from"]
        == (date.fromisoformat(past["period"]["date_from"]) + timedelta(days=2)).isoformat()
    )
    assert past["reservations"] and all(r["status"] != "booked" for r in past["reservations"])
    assert bad.is_error and "tomorrow" in text


async def test_has_the_order_reached_the_table(pos_api):
    """'Has Hall 6's order been served?' - and the waiter saying that it has."""
    async with Client(mcp) as client:
        await client.call_tool(
            "create_order",
            {
                "table_name": "Hall 6",
                "items": [{"name": "Ayran", "quantity": 2}, {"name": "Tea", "quantity": 1}],
                "user_message": "Hall 6: 2 ayran and 1 tea.",
            },
        )
        waiting = data(await client.call_tool("get_order", {"table_name": "Hall 6"}))
        partly = data(
            await client.call_tool(
                "update_order_progress",
                {
                    "table_name": "Hall 6",
                    "stage": "served",
                    "items": ["tea"],
                    "user_message": "Hall 6'nın çayı servis edildi.",
                },
            )
        )
        wrong_item, wrong_text = await call(
            client,
            "update_order_progress",
            {"table_name": "Hall 6", "stage": "ready", "items": ["Kunefe"]},
        )
        wrong_table, table_text = await call(
            client,
            "update_order_progress",
            {"table_name": "Hall 5", "stage": "served", "user_message": "Hall 6 is served."},
        )
        done = data(
            await client.call_tool(
                "update_order_progress", {"table_name": "Hall 6", "stage": "served"}
            )
        )
        empty, empty_text = await call(
            client, "update_order_progress", {"table_name": "Garden 1", "stage": "served"}
        )

    assert waiting["all_served"] is False
    assert {i["kitchen_status"] for i in waiting["items"]} == {"preparing"}
    assert {i["name"]: i["kitchen_status"] for i in partly["items"]} == {
        "Ayran": "preparing",
        "Tea": "served",
    }
    assert "servis edildi olarak işaretlendi" in partly["summary"] and partly["all_served"] is False
    assert wrong_item.is_error and "NOT SAVED" in wrong_text and "Ayran" in wrong_text
    assert wrong_table.is_error and "The user said 'Hall 6'" in table_text
    assert done["all_served"] is True and "all items marked as served" in done["summary"]
    assert empty.is_error and "no open order" in empty_text


async def test_a_tip_is_part_of_what_the_user_approves(pos_api):
    asked = []

    async def user(context, params):
        asked.append(params.message)
        return ElicitResult(action="accept", content={"approve": True})

    async with Client(mcp, elicitation_callback=user) as client:
        order = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 2",
                    "items": [{"name": "Ayran", "quantity": 2}],
                    "user_message": "Hall 2: 2 ayran.",
                },
            )
        )
        paid = data(
            await client.call_tool(
                "pay_order", {"order_id": order["id"], "method": "cash", "tip": 20}
            )
        )
        row = data(
            await client.call_tool(
                "query_data",
                {
                    "sql": f"SELECT tip, status, payment_method FROM orders WHERE order_id = {order['id']}"
                },
            )
        )["rows"][0]

    assert "plus a 20.00 TRY tip" in asked[0]
    assert paid["tip"] == 20 and paid["total"] == order["total"]  # a tip is never revenue
    assert row == {"tip": 20.0, "status": "paid", "payment_method": "cash"}


async def test_a_tip_changed_after_the_preview_invalidates_the_token(pos_api):
    async with Client(mcp) as client:
        order = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 3",
                    "items": [{"name": "Ayran", "quantity": 1}],
                    "user_message": "Hall 3: 1 ayran.",
                },
            )
        )
        args = {"order_id": order["id"], "method": "cash", "tip": 10}
        preview = data(await client.call_tool("pay_order", args))
        approval = {"confirmation_token": preview["confirmation_token"], "user_reply": "yes"}
        tampered = data(await client.call_tool("pay_order", args | approval | {"tip": 20}))
        fresh = data(await client.call_tool("pay_order", args))  # a refused token is spent
        approval = {"confirmation_token": fresh["confirmation_token"], "user_reply": "yes"}
        paid = data(await client.call_tool("pay_order", args | approval))

    assert "10.00 TRY tip" in preview["preview"]
    assert tampered["status"] == "confirmation_invalid"
    assert paid["status"] == "paid" and paid["tip"] == 10


async def test_a_report_about_other_days_than_the_user_named_is_refused(pos_api):
    """ "Give me today's Z report" was answered with yesterday's."""
    ask = "Give me today's Z report."
    async with Client(mcp) as client:
        result, text = await call(client, "get_daily_summary", {"day": "-1", "user_message": ask})
        assert result.is_error and "The user asked about today" in text and "'today'" in text
        result, _ = await call(client, "get_daily_summary", {"day": "today", "user_message": ask})
        assert not result.is_error


async def test_the_period_the_user_named_decides_over_days_that_overlap_it(pos_api):
    """ "Yesterday's top 5" was answered with the week's ranking, and "last week" with the
    last seven days. A note on the figures did not stop the model presenting them."""
    ask = "What were yesterday's top 5 best-selling items?"
    week_ask = "How much of last week's revenue came from delivery?"
    async with Client(mcp) as client:
        week = data(
            await client.call_tool("get_top_items", {"period": "last_7_days", "user_message": ask})
        )
        day = data(
            await client.call_tool("get_top_items", {"date_from": "yesterday", "user_message": ask})
        )
        named = data(await client.call_tool("get_sales_report", {"period": "last_week"}))
        for tool, args in (
            ("get_sales_report", {"date_from": "-6", "date_to": "today", "group_by": "channel"}),
            ("get_sales_report", {"date_from": "-7", "date_to": "yesterday"}),
            ("get_business_overview", {}),
            ("get_business_overview", {"period": "last_7_days"}),
            ("analyze", {"dataset": "orders", "metrics": ["revenue"], "date_from": "-6"}),
        ):
            if args.get("date_from") == "-6" and "date_to" not in args:
                args["date_to"] = "today"
            got = data(await client.call_tool(tool, args | {"user_message": week_ask}))
            window = got.get("period") if isinstance(got.get("period"), dict) else got
            assert (window["date_from"], window["date_to"]) == (
                named["date_from"],
                named["date_to"],
            ), (tool, args)
            assert "check" not in got
    assert week == day and "check" not in week


async def test_the_period_the_user_named_leaves_other_calls_alone(pos_api):
    """A comparison names no single period; days that do not touch it are still refused;
    SQL without a period keeps all its days."""
    async with Client(mcp) as client:
        compare = "Was last week better than the week before?"
        args = {"date_from": "-6", "date_to": "today"}
        loose = data(await client.call_tool("get_sales_report", args | {"user_message": compare}))
        plain = data(await client.call_tool("get_sales_report", args))
        assert (loose["date_from"], loose["date_to"]) == (plain["date_from"], plain["date_to"])

        ask = "How many orders did we take last week?"
        result, text = await call(
            client, "get_sales_report", {"period": "today", "user_message": ask}
        )
        assert result.is_error and "The user asked about last week" in text

        sql = {"sql": "SELECT COUNT(*) AS n FROM sales"}
        every = data(await client.call_tool("query_data", sql))
        still = data(await client.call_tool("query_data", sql | {"user_message": ask}))
        week = data(
            await client.call_tool(
                "query_data", sql | {"period": "last_7_days", "user_message": ask}
            )
        )
        named = data(await client.call_tool("query_data", sql | {"period": "last_week"}))
    assert every["rows"] == still["rows"] and week["rows"] == named["rows"]


async def test_a_period_and_the_same_dates_are_said_twice_not_refused(pos_api):
    async with Client(mcp) as client:
        for tool in ("get_sales_report", "get_business_overview"):
            both = {"period": "last_7_days", "date_from": "-6", "date_to": "today"}
            result, text = await call(client, tool, both)
            assert not result.is_error, text


async def test_staff_reports_say_that_cooks_are_not_recorded(pos_api):
    async with Client(mcp) as client:
        staff = data(await client.call_tool("get_staff_performance", {}))
        pivot = data(
            await client.call_tool(
                "analyze",
                {"dataset": "order_items", "metrics": ["quantity"], "group_by": ["staff"]},
            )
        )
    assert "Who cooked" in staff["note"] and "Who cooked" in pivot["note"]


async def test_an_answer_fits_in_a_models_context(pos_api):
    """SELECT * FROM sold_items was 359,000 characters: more than a local model can hold."""
    async with Client(mcp) as client:
        for tool, args, rows in (
            ("query_data", {"sql": "SELECT * FROM sold_items", "limit": 500}, "rows"),
            ("list_reservations", {"date_from": "-60", "date_to": "+30"}, "reservations"),
        ):
            answer = data(await client.call_tool(tool, args))
            assert len(json.dumps(answer)) < 20_000 and answer[rows]
            assert (
                answer["truncated"] is True and "rows fit in this answer" in answer["rows_left_out"]
            )


@pytest.mark.parametrize(
    ("day", "hint"),
    [("last week", "pass period='last_week'"), ("Monday", "The last Monday was")],
)
async def test_a_period_or_weekday_in_a_date_says_what_to_send(pos_api, day, hint):
    async with Client(mcp) as client:
        result, text = await call(client, "get_top_items", {"date_from": day})
    assert result.is_error and hint in text


async def test_reading_a_table_that_does_not_exist_is_not_a_failed_save(pos_api):
    async with Client(mcp) as client:
        result, text = await call(client, "get_order", {"table_name": "Hall 99"})
        assert result.is_error and "No table is named 'Hall 99'" in text
        assert "NOT SAVED" not in text
        result, text = await call(client, "get_order", {"order_id": 10**20})
        assert result.is_error and "less than or equal" in text


async def test_the_void_report_counts_cancelled_orders_apart_from_voided_lines(pos_api):
    """ "How many orders were cancelled last week?" was answered with the voided lines."""
    async with Client(mcp) as client:
        report = data(await client.call_tool("get_void_report", {"period": "last_7_days"}))
        sales = data(await client.call_tool("get_sales_report", {"period": "last_7_days"}))
        counted = data(
            await client.call_tool(
                "query_data",
                {
                    "sql": "SELECT COUNT(*) AS n FROM orders WHERE status = 'cancelled'",
                    "period": "last_7_days",
                },
            )
        )
    assert report["cancelled_orders"] == counted["rows"][0]["n"] > 0
    assert sales["cancelled_orders"] == report["cancelled_orders"]
    assert report["cancelled_orders"] < sum(row["quantity"] for row in report["voids"])
    assert "do not count them as orders" in report["note"]


async def test_above_and_below_leave_the_bound_out(pos_api):
    """ "Orders above 5,000 TRY" was sent as min 5000 and counted those of exactly 5,000."""
    async with Client(mcp) as client:
        prices = data(
            await client.call_tool(
                "query_data", {"sql": "SELECT price, COUNT(*) AS n FROM menu GROUP BY price"}
            )
        )["rows"]
        price = max(prices, key=lambda row: row["n"])["price"]
        bound = float(str(price).replace(",", ""))

        def count(filters, **more):
            args = {"dataset": "menu", "metrics": ["items"], "filters": filters} | more
            return client.call_tool("analyze", args)

        included = data(await count({"price": {"min": bound}}))
        above = data(await count({"price": {"above": bound}}))
        said = data(
            await count(
                {"price": {"min": bound}}, user_message=f"How many items cost more than {bound:g}?"
            )
        )
        below = data(await count({"price": {"below": bound}}))
        up_to = data(await count({"price": {"max": bound}}))
    on_it = max(row["n"] for row in prices)
    assert included["totals"]["items"] - above["totals"]["items"] == on_it
    assert up_to["totals"]["items"] - below["totals"]["items"] == on_it
    assert said["totals"] == above["totals"] and said["filters"]["price"] == {"above": bound}
    assert "'above'" in included["bounds"] and "bounds" not in above
