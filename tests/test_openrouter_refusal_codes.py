"""OpenRouter's free-model refusals reach the connection check and Krell chat as plain codes.

On a connection on the ``openrouter`` preset only:

- a 429 on a model id ending in ``:free`` is ``provider_free_limit``;
- a refusal because the account's privacy settings exclude every endpoint for
  the model is ``provider_data_policy_refused``;
- an unknown model, or one with no endpoints at all, is
  ``provider_model_unavailable``.

Every other preset keeps its codes and messages for the same answers, a 429 on
a model without ``:free`` stays ``provider_rate_limited``, and OpenRouter's
other answers keep the codes they had. The adapter reads OpenRouter's error
body to classify it, and neither the body nor the credential, which every fake
body echoes, reaches an error, a log, a check result, an API response, Krell
chat or the disk. A body the classifier cannot read (too large, not JSON,
truncated, binary) never raises and keeps the existing code.

Fakes only: ``FakeAiTransport`` (no socket) and ``FakeKeyring``.

Where the fakes come from. Each fake was checked against OpenRouter's live
documentation on 2026-12-20; its comment quotes what the documentation
confirms, with the link, and says what it does not. Where the documentation
gives no wording, the message is the one OpenRouter answered in the public
issue linked beside the fake. Confirmed for every fake, on
https://openrouter.ai/docs/api_reference/errors-and-debugging (where
https://openrouter.ai/docs/api-reference/errors redirects):

- the envelope: "For errors, OpenRouter returns a JSON response with the
  following shape: ... error: { code: number; message: string; metadata?:
  Record<string, unknown>; }";
- the status: "The HTTP Response will have the same status code as
  `error.code`, forming a request error if: Your original request is invalid";
- the moment: "Errors that occur before any tokens are sent follow the
  standard error format above, with appropriate HTTP status codes", while
  after that "Every failure after that point is therefore reported inside the
  response instead of in the status".

The privacy settings (https://openrouter.ai/settings/privacy) are described at
https://openrouter.ai/docs/guides/privacy/provider-logging (where
/docs/guides/privacy/logging redirects): "There are separate settings for paid
and free models. ... If you opt out of training in your account settings,
OpenRouter will not route to providers that train."

Not modelled: guardrail refusals. "When a guardrail's runtime checks block a
request (for example a content filter or prompt-injection detector),
OpenRouter returns an HTTP **403 Forbidden** response. Note that budget limits,
allowlist restrictions, and data region restrictions also produce 403
responses" (https://openrouter.ai/docs/guides/features/guardrails). No page of
the documentation has the wording "No endpoints available matching your
guardrail restrictions and data policy". Guardrail refusals keep their codes.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict
from pathlib import Path

import pytest

from krellbot.agent import krell_loop
from krellbot.ai.connections import Connection, ConnectionStore, build_adapter
from krellbot.ai.http import TransportError, UrllibTransport, error_from_transport
from krellbot.ai.openai_compat import (
    OPENROUTER_MESSAGES,
    OPENROUTER_REFUSALS,
    OpenAICompatAdapter,
    for_preset,
    openrouter_refusal,
)
from krellbot.ai.probe import probe
from krellbot.ai.providers import PRESETS
from krellbot.ai.types import ChatMessage, ProviderError
from tests.fakes.fake_ai_transport import FakeAiTransport
from tests.test_krell_loop_api import KEY, Client, ScriptedModel, _error, reply_text

pytestmark = pytest.mark.usefixtures("fresh_keyring")

OPENROUTER_URL = PRESETS["openrouter"].base_url
FREE_MODEL = "acme/tool-caller-31b:free"
PAID_MODEL = "acme/tool-caller-31b"
# Put in every fake body, with the credential: neither may ever leave the adapter.
SENTINEL = "zq-openrouter-body-sentinel-5150"

FREE_LIMIT = "You've used OpenRouter's free requests for now. The allowance resets daily. Try again later, add credits on OpenRouter, or pick another model in Settings → AI model."
DATA_POLICY = "Your OpenRouter privacy settings block this free model. Change them on OpenRouter's privacy settings page, or pick another model."
MODEL_GONE = "This free model is no longer available."


def body(message: str, code: int, **metadata: object) -> str:
    """OpenRouter's error envelope (errors doc): ``error.code`` equals the HTTP status.

    The message and the metadata also carry the sentinel and echo the credential the request sent, as a
    provider's body may.
    """
    error: dict = {"message": f"{message} {SENTINEL} {KEY}", "code": code}
    error["metadata"] = {"raw": f"{SENTINEL} Authorization: Bearer {KEY}", **metadata}
    return json.dumps({"error": error, "user_id": f"user_{SENTINEL}"})


# 429 from the free-model limit. Confirmed (https://openrouter.ai/docs/api_reference/limits, where
# /docs/api-reference/limits redirects): "If you're using a free model variant (with an ID ending in `:free`),
# the following limits apply:" 20 requests a minute and 50 a day (1000 with at least 10 credits purchased);
# "Requests rejected with `429` fail with a standard error response" whose example is this body's message and
# ``error_type``. Not distinguished: the same page says "A `429` error can come from two places": OpenRouter's
# limits or "The upstream provider". The classification reads only the status and the ``:free`` suffix.
FREE_LIMIT_429 = TransportError(429, body("Rate limit exceeded", 429, error_type="rate_limit_exceeded"))
# 404 when the privacy settings' data policy excludes every endpoint. Not confirmed: no page of the
# documentation gives this refusal's wording or status (its search finds no "No endpoints found matching your
# data policy"); the FAQ says only that when "none of the providers match the level of privacy specified in your
# account settings, you will get an error and your request will not complete" (https://openrouter.ai/docs/faq).
# Message and status as OpenRouter answered in https://github.com/BerriAI/litellm/issues/21377.
DATA_POLICY_404 = TransportError(
    404,
    body(
        "No endpoints found matching your data policy (Free model publication). "
        "Configure: https://openrouter.ai/settings/privacy",
        404,
    ),
)
# 404 when the privacy settings' allowed providers exclude every endpoint. Confirmed: "your account-wide allowed
# providers act as the ceiling ... If no provider satisfies both, the request fails with a 404"
# (https://openrouter.ai/docs/guides/routing/provider-selection, where /docs/features/provider-routing
# redirects), and the message, under "No Providers Available (404)": "No allowed providers are available for the
# selected model. Providers serving openai/gpt-4o-mini: openai, but your request's provider.only preference
# permits only: azure." (https://openrouter.ai/docs/guides/routing/routers/router-metadata). Krellbot sends no
# ``provider.only``, so for it only the privacy settings narrow the providers, as in the answers reported in
# https://github.com/agent0ai/agent-zero/issues/1255 and https://github.com/farion1231/cc-switch/issues/995.
PROVIDERS_EXCLUDED_404 = TransportError(
    404,
    body(
        f"No allowed providers are available for the selected model. Providers serving {FREE_MODEL}: acme-cloud, "
        "but your request's provider.only preference permits only: other-cloud.",
        404,
    ),
)
# 404 when no endpoint serves the model. Not confirmed: no page of the documentation has "No endpoints found
# for". It gives the sibling 404s "No endpoints found that support stream_format sse."
# (https://openrouter.ai/docs/guides/overview/multimodal/tts) and "No endpoints found that support
# document-chunk (`string[][]`) input" (https://openrouter.ai/docs/api_reference/embeddings), which name a
# missing capability and so keep their codes, as NO_TOOL_ENDPOINTS_404 below does. Message and status as
# OpenRouter answered in https://github.com/Aider-AI/aider/issues/2444.
NO_ENDPOINTS_404 = TransportError(404, body("No endpoints found for this model.", 404))
# 400 for a model id OpenRouter does not know. The wording is confirmed: "`moondream/moondream3 is not a valid
# model ID` | Wrong model slug" (https://openrouter.ai/docs/cookbook/image-understanding/find-objects-in-images).
# The status is not stated there; the errors page lists "400: Bad Request (invalid or missing params, CORS)".
# Status as OpenRouter answered in https://github.com/BerriAI/litellm/issues/24795.
UNKNOWN_MODEL_400 = TransportError(400, body(f"{FREE_MODEL} is not a valid model ID", 400))
# 404 when endpoints exist but none takes tools: not "no endpoints at all", so it keeps its code. The
# documentation's "No endpoints found that support ..." 404s above have this shape. Message as OpenRouter
# answered in https://github.com/lastmile-ai/mcp-agent/issues/237.
NO_TOOL_ENDPOINTS_404 = TransportError(
    404,
    body(
        "No endpoints found that support tool use. To learn more about provider routing, visit: "
        "https://openrouter.ai/docs/provider-routing",
        404,
    ),
)

REFUSALS = {
    "free_limit": (FREE_LIMIT_429, "provider_free_limit"),
    "data_policy": (DATA_POLICY_404, "provider_data_policy_refused"),
    "providers_excluded": (PROVIDERS_EXCLUDED_404, "provider_data_policy_refused"),
    "no_endpoints": (NO_ENDPOINTS_404, "provider_model_unavailable"),
    "unknown_model": (UNKNOWN_MODEL_400, "provider_model_unavailable"),
}


def connection(preset: str, model: str = FREE_MODEL, *, base_url: str | None = None) -> Connection:
    spec = PRESETS[preset]
    return Connection(
        id="0123456789abcdef",
        preset=preset,
        label=spec.label,
        format=spec.format,
        base_url=base_url or spec.base_url,
        model=model,
        auth="api_key",
        capability="unprobed",
        created_at="2026-12-20T00:00:00Z",
    )


def check(conn: Connection, answer: Exception):
    """The connection check against one scripted answer, through the adapter Krellbot builds for ``conn``."""
    return probe(conn, build_adapter(conn, KEY, FakeAiTransport(responses=[answer])))


def stream(adapter, model: str = FREE_MODEL) -> list:
    return list(adapter.stream(model=model, system="s", messages=[ChatMessage("user", "hi")], tools=[], max_tokens=16))


def existing(answer: TransportError) -> tuple[str, str]:
    """The code and message every preset gave this answer before OpenRouter's refusals had codes."""
    error = error_from_transport(answer)
    return error.code, error.message


