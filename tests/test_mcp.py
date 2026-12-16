"""End-to-end tests: MCP client -> MCP server -> POS API -> SQLite, all in-process."""

from datetime import date, timedelta

import pytest
from mcp import Client as _Client
from mcp.types import ElicitResult

from pos_mcp import api
from pos_mcp.confirmation import approves
from pos_mcp.server import mcp

WRITE_TOOLS = {
    "create_order",
    "add_items_to_order",
    "set_table_status",
    "update_order_progress",
    "void_order_item",
    "cancel_order",
    "pay_order",
    "record_stock_purchase",
}


class Client(_Client):
    """The MCP client, as a model that copies the user's message into write tools (an
    English one unless a test passes its own)."""

    async def call_tool(self, name, arguments=None, *args, **kwargs):
        if name in WRITE_TOOLS and arguments is not None:
            arguments = {"user_message": "Please do it.", **arguments}
        return await super().call_tool(name, arguments, *args, **kwargs)


def data(result):
    assert not result.is_error, result.content
    payload = result.structured_content
    return payload["result"] if set(payload) == {"result"} else payload


async def open_adana_order(client) -> dict:
    adana = data(await client.call_tool("search_menu", {"query": "adana"}))[0]
    detail = data(await client.call_tool("get_menu_item", {"menu_item_id": adana["id"]}))
    spice = next(g for g in detail["modifier_groups"] if g["name"] == "Spice Level")
    table = data(await client.call_tool("list_tables", {"status": "free"}))[0]
    line = {
        "name": "Adana Kebab",
        "menu_item_id": adana["id"],
        "quantity": 2,
        "modifier_ids": [spice["modifiers"][0]["id"]],
    }
    return data(
        await client.call_tool("create_order", {"table_id": table["table_id"], "items": [line]})
    )


