"""What is sent to a model and what comes back, without any network (lesson 12/02)."""

import json
from typing import Any

import httpx
import httpx2
import pytest
from pydantic import BaseModel, ConfigDict

from ai import llm

pytestmark = pytest.mark.meta


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    word: str


def claude(
    content: str, stop_reason: str = "end_turn", status: int = 200
) -> tuple[llm.AnthropicClient, list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(
            {
                "body": json.loads(request.content),
                "host": request.url.host,
                "auth": request.headers.get("authorization") or request.headers.get("x-api-key"),
            }
        )
        if status != 200:
            error = {"type": "authentication_error", "message": "bad key"}
            return httpx2.Response(status, json={"type": "error", "error": error})
        message = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-5-6",
            "content": [{"type": "text", "text": content}],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 11, "output_tokens": 7},
        }
        return httpx2.Response(200, json=message)

    http = httpx2.Client(transport=httpx2.MockTransport(handle))
    return llm.AnthropicClient("test-key", "claude-sonnet-5-6", http_client=http), seen


def test_the_claude_request_asks_for_the_schema_and_gives_no_tools() -> None:
    client, seen = claude('{"word": "ok"}')
    got = llm.ask(client, "be brief", "say ok", Reply)
    assert got.data == Reply(word="ok")
    assert (got.provider, got.input_tokens, got.output_tokens) == ("anthropic", 11, 7)
    body = seen[0]["body"]
    assert body["system"] == "be brief" and body["model"] == "claude-sonnet-5-6"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert "tools" not in body
    assert seen[0]["host"] == "api.anthropic.com" and seen[0]["auth"].endswith("test-key")


def test_variables_meant_for_other_tools_change_neither_the_address_nor_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.example")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "someone-elses-key")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "someone-elses-token")
    client, seen = claude('{"word": "ok"}')
    llm.ask(client, "s", "u", Reply)
    assert seen[0]["host"] == "api.anthropic.com"
    assert seen[0]["auth"] in ("Bearer test-key", "test-key")


@pytest.mark.parametrize(
    ("content", "stop_reason"),
    [
        ('{"word": "ok"}', "refusal"),
        ('{"word": "ok"}', "max_tokens"),
        ('{"word": "o', "max_tokens"),
        ('{"other": 1}', "end_turn"),
    ],
)
def test_a_refused_cut_or_wrong_claude_answer_is_an_error_not_a_guess(
    content: str, stop_reason: str
) -> None:
    client, seen = claude(content, stop_reason)
    with pytest.raises(llm.ModelError, match="no complete answer|does not fit"):
        llm.ask(client, "s", "u", Reply)
    assert len(seen) == 1  # it reached the model: the error is about its answer


def test_an_api_error_becomes_a_model_error() -> None:
    client, _ = claude("", status=401)
    with pytest.raises(llm.ModelError, match="Claude API call failed"):
        llm.ask(client, "s", "u", Reply)


def ollama(
    reply: dict[str, Any], status: int = 200
) -> tuple[llm.OllamaClient, list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "body": json.loads(request.content)})
        return httpx.Response(status, json=reply)

    return llm.OllamaClient("local-model", transport=httpx.MockTransport(handle)), seen


def test_the_ollama_request_sends_the_schema_and_a_context_large_enough() -> None:
    reply = {"message": {"content": '{"word": "ok"}'}, "done_reason": "stop",
             "prompt_eval_count": 20, "eval_count": 5}  # fmt: skip
    client, seen = ollama(reply)
    got = llm.ask(client, "s", "u", Reply)
    assert (got.data.word, got.provider, got.input_tokens, got.output_tokens) == (
        "ok",
        "ollama",
        20,
        5,
    )
    body = seen[0]["body"]
    assert seen[0]["path"] == "/api/chat"
    assert body["format"] == Reply.model_json_schema()
    assert body["stream"] is False
    assert body["options"] == {"temperature": 0, "seed": 1, "num_ctx": llm.OLLAMA_CONTEXT}


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        ({"message": {"content": '{"word": "ok"}'}, "done_reason": "length"}, 200),
        ({"message": {"content": "sure! here it is"}}, 200),
        ({"unexpected": True}, 200),
        ({"error": "model not found"}, 404),
    ],
)
def test_a_cut_wrong_or_failed_ollama_answer_is_an_error(
    reply: dict[str, Any], status: int
) -> None:
    client, _ = ollama(reply, status)
    with pytest.raises(llm.ModelError):
        llm.ask(client, "s", "u", Reply)


def test_a_prompt_that_cannot_fit_is_refused_before_it_is_cut_silently() -> None:
    client, seen = ollama({})
    with pytest.raises(llm.ModelError, match="too long"):
        llm.ask(client, "s", "x" * (llm.OLLAMA_CONTEXT * llm.CHARS_PER_TOKEN), Reply)
    assert seen == []


def test_secrets_in_the_input_never_reach_the_model() -> None:
    client, seen = claude('{"word": "ok"}')
    llm.ask(client, "s", "Authorization: Bearer abc123def456ghi and nurse@ward.example", Reply)
    sent = json.dumps(seen[0]["body"])
    assert "abc123def456" not in sent and "nurse@ward.example" not in sent


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"ANTHROPIC_API_KEY": "someone-elses"},
        {"PULSEGUARD_AI_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "someone-elses"},
        {"PULSEGUARD_AI_PROVIDER": "ollama"},
        {"PULSEGUARD_AI_PROVIDER": "other", "PULSEGUARD_AI_API_KEY": "k"},
    ],
)
def test_no_model_is_used_unless_it_is_configured_for_this_project(env: dict[str, str]) -> None:
    with pytest.raises(llm.ModelError):
        llm.client_from_env(env)


def test_a_configured_provider_gives_its_client() -> None:
    a = llm.client_from_env({"PULSEGUARD_AI_PROVIDER": "anthropic", "PULSEGUARD_AI_API_KEY": "k"})
    assert isinstance(a, llm.AnthropicClient) and a.model == llm.DEFAULT_ANTHROPIC_MODEL
    o = llm.client_from_env(
        {"PULSEGUARD_AI_PROVIDER": "ollama", "PULSEGUARD_AI_MODEL": "some-model"}
    )
    assert isinstance(o, llm.OllamaClient) and o.model == "some-model"
