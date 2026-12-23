"""A restaurant's own menu and orders: reading the files, and honest reports afterwards."""

import base64
import csv
import io
import json
import zipfile
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import httpx
import openpyxl
import pytest
from mcp.client import Client
from sqlalchemy import text
from sqlmodel import delete

from pos_api.db.models import Order, OrderItem, Payment
from pos_api.db.seed import ensure_demo_data
from pos_api.services import importer
from pos_api.services.analytics import Data
from pos_api.services.importer import Unclear, at_clock, day, moment, number
from pos_api.services.tables import Unreadable, open_table
from pos_mcp.server import mcp
from pos_web.app import create_app

EXAMPLES = Path(__file__).parent.parent / "web" / "public" / "examples"
MENU = "item,category,price\nTea,Drinks,20\nSoup,Starters,80\n"
ORDERS = "order_id,opened_at,channel\n1,2026-01-05 12:00,dine_in\n2,2026-01-06 19:30,delivery\n"
LINES = "order_id,item,quantity,unit_price\n1,Tea,2,20\n1,Soup,1,80\n2,Soup,3,80\n"


def encoded(file: str | bytes) -> str:
    return base64.b64encode(file if isinstance(file, bytes) else file.encode()).decode()


def pack(menu=MENU, orders=ORDERS, order_lines=LINES, words=None, **how) -> dict:
    """The request for these files. A kind takes one file, or a dict of files by name.
    `how`: per file name, the columns and the values for every row."""
    body: dict = {"files": [], "words": words or {}}
    for kind, given in (("menu", menu), ("orders", orders), ("order_lines", order_lines)):
        body[kind] = []
        for name, file in (given if isinstance(given, dict) else {f"{kind}.csv": given}).items():
            body[kind].append({"file": len(body["files"]), **how.get(name.split(".")[0], {})})
            body["files"].append({"name": name, "content": encoded(file)})
    return body


def send(client, check=False, **files) -> dict:
    answer = client.post("/data/import", params={"check": check}, json=pack(**files))
    assert answer.status_code == 200, answer.text
    return answer.json()


def problems(client, **files) -> list[tuple]:
    report = send(client, check=True, **files)
    assert not report["ok"]
    return [(p["kind"], p["row"], p["column"]) for p in report["problems"]]


@pytest.mark.parametrize(
    ("written", "meant"),
    [
        ("12", "12"),
        ("12.5", "12.5"),
        ("12,50", "12.50"),
        ("1,234.50", "1234.50"),
        ("1.234,50", "1234.50"),
        ("1.234.567", "1234567"),
        ("₺ 1 250,00", "1250.00"),
        ("0.500", "0.500"),
        ("12.5000", "12.5000"),
        ("-3", "-3"),
    ],
)
def test_numbers(written, meant):
    assert number(written) == Decimal(meant)


@pytest.mark.parametrize(
    "written", ["1,234", "1.234", "12.3.4", "1,23.45", "1e5", "abc", "--1", "٣"]
)
def test_unclear_numbers_are_refused(written):
    with pytest.raises(Unclear):
        number(written)


@pytest.mark.parametrize(
    "written", ["2026-01-05 12:00", "2026-01-05T12:00:00", "05.01.2026 12:00", "2026-01-05T09:00Z"]
)
def test_times_are_local(written):
    assert moment(written).isoformat() == "2026-01-05T09:00:00+00:00"


@pytest.mark.parametrize(
    "written", ["03/04/2026 12:00", "2026-01-05", "2026-02-30 10:00", "2999-01-01 10:00", "noon"]
)
def test_unclear_times_are_refused(written):
    with pytest.raises(Unclear):
        moment(written)


def test_the_example_files_work(client):
    files = {n: (EXAMPLES / f"{n}.csv").read_bytes() for n in importer.FILES}
    report = send(client, **files)
    assert report["ok"] and report["revenue"] == 810 and not report["ignored_columns"]
    for name, spec in importer.FILES.items():
        header = files[name].decode().splitlines()[0].split(",")
        assert header == spec["required"] + spec["optional"] or set(header) == {
            *spec["required"],
            *spec["optional"],
        }


def test_a_check_saves_nothing(client):
    before = client.get("/data").json()
    report = send(client, check=True)
    assert report["ok"] and (report["orders"], report["order_lines"]) == (2, 3)
    assert report["revenue"] == 360
    assert client.get("/data").json() == before


def test_every_problem_is_named_and_nothing_is_saved(client):
    before = client.get("/data").json()
    files = {
        "menu": MENU + "tea,Drinks,30\n",
        "orders": ORDERS + "2,2026-01-06 20:00,drone\n3,2026-01-07 20:00,pickup\n",
        "order_lines": LINES + "1,Soup,0.5,80\n9,Soup,1,80\n",
    }
    assert problems(client, **files) == [
        ("menu", 4, "item"),
        ("orders", 4, "channel"),
        ("order_lines", 5, "quantity"),
    ]
    assert send(client, **files)["ok"] is False
    assert client.get("/data").json() == before


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"order_lines": LINES + "9,Soup,1,80\n"}, ("order_lines", 5, "order_id")),
        ({"order_lines": LINES + "1,Pizza,1,80\n"}, ("order_lines", 5, "item")),
        ({"orders": ORDERS + "2,2026-01-06 20:00,pickup\n"}, ("orders", 4, "order_id")),
        ({"orders": ORDERS + "3,2026-01-06 20:00,pickup\n"}, ("orders", 4, "order_id")),
        ({"menu": "item,price\nTea,20\n"}, ("menu", 1, None)),
        ({"menu": b"PK\x03\x04\x00\x00"}, ("menu", None, None)),
        ({"menu": b""}, ("menu", 1, None)),
        ({"menu": "item,category,price\n"}, ("menu", None, None)),
        ({"menu": "item,category,price\nTea,Hot, drinks,20\n"}, ("menu", 2, None)),
        (
            {
                "orders": ORDERS.replace("channel", "channel,discount").replace(
                    "dine_in", "dine_in,500"
                )
            },
            ("orders", 2, "discount"),
        ),
    ],
)
def test_problems_in_the_files(client, files, expected):
    assert problems(client, **files)[0] == expected