async def test_tools_are_listed_with_safety_annotations(pos_api):
    async with Client(mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert len(tools) == 32
    assert tools["get_sales_report"].annotations.read_only_hint is True
    assert tools["cancel_order"].annotations.destructive_hint is True
    assert all(t.description for t in tools.values())


async def test_search_and_reports(pos_api):
    async with Client(mcp) as client:
        items = data(await client.call_tool("search_menu", {"query": "iskender"}))
        assert [i["name"] for i in items] == ["Iskender Kebab"]
        low = data(await client.call_tool("get_inventory", {"low_stock_only": True}))
        assert low and all(i["below_reorder"] for i in low)
        summary = data(await client.call_tool("get_daily_summary", {}))
        assert "net_sales" in summary


async def test_search_menu_falls_back_to_closest_items_with_a_note(pos_api):
    async with Client(mcp) as client:
        exact = data(await client.call_tool("search_menu", {"query": "adana kebab"}))
        assert exact[0]["name"] == "Adana Kebab"
        close = data(await client.call_tool("search_menu", {"query": "adana dürüm"}))
        assert close["items"][0]["name"] == "Adana Kebab"
        assert "ask the user" in close["note"]
        none = data(await client.call_tool("search_menu", {"query": "sushi"}))
        assert none["items"] == [] and "one key word" in none["note"]


async def test_api_errors_reach_the_model_with_recovery_hints(pos_api):
    async with Client(mcp) as client:
        adana = data(await client.call_tool("search_menu", {"query": "adana"}))[0]
        result = await client.call_tool(
            "create_order",
            {"channel": "pickup", "items": [{"name": "Adana", "menu_item_id": adana["id"]}]},
        )
    assert result.is_error
    message = result.content[0].text
    # a missing required choice is a question for the user, written by the server
    assert "NOT SAVED" in message and "ASK_USER: Spice Level for the Adana Kebab" in message
    assert "Not Spicy" in message


async def test_cancel_needs_token_and_token_is_bound_to_arguments(pos_api):
    async with Client(mcp) as client:
        order = await open_adana_order(client)
        args = {"order_id": order["id"], "reason": "Müşteri gitti"}

        first = data(await client.call_tool("cancel_order", args))
        assert first["status"] == "confirmation_required"
        assert f"#{order['id']}" in first["preview"]
        assert "Stock is not returned" in first["preview"]
        assert (
            data(await client.call_tool("get_order", {"order_id": order["id"]}))["status"] == "open"
        )

        # A token issued for one action cannot be reused for different arguments.
        tampered = args | {
            "reason": "Başka sebep",
            "confirmation_token": first["confirmation_token"],
        }
        assert (
            data(await client.call_tool("cancel_order", tampered))["status"]
            == "confirmation_invalid"
        )

        # Changing return_to_stock also invalidates the token.
        token = data(await client.call_tool("cancel_order", args))["confirmation_token"]
        restock = args | {"return_to_stock": True, "confirmation_token": token}
        assert (
            data(await client.call_tool("cancel_order", restock))["status"]
            == "confirmation_invalid"
        )

        fresh = data(await client.call_tool("cancel_order", args))
        approved = {"confirmation_token": fresh["confirmation_token"], "user_reply": "Evet"}
        done = data(await client.call_tool("cancel_order", args | approved))
        assert done["status"] == "cancelled"


@pytest.mark.parametrize(("approve", "expected"), [(True, "paid"), (False, "open")])
async def test_elicitation_asks_the_user_directly(pos_api, approve, expected):
    asked = []

    async def user(context, params):
        asked.append(params.message)
        return ElicitResult(action="accept", content={"approve": approve})

    async with Client(mcp, elicitation_callback=user) as client:
        order = await open_adana_order(client)
        result = data(
            await client.call_tool("pay_order", {"order_id": order["id"], "method": "credit_card"})
        )
        after = data(await client.call_tool("get_order", {"order_id": order["id"]}))

    assert len(asked) == 1 and "charge" in asked[0]
    assert after["status"] == expected
    assert result["status"] == ("paid" if approve else "declined")


async def test_writes_are_audited_with_the_mcp_actor(pos_api):
    async with Client(mcp) as client:
        await open_adana_order(client)
    log = (await pos_api.get("/audit-log", params={"actor": api.ACTOR})).json()
    assert log[0]["action"] == "create_order"


async def test_menu_resource_and_prompts(pos_api):
    async with Client(mcp) as client:
        menu = await client.read_resource("restaurant://menu")
        prompts = {p.name for p in (await client.list_prompts()).prompts}
    assert "Adana Kebab" in menu.contents[0].text
    assert prompts == {"daily_briefing", "stock_investigation"}


async def test_reports_echo_the_period_they_cover(pos_api):
    async with Client(mcp) as client:
        today = data(await client.call_tool("get_current_time", {}))["date"]
        top = data(await client.call_tool("get_top_items", {"limit": 3}))
        day = data(await client.call_tool("get_void_report", {"date_from": today}))
    # no dates = today only, and the answer says so
    assert top["period"] == {"date_from": today, "date_to": today}
    assert len(top["items"]) <= 3
    assert day["period"] == {"date_from": today, "date_to": today}


async def test_read_tools_hint_the_language_only_when_given_user_message(pos_api):
    """Report-style read tools return data, not a sentence to copy, so unlike write tools the
    language hint is opt-in: no reminder without user_message, and none either when its
    language cannot be told (too short or mixed)."""
    async with Client(mcp) as client:
        tr = data(
            await client.call_tool(
                "get_sales_report", {"user_message": "Bu haftanın saatlik satışları ne?"}
            )
        )
        en = data(await client.call_tool("get_top_items", {"user_message": "What sold the most?"}))
        bare = data(await client.call_tool("get_void_report", {}))
        unclear = data(await client.call_tool("get_daily_summary", {"user_message": "ok"}))
    assert tr["answer_the_user_in"] == "Turkish"
    assert en["answer_the_user_in"] == "English"
    assert "answer_the_user_in" not in bare
    assert "answer_the_user_in" not in unclear


async def test_instructions_and_parameter_hints_reach_the_model(pos_api):
    async with Client(mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    props = tools["get_stock_movements"].input_schema["properties"]
    assert "get_inventory" in props["ingredient_id"]["description"]
    # a table is passed by the name the user said; no tool makes the model look up an id
    assert tools["set_table_status"].input_schema["required"] == [
        "table_name",
        "status",
        "user_message",
    ]
    for name in ("pay_order", "cancel_order", "void_order_item"):
        schema = tools[name].input_schema
        assert "order_id" not in schema["required"] and "table_name" not in schema["required"]
        assert "the user named" in schema["properties"]["table_name"]["description"]
        assert "pickup and delivery" in schema["properties"]["order_id"]["description"]
    assert "still exists" in tools["list_tables"].description
    # gpt-oss-20b sent '10% loyalty discount' without the reason, three times of three
    reason = tools["pay_order"].input_schema["properties"]["discount_reason"]
    assert "loyalty" in reason["description"]
    # magistral-small left sort out for "brought in the most revenue", half of the time
    sort = tools["get_top_items"].input_schema["properties"]["sort"]["description"]
    assert "'best-selling'" in sort and "'most revenue'" in sort


async def test_top_items_say_what_ranks_them(pos_api):
    """Each row has a quantity and a revenue. Asked for the top by revenue without
    sort='revenue', magistral-small got the best sellers and answered with those: the result
    now says what it is ranked by, numbers the rows and names the other sort."""
    async with Client(mcp) as client:
        week = {"date_from": "-6", "date_to": "today", "limit": 5}
        sold = data(await client.call_tool("get_top_items", week))
        earned = data(await client.call_tool("get_top_items", week | {"sort": "revenue"}))
        least = data(await client.call_tool("get_top_items", week | {"order": "asc"}))
    assert sold["ranked_by"].startswith("units sold, highest first.")
    assert "revenue needs sort='revenue'" in sold["ranked_by"]
    assert earned["ranked_by"].startswith("revenue, highest first.")
    assert "units sold needs sort='quantity'" in earned["ranked_by"]
    assert least["ranked_by"].startswith("units sold, lowest first.")
    assert [row["rank"] for row in sold["items"]] == [1, 2, 3, 4, 5]
    # read before the rows; "check": these may be meant as "last week"
    assert list(sold) == ["check", "period", "ranked_by", "items"]
    quantities = [row["quantity"] for row in sold["items"]]
    revenues = [float(str(row["revenue"]).replace(",", "")) for row in earned["items"]]
    assert quantities == sorted(quantities, reverse=True)
    assert revenues == sorted(revenues, reverse=True)


async def test_impossible_dates_are_refused_with_a_hint(pos_api):
    async with Client(mcp) as client:
        today = data(await client.call_tool("get_current_time", {}))["date"]
        year = int(today[:4])
        old = await client.call_tool("get_void_report", {"date_from": f"{year - 2}{today[4:]}"})
        future = await client.call_tool("get_top_items", {"date_from": f"{year + 1}-01-01"})
        bad = await client.call_tool("get_daily_summary", {"day": "geçen salı"})
        yesterday = data(await client.call_tool("get_top_items", {"date_from": "dün"}))
        week = data(
            await client.call_tool("get_void_report", {"date_from": "-7", "date_to": "today"})
        )
        reversed_orders = await client.call_tool(
            "list_orders", {"date_from": today, "date_to": "-7"}
        )
        reversed_top = await client.call_tool(
            "get_top_items", {"date_from": today, "date_to": "yesterday"}
        )
    assert old.is_error and f"Did you mean {today}" in old.content[0].text
    assert future.is_error and today in future.content[0].text
    assert bad.is_error and "YYYY-MM-DD" in bad.content[0].text
    # relative days need no date arithmetic from the model
    day_before = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    assert yesterday["period"] == {"date_from": day_before, "date_to": day_before}
    week_ago = (date.fromisoformat(today) - timedelta(days=7)).isoformat()
    assert week["period"] == {"date_from": week_ago, "date_to": today}
    # a reversed range is refused, not silently swapped (it used to just swap the two)
    assert reversed_orders.is_error
    assert "date_from" in reversed_orders.content[0].text
    assert "date_to" in reversed_orders.content[0].text
    assert reversed_top.is_error and "date_to" in reversed_top.content[0].text


async def test_ids_are_checked_against_the_name_the_user_said(pos_api):
    async with Client(mcp) as client:
        tables = data(await client.call_tool("list_tables", {}))
        teras = next(t for t in tables if t["name"] == "Terrace 1")
        other = next(t for t in tables if t["name"] != "Terrace 1")
        wrong = await client.call_tool(
            "set_table_status",
            {"table_id": other["table_id"], "table_name": "Terrace 1", "status": "reserved"},
        )
        right = await client.call_tool(
            "set_table_status",
            {"table_id": teras["table_id"], "table_name": "terrace 1", "status": "reserved"},
        )
        kiyma = data(await client.call_tool("get_inventory", {"search": "ground beef"}))[0]
        guessed = await client.call_tool(
            "get_stock_movements",
            {"ingredient_id": kiyma["ingredient_id"] + 1, "ingredient_name": "Ground Beef"},
        )
        purchase = await client.call_tool(
            "record_stock_purchase",
            {
                "ingredient_id": kiyma["ingredient_id"] + 1,
                "ingredient_name": "Ground Beef",
                "quantity": 10,
            },
        )
    assert wrong.is_error
    assert f"'Terrace 1' is table_id {teras['table_id']}" in wrong.content[0].text
    assert data(right)["status"] == "reserved"
    assert "id" not in kiyma
    for result in (guessed, purchase):  # nothing previewed or changed for the wrong item
        assert result.is_error
        assert f"= ingredient_id {kiyma['ingredient_id']}" in result.content[0].text


async def test_tokens_survive_a_server_restart_and_rejections_explain_themselves(pos_api, tmp_path):
    """LM Studio may reach the server through a new process between preview and approval."""
    from pos_mcp import confirmation

    async with Client(mcp) as client:
        order = await open_adana_order(client)
        args = {"order_id": order["id"], "reason": "Müşteri gitti", "return_to_stock": True}
        first = data(await client.call_tool("cancel_order", args))
        token = first["confirmation_token"]
        # the pending token lives on disk, so a new server process can still accept it
        assert token in confirmation._store_path().read_text(encoding="utf-8")

        changed = data(
            await client.call_tool(
                "cancel_order", args | {"reason": "Başka", "confirmation_token": token}
            )
        )
        assert changed["status"] == "confirmation_invalid"
        assert "reason ('Müşteri gitti' -> 'Başka')" in changed["message"]
        assert "Başka" in changed["preview"]  # a fresh preview for what was actually sent

        unknown = data(
            await client.call_tool("cancel_order", args | {"confirmation_token": "nope"})
        )
        assert unknown["status"] == "confirmation_invalid"
        assert "unknown" in unknown["message"]
        assert (
            data(await client.call_tool("get_order", {"order_id": order["id"]}))["status"] == "open"
        )

        # the fresh token from a rejection works, once
        again = args | {"confirmation_token": unknown["confirmation_token"], "user_reply": "yes"}
        assert data(await client.call_tool("cancel_order", again))["status"] == "cancelled"
        reused = await client.call_tool("cancel_order", again)
        # a used token on a now-cancelled order: refused before any new preview
        assert reused.is_error and "is cancelled" in reused.content[0].text


# ----------------------------------------------------------------- v5: live-chat findings


async def call(client, tool, args):
    result = await client.call_tool(tool, args)
    return result, (result.content[0].text if result.is_error else data(result))


async def test_order_lines_by_name_and_option_names(pos_api):
    async with Client(mcp) as client:
        order = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 4",
                    "items": [
                        {"name": "adana kebab", "options": ["spicy"]},
                        {"name": "Adana Kebab", "options": ["not spicy", "Acısız"]},
                        {"name": "lahmajun", "quantity": 3, "options": ["Acısız"]},
                        {"name": "Ayran", "options": ["large"]},
                    ],
                },
            )
        )
    assert order["table"] == "Hall 4"
    assert order["summary"].startswith(f"OPENED order #{order['id']} on Hall 4: ")
    got = sorted((i["name"], i["quantity"], i["modifiers"]) for i in order["items"])
    assert got == [
        ("Adana Kebab", 1, "Not Spicy"),
        ("Adana Kebab", 1, "Spicy"),
        ("Ayran", 1, "Large"),
        ("Lahmacun", 3, "Not Spicy"),
    ]