# ---- the connection check ------------------------------------------------------------


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_the_connection_check_returns_each_openrouter_refusal_as_its_failure_code(case):
    answer, code = REFUSALS[case]
    result = check(connection("openrouter"), answer)
    assert (result.capability, result.error, result.message) == ("failed", code, OPENROUTER_MESSAGES[code])


def test_the_three_refusal_messages_are_the_plain_words_krell_says():
    assert OPENROUTER_MESSAGES == {
        "provider_free_limit": FREE_LIMIT,
        "provider_data_policy_refused": DATA_POLICY,
        "provider_model_unavailable": MODEL_GONE,
    }


def test_a_429_on_an_openrouter_model_without_the_free_suffix_stays_provider_rate_limited():
    result = check(connection("openrouter", PAID_MODEL), FREE_LIMIT_429)
    assert (result.error, result.message) == existing(FREE_LIMIT_429)
    assert result.error == "provider_rate_limited"
    # A model id that only contains ":free" is not a free model id.
    result = check(connection("openrouter", "acme/model:free-trial"), FREE_LIMIT_429)
    assert result.error == "provider_rate_limited"


def test_a_429_on_a_free_model_is_the_free_limit_whatever_its_body_says():
    for text in ("", "not json", json.dumps({"error": {"message": "Provider returned error", "code": 429}})):
        assert check(connection("openrouter"), TransportError(429, text)).error == "provider_free_limit"


