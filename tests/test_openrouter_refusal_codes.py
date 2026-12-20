"""Offline examples for https://openrouter.ai/docs/api-reference/errors
and https://openrouter.ai/docs/api-reference/limits. Treat provider prose
as untrusted input, never a stable contract or display copy.
"""

import io
import json
from urllib.error import HTTPError

import pytest

from krellbot.ai.connections import Connection, build_adapter
from krellbot.ai.http import TransportError, UrllibTransport
from krellbot.ai.probe import probe
from krellbot.ai.providers import PRESETS

FREE = "acme/model:free"
DAILY = "Rate limit exceeded: free-models-per-day. secret-marker"
BUSY = "Provider returned error"
POLICY = "No endpoints found matching your data policy (Free model publication). secret-marker"


def connection(model=FREE, preset="openrouter"):
    return Connection(
        "id", preset, "Test", "openai_compatible", PRESETS["openrouter"].base_url, model, "api_key", "unprobed", "now"
    )


class Refusal:
    def __init__(self, status, message, *, stream=False, metadata=None):
        self.status = status
        self.error = {"message": message, "code": status, "metadata": metadata}
        self.stream = stream

    def post_stream(self, *args):
        body = json.dumps({"error": self.error})
        if self.stream:
            yield b"data: " + body.encode()
        else:
            raise TransportError(self.status, body)


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize(
    "model,status,message,code",
    [
        (FREE, 429, DAILY, "provider_free_limit"),
        ("acme/paid", 429, DAILY, "provider_rate_limited"),
        ("mistyped:free", 429, DAILY, "provider_rate_limited"),
        (FREE, 429, "Too many requests", "provider_rate_limited"),
        (FREE, 429, "Rate limit exceeded: free-models-per-minute", "provider_rate_limited"),
        (FREE, 429, "Model temporarily rate-limited", "provider_model_busy"),
        (FREE, 503, "Service unavailable", "provider_upstream_busy"),
        (FREE, 404, POLICY, "provider_data_policy_refused"),
        ("acme/paid", 404, POLICY, "provider_data_policy_refused"),
        (FREE, 404, "No endpoints found for acme/model:free", "provider_model_unavailable"),
        ("acme/typo", 400, "acme/typo is not a valid model ID", "provider_model_unavailable"),
        (FREE, 404, "Not Found", "provider_bad_response"),
        (FREE, 401, DAILY, "provider_auth_failed"),
        (FREE, 403, "Access denied", "provider_auth_failed"),
    ],
)
def test_refusal_in_check_and_chat(model, status, message, code, stream):
    conn = connection(model)
    adapter = build_adapter(conn, "fake", Refusal(status, message, stream=stream))
    result = probe(conn, adapter)
    assert result.capability == "failed"
    assert result.error == code
    assert "secret-marker" not in repr(result)
    if code != "provider_free_limit":
        assert "free" not in result.message.lower()
        assert "daily" not in result.message.lower()
    else:
        assert "daily" in result.message.lower()
    (event,) = adapter.stream(model=model, system="", messages=[], tools=[], max_tokens=8)
    assert event.code == code
    assert event.detail is None and event.request_id is None
    assert "secret-marker" not in repr(event)


def test_upstream_limit_and_account_limit_have_distinct_scope():
    conn = connection()
    data = {"raw": "acme/model:free is temporarily rate-limited upstream. secret-marker"}
    busy = probe(conn, build_adapter(conn, "fake", Refusal(429, BUSY, metadata=data)))
    assert busy.error == "provider_model_busy"
    assert "secret-marker" not in busy.message
    daily = probe(conn, build_adapter(conn, "fake", Refusal(429, DAILY, metadata=data)))
    assert daily.error == "provider_free_limit"


@pytest.mark.parametrize("header", ["60", "Sat, 31 Dec 2050 23:59:59 GMT", "malformed"])
def test_retry_after_suspends_automatic_fallback(monkeypatch, header):
    def refused(*args, **kwargs):
        body = json.dumps({"error": {"code": 503, "message": "Service unavailable"}})
        raise HTTPError("https://example.invalid", 503, "", {"Retry-After": header}, io.BytesIO(body.encode()))

    monkeypatch.setattr("krellbot.ai.http._open", refused)
    conn = connection()
    result = probe(conn, build_adapter(conn, "fake", UrllibTransport()))
    assert result.error == "provider_retry_later"
    assert header not in result.message


def test_custom_endpoint_matching_the_preset_url_keeps_generic_errors():
    conn = connection(preset="custom_openai")
    result = probe(conn, build_adapter(conn, "fake", Refusal(429, DAILY)))
    assert result.error == "provider_rate_limited"
    assert result.message == "The provider is rate limiting requests."


def test_daily_bucket_describes_account_and_never_labels_a_typed_model_free():
    for model in ("owner/:free", "owner/typo:free", "owner/typo"):
        conn = connection(model)
        result = probe(conn, build_adapter(conn, "fake", Refusal(429, DAILY)))
        assert "free model" not in result.message.lower()
        assert "daily" not in result.message or "account" in result.message
        if model != "owner/typo:free":
            assert result.error == "provider_rate_limited"


@pytest.mark.parametrize("headers", [{"X-RateLimit-Remaining": "0"}, {"retry-after": "120"}])
def test_limit_in_upstream_metadata_prevents_automatic_fallback(headers):
    conn = connection()
    meta = {"headers": headers, "raw": "temporarily rate-limited upstream"}
    result = probe(conn, build_adapter(conn, "fake", Refusal(429, BUSY, metadata=meta)))
    assert result.error == "provider_retry_later"