async def test_a_remembered_id_that_does_not_match_the_name_is_refused(pos_api):
    async with Client(mcp) as client:
        adana = data(await client.call_tool("search_menu", {"query": "adana"}))[0]
        line = {"name": "Lahmacun", "menu_item_id": adana["id"], "options": ["Acısız"]}
        result, text = await call(
            client, "create_order", {"table_name": "Garden 2", "items": [line]}
        )
        assert result.is_error and text.count("NOT SAVED") == 1
        assert "is 'Adana Kebab', not 'Lahmacun'" in text and "'Lahmacun' (menu_item_id" in text
        result, text = await call(
            client, "create_order", {"channel": "pickup", "items": [{"name": "kebap"}]}
        )
        assert result.is_error and "Ask the user which one" in text
        result, text = await call(
            client,
            "create_order",
            {"channel": "pickup", "items": [{"name": "Cola", "size": "L"}]},
        )
        assert result.is_error  # unknown fields are refused, not silently dropped
        result, text = await call(
            client,
            "create_order",
            {"channel": "pickup", "items": [{"name": "Ayran", "options": ["iced"]}]},
        )
        assert result.is_error and "Large" in text


async def test_orders_go_to_the_named_table_whatever_order_id_was_remembered(pos_api):
    """Seen in LM Studio: "Garden 3'e ... ekle" went to the previous table's order id."""
    async with Client(mcp) as client:
        order = await open_adana_order(client)  # on the first free table
        table = order["table"]
        # an order id from earlier in a chat does not matter for a table: the name decides
        ok = data(
            await client.call_tool(
                "add_items_to_order",
                {
                    "order_id": order["id"] + 1000,
                    "table_name": table,
                    "items": [{"name": "Tea", "quantity": 2}],
                },
            )
        )
        assert ok["id"] == order["id"]
        assert ok["summary"].startswith(f"ADDED to {table}'s open order #{order['id']}")
        assert "2 x Tea" in ok["summary"] and "Adana" not in ok["summary"]
        # "add" to a table without an order opens one there
        teras = data(
            await client.call_tool(
                "add_items_to_order", {"table_name": "Terrace 2", "items": [{"name": "Water"}]}
            )
        )
        assert teras["table"] == "Terrace 2" and teras["summary"].startswith("OPENED order #")
        # "open" on a table that already has an order adds to it (no second order, no error)
        again = data(
            await client.call_tool(
                "create_order", {"table_name": "Terrace 2", "items": [{"name": "Cola"}]}
            )
        )
        assert again["id"] == teras["id"] and again["summary"].startswith("ADDED to Terrace 2")
        # get_order by table name: no order id needed for "what is Terrace 2's bill"
        bill = data(await client.call_tool("get_order", {"table_name": "terrace 2"}))
        assert bill["id"] == teras["id"] and len(bill["items"]) == 2
        result, text = await call(
            client,
            "create_order",
            {"channel": "pickup", "table_name": "Terrace 2", "items": [{"name": "Water"}]},
        )
        assert result.is_error and "no table" in text


async def test_a_table_the_user_did_not_say_is_refused(pos_api):
    """Found testing live: table_name/table_id is trusted with no check against what the
    user actually said, unlike every other argument (quantities, options, channel). A model
    that mixes up two tables - or still has a stale table_id from earlier in the chat - used
    to open or add to the WRONG table's bill without a word of complaint."""
    async with Client(mcp) as client:
        wrong, text = await call(
            client,
            "create_order",
            {
                "table_name": "Hall 4",  # the model's argument...
                "items": [{"name": "Ayran", "quantity": 1}],
                "user_message": "Terrace 2'ye 1 ayran aç.",  # ...does not match the user's words
            },
        )
        assert wrong.is_error
        assert "user said 'Terrace 2', not 'Hall 4'" in text
        assert "table_name='Terrace 2'" in text
        # the same table_id taken from an earlier turn, now stale
        hall4 = next(
            t for t in data(await client.call_tool("list_tables", {})) if t["name"] == "Hall 4"
        )
        stale_id, text = await call(
            client,
            "create_order",
            {
                "table_id": hall4["table_id"],
                "items": [{"name": "Ayran", "quantity": 1}],
                "user_message": "Terrace 2'ye 1 ayran aç.",
            },
        )
        assert stale_id.is_error and "user said 'Terrace 2', not 'Hall 4'" in text
        # add_items_to_order is checked the same way
        wrong_add, text = await call(
            client,
            "add_items_to_order",
            {
                "table_name": "Hall 4",
                "items": [{"name": "Ayran", "quantity": 1}],
                "user_message": "Terrace 2'ye 1 ayran ekle.",
            },
        )
        assert wrong_add.is_error and "user said 'Terrace 2', not 'Hall 4'" in text
        # the matching table still works
        ok = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Terrace 2",
                    "items": [{"name": "Ayran", "quantity": 1}],
                    "user_message": "Terrace 2'ye 1 ayran aç.",
                },
            )
        )
        assert ok["table"] == "Terrace 2"
        # a message naming no table at all (an answer, a generic "add it") is never held
        # against the caller's table_name - same conservative rule as quantities()
        ok2 = data(
            await client.call_tool(
                "add_items_to_order",
                {
                    "table_name": "Terrace 2",
                    "items": [{"name": "Tea", "quantity": 1}],
                    "user_message": "evet, ekleyin",
                },
            )
        )
        assert ok2["table"] == "Terrace 2"


async def test_cancel_void_pay_are_checked_against_the_table_the_user_said(pos_api):
    """Found testing live: create_order/add_items_to_order check table_name against the
    user's words (test_a_table_the_user_did_not_say_is_refused above), but cancel_order,
    void_order_item and pay_order take order_id, not table_name, so that guard never ran
    for them. A stale or hallucinated order_id from earlier in the chat could act on the
    wrong table's order: "cancel the order on Garden 2" ran against an order_id that was
    actually Hall 3's, with no table ever opened on Garden 2 at all."""
    async with Client(mcp) as client:
        order = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 4",
                    "items": [{"name": "Ayran", "quantity": 1}],
                    "user_message": "Hall 4'e 1 ayran aç.",
                },
            )
        )
        line_id = order["items"][0]["id"]
        args = {"order_id": order["id"], "reason": "x"}

        wrong_void, text = await call(
            client,
            "void_order_item",
            {
                **args,
                "order_item_id": line_id,
                "user_message": "Remove the ayran from the order on Terrace 2.",
            },
        )
        assert wrong_void.is_error
        assert "user said 'Terrace 2'" in text and f"order #{order['id']}" in text

        wrong_cancel, text = await call(
            client, "cancel_order", {**args, "user_message": "Cancel the order on Terrace 2."}
        )
        assert wrong_cancel.is_error and "user said 'Terrace 2'" in text

        wrong_pay, text = await call(
            client,
            "pay_order",
            {
                "order_id": order["id"],
                "method": "cash",
                "user_message": "Take cash for the Terrace 2 bill.",
            },
        )
        assert wrong_pay.is_error and "user said 'Terrace 2'" in text

        # the matching table still works, and still asks for approval as usual
        ok = data(
            await client.call_tool(
                "cancel_order", {**args, "user_message": "Cancel the order on Hall 4."}
            )
        )
        assert ok["status"] == "confirmation_required"
        # a message naming no table at all is never held against the real order_id
        ok2 = data(await client.call_tool("cancel_order", {**args, "user_message": "Cancel it."}))
        assert ok2["status"] == "confirmation_required"