@pytest.mark.parametrize(
    "answer",
    [
        NO_TOOL_ENDPOINTS_404,
        TransportError(404, body("Some other refusal.", 404)),
        TransportError(400, body("Invalid request: tools must be an array.", 400)),
        TransportError(401, body("No auth credentials found", 401)),
        TransportError(402, body("Insufficient credits.", 402)),
        TransportError(403, body("Input flagged by moderation", 403)),
        # A guardrail's block, as the errors page's "Guardrail errors" shows it.
        TransportError(
            403,
            body(
                "Request blocked: prompt injection patterns detected",
                403,
                patterns=["ignore all previous instructions"],
            ),
        ),
        TransportError(502, body("No endpoints found for this model.", 502)),
        TransportError(503, body("No endpoints found matching your data policy", 503)),
        # A known message under another status is not that refusal.
        TransportError(400, body("No endpoints found matching your data policy", 400)),
        TransportError(404, body(f"{FREE_MODEL} is not a valid model ID", 404)),
        TransportError(None, "ConnectionResetError"),
    ],
)
def test_other_openrouter_answers_keep_their_existing_codes(answer):
    result = check(connection("openrouter"), answer)
    assert (result.error, result.message) == existing(answer)


@pytest.mark.parametrize(
    "preset", sorted(p for p in PRESETS if p not in ("openrouter", "custom_openai", "custom_anthropic"))
)
@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_every_other_preset_keeps_its_codes_for_the_same_answers(preset, case):
    answer, _code = REFUSALS[case]
    result = check(connection(preset), answer)
    assert (result.capability, result.error, result.message) == ("failed", *existing(answer))


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_a_custom_endpoint_at_openrouters_address_keeps_its_codes(case):
    answer, _code = REFUSALS[case]
    for preset, url in (("custom_openai", OPENROUTER_URL), ("custom_anthropic", "https://openrouter.ai/api")):
        result = check(connection(preset, base_url=url), answer)
        assert (result.error, result.message) == existing(answer)


