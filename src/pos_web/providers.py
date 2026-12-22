"""The model providers the user added, kept in a file on this computer.

The file holds API keys in plain text, like most command line tools do: it is in the user's
home folder and only their account can read it. Keys never go back to the browser.
"""

import json
import os
import secrets
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationError, field_validator

from pos_web.llm import PROVIDERS

Kind = Literal["openai", "anthropic"]  # which API it speaks

# What the page offers to add. `key`: whether the provider needs an API key.
PRESETS: list[dict[str, Any]] = [
    {"name": "LM Studio", "kind": "openai", "base_url": PROVIDERS["lmstudio"][0], "key": False},
    {"name": "Ollama", "kind": "openai", "base_url": PROVIDERS["ollama"][0], "key": False},
    {
        "name": "Anthropic",
        "kind": "anthropic",
        "base_url": "https://api.anthropic.com",
        "key": True,
    },
    {"name": "OpenAI", "kind": "openai", "base_url": "https://api.openai.com/v1", "key": True},
    {"name": "Google Gemini", "kind": "openai", "base_url": PROVIDERS["gemini"][0], "key": True},
    {"name": "Groq", "kind": "openai", "base_url": PROVIDERS["groq"][0], "key": True},
    {"name": "OpenRouter", "kind": "openai", "base_url": PROVIDERS["openrouter"][0], "key": True},
]


class ProviderInput(BaseModel):
    """What the page sends. An `api_key` of None keeps the saved one."""

    name: str = Field(min_length=1, max_length=60)
    kind: Kind = "openai"
    base_url: str = Field(max_length=500)
    api_key: str | None = Field(default=None, max_length=1000)

    @field_validator("name", "api_key")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return value.strip() if value else value

    @field_validator("base_url")
    @classmethod
    def _address(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("The address must start with http:// or https://")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("The address must not contain a password, ? or #")
        return value


class Provider(BaseModel):
    id: str
    name: str
    kind: Kind
    base_url: str
    api_key: str | None = None

    def public(self) -> dict[str, Any]:
        return {**self.model_dump(exclude={"api_key"}), "has_key": bool(self.api_key)}


class Active(BaseModel):
    """The model the chat uses."""

    provider_id: str
    model: str = Field(min_length=1, max_length=300)


class Saved(BaseModel):
    providers: list[Provider]
    active: Active | None = None


class StoreError(Exception):
    """The file cannot be used. The message is written for the user."""


class ProviderStore:
    def __init__(self, path: Path | None = None):
        base = os.getenv("POS_MCP_STATE_DIR") or Path.home() / ".restaurant-mcp-server"
        self.path = path or Path(base) / "providers.json"

    def load(self) -> Saved:
        try:
            return Saved.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            url = os.getenv("POS_WEB_LLM_URL") or PROVIDERS["lmstudio"][0]
            local = Provider(id="local", name="LM Studio", kind="openai", base_url=url)
            return Saved(providers=[local])
        except (OSError, ValidationError) as exc:
            # Never start over: that would throw the saved keys away.
            raise StoreError(f"{self.path} cannot be read. Repair or delete it.") from exc

    def _save(self, saved: Saved) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(f".{secrets.token_hex(4)}.tmp")
        # Private from the start, not after the keys are already in it.
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            json.dump(saved.model_dump(), file, indent=2)
        tmp.replace(self.path)

    def get(self, provider_id: str) -> Provider | None:
        return next((p for p in self.load().providers if p.id == provider_id), None)

    def add(self, data: ProviderInput) -> Provider:
        saved = self.load()
        provider = Provider(id=secrets.token_hex(6), **data.model_dump())
        saved.providers.append(provider)
        self._save(saved)
        return provider

    def update(self, provider_id: str, data: ProviderInput) -> Provider | None:
        saved = self.load()
        for index, old in enumerate(saved.providers):
            if old.id == provider_id:
                saved.providers[index] = with_saved_key(old, data)
                self._save(saved)
                return saved.providers[index]
        return None

    def remove(self, provider_id: str) -> bool:
        saved = self.load()
        kept = [p for p in saved.providers if p.id != provider_id]
        if len(kept) == len(saved.providers):
            return False
        saved.providers = kept
        if saved.active and saved.active.provider_id == provider_id:
            saved.active = None
        self._save(saved)
        return True

    def activate(self, active: Active) -> bool:
        saved = self.load()
        if not any(p.id == active.provider_id for p in saved.providers):
            return False
        saved.active = active
        self._save(saved)
        return True


def with_saved_key(old: Provider | None, data: ProviderInput) -> Provider:
    """The edited provider. The saved key is only reused at the address it was saved for,
    so changing the address can never send it to another server."""
    values = data.model_dump()
    if data.api_key is None and old and (old.base_url, old.kind) == (data.base_url, data.kind):
        values["api_key"] = old.api_key
    return Provider(id=old.id if old else "new", **values)