async def test_table_names_match_whole_words(pos_api):
    async with Client(mcp) as client:
        tables = data(await client.call_tool("list_tables", {}))
        hall1 = next(t for t in tables if t["name"] == "Hall 1")
        result, text = await call(
            client,
            "set_table_status",
            {"table_id": hall1["table_id"], "table_name": "Hall 10", "status": "reserved"},
        )
        assert result.is_error and "no table is named 'Hall 10'" in text
        for said in ("hall1", "Hall 1 masası"):
            data(
                await client.call_tool(
                    "set_table_status",
                    {"table_id": hall1["table_id"], "table_name": said, "status": "free"},
                )
            )


async def test_impossible_actions_fail_before_the_approval_step(pos_api):
    async with Client(mcp) as client:
        order = await open_adana_order(client)
        today = data(await client.call_tool("get_current_time", {}))["date"]
        week_ago = (date.fromisoformat(today) - timedelta(days=6)).isoformat()
        paid_args = {"status": "paid", "limit": 1, "date_from": week_ago, "date_to": today}
        paid = data(await client.call_tool("list_orders", paid_args))[0]  # any time of day
        result, text = await call(client, "cancel_order", {"order_id": paid["id"], "reason": "x"})
        assert result.is_error and "is paid" in text
        result, text = await call(
            client,
            "void_order_item",
            {"order_id": order["id"], "order_item_id": 999999, "reason": "x"},
        )
        assert result.is_error and "Active lines:" in text and "Adana Kebab (Spicy)" in text
        line = order["items"][0]["id"]
        preview = data(
            await client.call_tool(
                "void_order_item", {"order_id": order["id"], "order_item_id": line, "reason": "x"}
            )
        )["preview"]
        assert "Adana Kebab (Spicy)" in preview
        result, text = await call(
            client, "pay_order", {"order_id": order["id"], "method": "cash", "discount_percent": 10}
        )
        assert result.is_error and "discount_reason" in text
        inv = data(await client.call_tool("get_inventory", {"search": "ground beef"}))[0]
        args = {
            "ingredient_id": inv["ingredient_id"],
            "ingredient_name": inv["name"],
            "quantity": 1_000_000,
        }
        result, text = await call(client, "record_stock_purchase", args)
        assert result.is_error and "1,000,000" in text and "e+" not in text


async def test_english_category_in_reports(pos_api):
    async with Client(mcp) as client:
        today = data(await client.call_tool("get_current_time", {}))["date"]
        yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
        args = {"category": "drinks", "date_from": yesterday}
        top = data(await client.call_tool("get_top_items", args))
        assert top["items"] and {i["category"] for i in top["items"]} == {"Beverages"}


async def test_a_token_does_not_run_the_action_when_the_user_said_no(pos_api):
    """Seen in LM Studio: "Hayır, tüm siparişi iptal etme!" and the model used the token."""
    async with Client(mcp) as client:
        order = await open_adana_order(client)
        args = {"order_id": order["id"], "reason": "Yanlış masa"}

        async def status():
            return data(await client.call_tool("get_order", {"order_id": order["id"]}))["status"]

        for reply in ("Hayır, tüm siparişi iptal etme!", "onaylamıyorum", "wait", None, "hmm"):
            token = data(await client.call_tool("cancel_order", args))["confirmation_token"]
            sent = args | {"confirmation_token": token}
            if reply is not None:
                sent["user_reply"] = reply
            answer = data(await client.call_tool("cancel_order", sent))
            assert answer["status"] == "not_approved", reply
            assert await status() == "open"
        assert (
            "user_reply is missing"
            in data(
                await client.call_tool(
                    "cancel_order",
                    args
                    | {
                        "confirmation_token": data(await client.call_tool("cancel_order", args))[
                            "confirmation_token"
                        ]
                    },
                )
            )["message"]
        )

        token = data(await client.call_tool("cancel_order", args))["confirmation_token"]
        done = args | {"confirmation_token": token, "user_reply": "CONFIRM"}
        assert data(await client.call_tool("cancel_order", done))["status"] == "cancelled"


@pytest.mark.parametrize(
    "reply",
    [
        "onaylamıyorum",  # bare "etme"/"yapma" aren't the only negative forms: Turkish
        "onaylamayın",  # negates a verb with an infix ("-ma-/-me-"), not a separate word
        "onaylamadım",  # like English "not" - these all contain _YES's own "onay", and
        "hiç onaylamıyorum bunu",  # none of them is "Hayır, ... iptal etme!", the one
        "kabul etmiyorum",  # phrasing the original LM Studio bug report happened to use.
        "kabul etmeyin",
        "kabul etmem",
        "yapmayın",
        "istemiyorum",
    ],
)
def test_turkish_negated_verbs_are_not_mistaken_for_approval(reply):
    """A gap found by reading confirmation.py, not from a bug report: each of these reads
    as a refusal to a person, but used to come back approved() == True."""
    assert not approves(reply), reply


@pytest.mark.parametrize(
    "reply",
    [
        "evet ama iptal etme",  # a "yes" followed by a refusal of the actual action: a
        "evet ama onaylamıyorum, vazgeçtim",  # person reading this would not take it as
        "tamam ama yapma",  # approval, and a model could otherwise read the bare "evet"/
        "onaylıyorum ama hayır",  # "tamam"/"onaylıyorum" and run the action anyway.
        "yes but actually don't void it, I changed my mind again",
        "yes but no, cancel that",
        "sure, but don't do it",
    ],
)
def test_a_yes_followed_by_a_refusal_is_not_approved(reply):
    """'Evet ama iptal etme' / "yes but don't do it": a live adversarial test tried to send
    this to a real confirmation preview to check it, but could not (fabricating a user's
    approval reply is correctly refused by the calling agent's own permission layer).
    Covered here directly against approves() instead; the module docstring already claims
    "a refusal anywhere wins over a yes" (confirmation.py:138) but this exact compound
    pattern had no test of its own."""
    assert not approves(reply), reply


# --------------------------------------------------------------------------- #
# reply_language: what write tools say back is in the user's language
# --------------------------------------------------------------------------- #


async def test_write_results_are_in_the_users_language(pos_api):
    line = {"name": "Adana Kebab", "quantity": 1, "options": ["spicy"]}
    async with Client(mcp) as client:
        tr = data(
            await client.call_tool(
                "create_order",
                {"table_name": "Hall 1", "items": [line], "user_message": "Hall 1'e acılı Adana"},
            )
        )
        en = data(
            await client.call_tool(
                "create_order",
                {"table_name": "Hall 1", "items": [line], "user_message": "Add a spicy Adana"},
            )
        )
        de = data(
            await client.call_tool(
                "create_order",
                # German is not detected: the model's reply_language decides
                {
                    "channel": "pickup",
                    "items": [line],
                    "user_message": "Einmal Adana zum Mitnehmen",
                    "reply_language": "de",
                },
            )
        )
    assert tr["summary"].startswith("AÇILDI: Hall 1 için")
    assert "1 x Adana Kebab (Spicy = acılı)" in tr["summary"] and "Sipariş toplamı" in tr["summary"]
    assert en["summary"].startswith("ADDED to Hall 1's open order")
    assert "1 x Adana Kebab (Spicy)" in en["summary"] and "Order total" in en["summary"]
    # other languages: English text, and an explicit language to answer in
    assert de["summary"].startswith("OPENED pickup order")
    assert (tr["answer_the_user_in"], en["answer_the_user_in"]) == ("Turkish", "English")
    assert de["answer_the_user_in"] == "German"
    assert list(en)[-1] == "answer_the_user_in"  # read last, after the Turkish data