# ---- the adapter --------------------------------------------------------------------


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_the_adapter_records_openrouters_refusal_beside_the_existing_code(case):
    answer, code = REFUSALS[case]
    [error] = stream(OpenAICompatAdapter(OPENROUTER_URL, KEY, FakeAiTransport(responses=[answer])))
    # Every field is the existing mapping's or the refusal's code: none carries the body.
    assert error == ProviderError(*existing(answer), openrouter_code=code)
    # Only a connection on the openrouter preset reports it.
    assert for_preset(error, "custom_openai") is error
    assert for_preset(error, "openrouter") == ProviderError(code, OPENROUTER_MESSAGES[code], openrouter_code=code)


def test_the_adapter_reads_no_error_body_from_another_host():
    for url in ("https://api.x.ai/v1", "https://openrouter.ai.example/api/v1", "https://openrouter.ai/api/v2"):
        for answer, _code in REFUSALS.values():
            [error] = stream(OpenAICompatAdapter(url, KEY, FakeAiTransport(responses=[answer])))
            assert error == ProviderError(*existing(answer)), url
            assert error.openrouter_code is None


def test_an_error_inside_an_openrouter_stream_keeps_its_existing_code():
    # A rate limit after the 200, as the limits page's "Mid-stream rate limits" shows it
    # (https://openrouter.ai/docs/api_reference/limits): an SSE chunk with finish_reason "error".
    chunk = {
        "id": "cmpl-abc123",
        "object": "chat.completion.chunk",
        "created": 1234567890,
        "model": FREE_MODEL,
        "provider": "acme-cloud",
        "error": {"code": 429, "message": f"Rate limit exceeded {SENTINEL} {KEY}"},
        "choices": [{"index": 0, "delta": {"content": ""}, "finish_reason": "error"}],
    }
    lines = [f"data: {json.dumps(chunk)}\n", "\n"]
    [error] = stream(OpenAICompatAdapter(OPENROUTER_URL, KEY, FakeAiTransport(responses=[lines])))
    assert error == ProviderError("provider_rate_limited", "The provider reported an error.")


def test_the_refusals_are_one_small_table_of_status_and_message_phrase():
    assert all(
        isinstance(status, int) and phrase == phrase.casefold() and code in OPENROUTER_MESSAGES
        for status, phrase, code in OPENROUTER_REFUSALS
    )
    assert {code for _s, _p, code in OPENROUTER_REFUSALS} == {
        "provider_data_policy_refused",
        "provider_model_unavailable",
    }


