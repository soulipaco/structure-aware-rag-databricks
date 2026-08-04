"""Language-model client boundary.

The pipeline depends on the :class:`LLMClient` protocol, never on a vendor SDK.
Three implementations ship here:

:class:`PassthroughClient`
    No model. Returns a deterministic result derived from the input. This is
    what the local demo and the test suite use, which is why the whole pipeline
    runs offline and its tests have no flaky model calls.
:class:`DatabricksServingClient`
    Calls a model serving endpoint over HTTP. Environment-dependent — it needs a
    reachable workspace and credentials, so it is exercised by configuration
    tests only, never by unit tests.
:class:`RecordingClient`
    Wraps another client and records every exchange. Useful for building
    fixtures and for reviewing what was actually sent to a model.

Prompts and responses are JSON, and every response is validated before use. A
model that returns malformed output is a normal operating condition, not an
exception: :func:`safe_json` handles fenced code blocks and trailing prose, and
callers fall back to deterministic behaviour when parsing fails.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

LOGGER = logging.getLogger(__name__)

#: Deterministic output is required: the same corpus must normalise identically
#: across runs, or the content hashes change and every chunk looks modified.
DEFAULT_TEMPERATURE = 0.0
DEFAULT_MAX_TOKENS = 4096


@dataclass
class LLMResponse:
    """One model exchange, with enough metadata to attribute its output."""

    text: str
    model: str
    prompt_version: str = ""
    ok: bool = True
    error: str | None = None
    latency_ms: int = 0

    def json(self) -> dict[str, Any] | None:
        return safe_json(self.text) if self.ok else None


@runtime_checkable
class LLMClient(Protocol):
    """Minimal interface the enrichment stage needs."""

    name: str

    @property
    def available(self) -> bool:
        """Whether this client can currently serve a request."""
        ...

    def complete(self, system: str, user: str, *, prompt_version: str = "") -> LLMResponse:
        ...


# ---------------------------------------------------------------------------
# Offline client
# ---------------------------------------------------------------------------


class PassthroughClient:
    """Deterministic stand-in that calls no model.

    Returns a single section echoing the source text verbatim and marks it
    ``derivation="observed"``. That is the honest answer for a client that
    generates nothing: downstream provenance then correctly reports the text as
    source-observed rather than model-written.
    """

    name = "passthrough"

    def __init__(self, *, prompt_version: str = "passthrough-v1") -> None:
        self._prompt_version = prompt_version

    @property
    def available(self) -> bool:
        return True

    def complete(self, system: str, user: str, *, prompt_version: str = "") -> LLMResponse:
        sources = _extract_source_blocks(user)
        sections = [
            {
                "title": block["heading"] or "Untitled section",
                "content": block["text"],
                "source_chunk_ids": [block["chunk_id"]] if block["chunk_id"] else [],
                "keywords": [],
                "example_questions": [],
                "applicable_scenarios": [],
                "summary": "",
                "derivation": "observed",
                "groundedness": "grounded",
                "confidence": 1.0,
            }
            for block in sources
        ]
        return LLMResponse(
            text=json.dumps({"sections": sections}, ensure_ascii=False),
            model=self.name,
            prompt_version=prompt_version or self._prompt_version,
        )


# ---------------------------------------------------------------------------
# Databricks model serving
# ---------------------------------------------------------------------------


class DatabricksServingClient:
    """Calls a Databricks model serving endpoint.

    Environment-dependent: requires ``host``, ``token``, and a deployed
    endpoint. Constructing it never raises, and :attr:`available` reports
    whether it is usable, so a caller can degrade to deterministic behaviour
    instead of crashing a batch job.
    """

    name = "databricks-serving"

    def __init__(
        self,
        endpoint: str,
        *,
        host: str | None = None,
        token: str | None = None,
        timeout: int = 120,
        max_retries: int = 2,
    ) -> None:
        self.endpoint = endpoint
        self._host = (host or "").rstrip("/")
        self._token = token or ""
        self.timeout = timeout
        self.max_retries = max_retries

    @property
    def available(self) -> bool:
        return bool(self._host and self._token and self.endpoint)

    def complete(self, system: str, user: str, *, prompt_version: str = "") -> LLMResponse:
        if not self.available:
            return LLMResponse(
                text="", model=self.endpoint, prompt_version=prompt_version, ok=False,
                error="client not configured: host, token, and endpoint are all required",
            )

        try:
            import requests  # imported lazily so the offline path needs no HTTP stack
        except ImportError:
            return LLMResponse(
                text="", model=self.endpoint, prompt_version=prompt_version, ok=False,
                error="requests is not installed",
            )

        url = f"{self._host}/serving-endpoints/{self.endpoint}/invocations"
        payload = {
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": DEFAULT_MAX_TOKENS,
            "temperature": DEFAULT_TEMPERATURE,
        }

        last_error = "unknown error"
        for attempt in range(self.max_retries + 1):
            started = time.monotonic()
            try:
                response = requests.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {self._token}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=self.timeout,
                )
                response.raise_for_status()
                text = response.json()["choices"][0]["message"]["content"]
                return LLMResponse(
                    text=text,
                    model=self.endpoint,
                    prompt_version=prompt_version,
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                # Backing off matters: enrichment fans out one call per chunk
                # batch, so a rate-limited endpoint would otherwise be hammered
                # by the whole corpus at once.
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)

        LOGGER.warning("Model call failed after %d attempt(s): %s", self.max_retries + 1, last_error)
        return LLMResponse(
            text="", model=self.endpoint, prompt_version=prompt_version,
            ok=False, error=last_error,
        )


# ---------------------------------------------------------------------------
# Recording wrapper
# ---------------------------------------------------------------------------


@dataclass
class Exchange:
    system: str
    user: str
    response: LLMResponse


class RecordingClient:
    """Delegates to another client and keeps every exchange."""

    def __init__(self, inner: LLMClient) -> None:
        self.inner = inner
        self.exchanges: list[Exchange] = []

    @property
    def name(self) -> str:
        return f"recording({self.inner.name})"

    @property
    def available(self) -> bool:
        return self.inner.available

    def complete(self, system: str, user: str, *, prompt_version: str = "") -> LLMResponse:
        response = self.inner.complete(system, user, prompt_version=prompt_version)
        self.exchanges.append(Exchange(system=system, user=user, response=response))
        return response


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------

_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*\n?|\n?```\s*$")


def safe_json(text: str) -> dict[str, Any] | None:
    """Parse a model response into a dict, or return None.

    Tolerates the two things models do to otherwise-valid JSON: wrapping it in a
    fenced code block, and adding a sentence before or after it. Returning None
    rather than raising lets callers fall back deterministically.
    """
    if not text or not text.strip():
        return None

    stripped = _FENCE.sub("", text.strip())

    try:
        parsed = json.loads(stripped)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass

    # Fall back to the outermost brace-balanced span, which handles a JSON
    # object surrounded by commentary.
    start = stripped.find("{")
    if start == -1:
        return None

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(stripped)):
        char = stripped[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(stripped[start:index + 1])
                    return parsed if isinstance(parsed, dict) else None
                except json.JSONDecodeError:
                    return None
    return None


_BLOCK = re.compile(
    r"\[chunk_id:\s*(?P<chunk_id>[^\]]*)\]\s*\n"
    r"\[heading:\s*(?P<heading>[^\]]*)\]\s*\n"
    r"(?P<text>.*?)(?=\n\[chunk_id:|\Z)",
    re.DOTALL,
)


def _extract_source_blocks(user_prompt: str) -> list[dict[str, str]]:
    """Recover the source chunks the prompt builder embedded in a user prompt.

    Only :class:`PassthroughClient` needs this; it lets the offline client
    produce a structurally valid response without understanding the prompt.

    Parsing is confined to the region between the source fences. Without that
    bound the final block's match would run to the end of the prompt and swallow
    the instructions that follow it.
    """
    from .prompts import SOURCE_BEGIN, SOURCE_END

    start = user_prompt.find(SOURCE_BEGIN)
    end = user_prompt.find(SOURCE_END)
    region = (
        user_prompt[start + len(SOURCE_BEGIN):end]
        if start != -1 and end > start
        else user_prompt
    )

    blocks: list[dict[str, str]] = []
    for match in _BLOCK.finditer(region):
        # Strip the "---" separator that trails every block but the last.
        text = match.group("text").strip().rstrip("-").strip()
        if text:
            blocks.append({
                "chunk_id": match.group("chunk_id").strip(),
                "heading": match.group("heading").strip(),
                "text": text,
            })
    return blocks