def test_a_long_list_of_problems_is_cut(client):
    bad = MENU + "".join(f"Dish {n},Mains,free\n" for n in range(200))
    report = send(client, check=True, menu=bad)
    assert len(report["problems"]) == importer.MAX_PROBLEMS and report["problem_count"] == 200


def test_turkish_excel_files(client):
    """Semicolons, decimal commas and the Windows code page."""
    menu = "item;category;price\nÇay;İçecek;20,00\nŞiş Köfte;Izgara;1.250,50\n".encode("cp1254")
    orders = "order_id;opened_at;channel\n1;05.01.2026 12:00;dine_in\n"
    lines = "order_id;item;quantity;unit_price\n1;Çay;2;20,00\n1;Şiş Köfte;1;1.250,50\n"
    report = send(client, menu=menu, orders=orders, order_lines=lines)
    assert report["ok"] and report["revenue"] == 1290.5
    assert {i["name"] for i in client.get("/menu/items").json()} == {"Çay", "Şiş Köfte"}


def test_what_the_user_should_look_at(client):
    report = send(
        client,
        orders="order_id,opened_at,channel,staff,total,colour\n"
        "A-1,2026-01-05 12:00,dine_in,Ann,120,red\nA-2,2026-01-06 19:30,delivery,,999,blue\n",
        order_lines=LINES.replace("\n1,", "\nA-1,").replace("\n2,", "\nA-2,"),
    )
    assert report["ok"] and report["ignored_columns"] == {"orders": ["colour"]}
    said = " ".join(report["warnings"])
    assert "staff is empty in 1 of 2" in said
    assert "1 of 2 orders have a total that differs" in said and "A-2" in said
    assert "numbered 1, 2, 3" in said


def test_own_data_is_never_refreshed(client, engine):
    send(client)
    status = client.get("/data").json()
    assert status["own_data"] and not status["auto_refresh"]
    assert ensure_demo_data(engine) == "not used: this is your own data"
    assert client.get("/data").json() == status
    # Demo data can be brought back, and is demo data again.
    demo = client.post("/data/regenerate", json={"days": 7}).json()
    assert not demo["own_data"] and demo["not_recorded"] == {}


def test_own_data_of_an_older_version_stops_the_start(client, engine):
    send(client)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE orders DROP COLUMN tip"))
    with pytest.raises(SystemExit, match="Your imported data"):
        ensure_demo_data(engine)


def test_missing_figures_are_null_not_zero(client):
    send(client)
    days = {"date_from": "2026-01-01", "date_to": "2026-01-31"}
    overview = client.get("/analytics/overview", params=days).json()
    assert overview["sales"]["revenue"] == 360 and overview["sales"]["discounts"] is None
    assert overview["profit_and_loss"]["food_cost"] is None
    assert overview["profit_and_loss"]["operating_profit"] is None
    assert {"costs", "discounts", "customers", "labor"} <= overview["not_recorded"].keys()
    assert overview["data_covers"].startswith("2026-01-05 to 2026-01-06")
    inside = {"date_from": "2026-01-05", "date_to": "2026-01-06"}
    assert "data_covers" not in client.get("/analytics/overview", params=inside).json()
    assert client.get("/analytics/labor", params=days).json()["staff"] is None
    assert client.get("/analytics/inventory", params=days).json()["ingredients"] is None

    def query(**body) -> dict:
        return client.post("/analytics/query", json={**days, **body}).json()

    profit = query(dataset="orders", metrics=["revenue", "profit"])
    assert (
        profit["totals"] == {"revenue": 360, "profit": None} and "costs" in profit["not_recorded"]
    )
    assert query(dataset="shifts", metrics=["hours"])["totals"] == {"hours": None}
    assert "not_recorded" not in query(dataset="orders", metrics=["revenue"])

    def sql(statement: str) -> dict:
        return client.post("/analytics/sql", json={"sql": statement}).json()

    assert sql("SELECT SUM(discount) AS d FROM sales")["rows"] == [{"d": None}]
    assert "reviews" in sql("SELECT COUNT(*) FROM reviews")["not_recorded"]
    assert "not_recorded" not in sql("SELECT SUM(total) FROM sales")


def test_the_demo_data_lacks_nothing(client):
    for report in ("overview", "menu", "customers", "labor", "inventory", "service"):
        answer = client.get(f"/analytics/{report}").json()
        assert "not_recorded" not in answer and "data_covers" not in answer