@pytest.mark.parametrize(
    "message",
    [
        (
            "No endpoints found matching your data policy (Zero data retention). "
            "Configure: https://openrouter.ai/settings/privacy"
        ),
        f"No endpoints found matching your data policy (Free model training). No endpoints found for {FREE_MODEL}.",
        f"No allowed providers are available for the selected model. No endpoints found for {FREE_MODEL}.",
    ],
)
def test_a_data_policy_refusal_stays_one_whatever_its_message_adds(message):
    # The first matching phrase wins, and the data policy's phrases come before "no endpoints found for".
    assert openrouter_refusal(404, body(message, 404), FREE_MODEL) == "provider_data_policy_refused"
    assert check(connection("openrouter"), TransportError(404, body(message, 404))).error == (
        "provider_data_policy_refused"
    )


# ---- unreadable bodies ----------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        None,
        b'{"error": {"message": "No endpoints found for this model.", "code": 404}}',
        "",
        "No endpoints found for this model.",  # the phrase, but not in OpenRouter's envelope
        "<html>404 No endpoints found for this model.</html>",
        '{"error": {"message": "No endpoints found for this model.", "code": 404',  # cut off
        json.dumps({"error": "No endpoints found for this model."}),
        json.dumps({"error": {"message": ["No endpoints found for this model."]}}),
        json.dumps({"error": {"message": 404}}),
        json.dumps(["No endpoints found for this model."]),
        json.dumps({"message": "No endpoints found for this model."}),
        "\x00\xff\ufffd" * 500,
        "[" * 2000 + "]" * 2000,  # deeply nested, inside the size bound
        '{"error": {"message": "' + "x" * 10_000_000 + ' No endpoints found for this model."}}',
    ],
    ids=lambda t: f"{type(t).__name__}:{len(t) if t else 0}",
)
def test_a_body_the_classifier_cannot_read_never_raises_or_classifies(text):
    started = time.monotonic()
    assert openrouter_refusal(404, text, FREE_MODEL) is None
    [error] = stream(OpenAICompatAdapter(OPENROUTER_URL, KEY, FakeAiTransport(responses=[TransportError(404, text)])))
    assert error == ProviderError("provider_bad_response", "The provider returned HTTP 404.")
    # A bounded read: even a 10 MB body is refused without being parsed.
    assert time.monotonic() - started < 1.0


def test_the_real_transport_reads_a_bounded_error_body_and_still_classifies_a_refusal(monkeypatch):
    import io
    import urllib.error

    import krellbot.ai.http as http_mod

    answers = [
        DATA_POLICY_404.body.encode(),
        # 5 MB: the transport reads only its start, which is not a whole JSON body.
        b'{"error": {"message": "No endpoints found for this model.", "code": 404, "x": "' + b"a" * 5_000_000 + b'"}}',
    ]
    urls: list[str] = []

    def fake_open(req, timeout):
        urls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(answers.pop(0)))

    monkeypatch.setattr(http_mod, "_open", fake_open)

    def run() -> ProviderError:
        [error] = stream(OpenAICompatAdapter(OPENROUTER_URL, KEY, UrllibTransport()))
        return for_preset(error, "openrouter")

    assert run().code == "provider_data_policy_refused"
    assert run() == ProviderError("provider_bad_response", "The provider returned HTTP 404.")
    assert urls == [f"{OPENROUTER_URL}/chat/completions"] * 2


# ---- the check's route and Krell chat -------------------------------------------------


