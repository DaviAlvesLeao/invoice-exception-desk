"""Talks to any API that follows the OpenAI chat format."""

from collections.abc import Mapping
from typing import Any

import httpx

from invoice_desk.application.ports import IncompleteAnswer, TemporaryFailure

DEFAULT_BASE_URL = "http://localhost:11434/v1"
DEFAULT_MODEL = "qwen2.5:7b"
TIMEOUT_SECONDS = 120.0


class ChatModel:
    def __init__(
        self, base_url: str, api_key: str | None, model: str, client: httpx.Client
    ) -> None:
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._model = model
        self._client = client

    @classmethod
    def from_env(cls, env: Mapping[str, str], client: httpx.Client) -> "ChatModel":
        return cls(
            env.get("LLM_BASE_URL") or DEFAULT_BASE_URL,
            env.get("LLM_API_KEY") or None,
            env.get("LLM_MODEL") or DEFAULT_MODEL,
            client,
        )

    def complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        body = {
            "model": self._model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": schema},
            },
        }
        try:
            response = self._client.post(self._url, json=body, headers=self._headers)
        except httpx.TransportError as error:
            raise TemporaryFailure(f"the model is unreachable: {type(error).__name__}") from None
        if response.status_code == 429 or response.is_server_error:
            raise TemporaryFailure(f"the model answered HTTP {response.status_code}")
        if not response.is_success:
            # Some providers repeat part of the key in the body, so it is left out.
            raise RuntimeError(f"the model refused the request with HTTP {response.status_code}")
        try:
            choice = response.json()["choices"][0]
            content, reason = choice["message"]["content"], choice.get("finish_reason")
        except (ValueError, LookupError, TypeError):
            raise IncompleteAnswer("the model sent an unexpected response") from None
        if reason == "length":
            raise IncompleteAnswer("the answer was cut before its end")
        if not content:
            raise IncompleteAnswer("the answer is empty")
        return content
