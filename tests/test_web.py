"""The web chat: scripted model server -> real agent loop -> real MCP server -> test DB."""

import asyncio
import json

import httpx
import pytest

from pos_web.app import create_app
from pos_web.llm import ChatModel, visible_so_far

PAY = {"table_name": "Hall 3", "method": "cash", "user_message": "They pay cash."}


def call(name: str, **args) -> dict:
    return {"name": name, "args": args}


def sse(*steps) -> httpx.Response:
    """A streamed model reply: text pieces and tool calls (arguments split in two chunks)."""
    lines = []
    for index, step in enumerate(steps):
        if isinstance(step, str):
            deltas = [{"content": step}]
        else:
            raw = json.dumps(step["args"])
            deltas = [
                {
                    "tool_calls": [
                        {
                            "index": index,
                            "id": f"c{index}",
                            "function": {"name": step["name"], "arguments": raw[:5]},
                        }
                    ]
                },
                {"tool_calls": [{"index": index, "function": {"arguments": raw[5:]}}]},
            ]
        lines += [f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n" for d in deltas]
    return httpx.Response(200, text="".join(lines) + "data: [DONE]\n\n")


class FakeModel:
    """Plays its replies in order and records what it was sent."""

    def __init__(self, *replies: httpx.Response):
        self.replies = list(replies)
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        return self.replies.pop(0)


@pytest.fixture
def web(pos_api):
    def start(model: FakeModel) -> httpx.AsyncClient:
        app = create_app(
            lambda name: ChatModel(name, "http://llm/v1", transport=httpx.MockTransport(model))
        )
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        )

    return start


async def ask(http: httpx.AsyncClient, message: str, **extra) -> list[dict]:
    response = await http.post("/api/chat", json={"message": message, "model": "m", **extra})
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line]


def kinds(events: list[dict]) -> list[str]:
    return [e["type"] for e in events]


async def test_a_question_runs_a_tool_and_answers(web):
    model = FakeModel(
        sse("<think>which report?</think>", call("get_daily_summary", date_from="yesterday")),
        sse("Net sales ", "were fine."),
    )
    async with web(model) as http:
        events = await ask(http, "How was yesterday?")
    start = next(e for e in events if e["type"] == "tool_start")
    assert (start["name"], start["args"]) == ("get_daily_summary", {"date_from": "yesterday"})
    end = next(e for e in events if e["type"] == "tool_end")
    assert not end["error"] and "net_sales" in json.loads(end["result"])
    assert [e["text"] for e in events if e["type"] == "text"][-1] == "Net sales were fine."
    assert kinds(events)[-1] == "done"
    assert not any("think" in e.get("text", "") for e in events)
    # The model saw all tools and got the result back under its own call id.
    assert len(model.requests[0]["tools"]) == 32
    assert model.requests[1]["messages"][-1]["tool_call_id"] == "c1"


async def test_the_next_question_knows_the_conversation(web):
    model = FakeModel(sse("Lahmacun."), sse("Ayran."))
    async with web(model) as http:
        first = await ask(http, "Best seller?")
        await ask(http, "And drinks?", conversation_id=first[0]["conversation_id"])
    said = [(m["role"], m["content"]) for m in model.requests[1]["messages"][1:]]
    assert said == [("user", "Best seller?"), ("assistant", "Lahmacun."), ("user", "And drinks?")]


@pytest.mark.parametrize(("approve", "status"), [(True, "paid"), (False, "open")])
async def test_payment_waits_for_the_users_click(web, pos_api, approve, status):
    model = FakeModel(
        sse(
            call(
                "create_order",
                table_name="Hall 3",
                items=[{"name": "Ayran", "quantity": 2}],
                user_message="2 Ayran for Hall 3",
            )
        ),
        sse(call("pay_order", **PAY)),
        sse("Finished."),
    )
    async with web(model) as http:
        body = {"message": "2 Ayran for Hall 3. They pay cash.", "model": "m"}
        turn = asyncio.create_task(http.post("/api/chat", json=body))
        approvals = http._transport.app.state.approvals
        async with asyncio.timeout(20):
            while not approvals.waiting:
                await asyncio.sleep(0.01)
        [key] = approvals.waiting
        order = (await pos_api.get("/orders", params={"status": "open"})).json()
        assert len(order) == 1  # nothing is paid before the click
        assert (await http.post(f"/api/approvals/{key}", json={"approve": approve})).is_success
        events = [json.loads(x[6:]) for x in (await turn).text.splitlines() if x]
        assert (await http.post(f"/api/approvals/{key}", json={"approve": True})).status_code == 404
    assert next(e for e in events if e["type"] == "approval_end")["approved"] is approve
    after = (await pos_api.get(f"/orders/{order[0]['id']}")).json()
    assert after["status"] == status


async def test_model_server_errors_reach_the_user_and_the_chat_goes_on(web):
    model = FakeModel(
        sse(call("get_current_time")), httpx.Response(400, text="context too long"), sse("Hi.")
    )
    async with web(model) as http:
        events = await ask(http, "What time is it?")
        assert "context too long" in next(e for e in events if e["type"] == "error")["message"]
        await ask(http, "Hello?", conversation_id=events[0]["conversation_id"])
    # The next turn knows which tools already ran.
    assert "get_current_time" in model.requests[2]["messages"][2]["content"]


async def test_invalid_tool_arguments_go_back_to_the_model(web):
    broken = {
        "choices": [{"delta": {"tool_calls": [{"function": {"name": "x", "arguments": "{"}}]}}]
    }
    model = FakeModel(httpx.Response(200, text=f"data: {json.dumps(broken)}\n\n"), sse("Sorry."))
    async with web(model) as http:
        events = await ask(http, "Hi")
    assert next(e for e in events if e["type"] == "tool_end")["error"]
    assert "Invalid JSON" in model.requests[1]["messages"][-1]["content"]


async def test_unknown_chat_and_foreign_host_are_refused(web):
    async with web(FakeModel()) as http:
        body = {"message": "Hi", "model": "m", "conversation_id": "gone"}
        assert (await http.post("/api/chat", json=body)).status_code == 404
        foreign = await http.get("/api/models", headers={"Host": "evil.example"})
        assert foreign.status_code == 400


async def test_models_reports_an_unreachable_server(web, monkeypatch):
    monkeypatch.setenv("POS_WEB_LLM_URL", "http://127.0.0.1:9/v1")
    async with web(FakeModel()) as http:
        answer = (await http.get("/api/models")).json()
    assert answer["models"] == [] and "127.0.0.1:9" in answer["error"]


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("Hello", "Hello"),
        ("<think>secret", ""),
        ("<think>secret</think>Hi", "Hi"),
        ("[THINK]secret[/THINK]Hi", "Hi"),
        ("Hi <thi", "Hi"),
        ("a < b", "a < b"),
    ],
)
def test_thinking_stays_hidden_while_streaming(raw, shown):
    assert visible_so_far(raw) == shown