def as_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def test_the_same_orders_give_the_same_figures(client, session):
    """The demo data written to files and imported: every sales figure must survive."""
    data = Data(session)
    orders = [
        {
            **{k: o[k] for k in ("order_id", "opened_at", "closed_at", "channel", "status")},
            **{k: o[k] for k in ("staff", "payment_method", "source", "discount", "tip")},
            **{k: o[k] for k in ("discount_reason", "guest_count", "total")},
            "table": o["table_name"],
            "customer": o["customer_id"],
        }
        for o in data.orders
        if o["payment_method"] != "split"  # one payment method per order in the file
    ]
    kept = {o["order_id"] for o in orders}
    lines = [
        {
            **{k: i[k] for k in ("order_id", "item", "quantity", "unit_price", "options")},
            "voided": "yes" if i["status"] == "void" else "no",
            "void_reason": i["void_reason"],
        }
        for i in data.order_items
        if i["order_id"] in kept
    ]
    menu = [{k: i[k] for k in ("item", "category", "price")} for i in data.menu]
    days = {"date_from": orders[0]["opened_at"][:10], "date_to": orders[-1]["opened_at"][:10]}
    for model, column in (
        (Payment, Payment.order_id),
        (OrderItem, OrderItem.order_id),
        (Order, Order.id),
    ):
        session.exec(delete(model).where(column.not_in(kept)))
    session.commit()

    def figures() -> dict:
        overview = client.get("/analytics/overview", params=days).json()
        sales = {k: v for k, v in overview["sales"].items() if k != "delivery_fees"}
        operations = ("dine_in_orders", "cancelled_orders", "voided_lines", "voided_value")
        items = client.get("/reports/top-items", params={**days, "limit": 50}).json()
        return {
            **sales,
            **{k: overview["operations"][k] for k in operations},
            "channels": {r["channel"]: r["revenue"] for r in overview["by_channel"]},
            "sources": {r["source"]: r["revenue"] for r in overview["by_source"]},
            "methods": {r["method"]: r["amount"] for r in overview["by_payment_method"]},
            "trend": overview["trend"],
            "dayparts": overview["by_daypart"],
            "items": sorted((i["name"], i["quantity"], i["revenue"]) for i in items),
            "staff": sorted(
                (r["name"], r["orders"], r["revenue"])
                for r in client.get("/reports/staff", params=days).json()
            ),
        }

    before = figures()
    report = send(client, menu=as_csv(menu), orders=as_csv(orders), order_lines=as_csv(lines))
    assert report["ok"], report["problems"][:3]
    assert not [w for w in report["warnings"] if "differs" in w]
    assert figures() == before


async def test_the_model_is_told_what_is_missing(pos_api):
    await pos_api.post("/data/import", params={"check": False}, json=pack())
    async with Client(mcp) as mcp_client:

        async def call(name: str, **args):
            result = await mcp_client.call_tool(name, args)
            return json.loads(result.content[0].text)

        assert "staff" in (await call("get_staff_performance"))["not_recorded"]
        voids = await call("get_void_report")
        assert voids["cancelled_orders"] is None and "voids" in voids["not_recorded"]
        assert "stock" in (await call("get_inventory"))["not_recorded"]
        assert "reservations" in (await call("list_reservations"))["not_recorded"]
        assert "2026-01-05 to 2026-01-06" in (await call("get_sales_report"))["data_covers"]
        assert "data_covers" in await call("get_top_items")
        assert (await call("get_daily_summary"))["discounts"] is None


async def test_the_web_app_checks_and_imports(pos_api):
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        checked = await http.post("/api/data/import/check", json=pack())
        assert checked.json()["ok"] and not (await http.get("/api/data")).json()["own_data"]
        assert (await http.post("/api/data/import", json=pack())).json()["ok"]
        assert (await http.get("/api/data")).json()["own_data"]
        # Another web site can only send a form or plain text here: neither is read.
        raw = json.dumps(pack())
        foreign = await http.post(
            "/api/data/import", content=raw, headers={"Content-Type": "text/plain"}
        )
        assert foreign.status_code == 422
        look = await http.post(
            "/api/data/import/look", json={"kind": "menu", "content": encoded(MENU)}
        )
        assert look.json()["rows"] == 2


# --------------------------------------------------------------------------- #
# Files of another POS
# --------------------------------------------------------------------------- #

THEIR_ORDERS = (
    "Check No;Open Time;Order Type;Payment;Server;Amount\n"
    "1;05.01.2026 12:00;Table;VISA;Ann;120\n"
    "2;06.01.2026 19:30;To Go;Barter;Bob;240\n"
    "3;06.01.2026 20:30;TO-GO;CASH;Bob;80\n"
)
THEIR_LINES = "Check No,Product,Qty,Price,Line Amount\n1,Tea,2,20,40\n1,Soup,1,80,80\n"
THEIR_LINES += "2,Soup,3,80,240\n3,Soup,1,80,80\n"
ORDER_COLUMNS = {
    "order_id": "Check No",
    "opened_at": "Open Time",
    "channel": "Order Type",
    "payment_method": "Payment",
    "staff": "Server",
}
LINE_COLUMNS = {
    "order_id": "Check No",
    "item": "Product",
    "quantity": "Qty",
    "unit_price": "Price",
}


def look(client, kind: str, file: str | bytes, sheet: str | None = None) -> dict:
    body = {"kind": kind, "content": encoded(file), "sheet": sheet}
    answer = client.post("/data/import/look", json=body)
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_the_columns_of_another_pos_are_proposed(client):
    seen = look(client, "orders", THEIR_ORDERS)
    assert seen["rows"] == 3 and not seen["error"] and not seen["our_names"]
    assert seen["matches"] == ORDER_COLUMNS
    columns = {c["name"]: c for c in seen["columns"]}
    assert columns["Open Time"]["examples"][0] == "05.01.2026 12:00"
    words = {w["text"]: (w["count"], w["unknown"]) for w in columns["Order Type"]["words"]}
    assert words["To Go"][0] == 2 and words["To Go"][1]["channel"] == "pickup"
    assert words["Table"][1]["channel"] == "dine_in"
    paid = {w["text"]: w["unknown"] for w in columns["Payment"]["words"]}
    assert "payment_method" not in paid["CASH"]  # known, nothing to ask
    assert paid["VISA"]["payment_method"] == "credit_card"
    assert paid["Barter"]["payment_method"] is None
    # "Price" could be for the whole line: the owner has to say so.
    assert look(client, "order_lines", THEIR_LINES)["matches"] == {
        k: v for k, v in LINE_COLUMNS.items() if k != "unit_price"
    }


