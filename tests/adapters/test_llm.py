import json

import httpx
import pytest

from invoice_desk.adapters.llm import ChatModel
from invoice_desk.application.ports import IncompleteAnswer, TemporaryFailure

KEY = "sk-very-secret"
SCHEMA = {"type": "object"}


def ask(answer, key=KEY):
    seen = []

    def handler(request):
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    client = httpx.Client(transport=httpx.MockTransport(handler))
    model = ChatModel("http://llm/v1/", key, "small-model", client)
    return model.complete("Copy.", "Text", SCHEMA), seen[0]


def reply(content, finish_reason="stop"):
    choice = {"message": {"content": content}, "finish_reason": finish_reason}
    return httpx.Response(200, json={"choices": [choice]})


def test_request_follows_the_openai_format():
    content, request = ask(reply("{}"))
    body = json.loads(request.content)
    assert content == "{}"
    assert str(request.url) == "http://llm/v1/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert body["model"] == "small-model"
    assert body["temperature"] == 0
    assert [message["role"] for message in body["messages"]] == ["system", "user"]
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA


def test_a_local_model_needs_no_key():
    _, request = ask(reply("{}"), key=None)
    assert "Authorization" not in request.headers


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(429), httpx.Response(503), httpx.ReadTimeout("slow"), httpx.ConnectError("no")],
)
def test_busy_or_unreachable_models_are_temporary_failures(answer):
    with pytest.raises(TemporaryFailure):
        ask(answer)


@pytest.mark.parametrize(
    "answer",
    [
        reply('{"a":', finish_reason="length"),
        reply(None),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, text="<html>"),
    ],
)
def test_unusable_answers_are_reported(answer):
    with pytest.raises(IncompleteAnswer):
        ask(answer)


def test_a_refused_key_never_appears_in_the_error():
    with pytest.raises(RuntimeError, match="401") as caught:
        ask(httpx.Response(401, json={"error": f"Incorrect API key provided: {KEY}"}))
    assert KEY not in str(caught.value)
    assert caught.value.__cause__ is None
