"""One chat turn: the model, the MCP server's tools, and the user's approvals.

The turn runs as a task and reports what happens as events, which the web app streams to
the browser. The MCP server is a real MCP connection inside this process. It supports
elicitation, so cancelling, voiding, paying and stock purchases stop and ask the *user*:
the model cannot approve for them.
"""

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from mcp import Client
from mcp.types import ElicitResult

from pos_mcp.server import INSTRUCTIONS, mcp
from pos_web.llm import (
    ChatModel,
    LLMError,
    tool_result_text,
    tool_specs,
    visible_so_far,
    visible_text,
)

SYSTEM_PROMPT = (
    INSTRUCTIONS
    + """
You chat with the restaurant's staff in a web app. Answer in short Markdown: the answer
first, then a table if several rows matter. The app shows Approve / Decline buttons by
itself when an action needs approval: call the tool directly.
"""
)

MAX_STEPS = 12

Event = dict[str, Any]


@dataclass
class Conversation:
    """What earlier turns leave behind: the words of both sides, not the tool results.

    Ids and numbers must be looked up again in each turn anyway (see INSTRUCTIONS), and a
    few reports would fill a local model's context.
    """

    messages: list[dict[str, str]] = field(default_factory=list)
    busy: bool = False


class Approvals:
    """Questions waiting for the user's click."""

    def __init__(self) -> None:
        self.waiting: dict[str, asyncio.Future[bool]] = {}

    def open(self) -> tuple[str, asyncio.Future[bool]]:
        key = secrets.token_urlsafe(16)
        self.waiting[key] = asyncio.get_running_loop().create_future()
        return key, self.waiting[key]

    def close(self, key: str) -> None:
        self.waiting.pop(key, None)

    def answer(self, key: str, approved: bool) -> bool:
        """False if nothing waits under this key (already answered, or the turn ended)."""
        future = self.waiting.get(key)
        if future is None or future.done():
            return False
        future.set_result(approved)
        return True


async def run_turn(
    conversation: Conversation, message: str, model: ChatModel, approvals: Approvals
) -> AsyncIterator[Event]:
    """Answer `message`. Closing the iterator (the user pressed Stop, or left) ends the turn."""
    queue: asyncio.Queue[Event | None] = asyncio.Queue()
    task = asyncio.create_task(_Turn(conversation, message, model, approvals, queue).run())
    task.add_done_callback(lambda _: queue.put_nowait(None))
    try:
        while (event := await queue.get()) is not None:
            yield event
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


class _Turn:
    def __init__(
        self,
        conversation: Conversation,
        message: str,
        model: ChatModel,
        approvals: Approvals,
        queue: asyncio.Queue[Event | None],
    ):
        self.conversation = conversation
        self.message = message
        self.model = model
        self.approvals = approvals
        self.emit = queue.put_nowait
        self.text = ""  # the visible text of the current step
        self.tools_run: list[str] = []

    async def run(self) -> None:
        answer = None
        try:
            async with Client(mcp, elicitation_callback=self._ask_user) as client:
                try:
                    answer = await self._loop(client)
                except LLMError as exc:  # here: leaving the client would wrap it in a group
                    self.emit({"type": "error", "message": str(exc)})
        except Exception as exc:  # noqa: BLE001 - the browser must hear about it
            self.emit({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            self._remember(answer)
        self.emit({"type": "done"})

    def _remember(self, answer: str | None) -> None:
        """Keep the turn, also a broken one: the model must know which tools already ran."""
        if not answer:
            ran = ", ".join(self.tools_run) or "none"
            answer = f"{self.text}\n(This answer was interrupted. Tools already run: {ran}.)"
        self.conversation.messages += [
            {"role": "user", "content": self.message},
            {"role": "assistant", "content": answer.strip()},
        ]

    async def _loop(self, client: Client) -> str | None:
        tools = tool_specs(
            [
                {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
                for t in (await client.list_tools()).tools
            ]
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *self.conversation.messages,
            {"role": "user", "content": self.message},
        ]
        for _ in range(MAX_STEPS):
            self.text = ""
            reply = await self.model.stream(messages, tools, self._on_text)
            self.text = visible_text(reply.content)
            if self.text:
                self.emit({"type": "text", "text": self.text})
            if not reply.tool_calls:
                if not self.text:
                    raise LLMError("The model sent an empty answer. Try again.")
                return self.text
            messages.append(
                {
                    "role": "assistant",
                    "content": reply.content,
                    "tool_calls": reply.tool_calls,
                }
            )
            self.emit({"type": "step"})
            for call in reply.tool_calls:
                result = await self._call(client, call)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        raise LLMError(f"No answer after {MAX_STEPS} steps. Try a more specific question.")

    def _on_text(self, raw: str) -> None:
        text = visible_so_far(raw)
        if text != self.text:
            self.text = text
            self.emit({"type": "text", "text": text})

    async def _call(self, client: Client, call: dict[str, Any]) -> str:
        key, name = secrets.token_urlsafe(8), call["function"]["name"]
        raw = call["function"]["arguments"] or "{}"
        try:
            args = json.loads(raw)
        except ValueError:
            args = None
        if not isinstance(args, dict):
            args, text, failed = {}, f"Invalid JSON arguments: {raw[:200]}", True
            self.emit({"type": "tool_start", "id": key, "name": name, "args": args})
        else:
            self.emit({"type": "tool_start", "id": key, "name": name, "args": args})
            self.tools_run.append(name)
            try:
                result = await client.call_tool(name, args)
                text, failed = tool_result_text(result), bool(result.is_error)
            except Exception as exc:  # noqa: BLE001 - the model can correct a bad call
                text, failed = f"{type(exc).__name__}: {exc}", True
        self.emit({"type": "tool_end", "id": key, "error": failed, "result": text})
        return text

    async def _ask_user(self, context: Any, params: Any) -> ElicitResult:
        key, answer = self.approvals.open()
        self.emit({"type": "approval", "id": key, "message": params.message})
        try:
            approved = await answer
        finally:
            self.approvals.close(key)
        self.emit({"type": "approval_end", "id": key, "approved": approved})
        if approved:
            return ElicitResult(action="accept", content={"approve": True})
        return ElicitResult(action="decline")
