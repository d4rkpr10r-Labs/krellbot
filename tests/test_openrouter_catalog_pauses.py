"""A limit on a catalog read must stop the rest of the OpenRouter setup attempt."""

import pytest

from krellbot.ai.connections import build_adapter
from krellbot.ai.free_models import pick_free_models
from krellbot.ai.http import TransportError
from krellbot.ai.probe import probe
from tests.fakes.fake_ai_transport import FakeAiTransport
from tests.test_ai_connections_api import oa_ping_call
from tests.test_openrouter_free_model_pick import endpoints, listing, model
from tests.test_openrouter_refusal_codes import connection

LIMITS = [
    (429, False, "provider_rate_limited"),
    (503, True, "provider_retry_later"),
    (403, True, "provider_retry_later"),
]


@pytest.mark.parametrize("status,pause,code", LIMITS)
def test_catalog_pause_prevents_ping(status, pause, code):
    conn = connection()
    transport = FakeAiTransport([oa_ping_call()], [TransportError(status, "secret-marker", retry_after=pause)])
    result = probe(
        conn, build_adapter(conn, "fake", transport), list_models=lambda: transport.get_json("/models", {}, 1)
    )
    assert result.error == code
    assert "secret-marker" not in result.message
    assert not transport.requests


@pytest.mark.parametrize("status,pause,code", LIMITS)
def test_endpoint_pause_stops_even_after_one_candidate_was_found(status, pause, code):
    transport = FakeAiTransport(
        json_responses=[
            listing(*(model(f"owner/mod-{i}:free", context=90000 - i) for i in range(3))),
            endpoints("First"),
            TransportError(status, "secret-marker", retry_after=pause),
            endpoints("Third"),
        ]
    )
    result = pick_free_models(transport)
    assert len(transport.get_requests) == 3
    assert result.error.code == code
    assert "secret-marker" not in result.error.message
    assert result.models == []


def test_other_listing_failures_still_allow_ping():
    conn = connection()
    transport = FakeAiTransport([oa_ping_call()], [TransportError(503)])
    result = probe(
        conn, build_adapter(conn, "fake", transport), list_models=lambda: transport.get_json("/models", {}, 1)
    )
    assert result.capability == "tools"
    assert len(transport.requests) == 1
