"""Talking to OpenAI-compatible model servers. Shared by the web chat and the evals."""

import json
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

PROVIDERS = {
    # name: (base_url, env var holding the API key or None)
    "lmstudio": ("http://localhost:1234/v1", None),
    "ollama": ("http://localhost:11434/v1", None),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
}

_THINK = re.compile(r"<think>.*?</think>|\[THINK\].*?\[/THINK\]", re.DOTALL)
_OPEN_TAGS = ("<think>", "[THINK]")
_CLOSE_TAGS = ("</think>", "[/THINK]")


def visible_text(text: str | None) -> str:
    """Drop the thinking blocks some local reasoning models put in the answer."""
    text = _THINK.sub("", text or "")
    for tag in _CLOSE_TAGS:  # opening tag was in the prompt template
        if tag in text:
            text = text.split(tag, 1)[1]
    return text.strip()


def visible_so_far(text: str) -> str:
    """visible_text for an answer still being written: also hides an unfinished thinking
    block, and an ending that may turn out to be the start of a tag."""
    text = visible_text(text)
    for tag in _OPEN_TAGS:
        text = text.split(tag, 1)[0]
    for tag in _OPEN_TAGS + _CLOSE_TAGS:
        for size in range(len(tag) - 1, 0, -1):
            if text.endswith(tag[:size]):
                return text[:-size].rstrip()
    return text.rstrip()


def tool_specs(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """MCP tools (name, description, input_schema) in the chat completions format."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
            },
        }
        for t in tools
    ]


def tool_result_text(result: Any) -> str:
    """What the model reads of an MCP tool result."""
    payload = result.structured_content
    if payload is not None and not result.is_error:
        if set(payload) == {"result"}:
            payload = payload["result"]
        return json.dumps(payload, ensure_ascii=False, default=str)
    return "\n".join(getattr(c, "text", "") for c in result.content)


class LLMError(Exception):
    """The model server failed. The message is written for the person in the chat."""


@dataclass
class Reply:
    """One model turn: raw text (thinking included) and the tool calls it asked for."""

    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    native: Any = None  # the provider's own form of the message, if it must be sent back as is


def _http_error(status: int, text: str) -> LLMError:
    if status == 401:
        return LLMError("The provider did not accept the API key.")
    if status == 429:
        return LLMError(f"The provider's rate limit is reached. {text[:300]}")
    return LLMError(f"The model server answered {status}: {text[:500]}")


class ChatModel:
    """Streaming /chat/completions client for one model."""

    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str | None = None,
        max_tokens: int = 4096,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.model = model
        self.base_url = base_url
        self.max_tokens = max_tokens
        # OpenAI's newer models refuse the name every other server still expects.
        openai = urlsplit(base_url).hostname == "api.openai.com"
        self.limit = "max_completion_tokens" if openai else "max_tokens"
        self.http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            # A local model can read a long prompt for minutes before its first token.
            timeout=httpx.Timeout(600, connect=5),
            transport=transport,
        )

    async def close(self) -> None:
        await self.http.aclose()

    async def stream(
        self, messages: list[dict], tools: list[dict], on_text: Callable[[str], None]
    ) -> Reply:
        """Run one turn. `on_text` gets the raw text so far each time it grows."""
        reply = Reply()
        calls: dict[int, dict[str, Any]] = {}
        async for chunk in self._chunks(
            {
                "model": self.model,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
                self.limit: self.max_tokens,
                "stream": True,
            }
        ):
            if chunk.get("error"):
                error = chunk["error"]
                raise LLMError(str(error.get("message") if isinstance(error, dict) else error))
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    reply.content += delta["content"]
                    on_text(reply.content)
                for position, part in enumerate(delta.get("tool_calls") or []):
                    index = part.get("index", position)
                    call = calls.setdefault(
                        index,
                        {
                            "id": "",
                            "type": "function",
                            "function": {"name": "", "arguments": ""},
                        },
                    )
                    if part.get("extra_content"):  # Gemini wants its signature back
                        call["extra_content"] = part["extra_content"]
                    function = part.get("function") or {}
                    call["id"] = part.get("id") or call["id"]
                    call["function"]["name"] = function.get("name") or call["function"]["name"]
                    call["function"]["arguments"] += function.get("arguments") or ""
        reply.tool_calls = [calls[i] for i in sorted(calls)]
        for position, call in enumerate(reply.tool_calls):
            call["id"] = call["id"] or f"call_{position}"
        return reply

    def assistant_message(self, reply: Reply) -> dict[str, Any]:
        """The reply as the next request must repeat it."""
        return {"role": "assistant", "content": reply.content, "tool_calls": reply.tool_calls}

    def tool_messages(self, results: list[tuple[str, str, bool]]) -> list[dict[str, Any]]:
        """Tool results: (call id, text, failed)."""
        return [
            {"role": "tool", "tool_call_id": call_id, "content": text}
            for call_id, text, _ in results
        ]

    async def _chunks(self, body: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        try:
            async with self.http.stream("POST", "chat/completions", json=body) as response:
                if response.is_error:
                    text = (await response.aread()).decode(errors="replace")
                    raise _http_error(response.status_code, text)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    yield json.loads(data)
        except httpx.ConnectError as exc:
            raise LLMError(
                f"Cannot reach the model server at {self.base_url}. Is it running?"
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"The model server stopped answering ({type(exc).__name__}).") from exc
        except json.JSONDecodeError as exc:
            raise LLMError("The model server sent an answer that is not valid JSON.") from exc


async def list_models(
    base_url: str, api_key: str | None = None, transport: httpx.AsyncBaseTransport | None = None
) -> list[str]:
    """Chat models the server offers (embedding models left out)."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient(
        base_url=base_url.rstrip("/") + "/", headers=headers, timeout=5, transport=transport
    ) as http:
        try:
            response = await http.get("models")
            if response.is_error:
                raise _http_error(response.status_code, response.text)
            ids = [m["id"] for m in response.json()["data"]]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise LLMError(f"Cannot list models at {base_url} ({type(exc).__name__}).") from exc
    return [i for i in ids if "embed" not in i.lower()]
