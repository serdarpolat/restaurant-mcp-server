"""The Data page: what the database holds, new demo data, automatic refresh."""

import sqlite3
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlmodel import create_engine

from pos_api.db.database import RESTAURANT_TZ
from pos_api.db.seed import data_info, ensure_demo_data, schema_outdated
from pos_api.services import demo_data
from pos_web.app import create_app
from pos_web.llm import ChatModel


def rows(status: dict, name: str) -> int:
    return next(t["rows"] for t in status["tables"] if t["name"] == name)


def test_status_counts_what_is_there(client):
    status = client.get("/data").json()
    assert rows(status, "Tables") == 15 and rows(status, "Menu items") == 37
    assert rows(status, "Orders") > 100
    assert status["days"] == 7 and status["created_at"] and status["auto_refresh"]
    assert status["first_order"] < status["last_order"]
    assert status["changes"] == 0


def test_regenerating_replaces_everything_but_the_users_choice(client):
    assert client.put("/data/auto-refresh", json={"enabled": False}).json()["auto_refresh"] is False
    table = client.get("/tables", params={"status": "free"}).json()[0]
    assert client.patch(f"/tables/{table['id']}", json={"status": "reserved"}).is_success
    assert client.get("/data").json()["changes"] == 1

    status = client.post("/data/regenerate", json={"days": 9}).json()
    assert (status["days"], status["changes"], status["auto_refresh"]) == (9, 0, False)
    assert client.get("/data").json() == status
    assert client.get("/reports/daily-summary").is_success


@pytest.mark.parametrize("days", [6, 366, "x", None])
def test_days_are_limited(client, days):
    assert client.post("/data/regenerate", json={"days": days}).status_code == 422


def test_a_failure_keeps_the_old_data(client, monkeypatch):
    before = client.get("/data").json()

    def broken(**kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(demo_data, "seed", broken)
    with pytest.raises(RuntimeError):
        client.post("/data/regenerate", json={"days": 7})
    assert client.get("/data").json() == before
    assert not demo_data._regenerating.locked()


def test_a_locked_database_is_left_alone(client, engine, monkeypatch):
    before = client.get("/data").json()
    monkeypatch.setattr(demo_data, "LOCK_WAIT_SECONDS", 0)
    other = sqlite3.connect(engine.url.database, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        answer = client.post("/data/regenerate", json={"days": 7})
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert answer.status_code == 409 and "in use" in answer.json()["detail"]
    assert client.get("/data").json() == before


def test_the_environment_wins_over_the_switch(client, monkeypatch):
    monkeypatch.setenv("POS_DEMO_REFRESH", "0")
    status = client.get("/data").json()
    assert not status["auto_refresh"] and status["auto_refresh_locked"]
    assert client.put("/data/auto-refresh", json={"enabled": True}).status_code == 409


def test_old_data_is_kept_when_the_refresh_is_off_and_keeps_its_length(tmp_path):
    db = create_engine(f"sqlite:///{tmp_path / 'demo.db'}")
    now = datetime.now(RESTAURANT_TZ).replace(microsecond=0)
    ensure_demo_data(db, days=3, now=now - timedelta(days=10))
    with db.begin() as connection:
        connection.execute(text("UPDATE data_info SET auto_refresh = 0"))
    assert ensure_demo_data(db, now=now) == "fresh"
    with db.begin() as connection:
        connection.execute(text("UPDATE data_info SET auto_refresh = 1"))
    assert ensure_demo_data(db, now=now) == "refreshed"
    assert data_info(db).days == 3
    db.dispose()


def test_a_database_from_before_this_page_is_not_rebuilt(engine):
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE data_info"))
    assert schema_outdated(engine) is False
    assert ensure_demo_data(engine) == "fresh"
    assert data_info(engine).auto_refresh


async def test_the_web_app_passes_it_on(pos_api):
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        assert rows((await http.get("/api/data")).json(), "Tables") == 15
        off = await http.put("/api/data/auto-refresh", json={"enabled": False})
        assert off.json()["auto_refresh"] is False
        new = await http.post("/api/data/regenerate", json={"days": 8})
        assert new.json()["days"] == 8
        assert (await http.post("/api/data/regenerate", json={"days": 1})).status_code == 422


async def test_the_web_app_says_when_the_api_is_down(monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("refused")

    down = httpx.AsyncClient(transport=httpx.MockTransport(refuse), base_url="http://pos")
    monkeypatch.setattr("pos_mcp.api._client", down)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        answer = await http.get("/api/data")
    assert answer.status_code == 502 and "cannot be reached" in answer.json()["detail"]


async def test_chat_and_new_data_wait_for_each_other(pos_api, monkeypatch):
    refused = []

    async def model_server(request: httpx.Request) -> httpx.Response:
        refused.append(await http.post("/api/data/regenerate", json={"days": 7}))
        return httpx.Response(200, text="data: [DONE]\n\n")

    app = create_app(
        lambda provider, name: ChatModel(
            name, "http://llm/v1", transport=httpx.MockTransport(model_server)
        )
    )
    question = {"message": "Hi", "model": "m", "provider_id": "local"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        await http.post("/api/chat", json=question)
        assert refused and all(r.status_code == 409 for r in refused)

        async def slow(*args) -> dict:
            refused.append(await http.post("/api/chat", json=question))
            refused.append(await http.post("/api/data/regenerate", json={"days": 7}))
            return {}

        monkeypatch.setattr("pos_web.app._pos", slow)
        refused.clear()
        assert (await http.post("/api/data/regenerate", json={"days": 7})).is_success
        assert [r.status_code for r in refused] == [409, 409]
