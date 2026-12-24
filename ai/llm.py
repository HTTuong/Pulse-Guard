"""Ask a model for a typed answer. No tools, no free text: the answer must fit a Pydantic model.

Nothing is sent unless a provider is configured:

    PULSEGUARD_AI_PROVIDER   "anthropic" or "ollama"
    PULSEGUARD_AI_MODEL      model name (anthropic has a default; ollama needs one)
    PULSEGUARD_AI_API_KEY    anthropic only; deliberately not ANTHROPIC_API_KEY, so that a key
                             that is on the machine for something else is never used by accident
    PULSEGUARD_AI_BASE_URL   anthropic only, default https://api.anthropic.com
    PULSEGUARD_OLLAMA_URL    default http://127.0.0.1:11434

Every caller goes through `ask()`, which redacts the text first.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ValidationError

from ai.redact import redact

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-6"
ANTHROPIC_URL = "https://api.anthropic.com"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
MAX_OUTPUT_TOKENS = 16_000
OLLAMA_CONTEXT = 16_384  # Ollama's own default is small and it cuts a long prompt silently
CHARS_PER_TOKEN = 4  # a rough estimate, only to refuse a prompt that cannot fit


class ModelError(Exception):
    """The model could not give a usable answer. Nothing is guessed in its place."""


@dataclass(frozen=True)
class Answer[T: BaseModel]:
    data: T
    provider: str
    model: str
    input_tokens: int | None
    output_tokens: int | None


class Client(Protocol):
    def complete[T: BaseModel](self, system: str, user: str, schema: type[T]) -> Answer[T]: ...


class AnthropicClient:
    def __init__(
        self, api_key: str, model: str, url: str = ANTHROPIC_URL, http_client: Any = None
    ) -> None:
        import anthropic  # here: the rest of the package works without the SDK installed

        self.model = model
        # Address and key are both given: left out, the SDK takes them from ANTHROPIC_* variables
        # that are on the machine for something else, and the key would go wherever they point.
        self._client = anthropic.Anthropic(api_key=api_key, base_url=url, http_client=http_client)

    def complete[T: BaseModel](self, system: str, user: str, schema: type[T]) -> Answer[T]:
        import anthropic

        try:
            response = self._client.messages.parse(
                model=self.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=schema,
            )
        except anthropic.APIError as error:
            raise ModelError(f"the Claude API call failed: {error}") from error
        except ValidationError as error:  # a cut or refused answer does not fit the model
            raise ModelError(f"the answer does not fit {schema.__name__}: {error}") from error
        if response.stop_reason in ("refusal", "max_tokens"):
            raise ModelError(f"no complete answer (stop_reason {response.stop_reason})")
        if response.parsed_output is None:
            raise ModelError("the answer holds no structured output")
        usage = response.usage
        return Answer(
            response.parsed_output,
            "anthropic",
            response.model,
            usage.input_tokens,
            usage.output_tokens,
        )


class OllamaClient:
    """A local model: nothing leaves the machine."""

    def __init__(self, model: str, url: str = DEFAULT_OLLAMA_URL, transport: Any = None) -> None:
        self.model = model
        self._http = httpx.Client(base_url=url, timeout=600, transport=transport)

    def complete[T: BaseModel](self, system: str, user: str, schema: type[T]) -> Answer[T]:
        if (len(system) + len(user)) // CHARS_PER_TOKEN > OLLAMA_CONTEXT * 3 // 4:
            raise ModelError("the input is too long for the context window: cut it down")
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": schema.model_json_schema(),
            "stream": False,
            "options": {"temperature": 0, "seed": 1, "num_ctx": OLLAMA_CONTEXT},
        }
        try:
            response = self._http.post("/api/chat", json=body)
            response.raise_for_status()
            reply = response.json()
            if reply.get("done_reason") == "length":
                raise ModelError("no complete answer (the model ran out of room)")
            data = schema.model_validate_json(reply["message"]["content"])
        except (httpx.HTTPError, KeyError, ValueError) as error:  # ValidationError is a ValueError
            raise ModelError(f"the Ollama call failed: {error}") from error
        return Answer(
            data, "ollama", self.model, reply.get("prompt_eval_count"), reply.get("eval_count")
        )


def client_from_env(env: Mapping[str, str]) -> Client:
    provider = env.get("PULSEGUARD_AI_PROVIDER", "")
    model = env.get("PULSEGUARD_AI_MODEL", "")
    if provider == "anthropic":
        key = env.get("PULSEGUARD_AI_API_KEY", "")
        if not key:
            raise ModelError("set PULSEGUARD_AI_API_KEY to use the anthropic provider")
        url = env.get("PULSEGUARD_AI_BASE_URL", ANTHROPIC_URL)
        return AnthropicClient(key, model or DEFAULT_ANTHROPIC_MODEL, url)
    if provider == "ollama":
        if not model:
            raise ModelError("set PULSEGUARD_AI_MODEL to the name of a model Ollama has")
        return OllamaClient(model, env.get("PULSEGUARD_OLLAMA_URL", DEFAULT_OLLAMA_URL))
    raise ModelError(
        "no model is configured (PULSEGUARD_AI_PROVIDER = anthropic or ollama). "
        "Without one, use --prompt-only and --answer."
    )


def ask[T: BaseModel](client: Client, system: str, user: str, schema: type[T]) -> Answer[T]:
    """The one door to a model: secrets and addresses are removed on the way out."""
    return client.complete(system, redact(user), schema)