async def test_user_message_is_required_on_write_tools(pos_api):
    async with _Client(mcp) as client:  # the plain client: no user_message added
        tools = {t.name: t for t in (await client.list_tools()).tools}
        for name in WRITE_TOOLS:
            assert "user_message" in tools[name].input_schema["required"], name
            assert "reply_language" not in tools[name].input_schema["required"], name
        result = await client.call_tool(
            "create_order", {"table_name": "Hall 1", "items": [{"name": "Ayran"}]}
        )
    assert result.is_error and "user_message" in result.content[0].text


async def test_the_users_words_beat_the_models_language_guess(pos_api):
    """Seen in v6.3: the model wrote reply_language='tr' for English requests."""
    async with Client(mcp) as client:
        result = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 2",
                    "items": [{"name": "Tea", "quantity": 2}],
                    "user_message": "Add two teas to Hall 2.",
                    "reply_language": "tr",
                },
            )
        )
        short = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 2",
                    "items": [{"name": "Tea"}],
                    "user_message": "ok",  # too short to tell: reply_language decides
                    "reply_language": "tr",
                },
            )
        )
    assert result["summary"].startswith("OPENED") and result["answer_the_user_in"] == "English"
    assert short["summary"].startswith("EKLENDİ") and short["answer_the_user_in"] == "Turkish"


async def test_approval_preview_and_question_in_the_users_language(pos_api):
    async with Client(mcp) as client:
        order = await open_adana_order(client)
        args = {"order_id": order["id"], "reason": "Müşteri gitti", "return_to_stock": True}
        tr = data(
            await client.call_tool("cancel_order", args | {"user_message": "Siparişi iptal et"})
        )
        en = data(
            await client.call_tool("cancel_order", args | {"user_message": "Cancel the order"})
        )
        assert tr["preview"].startswith(f"#{order['id']} numaralı sipariş")
        assert "Malzemeler stoğa geri eklenecek" in tr["preview"]
        assert tr["ask_user"] == "Onaylıyor musunuz? (evet / hayır)"
        assert en["preview"].startswith(f"Cancel order #{order['id']}")
        assert en["ask_user"] == "Do you approve? (yes / no)"
        assert "in English" in en["message"] and en["answer_the_user_in"] == "English"

        # the language is not part of what is approved: a token from the Turkish preview
        # works when the user answers in English
        approved = {"confirmation_token": tr["confirmation_token"], "user_reply": "yes"}
        done = data(
            await client.call_tool("cancel_order", args | approved | {"user_message": "yes"})
        )
    assert done["status"] == "cancelled"
    assert done["summary"].startswith(f"CANCELLED order #{order['id']}")


async def test_elicitation_asks_in_the_users_language(pos_api):
    asked = []

    async def user(context, params):
        asked.append(params.message)
        return ElicitResult(action="accept", content={"approve": True})

    async with Client(mcp, elicitation_callback=user) as client:
        order = await open_adana_order(client)
        paid = data(
            await client.call_tool(
                "pay_order",
                {
                    "order_id": order["id"],
                    "method": "credit_card",
                    "user_message": "Kartla kapat",
                },
            )
        )
    assert "kredi kartı ile" in asked[0] and asked[0].endswith("Onaylıyor musunuz? (evet / hayır)")
    assert paid["summary"].startswith("ÖDENDİ") and paid["answer_the_user_in"] == "Turkish"


async def test_refusals_name_the_language_to_answer_in(pos_api):
    async with Client(mcp) as client:
        result, text = await call(
            client,
            "create_order",
            {"items": [{"name": "Ayran"}], "user_message": "2 ayran ekle"},  # no table
        )
    assert result.is_error and text.endswith("(Answer the user in Turkish.)")


async def test_approval_rule_is_in_the_tool_descriptions(pos_api):
    """Clients that drop the server instructions still tell the model how approval works."""
    async with Client(mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    for name in ("void_order_item", "cancel_order", "pay_order", "record_stock_purchase"):
        assert "do not ask the user to confirm first" in tools[name].description, name
    assert "ASK_USER" in tools["create_order"].description
    assert "do not choose for them" in tools["create_order"].description


def test_language_codes_and_neutral_instructions():
    from pos_mcp import i18n
    from pos_mcp.confirmation import approves
    from pos_mcp.server import INSTRUCTIONS

    assert i18n.use("Hall 4'e 1 Adana Kebab.") == "tr" and i18n.use("ok", "de") == "de"
    assert [i18n.code(x) for x in ("en", "EN", "English", "en-US", "Türkçe", "tr", "nl")] == [
        "en",
        "en",
        "en",
        "en",
        "tr",
        "tr",
        "nl",
    ]
    assert approves("ja") and approves("oui") and not approves("nein")
    # No rule about the answer's language: told to pick one, gpt-oss-20b picked Turkish for
    # half of its English requests ("Need to answer in Turkish": a kebab restaurant that
    # bills in TRY); told nothing, it answered in the language it was asked in, 20 of 20.
    assert "Answer in" not in INSTRUCTIONS and "Türkçe" not in INSTRUCTIONS
    assert "user_message" in INSTRUCTIONS


# --------------------------------------------------------------------------- #
# v6.5: the server holds order lines against the user's own words
# --------------------------------------------------------------------------- #


async def _open_orders(client, table: str) -> int | None:
    tables = data(await client.call_tool("list_tables", {}))
    return next(t["open_order_id"] for t in tables if t["name"] == table)


async def test_a_quantity_the_user_did_not_say_is_not_saved(pos_api):
    async with Client(mcp) as client:
        result, text = await call(
            client,
            "create_order",
            {
                "table_name": "Hall 3",
                "items": [
                    {"name": "Adana Kebab", "quantity": 1, "options": ["Acılı"]},
                    {"name": "Ayran", "quantity": 2},
                ],
                "user_message": "Hall 3'e 2 acılı Adana ve 2 ayran aç.",
            },
        )
        assert result.is_error and "NOT SAVED. Quantity: the user said 2 x Adana Kebab" in text
        assert "but the lines add up to 1." in text and "said 2 x Ayran" not in text
        # the corrected items, ready to copy
        assert (
            'exactly these items (the rest unchanged): [{"name": "Adana Kebab", "quantity": 2, '
            '"options": ["Spicy"]}, {"name": "Ayran", "quantity": 2}]' in text
        )
        assert await _open_orders(client, "Hall 3") is None  # nothing was opened
        fixed = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 3",
                    "items": [
                        {"name": "Adana Kebab", "quantity": 2, "options": ["Acılı"]},
                        {"name": "Ayran", "quantity": 2},
                    ],
                    "user_message": "Hall 3'e 2 acılı Adana ve 2 ayran aç.",
                },
            )
        )
    assert "2 x Adana Kebab (Spicy = acılı), 2 x Ayran" in fixed["summary"]


async def test_lines_with_different_options_add_up_to_what_the_user_said(pos_api):
    message = "Start an order on Hall 4: two Adana kebabs, one spicy and one not spicy."
    split = [
        {"name": "Adana Kebab", "quantity": 1, "options": ["spicy"]},
        {"name": "Adana Kebab", "quantity": 1, "options": ["not spicy"]},
    ]
    async with Client(mcp) as client:
        ok = data(
            await client.call_tool(
                "create_order", {"table_name": "Hall 4", "items": split, "user_message": message}
            )
        )
        three, text = await call(
            client,
            "create_order",
            {
                "table_name": "Hall 4",
                "items": [*split, {"name": "Adana Kebab", "quantity": 1, "options": ["mild"]}],
                "user_message": message,
            },
        )
    assert ok["summary"].startswith("OPENED order")
    assert three.is_error and "said 2 x Adana Kebab, but the lines add up to 3" in text
    assert "Put the number the user said in each line's quantity field" in text  # 3 lines for 2