def test_turkish_columns_are_proposed(client):
    menu = "ÜRÜN ADI;KATEGORİ;SATIŞ FİYATI\nÇay;İçecek;20\n".encode("cp1254")
    assert look(client, "menu", menu)["matches"] == {
        "item": "ÜRÜN ADI",
        "category": "KATEGORİ",
        "price": "SATIŞ FİYATI",
    }
    orders = "Adisyon No;Açılış Saati;Sipariş Tipi;Ödeme Türü\n1;05.01.2026 12:00;GEL AL;NAKİT\n"
    seen = look(client, "orders", orders)
    assert set(seen["matches"]) == {"order_id", "opened_at", "channel", "payment_method"}
    meanings = [w["unknown"] for c in seen["columns"][2:] for w in c["words"]]
    assert meanings[0]["channel"] == "pickup" and meanings[1]["payment_method"] == "cash"


def test_our_own_names_are_taken_at_their_word(client):
    seen = look(
        client, "orders", ORDERS.replace("channel", "Channel,Server").replace("in\n", "in,A\n")
    )
    assert seen["matches"] == {
        "order_id": "order_id",
        "opened_at": "opened_at",
        "channel": "Channel",
    }
    for kind in importer.FILES:
        example = look(client, kind, (EXAMPLES / f"{kind}.csv").read_bytes())
        assert example["our_names"] and set(example["matches"]) == {
            f["name"] for f in example["fields"]
        }
        for ours, theirs in example["matches"].items():
            words = next(c["words"] for c in example["columns"] if c["name"] == theirs)
            assert not [w for w in words if ours in w["unknown"]]


def test_two_columns_with_one_name_can_be_told_apart(client):
    menu = "Name,Name,Category,Price\nT1,Tea,Drinks,20\nS1,Soup,Starters,80\n"
    seen = look(client, "menu", menu)
    assert [c["name"] for c in seen["columns"]] == ["Name", "Name (2)", "Category", "Price"]
    columns = {"item": "Name (2)", "category": "Category", "price": "Price"}
    body = pack(menu={"m.csv": menu}, m={"columns": columns})
    assert client.post("/data/import", params={"check": True}, json=body).json()["ok"]
    assert look(client, "menu", "item,Item,category,price\n")["matches"].get("item") is None


@pytest.mark.parametrize("file", [b"", b"PK\x03\x04\x00\x00", b"\n"])
def test_a_file_without_a_table(client, file):
    seen = look(client, "menu", file)
    assert seen["error"] and not seen["columns"] and seen["fields"]


def test_a_column_with_many_words_is_not_offered_for_matching(client):
    orders = "Check No,Order Type\n" + "".join(f"{n},type {n}\n" for n in range(500))
    assert [c["words"] for c in look(client, "orders", orders)["columns"]] == [None, None]


def channels(client) -> dict[str, int]:
    days = {"date_from": "2026-01-01", "date_to": "2026-01-31"}
    rows = client.get("/analytics/overview", params=days).json()["by_channel"]
    return {r["channel"]: r["orders"] for r in rows}


def matched(**more) -> dict:
    words = {"channel": {"Table": "dine_in", "to go": "pickup"}}
    words["payment_method"] = {"VISA": "credit_card", "Barter": ""}
    return {
        "orders": THEIR_ORDERS,
        "order_lines": THEIR_LINES,
        "words": words,
        **more,
    }


def test_matched_files_are_imported(client):
    body = pack(**matched())
    body["orders"][0]["columns"], body["order_lines"][0]["columns"] = ORDER_COLUMNS, LINE_COLUMNS
    report = client.post("/data/import", params={"check": False}, json=body).json()
    assert report["ok"], report["problems"]
    assert report["revenue"] == 440
    assert report["ignored_columns"] == {"orders": ["Amount"], "order_lines": ["Line Amount"]}
    assert "payment_method is empty in 1 of 3 orders." in report["warnings"]
    assert channels(client) == {"dineIn": 1, "pickup": 2}


def test_a_word_nobody_explained_is_a_problem(client):
    body = pack(**matched(words={"channel": {"Table": "dine_in"}}))
    body["orders"][0]["columns"], body["order_lines"][0]["columns"] = ORDER_COLUMNS, LINE_COLUMNS
    report = client.post("/data/import", json=body).json()
    first = report["problems"][0]
    assert first["message"].startswith("'VISA' is not one of: cash, credit_card")
    assert (first["file"], first["row"]) == ("orders.csv", 2)
    assert (first["column"], first["their_column"]) == ("payment_method", "Payment")


def test_one_channel_for_all_orders(client):
    orders = {"o.csv": "order_id,opened_at\n1,2026-01-05 12:00\n2,2026-01-06 19:30\n"}
    how = {"every": {"channel": "delivery"}, "columns": {c: c for c in ("order_id", "opened_at")}}
    assert send(client, orders=orders, o=how)["ok"]
    assert channels(client) == {"delivery": 2}


@pytest.mark.parametrize(
    ("columns", "said"),
    [
        ({"item": "item", "category": "Group", "price": "price"}, "no column 'Group'"),
        ({"item": "item", "category": "item", "price": "price"}, "used for item and category"),
        ({"item": "item", "category": "category"}, "Missing columns: price"),
    ],
)
def test_a_wrong_match_is_a_problem(client, columns, said):
    report = send(client, menu={"m.csv": MENU}, m={"columns": columns})
    assert not report["ok"] and said in report["problems"][0]["message"]