def _connect(home: Path, preset: str, model: str, *, base_url: str | None = None) -> str:
    store = ConnectionStore(home, allow_injected_fake_backend=True)
    conn = store.add(preset, model=model, credential=KEY, base_url=base_url)
    store.activate(conn.id)
    store.set_capability(conn.id, "tools")
    return conn.id


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_the_check_route_answers_each_openrouter_refusal_with_its_code_and_plain_message(home, case):
    answer, code = REFUSALS[case]
    conn_id = _connect(home, "openrouter", FREE_MODEL)
    client = Client(home, ScriptedModel([answer]))

    status, _headers, raw = client.call("POST", f"/api/v1/ai/connections/{conn_id}/probe")

    assert status == 200, raw
    checked = json.loads(raw)
    assert checked["probe"] == {
        "capability": "failed",
        "models": [],
        "message": OPENROUTER_MESSAGES[code],
        "error": code,
    }
    assert checked["connection"]["capability"] == "failed"
    assert SENTINEL.encode() not in raw and KEY.encode() not in raw


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("free_limit", FREE_LIMIT),
        ("data_policy", DATA_POLICY),
        ("providers_excluded", DATA_POLICY),
        ("no_endpoints", MODEL_GONE),
        ("unknown_model", MODEL_GONE),
    ],
)
def test_krell_chat_says_the_plain_message_for_each_openrouter_refusal(home, case, message):
    answer, code = REFUSALS[case]
    _connect(home, "openrouter", FREE_MODEL)
    model = ScriptedModel([answer])
    client = Client(home, model)

    events = client.stream("/api/v1/krell/messages", {"text": "Hello"})

    error = _error(events)
    assert (error["code"], error["message"]) == (code, message)
    assert "provider" not in error
    assert model.calls == 1  # never retried
    stored = client.json("GET", "/api/v1/krell/conversation")["messages"][-1]["payload"]
    assert stored == {"kind": "error", "code": code, "message": message}


def test_krell_chat_on_an_openrouter_model_without_the_free_suffix_keeps_the_rate_limit_message(home):
    _connect(home, "openrouter", PAID_MODEL)
    client = Client(home, ScriptedModel([FREE_LIMIT_429]))
    error = _error(client.stream("/api/v1/krell/messages", {"text": "Hello"}))
    assert (error["code"], error["message"]) == (
        "provider_rate_limited",
        krell_loop.PROVIDER_MESSAGES["provider_rate_limited"],
    )


@pytest.mark.parametrize(("preset", "base_url"), [("xai", None), ("custom_openai", OPENROUTER_URL)])
@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_krell_chat_on_other_presets_keeps_the_existing_messages(home, preset, base_url, case):
    answer, _code = REFUSALS[case]
    _connect(home, preset, FREE_MODEL, base_url=base_url)
    client = Client(home, ScriptedModel([answer]))
    error = _error(client.stream("/api/v1/krell/messages", {"text": "Hello"}))
    old_code, _message = existing(answer)
    assert (error["code"], error["message"]) == (old_code, krell_loop.PROVIDER_MESSAGES[old_code])


# ---- the body and the credential never leave the adapter ----------------------------------


def test_openrouters_body_and_the_credential_never_reach_errors_logs_results_chat_or_disk(home, caplog):
    caplog.set_level(logging.DEBUG)
    answers = [answer for answer, _code in REFUSALS.values()]
    # Every body carries the sentinel and echoes the credential, so the checks below cannot pass for want of it.
    assert all(SENTINEL in answer.body and KEY in answer.body for answer in answers)
    seen: list[str] = []
    for answer in answers:
        [error] = stream(OpenAICompatAdapter(OPENROUTER_URL, KEY, FakeAiTransport(responses=[answer])))
        reported = for_preset(error, "openrouter")
        seen += [repr(error), repr(reported), json.dumps(asdict(error)), json.dumps(asdict(reported))]
        seen.append(repr(check(connection("openrouter"), answer)))

    conn_id = _connect(home, "openrouter", FREE_MODEL)
    model = ScriptedModel(answers)
    client = Client(home, model)
    for _ in answers:
        seen.append(json.dumps(client.stream("/api/v1/krell/messages", {"text": "Hello"})))
    model.then(reply_text("Back again."))
    seen.append(json.dumps(client.stream("/api/v1/krell/messages", {"text": "Still there?"})))
    seen.append(json.dumps(client.json("GET", "/api/v1/krell/conversation")))
    # The check's route last: a failed check leaves the connection unusable for chat.
    model.then(*answers)
    for _ in answers:
        seen.append(client.call("POST", f"/api/v1/ai/connections/{conn_id}/probe")[2].decode("utf-8", "replace"))
    seen.append(json.dumps(client.json("GET", "/api/v1/ai/connections")))
    seen.append(caplog.text)
    seen += [p.read_bytes().decode("utf-8", "replace") for p in Path(home).rglob("*") if p.is_file()]

    assert model.calls == 2 * len(answers) + 1
    for text in seen:
        assert SENTINEL not in text
        assert KEY not in text