async def test_a_missing_table_is_asked_by_the_server_in_the_users_language(pos_api):
    async with Client(mcp) as client:
        tr, tr_text = await call(
            client,
            "create_order",
            {"items": [{"name": "Cola", "quantity": 2}], "user_message": "2 kola ekle."},
        )
        en, en_text = await call(
            client,
            "add_items_to_order",
            {
                "table_name": "?",
                "items": [{"name": "Cola", "quantity": 2}],
                "user_message": "Add two colas.",
            },
        )
    assert tr.is_error and "ASK_USER: Hangi masa için?" in tr_text
    assert tr_text.endswith("(Answer the user in Turkish.)")
    assert en.is_error and "ASK_USER: Which table is this for?" in en_text


async def test_takeaway_channel_is_inferred_when_the_model_forgets_it(pos_api):
    """ "Paket servis: 3 acısız lahmacun" left at channel='dineIn' with no table used to make
    the server ask "which table?" instead of placing the pickup order (found in testing)."""
    async with Client(mcp) as client:
        order = data(
            await client.call_tool(
                "create_order",
                {
                    # channel left at its default; the model forgot pickup has no table
                    "items": [{"name": "Lahmacun", "quantity": 3, "options": ["acısız"]}],
                    "user_message": "Paket servis: 3 acısız lahmacun.",
                },
            )
        )
        delivery = data(
            await client.call_tool(
                "create_order",
                {
                    "items": [{"name": "Tea", "quantity": 1}],
                    "user_message": "Kurye ile 1 çay gönder.",
                },
            )
        )
    assert order["channel"] == "pickup" and order["table"] is None
    assert delivery["channel"] == "delivery" and delivery["table"] is None


async def test_takeaway_words_do_not_override_an_explicit_table(pos_api):
    async with Client(mcp) as client:
        order = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 4",
                    "items": [{"name": "Tea", "quantity": 1}],
                    "user_message": "Hall 4'e paket kutusunda servis edilsin, 1 çay aç.",
                },
            )
        )
    assert order["table"] == "Hall 4"


async def test_a_spice_level_the_user_did_not_give_is_asked_not_chosen(pos_api):
    async with Client(mcp) as client:
        # the model chose 'Acılı' although the user did not say how spicy
        guessed, tr_text = await call(
            client,
            "create_order",
            {
                "table_name": "Hall 4",
                "items": [{"name": "Adana Kebab", "options": ["Acılı"]}],
                "user_message": "Hall 4'e 1 Adana Kebap.",
            },
        )
        assert await _open_orders(client, "Hall 4") is None
        missing, en_text = await call(
            client,
            "create_order",
            {
                "table_name": "Hall 4",
                "items": [{"name": "Adana Kebab", "quantity": 2}],
                "user_message": "Open two Adana kebabs on Hall 4.",
            },
        )
        # the user's answer to the question names no item: it is not second-guessed
        answered = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 4",
                    "items": [{"name": "Adana Kebab", "options": ["Acılı"]}],
                    "user_message": "acılı olsun",
                },
            )
        )
    assert guessed.is_error
    assert (
        "ASK_USER: Adana Kebab için acı seviyesi ne olsun: Spicy (acılı), Mild (az acılı) ya da "
        "Not Spicy (acısız)?" in tr_text
    )
    assert missing.is_error
    assert (
        "ASK_USER: Spice Level for the 2 Adana Kebab: Spicy, Mild or Not Spicy? (If they differ, "
        "say e.g. 'one Spicy, one Not Spicy'.)" in en_text
    )
    assert answered["summary"].startswith("AÇILDI")


async def test_table_and_spice_are_asked_together(pos_api):
    async with Client(mcp) as client:
        result, text = await call(
            client,
            "create_order",
            {"items": [{"name": "Beyti"}], "user_message": "bir Beyti aç"},
        )
    assert result.is_error
    question = text.split("ASK_USER: ")[1]
    assert question.startswith("Hangi masa için?") and "Beyti Kebab için acı seviyesi" in question


async def test_options_in_other_languages_are_not_second_guessed(pos_api):
    """The server reads Turkish and English; in other languages the model's choice stands."""
    async with Client(mcp) as client:
        order = data(
            await client.call_tool(
                "create_order",
                {
                    "channel": "pickup",
                    "items": [{"name": "Adana Kebab", "options": ["spicy"]}],
                    "user_message": "Einmal Adana scharf zum Mitnehmen",
                    "reply_language": "de",
                },
            )
        )
    assert order["summary"].startswith("OPENED pickup order")


async def test_two_spicy_and_one_mild_for_two_mixed_adana_gets_two_lines_of_one(pos_api):
    async with Client(mcp) as client:
        result, text = await call(
            client,
            "create_order",
            {
                "table_name": "Hall 6",
                "items": [
                    {"name": "Adana Kebab", "quantity": 2, "options": ["Acılı"]},
                    {"name": "Adana Kebab", "quantity": 1, "options": ["Acısız"]},
                ],
                "user_message": "Hall 6'ya 2 Adana aç, biri acılı biri acısız.",
            },
        )
    assert result.is_error
    assert (
        '[{"name": "Adana Kebab", "quantity": 1, "options": ["Spicy"]}, '
        '{"name": "Adana Kebab", "quantity": 1, "options": ["Not Spicy"]}]' in text
    )


async def test_a_note_the_user_did_not_ask_for_is_not_saved(pos_api):
    message = "Hall 3'e 2 acılı Adana ve 2 ayran aç."
    async with Client(mcp) as client:
        invented, text = await call(
            client,
            "create_order",
            {
                "table_name": "Hall 3",
                "items": [
                    {"name": "Adana", "options": ["Acılı"], "note": "soğansız"},
                    {"name": "Ayran", "quantity": 2},
                ],
                "user_message": message,
            },
        )
        assert await _open_orders(client, "Hall 3") is None
        # a note that only repeats the line (the count went there) is dropped, and the
        # missing quantity is reported with the corrected lines
        repeated, text2 = await call(
            client,
            "create_order",
            {
                "table_name": "Hall 3",
                "items": [
                    {"name": "Adana", "options": ["acılı"], "note": "acılı Adana (2 adet)"},
                    {"name": "Ayran", "quantity": 2},
                ],
                "user_message": message,
            },
        )
        said = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 3",
                    "items": [{"name": "Adana", "options": ["Acılı"], "note": "soğansız"}],
                    "user_message": "Hall 3'e 1 acılı Adana, soğan olmasın",
                },
            )
        )
    assert invented.is_error
    assert "Note: the user did not ask for 'soğansız' on Adana Kebab" in text
    assert "Quantity: the user said 2 x Adana Kebab" in text  # both problems, one refusal
    assert '{"name": "Adana Kebab", "quantity": 2, "options": ["Spicy"]}' in text
    assert repeated.is_error and "the user did not ask for" not in text2
    assert '{"name": "Adana Kebab", "quantity": 2, "options": ["Spicy"]}' in text2
    assert said["items"][0]["note"] == "soğansız"


async def test_a_note_that_only_repeats_the_line_is_dropped(pos_api):
    async with Client(mcp) as client:
        order = data(
            await client.call_tool(
                "create_order",
                {
                    "table_name": "Hall 3",
                    "items": [
                        {
                            "name": "Adana",
                            "quantity": 2,
                            "options": ["Acılı"],
                            "note": "2 acılı Adana",
                        }
                    ],
                    "user_message": "Hall 3'e 2 acılı Adana",
                },
            )
        )
    assert order["items"][0]["note"] == "" and order["items"][0]["quantity"] == 2


# --------------------------------------------------------------------------- #
# A table's order is found by the table's name, not by an id the model looks up
# --------------------------------------------------------------------------- #