@pytest.mark.parametrize(
    "change",
    [
        {"words": {"channel": {"x": "drone"}}},
        {"words": {"staff": {"x": "y"}}},
        {"words": {"channel": {"x": ""}}},
        {"menu": [{"file": 9}]},
        {"menu": [{"file": 0, "columns": {"colour": "item"}}]},
        {"orders": [{"file": 1, "every": {"status": "paid"}}]},
    ],
)
def test_a_request_that_makes_no_sense_is_refused(client, change):
    assert client.post("/data/import", json={**pack(), **change}).status_code in (400, 422)


# --------------------------------------------------------------------------- #
# Several files of one kind
# --------------------------------------------------------------------------- #

FEBRUARY = "opened_at,order_id,channel,staff\n2026-02-05 12:00,3,pickup,Ann\n"
FEBRUARY_LINES = "order_id,item,quantity,unit_price\n3,Tea,1,20\n"


def test_files_are_joined(client):
    report = send(
        client,
        orders={"jan.csv": ORDERS, "feb.csv": FEBRUARY},
        order_lines={"jan.csv": LINES, "feb.csv": FEBRUARY_LINES},
    )
    assert report["ok"], report["problems"]
    assert (report["orders"], report["order_lines"], report["revenue"]) == (3, 4, 380)
    assert "staff is in some files but not in jan.csv. It is empty there." in report["warnings"]
    assert not [w for w in report["warnings"] if "staff is empty in" in w]


def test_a_missing_discount_column_is_not_read_as_zero_in_silence(client):
    more = FEBRUARY.replace("staff", "discount").replace("Ann", "5")
    report = send(
        client,
        orders={"jan.csv": ORDERS, "feb.csv": more},
        order_lines={"jan.csv": LINES, "feb.csv": FEBRUARY_LINES},
    )
    assert report["ok"] and "no discount" in " ".join(report["warnings"])


def test_an_order_in_two_files_stops_the_import(client):
    before = client.get("/data").json()
    report = send(
        client,
        orders={"jan.csv": ORDERS, "again.csv": ORDERS},
        order_lines={"jan.csv": LINES, "again.csv": LINES},
    )
    assert not report["ok"] and report["problem_count"] == 2
    assert client.get("/data").json() == before
    orders, lines = (p["message"] for p in report["problems"])
    assert "2 order numbers are in both jan.csv and again.csv, e.g. 1 (rows 2 and 2)" in orders
    assert "The lines of 2 orders are in both jan.csv and again.csv" in lines


def test_an_item_in_two_menus_stops_the_import(client):
    report = send(client, menu={"a.csv": MENU, "b.csv": "item,category,price\nTEA,Hot,30\n"})
    assert "1 menu item is in both a.csv and b.csv" in report["problems"][0]["message"]


def test_a_problem_names_its_file(client):
    bad = FEBRUARY.replace("pickup", "drone")
    report = send(client, orders={"jan.csv": ORDERS, "feb.csv": bad})
    problem = report["problems"][0]
    assert (problem["file"], problem["row"], problem["column"]) == ("feb.csv", 2, "channel")


def test_a_kind_without_files_is_a_problem(client):
    assert problems(client, menu={})[0] == ("menu", None, None)


async def test_the_web_app_limits_the_size(pos_api, monkeypatch):
    monkeypatch.setattr("pos_web.app.MAX_TOTAL", 10)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        answer = await http.post("/api/data/import/check", json=pack())
        assert answer.status_code == 422 and "144 MB" in answer.json()["detail"]


# --------------------------------------------------------------------------- #
# Excel and JSON
# --------------------------------------------------------------------------- #

XLS = (Path(__file__).parent / "files" / "pos.xls").read_bytes()  # by make_xls.py beside it


def xlsx(formats: dict[str, str] | None = None, **sheets: list[list]) -> bytes:
    """`formats`: how a cell is shown, by its place in any sheet ("B2")."""
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
        for place, shown_as in (formats or {}).items():
            sheet[place].number_format = shown_as
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def cells(file: bytes, sheet: str | None = None) -> list:
    return [row for _, row in open_table(file, sheet)[1]]


MENU_SHEET = [["item", "category", "price"], ["Tea", "Drinks", 20], ["Soup", "Starters", 80]]
ORDERS_SHEET = [
    ["order_id", "opened_at", "channel"],
    [1, datetime(2026, 1, 5, 12, 0), "dine_in"],
    [2, datetime(2026, 1, 6, 19, 30), "delivery"],
]
LINES_SHEET = [
    ["order_id", "item", "quantity", "unit_price"],
    [1, "Tea", 2, 20],
    [1, "Soup", 1, 80],
    [2, "Soup", 3, 80],
]


def test_excel_files_are_imported(client):
    report = send(
        client,
        menu=xlsx(a=MENU_SHEET),
        orders=xlsx(a=ORDERS_SHEET, empty=[]),  # an empty sheet is no choice
        order_lines=xlsx(a=LINES_SHEET),
    )
    assert report["ok"], report["problems"]
    assert report["revenue"] == 360 and report["first_order"].startswith("2026-01-05T12:00")


def test_excel_cells_are_read_as_what_they_are():
    rows = [
        ["a", "b"],
        [datetime(2026, 4, 3, 12, 0), 1234],  # as text both could be read in two ways
        [date(2026, 4, 3), 0.1],
        [0.1 + 0.2, True],
        [None, None],
        [20481.0, " x "],
    ]
    formats = {"A2": "DD/MM/YYYY HH:MM", "A3": "DD/MM/YYYY", "B2": "#,##0", "B3": "0%"}
    assert list(open_table(xlsx(formats, s=rows))[1]) == [
        (2, [datetime(2026, 4, 3, 12, 0), Decimal(1234)]),
        (3, [date(2026, 4, 3), "10%"]),
        (4, [Decimal("0.3"), "yes"]),
        (6, [Decimal(20481), " x "]),
    ]


