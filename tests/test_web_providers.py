"""Adding model providers in the web chat, and Claude models through Anthropic's SDK."""

import json
import os
import sys

import httpx
import httpx2
import pytest

from pos_web.app import create_app
from pos_web.claude import ClaudeModel, list_claude_models
from pos_web.llm import ChatModel, LLMError
from pos_web.providers import ProviderStore

GROQ = {"name": "Groq", "kind": "openai", "base_url": "https://groq.test/v1", "api_key": "sk-1"}


@pytest.fixture
async def http():
    transport = httpx.ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        yield client


async def add(http, **changes) -> dict:
    response = await http.post("/api/providers", json={**GROQ, **changes})
    assert response.status_code == 200, response.text
    return response.json()


async def test_starts_with_lm_studio_and_no_file(http, monkeypatch):
    monkeypatch.setenv("POS_WEB_LLM_URL", "http://127.0.0.1:9/v1")
    answer = (await http.get("/api/providers")).json()
    assert [p["base_url"] for p in answer["providers"]] == ["http://127.0.0.1:9/v1"]
    assert answer["active"] is None
    assert not ProviderStore().path.exists()
    models = (await http.get("/api/providers/local/models")).json()
    assert models["models"] == [] and "127.0.0.1:9" in models["error"]


async def test_key_is_saved_but_never_sent_back(http):
    added = await add(http)
    everything = (await http.get("/api/providers")).text
    assert added["has_key"] and "sk-1" not in everything and "sk-1" not in json.dumps(added)
    assert ProviderStore().get(added["id"]).api_key == "sk-1"
    if sys.platform != "win32":
        assert os.stat(ProviderStore().path).st_mode & 0o077 == 0


async def test_editing_keeps_the_key_only_at_the_same_address(http):
    url = f"/api/providers/{(await add(http))['id']}"
    edit = {k: v for k, v in GROQ.items() if k != "api_key"}
    assert (await http.put(url, json={**edit, "name": "Fast"})).json()["has_key"]
    moved = await http.put(url, json={**edit, "base_url": "https://evil.test/v1"})
    assert not moved.json()["has_key"]


async def test_testing_another_address_does_not_send_the_saved_key(http, monkeypatch):
    seen = []

    async def fake(base_url, api_key):
        seen.append((base_url, api_key))
        return ["m"]

    monkeypatch.setattr("pos_web.app.list_models", fake)
    saved = {**GROQ, "id": (await add(http))["id"], "api_key": None}
    for url in (GROQ["base_url"], "https://evil.test/v1"):
        answer = await http.post("/api/providers/test", json={**saved, "base_url": url})
        assert answer.json()["models"] == ["m"]
    assert seen == [(GROQ["base_url"], "sk-1"), ("https://evil.test/v1", None)]


async def test_active_model_is_remembered_until_its_provider_is_removed(http):
    active = {"provider_id": (await add(http))["id"], "model": "llama"}
    assert (await http.put("/api/active", json=active)).is_success
    assert (await http.get("/api/providers")).json()["active"] == active
    assert (await http.delete(f"/api/providers/{active['provider_id']}")).is_success
    assert (await http.get("/api/providers")).json()["active"] is None
    assert (await http.put("/api/active", json=active)).status_code == 404


@pytest.mark.parametrize("url", ["ftp://x/v1", "localhost:1234", "https://u:p@x/v1", "http://"])
async def test_bad_addresses_are_refused_without_repeating_the_key(http, url):
    answer = await http.post("/api/providers", json={**GROQ, "base_url": url})
    assert answer.status_code == 422
    assert "address" in answer.json()["detail"] and "sk-1" not in answer.text


async def test_a_broken_file_is_reported_not_replaced(http):
    path = ProviderStore().path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken")
    answer = await http.post("/api/providers", json=GROQ)
    assert answer.status_code == 500 and "Repair or delete" in answer.json()["detail"]
    assert path.read_text() == "{broken"


async def test_a_refused_key_is_said_in_plain_words():
    transport = httpx.MockTransport(lambda request: httpx.Response(401, text="no"))
    model = ChatModel("m", "http://llm/v1", "bad", transport=transport)
    with pytest.raises(LLMError, match="did not accept the API key"):
        await model.stream([], [], lambda text: None)


