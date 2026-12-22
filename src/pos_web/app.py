"""The web app: chat API plus the built frontend.

Meant for one person on their own computer. There is no login, so it only answers requests
addressed to this computer (a page on another site cannot reach it through DNS tricks).
"""

import json
import os
import secrets
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import anyio
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from pos_web.agent import Approvals, Conversation, run_turn
from pos_web.llm import PROVIDERS, ChatModel, LLMError, list_models

STATIC = Path(__file__).parent / "static"
MAX_CONVERSATIONS = 50

# The model the evals measure this server with: the default when the model server has it.
RECOMMENDED_MODEL = "magistral-small-2509"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    model: str = Field(min_length=1)
    conversation_id: str | None = None


class ApprovalAnswer(BaseModel):
    approve: bool


def base_url() -> str:
    return os.getenv("POS_WEB_LLM_URL") or PROVIDERS["lmstudio"][0]


def create_app(
    make_model: Callable[[str], ChatModel] | None = None, static: Path = STATIC
) -> FastAPI:
    make_model = make_model or (lambda name: ChatModel(name, base_url()))
    app = FastAPI(title="Restaurant chat", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    conversations: OrderedDict[str, Conversation] = OrderedDict()
    approvals = app.state.approvals = Approvals()

    @app.get("/api/models")
    async def models() -> dict:
        """Which models can be used. An unreachable server is an answer, not a failure."""
        url = base_url()
        try:
            names = await list_models(url)
        except LLMError as exc:
            return {"url": url, "models": [], "default": None, "error": str(exc)}
        default = next((n for n in names if RECOMMENDED_MODEL in n), names[0] if names else None)
        return {"url": url, "models": names, "default": default, "error": None}

    @app.post("/api/chat")
    async def chat(request: ChatRequest) -> StreamingResponse:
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

        async def stream() -> AsyncIterator[str]:
            conversation.busy = True
            model = make_model(request.model)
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