def test_typed_cells_are_checked_too():
    assert number(Decimal("1.234")) == Decimal("1.234")
    assert moment(datetime(2026, 1, 5, 12)).isoformat() == "2026-01-05T09:00:00+00:00"
    for read, cell in (
        (moment, date(2026, 1, 5)),  # no time
        (moment, Decimal(46027)),
        (moment, datetime(2999, 1, 1, 10)),
        (number, datetime(2026, 1, 5, 12)),  # Excel makes dates of numbers
        (number, "10%"),
    ):
        with pytest.raises(Unclear):
            read(cell)


def test_old_excel_files():
    assert cells(XLS, "Checks") == [
        [Decimal(1), datetime(2026, 4, 3, 12, 0), "To Go", "yes"],
        [Decimal(2), datetime(2026, 4, 3, 19, 30), "Table", "no"],
    ]
    assert cells(XLS, "Odd") == [[date(2026, 4, 3), "10%"]]
    assert cells(XLS, "Products")[1] == ["Soup", "Starters", Decimal("80.5")]


def test_one_workbook_for_everything(client):
    seen = look(client, "menu", XLS)
    assert seen["columns"] == [] and [
        (s["name"], s["rows"], s["kind"]) for s in seen["sheets"]
    ] == [
        ("Products", 2, "menu"),
        ("Checks", 2, "orders"),
        ("Check Items", 2, "order_lines"),
        ("Odd", 1, None),
    ]
    body: dict = {"files": [{"name": "pos.xls", "content": encoded(XLS)}], "words": {}}
    body["words"]["channel"] = {"To Go": "pickup", "Table": "dine_in"}
    for sheet in seen["sheets"][:3]:
        columns = look(client, sheet["kind"], XLS, sheet["name"])["matches"]
        body[sheet["kind"]] = [{"file": 0, "sheet": sheet["name"], "columns": columns}]
    report = client.post("/data/import", params={"check": False}, json=body).json()
    assert report["ok"], report["problems"]
    assert report["revenue"] == 120.5
    body["words"] = {}
    problem = client.post("/data/import", json=body).json()["problems"][0]
    assert (problem["file"], problem["row"]) == ("pos.xls › Checks", 2)


def test_what_a_sheet_probably_holds(client):
    def kinds(**sheets) -> dict:
        found = look(client, "menu", xlsx(**sheets))["sheets"]
        return {s["name"]: s["kind"] for s in found}

    ours = {"M": MENU_SHEET, "O": ORDERS_SHEET, "L": LINES_SHEET}
    notes = [["Notes"], ["Closed on Monday"]]
    expected = {"M": "menu", "O": "orders", "L": "order_lines"}
    assert kinds(**ours, Notes=notes) == {**expected, "Notes": "none"}
    checks = [["Check No", "Open Time", "Order Type"], [1, "x", "y"]]
    payments = [["Check No", "Date", "Amount"], [1, "x", 5]]
    assert kinds(Checks=checks, Payments=payments, Notes=notes) == {
        "Checks": "orders",
        "Payments": None,  # it has an order number and a date too
        "Notes": None,
    }


def test_a_workbook_with_several_sheets_needs_a_choice(client):
    book = xlsx(a=MENU_SHEET, b=MENU_SHEET)
    assert "Choose one of the sheets: a, b" in send(client, menu=book)["problems"][0]["message"]
    with pytest.raises(Unreadable, match="no sheet 'c'"):
        open_table(book, "c")


def test_a_table_below_empty_rows_keeps_its_row_numbers():
    assert list(open_table(xlsx(s=[[], [], ["a"], [1]]))[1]) == [(4, [Decimal(1)])]


