"""A restaurant's own menu and orders: reading the files, and honest reports afterwards."""

import base64
import csv
import io
import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from mcp.client import Client
from sqlalchemy import text
from sqlmodel import delete

from pos_api.db.models import Order, OrderItem, Payment
from pos_api.db.seed import ensure_demo_data
from pos_api.services import importer
from pos_api.services.analytics import Data
from pos_api.services.importer import Unclear, moment, number
from pos_mcp.server import mcp
from pos_web.app import create_app

EXAMPLES = Path(__file__).parent.parent / "web" / "public" / "examples"
MENU = "item,category,price\nTea,Drinks,20\nSoup,Starters,80\n"
ORDERS = "order_id,opened_at,channel\n1,2026-01-05 12:00,dine_in\n2,2026-01-06 19:30,delivery\n"
LINES = "order_id,item,quantity,unit_price\n1,Tea,2,20\n1,Soup,1,80\n2,Soup,3,80\n"


def pack(menu=MENU, orders=ORDERS, order_lines=LINES) -> dict[str, str]:
    files = {"menu": menu, "orders": orders, "order_lines": order_lines}
    return {
        name: base64.b64encode(f if isinstance(f, bytes) else f.encode()).decode()
        for name, f in files.items()
    }


def send(client, check=False, **files) -> dict:
    answer = client.post("/data/import", params={"check": check}, json=pack(**files))
    assert answer.status_code == 200, answer.text
    return answer.json()


def problems(client, **files) -> list[tuple]:
    report = send(client, check=True, **files)
    assert not report["ok"]
    return [(p["file"], p["row"], p["column"]) for p in report["problems"]]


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