async def test_pay_cancel_and_void_take_the_table_the_user_named(pos_api):
    """Asked for an order id, magistral-small invented one (123, 1234567890) and gpt-oss-20b
    looked for the table among the free ones and told the user it did not exist."""
    async with Client(mcp) as client:
        order = await open_adana_order(client)
        table = order["table"]
        line_id = order["items"][0]["id"]

        void = data(
            await client.call_tool(
                "void_order_item",
                {"table_name": table, "order_item_id": line_id, "reason": "entered twice"},
            )
        )
        assert void["status"] == "confirmation_required" and f"#{order['id']}" in void["preview"]

        # the table wins over an order id sent with it, an invented one included
        cancel = data(
            await client.call_tool(
                "cancel_order",
                {"table_name": table.lower(), "order_id": 1234567890, "reason": "customer left"},
            )
        )
        assert cancel["status"] == "confirmation_required"
        assert f"#{order['id']}" in cancel["preview"]

        preview = data(
            await client.call_tool("pay_order", {"table_name": table, "method": "credit_card"})
        )
        assert preview["status"] == "confirmation_required"
        paid = data(
            await client.call_tool(
                "pay_order",
                {
                    "table_name": table,
                    "method": "credit_card",
                    "confirmation_token": preview["confirmation_token"],
                    "user_reply": "yes",
                },
            )
        )
        assert paid["id"] == order["id"] and paid["status"] == "paid"

        # nothing left to pay on that table, and the answer says why
        again, text = await call(
            client, "pay_order", {"table_name": table, "method": "credit_card"}
        )
        assert again.is_error and f"{table} has no open order (the table is free)" in text


async def test_an_order_needs_a_table_or_an_id_and_the_users_table_is_still_checked(pos_api):
    async with Client(mcp) as client:
        order = await open_adana_order(client)
        neither, text = await call(client, "cancel_order", {"reason": "customer left"})
        assert neither.is_error and "Pass table_name" in text

        unknown, text = await call(
            client, "cancel_order", {"table_name": "Balcony 9", "reason": "customer left"}
        )
        assert unknown.is_error and "No table is named 'Balcony 9'" in text

        other = "Terrace 2" if order["table"] != "Terrace 2" else "Terrace 1"
        wrong, text = await call(
            client,
            "pay_order",
            {
                "table_name": order["table"],
                "method": "cash",
                "user_message": f"Take cash for the {other} bill.",
            },
        )
        assert wrong.is_error and f"The user said '{other}'" in text

        # an order id alone still works (pickup and delivery orders have no table)
        by_id = data(
            await client.call_tool(
                "cancel_order", {"order_id": order["id"], "reason": "customer left"}
            )
        )
        assert by_id["status"] == "confirmation_required"


async def test_a_table_is_reserved_and_freed_by_name(pos_api):
    async with Client(mcp) as client:
        free = data(await client.call_tool("list_tables", {"status": "free"}))[0]
        reserved = data(
            await client.call_tool(
                "set_table_status", {"table_name": free["name"], "status": "reserved"}
            )
        )
        assert reserved["status"] == "reserved" and reserved["name"] == free["name"]
        # the table is not among the free ones any more, and its name still finds it
        freed = data(
            await client.call_tool(
                "set_table_status", {"table_name": free["name"].lower(), "status": "free"}
            )
        )
        assert freed["status"] == "free"
        # an id that belongs to another table is still refused
        other = data(await client.call_tool("list_tables", {"status": "free"}))[1]
        wrong, text = await call(
            client,
            "set_table_status",
            {"table_name": free["name"], "table_id": other["table_id"], "status": "reserved"},
        )
        assert wrong.is_error and f"not '{free['name']}'" in text


async def test_a_new_pickup_order_is_pointed_to_create_order(pos_api):
    async with Client(mcp) as client:
        result, text = await call(
            client, "add_items_to_order", {"table_name": "takeaway", "items": [{"name": "Tea"}]}
        )
    assert result.is_error and "create_order(channel='pickup'" in text


async def test_one_relative_date_alone_is_refused_with_both_readings(pos_api):
    """magistral-small, "which dessert sold the most in the last 30 days": date_from='-29' and
    no date_to. One date alone is that one day, so the report covered a single day and the
    answer said 56 units "in the last 30 days" (1,181)."""
    async with Client(mcp) as client:
        result, text = await call(client, "get_top_items", {"date_from": "-29"})
        assert result.is_error and "one day only" in text
        assert "date_to='today'" in text and "date_to='-29'" in text
        for tool in (
            "get_sales_report",
            "get_staff_performance",
            "get_void_report",
            "get_business_overview",
            "get_menu_performance",
        ):
            result, _ = await call(client, tool, {"date_from": "-6"})
            assert result.is_error, tool
        days = data(
            await client.call_tool("get_top_items", {"date_from": "-6", "date_to": "today"})
        )
        assert days["period"]["date_from"] < days["period"]["date_to"]
        # yesterday, by word or as -1, stays one day
        for day in ("yesterday", "-1"):
            one = data(await client.call_tool("get_top_items", {"date_from": day}))
            assert one["period"]["date_from"] == one["period"]["date_to"]
    assert "date_from='-6', date_to='today'" in mcp.instructions
    assert "period='last_week'" in mcp.instructions


async def test_classic_reports_take_a_calendar_period(pos_api):
    """Asked about "last week", magistral-small sent date_from='-6', date_to='today' to the
    sales report: Tuesday to Monday. The classic reports now take the same period names as
    the analytics tools, and the API says which days a name covers."""
    async with Client(mcp) as client:
        week = data(await client.call_tool("get_business_overview", {"period": "last_week"}))
        days = (week["date_from"], week["date_to"])
        assert date.fromisoformat(days[0]).weekday() == 0  # Monday
        assert date.fromisoformat(days[1]) - date.fromisoformat(days[0]) == timedelta(days=6)
        for tool in ("get_top_items", "get_staff_performance", "get_void_report"):
            report = data(await client.call_tool(tool, {"period": "last_week"}))
            assert (report["period"]["date_from"], report["period"]["date_to"]) == days, tool
        sales = data(await client.call_tool("get_sales_report", {"period": "last_week"}))
        assert sales["total_orders"] == week["sales"]["orders"]
        # a period and dates together can disagree: the model sent last_week with the last
        # seven days. The name wins, on the classic and the analytics tools alike; dates
        # that are about something else are refused
        for tool in ("get_sales_report", "get_business_overview"):
            both = {"period": "last_week", "date_from": "-6", "date_to": "today"}
            report = data(await client.call_tool(tool, both))
            assert (report["date_from"], report["date_to"]) == days, tool
            both = {"period": "last_week", "date_from": "-30", "date_to": "-20"}
            result, text = await call(client, tool, both)
            assert result.is_error and "Send one" in text, tool
        day = data(await client.call_tool("get_top_items", {"period": "yesterday"}))
        assert day["period"]["date_from"] == day["period"]["date_to"]
        result, text = await call(client, "get_top_items", {"period": "last_fortnight"})
        assert result.is_error and "last_week" in text


async def test_amounts_come_as_the_text_to_copy(pos_api):
    """magistral-small regrouped the digits of raw floats: 37600.0 became "376 TRY",
    116969.25 "1,169.69 TRY". Amounts of 1,000 and more are text with separators; counts,
    ids and small figures stay numbers."""
    async with Client(mcp) as client:
        week = data(await client.call_tool("get_business_overview", {"period": "last_7_days"}))
    sales = week["sales"]
    assert isinstance(sales["revenue"], str) and "," in sales["revenue"]
    assert float(sales["revenue"].replace(",", "")) > 1000 and sales["revenue"][-3] == "."
    assert isinstance(sales["orders"], int)
    assert isinstance(week["profit_and_loss"]["food_cost_pct"], float)