# --------------------------------------------------------------------------- #
# Claude
# --------------------------------------------------------------------------- #


def claude_reply(blocks: list[dict], stop_reason: str) -> httpx2.Response:
    """The Messages API's event stream for these content blocks."""
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    events: list[dict] = [{"type": "message_start", "message": message}]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            start, delta = {**block, "text": ""}, {"type": "text_delta", "text": block["text"]}
        elif block["type"] == "tool_use":
            raw = json.dumps(block["input"])
            start, delta = (
                {**block, "input": {}},
                {"type": "input_json_delta", "partial_json": raw},
            )
        else:
            start = {**block, "signature": ""}
            delta = {"type": "signature_delta", "signature": block["signature"]}
        events += [
            {"type": "content_block_start", "index": index, "content_block": start},
            {"type": "content_block_delta", "index": index, "delta": delta},
            {"type": "content_block_stop", "index": index},
        ]
    events += [
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 5},
        },
        {"type": "message_stop"},
    ]
    text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, text=text, headers={"content-type": "text/event-stream"})


def claude_client(handler) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.MockTransport(handler))


async def test_claude_answers_with_a_tool_through_the_real_mcp_server(pos_api):
    replies = [
        claude_reply(
            [
                {"type": "thinking", "thinking": "", "signature": "signed"},
                {"type": "text", "text": "Let me look."},
                {"type": "tool_use", "id": "tu_1", "name": "get_current_time", "input": {}},
                {"type": "tool_use", "id": "tu_2", "name": "no_such_tool", "input": {}},
            ],
            "tool_use",
        ),
        claude_reply([{"type": "text", "text": "It is noon."}], "end_turn"),
    ]
    seen: list[dict] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return replies.pop(0)

    app = create_app(
        lambda provider, name: ClaudeModel(
            name, "https://claude.test", "key", http_client=claude_client(handler)
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        body = {"message": "What time is it?", "provider_id": "local", "model": "claude"}
        answer = await http.post("/api/chat", json=body)
    events = [json.loads(line[6:]) for line in answer.text.splitlines() if line]
    assert [e["text"] for e in events if e["type"] == "text"][-1] == "It is noon."
    assert not [e for e in events if e["type"] == "error"]

    first, second = seen
    assert len(first["tools"]) == 32 and "input_schema" in first["tools"][0]
    assert first["system"][0]["cache_control"] and first["cache_control"]
    assert first["messages"] == [{"role": "user", "content": "What time is it?"}]
    # Both results in one message, after Claude's own message with its signed thinking.
    thinking, results = second["messages"][1]["content"][0], second["messages"][2]["content"]
    assert thinking["signature"] == "signed"
    assert [(r["tool_use_id"], r["is_error"]) for r in results] == [
        ("tu_1", False),
        ("tu_2", True),
    ]


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (
            lambda: httpx2.Response(401, json={"error": {"message": "invalid x-api-key"}}),
            "did not accept the API key",
        ),
        (
            lambda: httpx2.Response(400, json={"error": {"message": "credit balance is too low"}}),
            "credit balance is too low",
        ),
        (lambda: claude_reply([], "refusal"), "declined"),
        (
            lambda: claude_reply(
                [{"type": "tool_use", "id": "t", "name": "pay_order", "input": {}}], "max_tokens"
            ),
            "cut",
        ),
    ],
)
async def test_claude_failures_are_explained(reply, message):
    model = ClaudeModel(
        "claude", "https://claude.test", "key", http_client=claude_client(lambda request: reply())
    )
    with pytest.raises(LLMError, match=message):
        await model.stream([{"role": "user", "content": "Hi"}], [], lambda text: None)


async def test_claude_models_are_listed_and_a_missing_key_is_not_borrowed(monkeypatch):
    page = {"data": [{"id": "claude-a", "type": "model"}], "has_more": False}
    client = claude_client(lambda request: httpx2.Response(200, json=page))
    assert await list_claude_models("https://claude.test", "key", client) == ["claude-a"]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-environment")
    with pytest.raises(LLMError, match="needs an API key"):
        await list_claude_models("https://claude.test", None)
