"""Claude models through Anthropic's SDK, with the same interface as llm.ChatModel."""

import json
from collections.abc import Callable
from typing import Any

from pos_web.llm import LLMError, Reply

try:
    import anthropic
except ImportError:  # the `web` extra
    anthropic = None

BAD_KEY = "The provider did not accept the API key."


def _client(base_url: str, api_key: str | None, http_client: Any = None, **options: Any) -> Any:
    if anthropic is None:
        raise LLMError(
            "Claude models need one more package. Stop the server and start it with: "
            "uv run --extra web restaurant-pos-web"
        )
    if not api_key:  # the SDK would look for one elsewhere on this computer
        raise LLMError("Anthropic needs an API key.")
    return anthropic.AsyncAnthropic(
        api_key=api_key, base_url=base_url, http_client=http_client, **options
    )


def _explain(exc: Exception) -> LLMError:
    if isinstance(exc, anthropic.AuthenticationError):
        return LLMError(BAD_KEY)
    if isinstance(exc, anthropic.RateLimitError):
        return LLMError("The provider's rate limit is reached. Wait a little and ask again.")
    if isinstance(exc, anthropic.APIStatusError):
        body = exc.body if isinstance(exc.body, dict) else {}
        message = (body.get("error") or {}).get("message") or exc.message
        return LLMError(f"Anthropic answered {exc.status_code}: {message}"[:600])
    return LLMError(f"Cannot reach Anthropic ({type(exc).__name__}).")


class ClaudeModel:
    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str | None,
        max_tokens: int = 16000,
        http_client: Any = None,
    ):
        self.model = model
        self.max_tokens = max_tokens
        self.client = _client(base_url, api_key, http_client)

    async def close(self) -> None:
        await self.client.close()

    async def stream(
        self, messages: list[dict], tools: list[dict], on_text: Callable[[str], None]
    ) -> Reply:
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        cached = {"type": "ephemeral"}
        text = ""
        try:
            async with self.client.messages.stream(
                model=self.model,
                max_tokens=self.max_tokens,
                # Two cache points: tools and instructions are the same in every question,
                # the messages so far only within one.
                system=[{"type": "text", "text": system, "cache_control": cached}],
                cache_control=cached,
                tools=[
                    {
                        "name": t["function"]["name"],
                        "description": t["function"]["description"],
                        "input_schema": t["function"]["parameters"],
                    }
                    for t in tools
                ],
                messages=[m for m in messages if m["role"] != "system"],
            ) as stream:
                async for piece in stream.text_stream:
                    text += piece
                    on_text(text)
                final = await stream.get_final_message()
        except anthropic.APIError as exc:
            raise _explain(exc) from exc
        if final.stop_reason == "refusal":
            raise LLMError("The model declined to answer this question.")
        if final.stop_reason == "max_tokens":  # a tool call may be cut in the middle
            raise LLMError("The answer got too long and was cut. Ask for less at once.")
        calls = [
            {
                "id": block.id,
                "type": "function",
                "function": {"name": block.name, "arguments": json.dumps(block.input)},
            }
            for block in final.content
            if block.type == "tool_use"
        ]
        return Reply(content=text, tool_calls=calls, native=final.content)

    def assistant_message(self, reply: Reply) -> dict[str, Any]:
        # Unchanged, thinking blocks included: the API checks them.
        return {"role": "assistant", "content": reply.native}

    def tool_messages(self, results: list[tuple[str, str, bool]]) -> list[dict[str, Any]]:
        return [
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": call_id,
                        "content": text,
                        "is_error": failed,
                    }
                    for call_id, text, failed in results
                ],
            }
        ]


async def list_claude_models(
    base_url: str, api_key: str | None, http_client: Any = None
) -> list[str]:
    async with _client(base_url, api_key, http_client, timeout=10, max_retries=0) as client:
        try:
            return [m.id async for m in client.models.list()]
        except anthropic.APIError as exc:
            raise _explain(exc) from exc