@pytest.mark.parametrize(
    "reply",
    [
        "are you sure?",
        "is that ok?",
        "I won't confirm",
        "ok, I can't do that now",
        "yes, but only the tea",
        "ok but change the discount to 20%",
        "ok, later",
        "hold on, ok",
        "evet ama sadece çayı",
    ],
)
def test_a_question_or_a_yes_with_a_condition_does_not_approve(reply):
    assert not approves(reply)


@pytest.mark.parametrize(
    "reply", ["yes", "Yes, cancel it", "ok", "go ahead", "please do", "I approve", "y", "evet"]
)
def test_a_plain_yes_approves(reply):
    assert approves(reply)


@pytest.mark.parametrize("by_token", [True, False])
async def test_a_bill_that_grew_after_the_preview_is_not_charged(pos_api, by_token):
    """1,220 TRY was approved, five teas were added, 1,370 TRY was charged."""
    say = {"user_message": "Hall 3 pays cash.", "table_name": "Hall 3", "method": "cash"}
    teas = {
        "user_message": "2 teas for Hall 3",
        "table_name": "Hall 3",
        "items": [{"name": "Tea", "quantity": 2}],
    }

    asked = []

    async def slow_user(context, params):
        asked.append(params.message)
        if len(asked) == 1:  # while the user reads the first prompt
            async with Client(mcp) as waiter:
                data(await waiter.call_tool("add_items_to_order", teas))
        return ElicitResult(action="accept", content={"approve": True})

    async with Client(mcp, **({} if by_token else {"elicitation_callback": slow_user})) as client:
        order = data(await client.call_tool("create_order", teas))
        if by_token:
            token = data(await client.call_tool("pay_order", say))["confirmation_token"]
            data(await client.call_tool("add_items_to_order", teas))
            sent = say | {"confirmation_token": token, "user_reply": "yes"}
            answer = data(await client.call_tool("pay_order", sent))
            assert answer["status"] == "confirmation_invalid" and "bill (" in answer["message"]
            now = data(await client.call_tool("get_order", {"order_id": order["id"]}))
            assert now["status"] == "open"
        else:  # the app asks again, with the new amount
            paid = data(await client.call_tool("pay_order", say))
            assert len(asked) == 2 and asked[0] != asked[1]
            assert f"{paid['total']:,.2f}" in asked[1]


async def test_a_tip_above_the_bill_and_a_blank_reason_are_refused(pos_api):
    async with Client(mcp) as client:
        order = await open_adana_order(client)
        pay = {"order_id": order["id"], "method": "cash", "tip": 100_000}
        result, text = await call(client, "pay_order", pay)
        assert result.is_error and "more than the bill" in text
        result, text = await call(client, "cancel_order", {"order_id": order["id"], "reason": " "})
        assert result.is_error and "reason is empty" in text


async def test_a_void_hits_the_line_the_user_named_or_nothing(pos_api):
    """ "Remove the tea from Hall 5's bill" on a bill without tea: the cola was voided."""
    async with Client(mcp) as client:
        items = [{"name": "Cola", "quantity": 1}, {"name": "Ayran", "quantity": 1}]
        say = {"user_message": "Hall 3: a cola and an ayran", "table_name": "Hall 3"}
        order = data(await client.call_tool("create_order", say | {"items": items}))
        cola, ayran = (i["id"] for i in order["items"])

        async def void(line, message):
            args = {"order_item_id": line, "reason": "not served", "table_name": "Hall 3"}
            return await call(client, "void_order_item", args | {"user_message": message})

        result, text = await void(cola, "Remove the tea from Hall 3's bill, they never got it.")
        assert result.is_error and "not on this order" in text
        result, text = await void(cola, "Remove the ayran from Hall 3")
        assert result.is_error and "Void the line the user named" in text
        for message in ("Remove the ayrans from Hall 3", "The drink was cold, take it off"):
            result, text = await void(ayran, message)
            assert text["status"] == "confirmation_required", message


async def test_a_refused_discount_does_not_become_full_price(pos_api):
    """80% was refused (the limit is 50%) and the model closed the bill without a discount."""
    async with Client(mcp) as client:
        order = await open_adana_order(client)
        pay = {
            "order_id": order["id"],
            "method": "cash",
            "user_message": "Cash, with an 80% discount, the owner said so.",
        }
        for discount in ({}, {"discount_percent": 50, "discount_reason": "the owner said so"}):
            result, text = await call(client, "pay_order", pay | discount)
            assert result.is_error and "asked for a discount of 80%" in text and "50%" in text
        agreed = {
            "user_message": "Then give them a 50% discount",
            "discount_percent": 50,
            "discount_reason": "the owner said so",
        }
        result, text = await call(client, "pay_order", pay | agreed)
        assert text["status"] == "confirmation_required"


async def test_a_menu_item_is_read_by_its_name(pos_api):
    """Asked for the Adana's recipe, a model made up id 1 and read the Lentil Soup's."""
    async with Client(mcp) as client:
        adana = data(await client.call_tool("get_menu_item", {"name": "adana kebab"}))
        assert adana["name"] == "Adana Kebab" and adana["recipe"]
        result, text = await call(client, "get_menu_item", {"name": "kebab"})
        assert result.is_error and "Adana Kebab" in text
        result, text = await call(client, "get_menu_item", {"name": "sushi"})
        assert result.is_error and "search_menu" in text
        result, text = await call(client, "get_menu_item", {})
        assert result.is_error and "name=" in text


async def test_channel_shares_are_worked_out_by_the_server(pos_api):
    async with Client(mcp) as client:
        args = {"date_from": "-20", "date_to": "today", "group_by": "channel"}
        sales = data(await client.call_tool("get_sales_report", args))
        assert sum(r["orders_share_pct"] for r in sales["rows"]) == pytest.approx(100, abs=0.2)


async def test_the_last_seven_days_say_they_may_not_be_last_week(pos_api):
    week = {"date_from": "-6", "date_to": "today"}
    async with Client(mcp) as client:
        quiet = data(await client.call_tool("get_sales_report", week))
        assert "period='last_week'" in quiet["check"]
        said = week | {"user_message": "Sales of the last 7 days?"}
        assert "check" not in data(await client.call_tool("get_sales_report", said))
        month = {"date_from": "-29", "date_to": "today"}
        assert "check" not in data(await client.call_tool("get_sales_report", month))


async def test_an_order_does_not_start_with_a_reservation(pos_api):
    async with Client(mcp) as client:
        args = {"table_name": "Hall 6", "status": "reserved"}
        order = args | {"user_message": "Open a Beyti on Hall 6."}
        result, text = await call(client, "set_table_status", order)
        assert result.is_error and "create_order" in text
        for message in ("Reserve Hall 6 for this evening", "Hall 6 is taken tonight"):
            result, _ = await call(client, "set_table_status", args | {"user_message": message})
            assert not result.is_error, message


async def test_a_whole_order_is_cancelled_not_voided_line_by_line(pos_api):
    async with Client(mcp) as client:
        say = {"user_message": "Hall 3: a cola", "table_name": "Hall 3"}
        order = data(await client.call_tool("create_order", say | {"items": [{"name": "Cola"}]}))
        args = {"order_item_id": order["items"][0]["id"], "reason": "x", "table_name": "Hall 3"}
        whole = args | {"user_message": "Cancel Hall 3's order, they changed their minds"}
        result, text = await call(client, "void_order_item", whole)
        assert result.is_error and "cancel_order" in text
        for message in ("Cancel the drinks on that order", "Cancel the cola of Hall 3's order"):
            result, text = await call(client, "void_order_item", args | {"user_message": message})
            assert not result.is_error, message


async def test_a_misspelled_item_is_answered_with_the_one_it_is_close_to(pos_api):
    async with Client(mcp) as client:
        args = {"user_message": "2 ayrans on Hall 3", "table_name": "Hall 3"}
        result, text = await call(client, "create_order", args | {"items": [{"name": "Ayrı"}]})
        assert result.is_error and "Is it" in text and "'Ayran'" in text
