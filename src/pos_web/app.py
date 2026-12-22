"""The web app: chat API plus the built frontend.

Meant for one person on their own computer. There is no login, so it only answers requests
addressed to this computer (a page on another site cannot reach it through DNS tricks).
"""

import json
import secrets
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from pos_web.agent import Approvals, Conversation, run_turn
from pos_web.claude import ClaudeModel, list_claude_models
from pos_web.llm import ChatModel, LLMError, list_models
from pos_web.providers import (
    PRESETS,
    Active,
    Provider,
    ProviderInput,
    ProviderStore,
    StoreError,
    with_saved_key,
)

STATIC = Path(__file__).parent / "static"
MAX_CONVERSATIONS = 50

# The model the evals measure this server with: the default when the model server has it.
RECOMMENDED_MODEL = "magistral-small-2509"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    provider_id: str
    model: str = Field(min_length=1)
    conversation_id: str | None = None


class ApprovalAnswer(BaseModel):
    approve: bool


class TestRequest(ProviderInput):
    """Settings to try before saving. `id`: the saved provider being edited, for its key."""

    id: str | None = None


def connect(provider: Provider, model: str) -> ChatModel | ClaudeModel:
    kind = ClaudeModel if provider.kind == "anthropic" else ChatModel
    return kind(model, provider.base_url, provider.api_key)


async def models_of(provider: Provider) -> dict:
    """The provider's models. An unreachable server is an answer, not a failure."""
    fetch = list_claude_models if provider.kind == "anthropic" else list_models
    try:
        names = await fetch(provider.base_url, provider.api_key)
    except LLMError as exc:
        return {"models": [], "default": None, "error": str(exc)}
    default = next((n for n in names if RECOMMENDED_MODEL in n), names[0] if names else None)
    return {"models": names, "default": default, "error": None}


def create_app(
    connect: Callable[[Provider, str], ChatModel | ClaudeModel] = connect,
    static: Path = STATIC,
) -> FastAPI:
    store = ProviderStore()
    app = FastAPI(title="Restaurant chat", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    conversations: OrderedDict[str, Conversation] = OrderedDict()
    approvals = app.state.approvals = Approvals()

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        """One readable line. The default answer repeats the input, API key included."""
        messages = [e["msg"].removeprefix("Value error, ") for e in exc.errors()]
        return JSONResponse({"detail": "; ".join(messages)}, status_code=422)

    @app.exception_handler(StoreError)
    async def broken_store(request: Request, exc: StoreError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=500)

    def find(provider_id: str) -> Provider:
        provider = store.get(provider_id)
        if provider is None:
            raise HTTPException(404, "This provider was removed.")
        return provider

    @app.get("/api/providers")
    async def providers() -> dict:
        saved = store.load()
        return {
            "providers": [p.public() for p in saved.providers],
            "active": saved.active,
            "presets": PRESETS,
        }

    @app.post("/api/providers")
    async def add_provider(data: ProviderInput) -> dict:
        return store.add(data).public()

    @app.post("/api/providers/test")
    async def test_provider(data: TestRequest) -> dict:
        saved = store.get(data.id) if data.id else None
        return await models_of(with_saved_key(saved, ProviderInput(**data.model_dump())))

    @app.put("/api/providers/{provider_id}")
    async def update_provider(provider_id: str, data: ProviderInput) -> dict:
        find(provider_id)
        return store.update(provider_id, data).public()

    @app.delete("/api/providers/{provider_id}")
    async def remove_provider(provider_id: str) -> dict:
        find(provider_id)
        store.remove(provider_id)
        return {"ok": True}

    @app.get("/api/providers/{provider_id}/models")
    async def models(provider_id: str) -> dict:
        return await models_of(find(provider_id))

    @app.put("/api/active")
    async def activate(active: Active) -> dict:
        find(active.provider_id)
        store.activate(active)
        return {"ok": True}

    @app.post("/api/chat")
    async def chat(request: ChatRequest) -> StreamingResponse:
        provider = find(request.provider_id)
        key = request.conversation_id
        if key is None:
            key = secrets.token_urlsafe(12)
            conversations[key] = Conversation()
            while len(conversations) > MAX_CONVERSATIONS:
                conversations.popitem(last=False)
        conversation = conversations.get(key)
        if conversation is None:
            raise HTTPException(404, "This chat is no longer in memory. Start a new one.")
        if conversation.busy:
            raise HTTPException(409, "The last question is still being answered.")
        conversations.move_to_end(key)
        try:
            model = connect(provider, request.model)
        except LLMError as exc:
            raise HTTPException(400, str(exc)) from exc

        async def stream() -> AsyncIterator[str]:
            conversation.busy = True
            turn = run_turn(conversation, request.message, model, approvals)
            try:
                yield _sse({"type": "start", "conversation_id": key})
                async for event in turn:
                    yield _sse(event)
            finally:
                # Also runs when the browser goes away, which cancels this request: the
                # shield lets the turn stop and be remembered before the next question.
                with anyio.CancelScope(shield=True):
                    await turn.aclose()
                    await model.close()
                conversation.busy = False

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    @app.post("/api/approvals/{key}")
    async def approve(key: str, answer: ApprovalAnswer) -> dict:
        if not approvals.answer(key, answer.approve):
            raise HTTPException(404, "This approval is no longer waiting.")
        return {"ok": True}

    if (static / "index.html").exists():
        app.mount("/", StaticFiles(directory=static, html=True))
    return app


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