def without_results(book: bytes, cell: bytes) -> bytes:
    """The workbook with this cell written as other programs write it."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(book)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            part = old.read(name)
            if name.endswith("sheet1.xml"):
                start = part.index(b'<c r="A2"')
                part = part[:start] + cell + part[part.index(b"</c>", start) + 4 :]
            new.writestr(name, part)
    return out.getvalue()


def test_a_formula_needs_its_result():
    book = xlsx(s=[["a", "b"], ["=1+1", 5]])
    with pytest.raises(Unreadable, match="formulas without a result"):
        cells(book)
    with pytest.raises(Unreadable, match="formulas without a result"):
        cells(without_results(book, b'<c r="A2" s="0"><f>1+1</f></c>'))
    done = without_results(book, b'<c r="A2"><f>1+1</f><v>2</v></c>')
    assert cells(done) == [[Decimal(2), Decimal(5)]]
    empty = without_results(book, b'<c r="A2" t="str"><f>""</f><v></v></c>')
    assert cells(empty) == [["", Decimal(5)]]


def test_a_wrong_sheet_size_loses_no_rows():
    book = xlsx(s=[["a", "b"], [1, 2], [3, 4]])
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(book)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            new.writestr(name, old.read(name).replace(b'ref="A1:B3"', b'ref="A1"'))
    assert len(cells(out.getvalue())) == 2 and len(cells(out.getvalue())[0]) == 2


def zipped(name: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(name, "x")
    return out.getvalue()


@pytest.mark.parametrize(
    ("file", "said"),
    [
        (b"<html><table><tr><td>item</td></tr></table></html>", "web page"),
        (b'\xef\xbb\xbf\n <?xml version="1.0"?><Workbook/>', "web page or XML"),
        (zipped("content.xml"), "not an .xlsx"),
        (zipped("xl/workbook.xml"), "cannot be read"),
        (b"PK\x03\x04 broken", "cannot be read"),
        (b"\xd0\xcf\x11\xe0 broken", "cannot be read"),
        (b"\xd0\xcf\x11\xe0" + "EncryptedPackage".encode("utf-16-le"), "password"),
        (b"\x89PNG\0\0", "not an Excel, CSV or JSON"),
        (b'{"item": "Tea"}', "another shape"),
        (b"[1, 2]", "another shape"),
        (b'[{"item": "Tea", "price": NaN}]', "NaN"),
        (b'[{"item": "Tea",}]', "cannot be read"),
        (b'[{"item": "Tea", "item": "Soup"}]', "same name twice"),
        (b'[{"item": "Tea", "category": "Hot", "price": [1]}]', "Rows inside rows"),
    ],
)
def test_files_that_cannot_be_read(client, file, said):
    assert said in look(client, "menu", file)["error"]
    assert said in send(client, menu=file)["problems"][0]["message"]


def test_a_csv_named_xls_is_read(client):
    assert send(client, menu={"menu.xls": MENU})["ok"]


def test_json_files_are_imported(client):
    menu = [
        {"item": "Tea", "category": "Drinks", "price": 20},
        {"item": "Soup", "category": "Starters", "price": 80.0, "active": True},
    ]
    report = send(client, menu=json.dumps(menu), order_lines=json.dumps(as_objects(LINES_SHEET)))
    assert report["ok"] and report["revenue"] == 360
    menu[1]["price"] = None
    problem = send(client, menu=json.dumps(menu))["problems"][0]
    assert (problem["row"], problem["column"], problem["message"]) == (2, "price", "Empty.")


def as_objects(rows: list[list]) -> list[dict]:
    return [dict(zip(rows[0], row, strict=True)) for row in rows[1:]]


def test_a_csv_may_start_with_a_bracket():
    assert open_table(b"[item],[price]\nTea,20\n")[0] == ["[item]", "[price]"]


# --------------------------------------------------------------------------- #
# The date and the time in two columns
# --------------------------------------------------------------------------- #

TWO = "order_id,channel,Date,Open Time,Close Time\n"
TWO_ROWS = "1,pickup,05.01.2026,12:00,12:40\n2,pickup,05.01.2026,23:40,{}\n"
TWO_HOW = {
    "columns": {"order_id": "order_id", "channel": "channel", "opened_at": "Date"},
    "times": {"opened_at": "Open Time"},
}
ONE_DAY = {
    "columns": {**TWO_HOW["columns"], "closed_at": "Date"},
    "times": {"opened_at": "Open Time", "closed_at": "Close Time"},
}


def moments(client) -> list[tuple]:
    orders = [client.get(f"/orders/{n}").json() for n in (1, 2)]
    return [
        tuple(o[k] and o[k][:16].replace("T", " ") for k in ("opened_at", "closed_at"))
        for o in orders
    ]


@pytest.mark.parametrize(
    ("written", "meant"),
    [
        ("9:05", time(9, 5)),
        ("19:30:15", time(19, 30, 15)),
        ("19:30:15.000", time(19, 30, 15)),
        ("7:30 PM", time(19, 30)),
        ("12:10 a.m.", time(0, 10)),
        ("24:00", None),
        ("13:00 PM", None),
        ("19.30", None),
        ("2026-01-05 12:00", None),
        (Decimal("19.3"), None),
    ],
)
def test_times_of_day(written, meant):
    if meant is not None:
        assert at_clock(written) == meant
        return
    with pytest.raises(Unclear):
        at_clock(written)


def test_days():
    for cell in ("2026-01-05", "05.01.2026", "2026-01-05 00:00:00", "2026-01-05T00:00"):
        assert day(cell) == date(2026, 1, 5)
    assert day(datetime(2026, 1, 5)) == day(date(2026, 1, 5)) == date(2026, 1, 5)
    for cell in ("03/04/2026", "2026-02-30", "05.01.26", "2026-01-05 12:00", "12:00", Decimal(1)):
        with pytest.raises(Unclear):
            day(cell)


@pytest.mark.parametrize(
    ("header", "row", "columns", "times"),
    [
        (
            "Date,Time",
            "05.01.2026,12:00",
            {"opened_at": "Date"},
            {"opened_at": "Time"},
        ),
        (
            "Date,Open Time,Close Time",
            "05/01/2026,12:00,13:00",
            {"opened_at": "Date", "closed_at": "Date"},
            {"opened_at": "Open Time", "closed_at": "Close Time"},
        ),
        (
            "Açılış Tarihi,Açılış Saati,Kapanış Tarihi,Kapanış Saati",
            "05.01.2026,12:00,05.01.2026,13:00",
            {"opened_at": "Açılış Tarihi", "closed_at": "Kapanış Tarihi"},
            {"opened_at": "Açılış Saati", "closed_at": "Kapanış Saati"},
        ),
        ("Tarih,Saat", "2026-01-05 00:00,12:00", {"opened_at": "Tarih"}, {"opened_at": "Saat"}),
        (
            "Open Time,Close Time",
            "2026-01-05 12:00,13:00",
            {"opened_at": "Open Time", "closed_at": "Open Time"},
            {"closed_at": "Close Time"},
        ),
        ("Date,Clock", "05.01.2026,12:00", {"opened_at": "Date"}, {}),  # not clear
        ("Open Time,Other", "12:00,x", {}, {}),  # a time, and no day
        ("Open Time,Date", "2026-01-05 12:00,05.01.2026", {"opened_at": "Open Time"}, {}),
    ],
)
def test_days_and_times_are_paired(client, header, row, columns, times):
    seen = look(client, "orders", f"Check No,Type,{header}\n1,x,{row}\n")
    assert {k: v for k, v in seen["matches"].items() if k.endswith("_at")} == columns
    assert seen["times"] == times and not seen["our_names"]


def test_our_own_names_with_a_separate_time(client):
    both = look(client, "orders", "order_id,opened_at,channel,Time\n1,2026-01-05,pickup,12:00\n")
    assert both["times"] == {"opened_at": "Time"} and not both["our_names"]
    assert look(client, "orders", ORDERS)["our_names"]


def two_columns(client, closing="23:55", how=ONE_DAY, rows=TWO_ROWS, **more) -> dict:
    return send(client, orders={"o.csv": TWO + rows.format(closing)}, o={**how, **more})


def test_a_day_and_its_times_are_joined(client):
    assert two_columns(client)["ok"]
    assert moments(client) == [
        ("2026-01-05 12:00", "2026-01-05 12:40"),
        ("2026-01-05 23:40", "2026-01-05 23:55"),
    ]


def test_closing_after_midnight_is_asked_and_told(client):
    report = two_columns(client, "00:25")
    [problem] = report["problems"]
    assert "1 order closes before the opening time, e.g. 23:40 to 00:25" in problem["message"]
    assert (problem["file"], problem["row"], problem["their_column"]) == ("o.csv", 3, "Close Time")
    report = two_columns(client, "00:25", next_day=True)
    assert report["ok"] and "1 order closed after midnight" in " ".join(report["warnings"])
    assert moments(client)[1] == ("2026-01-05 23:40", "2026-01-06 00:25")
    # A typing mistake is not a night of 23 hours.
    report = two_columns(client, "23:30", next_day=True)
    assert "more than 12 hours" in report["problems"][0]["message"]


@pytest.mark.parametrize(
    ("rows", "column", "said"),
    [
        ("1,pickup,,12:00,\n", "Date", "Empty"),
        ("1,pickup,05.01.2026,,\n", "Open Time", "Empty"),
        ("1,pickup,03/04/2026,12:00,\n", "Date", "could be swapped"),
        ("1,pickup,05.01.2026,noon,\n", "Open Time", "not a time"),
        ("1,pickup,05.01.2026 11:00,12:00,\n", "Date", "has a time already"),
        ("1,pickup,05.01.2999,12:00,\n", "Date", "in the future"),
    ],
)
def test_problems_with_two_columns(client, rows, column, said):
    problem = two_columns(client, how=TWO_HOW, rows=rows)["problems"][0]
    assert said in problem["message"]
    assert (problem["row"], problem["their_column"]) == (2, column)


def test_an_order_without_a_closing_time(client):
    report = two_columns(client, "")
    assert report["ok"] and "closed_at is empty in 1 of 2 orders." in report["warnings"]


def test_a_closing_day_of_its_own(client):
    orders = "order_id,channel,Day,From,Till,To\n1,pickup,05.01.2026,23:40,06.01.2026,00:25\n"
    orders += "2,pickup,05.01.2026,12:00,,\n"
    how = {
        "columns": {**TWO_HOW["columns"], "opened_at": "Day", "closed_at": "Till"},
        "times": {"opened_at": "From", "closed_at": "To"},
    }
    assert send(client, orders={"o.csv": orders}, o=how)["ok"]
    assert moments(client)[0] == ("2026-01-05 23:40", "2026-01-06 00:25")
    assert moments(client)[1][1] is None
    half = send(client, orders={"o.csv": orders.replace(",06.01.2026,", ",,")}, o=how)
    assert half["problems"][0]["their_column"] == "Till"


def test_seconds_do_not_make_a_night(client):
    how = {
        "columns": {**TWO_HOW["columns"], "opened_at": "At", "closed_at": "At"},
        "times": {"closed_at": "To"},
    }
    orders = "order_id,channel,At,To\n1,pickup,2026-01-05 12:00:30,12:00\n"
    orders += "2,pickup,2026-01-05 13:00:30,13:20\n"
    assert send(client, orders={"o.csv": orders}, o=how)["ok"]


def test_excel_and_json_with_a_separate_time(client):
    rows = [
        ["order_id", "channel", "Date", "Open Time"],
        [1, "pickup", date(2026, 1, 5), time(12, 0)],
        [2, "pickup", datetime(2026, 1, 6), "7:30 PM"],
    ]
    book = xlsx(a=rows)
    seen = look(client, "orders", book)
    assert seen["times"] == {"opened_at": "Open Time"}
    expected = [("2026-01-05 12:00", None), ("2026-01-06 19:30", None)]
    assert send(client, orders={"o.xlsx": book}, o=TWO_HOW)["ok"] and moments(client) == expected
    flat = json.dumps(as_objects(rows), default=str)
    assert send(client, orders={"o.json": flat}, o=TWO_HOW)["ok"] and moments(client) == expected


@pytest.mark.parametrize(
    "how",
    [
        {**TWO_HOW, "times": {"channel": "Open Time"}},
        {**TWO_HOW, "times": {"closed_at": "Close Time"}},
    ],
)
def test_a_time_for_nothing_is_refused(client, how):
    body = pack(orders={"o.csv": TWO + TWO_ROWS.format("")}, o=how)
    assert client.post("/data/import", json=body).status_code in (400, 422)


def test_a_time_column_is_used_once(client):
    how = {**ONE_DAY, "times": {"opened_at": "Open Time", "closed_at": "Open Time"}}
    said = two_columns(client, how=how)["problems"][0]["message"]
    assert "is used for the time of opened_at and the time of closed_at" in said
