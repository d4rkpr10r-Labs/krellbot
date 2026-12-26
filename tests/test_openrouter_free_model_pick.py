"""Free OpenRouter models, picked live from OpenRouter's public model list.

Fakes only: ``FakeAiTransport`` and an isolated home. No key is sent and no real
OpenRouter call is made. The fakes follow the shapes of OpenRouter's public API:
``GET https://openrouter.ai/api/v1/models`` answers ``{"data": [model, ...]}`` with
string prices under ``pricing``, a top-level ``context_length`` and
``supported_parameters``; ``GET https://openrouter.ai/api/v1/models/{id}/endpoints``
answers ``{"data": {"endpoints": [{"provider_name": ...}, ...]}}``. The endpoints URL
keeps the ``:free`` suffix (see ``docs/free-ai-backends.md``).
"""

from __future__ import annotations

import copy
import json
import re
from importlib import resources

import pytest

from krellbot.ai import brain_guide, free_models
from krellbot.ai.brain_guide import GuideError, load_guide
from krellbot.ai.free_models import pick_free_models
from krellbot.ai.http import TransportError
from tests.fakes.fake_ai_transport import FakeAiTransport
from tests.test_ai_connections_api import Client
from tests.test_ns06_api import TEST_PORT, asgi_call

ROUTE = "/api/v1/ai/openrouter/free-models"
MODELS_URL = "https://openrouter.ai/api/v1/models"
RAW = json.loads(resources.files("krellbot.ai").joinpath("brain_guide.json").read_text(encoding="utf-8"))
BODY_MARKER = "OPENROUTER-BODY-MUST-NOT-ECHO"
_OMIT = object()
_DEFAULT = object()


def model(
    model_id: str,
    *,
    name: object = _OMIT,
    context: object = 131072,
    prompt: object = "0",
    completion: object = "0",
    params: object = ("max_tokens", "temperature", "tools", "tool_choice"),
    pricing: object = _DEFAULT,
) -> dict:
    """One entry of OpenRouter's model list."""

    item: dict = {
        "id": model_id,
        "canonical_slug": model_id.removesuffix(":free"),
        "name": f"Display {model_id}" if name is _OMIT else name,
        "created": 1764547200,
        "description": "A model.",
        "architecture": {"modality": "text->text", "input_modalities": ["text"], "output_modalities": ["text"]},
        "top_provider": {"context_length": 1048576, "max_completion_tokens": None, "is_moderated": False},
        "per_request_limits": None,
    }
    if context is not _OMIT:
        item["context_length"] = context
    if pricing is not _DEFAULT:
        if pricing is not _OMIT:
            item["pricing"] = pricing
    else:
        price: dict = {"request": "0", "image": "0"}
        if prompt is not _OMIT:
            price["prompt"] = prompt
        if completion is not _OMIT:
            price["completion"] = completion
        item["pricing"] = price
    if params is not _OMIT:
        item["supported_parameters"] = list(params) if isinstance(params, tuple) else params
    return item


def listing(*models: dict) -> dict:
    return {"data": list(models)}


def endpoints(*providers: object) -> dict:
    """OpenRouter's endpoints answer for one model."""

    return {
        "data": {
            "id": "some/model:free",
            "name": "Some model",
            "endpoints": [
                {
                    "name": f"{p} | some/model:free",
                    "provider_name": p,
                    "context_length": 131072,
                    "pricing": {"prompt": "0", "completion": "0"},
                    "status": 0,
                    "data_policy": None,
                }
                for p in providers
            ],
        }
    }


def picked_ids(pick) -> list[str]:
    assert pick.error is None, pick.error
    return [m.id for m in pick.models]


def only_list(*models: dict) -> FakeAiTransport:
    """A transport that answers the list read and one empty endpoints read per possible model."""

    return FakeAiTransport(json_responses=[listing(*models), *([endpoints()] * free_models.WITH_PROVIDERS)])


# ---- the guide's free_models section -------------------------------------------------------------


def test_guide_carries_the_free_model_preferences_floor_and_source():
    section = RAW["free_models"]
    assert section["prefer"] == ["nemotron-3-ultra", "gemma-4-31b", "gemma-4-26b", "nemotron-3.5-super"]
    assert [entry["id"] for entry in section["avoid"]] == ["scaledown/toolcall:free", "liquid/lfm-3-1.7b:free"]
    assert all(entry["reason"].strip() for entry in section["avoid"])
    assert section["min_context"] == 32768
    assert section["as_of"] == "2026-12-01"
    assert section["source_url"] == "https://openrouter.ai/api/v1/models"

    loaded = load_guide().free_models
    assert loaded.prefer == tuple(section["prefer"])
    assert loaded.min_context == 32768
    assert loaded.as_of == "2026-12-01"
    assert loaded.source_url == "https://openrouter.ai/api/v1/models"
    assert loaded.avoids("scaledown/toolcall:free")
    assert loaded.avoids("Liquid/LFM-3-1.7B:free")
    assert not loaded.avoids("scaledown/toolcall-pro:free")


def test_guide_free_model_notes_carry_no_prices_or_scores():
    for entry in RAW["free_models"]["avoid"]:
        assert not re.search(r"[$%€£]|\b(?:score|benchmark|ranks?)\b", entry["reason"], re.IGNORECASE)


def _mutated(change) -> dict:
    raw = copy.deepcopy(RAW)
    change(raw)
    return raw


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.pop("free_models"),
        lambda r: r["free_models"].update(prefer=[]),
        lambda r: r["free_models"].update(prefer=["gemma", ""]),
        lambda r: r["free_models"].update(avoid="scaledown/toolcall:free"),
        lambda r: r["free_models"]["avoid"][0].pop("reason"),
        lambda r: r["free_models"]["avoid"][0].update(id=""),
        lambda r: r["free_models"].update(min_context=0),
        lambda r: r["free_models"].update(min_context=True),
        lambda r: r["free_models"].update(min_context="32768"),
        lambda r: r["free_models"].update(min_context=32768.0),
        lambda r: r["free_models"].pop("as_of"),
        lambda r: r["free_models"].update(source_url="http://openrouter.ai/api/v1/models"),
    ],
)
def test_guide_loading_fails_loudly_on_a_malformed_free_models_section(change):
    with pytest.raises(GuideError, match="free_models"):
        brain_guide._validate(_mutated(change))


def test_guide_docstring_allows_operating_thresholds_but_no_prices_scores_or_claims():
    doc = " ".join((brain_guide.__doc__ or "").split())
    assert "operating thresholds" in doc
    assert "no prices, scores or performance claims" in doc


# ---- keep ----------------------------------------------------------------------------------------


def test_keeps_free_tool_models_with_zero_prices_and_enough_context():
    transport = only_list(
        model("good/kept-a:free"),
        model("paid/not-free"),  # not a :free id, even at zero prices
        model("paid/prompt-costs:free", prompt="0.0000001"),
        model("paid/completion-costs:free", completion="0.000002"),
        model("no/tool-choice:free", params=("tools", "temperature")),
        model("no/tools:free", params=("tool_choice",)),
        model("no/params:free", params=_OMIT),
        model("odd/params:free", params="tools,tool_choice"),
        model("short/context:free", context=32767),
        model("floor/context:free", context=32768),
        model("missing/context:free", context=_OMIT),
        model("missing/pricing:free", pricing=_OMIT),
        model("missing/prompt:free", prompt=_OMIT),
        model("odd/pricing:free", pricing=["0", "0"]),
    )
    pick = pick_free_models(transport)
    assert sorted(picked_ids(pick)) == ["floor/context:free", "good/kept-a:free"]


def test_context_floor_reads_the_top_level_context_length_only():
    small_top = model("small/top-level:free", context=8192)
    small_top["top_provider"]["context_length"] = 1048576
    pick = pick_free_models(only_list(small_top, model("big/top-level:free", context=65536)))
    assert picked_ids(pick) == ["big/top-level:free"]


@pytest.mark.parametrize("context", [True, 65536.0, "65536", -1, 0, 10**12, None])
def test_a_context_length_that_is_not_a_plain_positive_integer_is_dropped(context):
    pick = pick_free_models(only_list(model("odd/context:free", context=context)))
    assert picked_ids(pick) == []


@pytest.mark.parametrize("price", ["0", "0.0", "0.0000000", "0E-7", "-0", " 0 ", 0])
def test_zero_prices_compare_as_decimal_zero(price):
    pick = pick_free_models(only_list(model("zero/price:free", prompt=price, completion=price)))
    assert picked_ids(pick) == ["zero/price:free"]


@pytest.mark.parametrize(
    "price",
    ["0.0000001", "1e-30", "NaN", "sNaN", "-NaN", "Infinity", "", "free", None, 0.0, False, [], {}],
)
def test_a_price_that_is_not_exactly_zero_is_not_free(price):
    pick = pick_free_models(only_list(model("maybe/paid:free", prompt=price)))
    assert picked_ids(pick) == []


# ---- drop ----------------------------------------------------------------------------------------


def test_drops_router_models_and_ids_on_the_avoid_list():
    pick = pick_free_models(
        only_list(
            model("openrouter/free"),
            model("openrouter/auto:free"),
            model("OpenRouter/odd-case:free"),
            model("scaledown/toolcall:free"),
            model("liquid/lfm-3-1.7b:free"),
            model("scaledown/toolcall-pro:free"),
        )
    )
    assert picked_ids(pick) == ["scaledown/toolcall-pro:free"]


@pytest.mark.parametrize(
    "model_id",
    [
        "a/b/c:free",
        "evil/../x:free",
        "../x:free",
        "a/b?x=1:free",
        "a/b#frag:free",
        "a/b%2f..:free",
        "a/b c:free",
        "no-author:free",
        "a/b:free:free",
        "a/b:FREE",
        "/b:free",
        "a/:free",
        "a/" + "b" * 300 + ":free",
    ],
)
def test_an_id_that_could_leave_the_endpoints_path_is_dropped_and_never_requested(model_id):
    transport = only_list(model(model_id))
    pick = pick_free_models(transport)
    assert picked_ids(pick) == []
    assert [r["url"] for r in transport.get_requests] == [MODELS_URL]


def test_a_repeated_id_is_kept_once():
    pick = pick_free_models(only_list(model("same/model:free", context=65536), model("same/model:free")))
    assert [(m.id, m.context_window) for m in pick.models] == [("same/model:free", 65536)]


# ---- order and limit -----------------------------------------------------------------------------


def test_orders_by_the_guide_prefer_patterns_then_longest_context():
    pick = pick_free_models(
        only_list(
            model("zeta/huge-unpreferred:free", context=2_000_000),
            model("google/gemma-4-26b-a4b-it:free", context=262144),
            model("nvidia/nemotron-3.5-super-120b:free", context=1_000_000),
            model("google/gemma-4-31b-it:free", context=131072),
            model("nvidia/nemotron-3-ultra-550b-a55b:free", context=65536),
            model("alpha/mid-unpreferred:free", context=262144),
            model("beta/mid-unpreferred:free", context=262144),
        )
    )
    assert picked_ids(pick) == [
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "google/gemma-4-31b-it:free",
        "google/gemma-4-26b-a4b-it:free",
        "nvidia/nemotron-3.5-super-120b:free",
        "zeta/huge-unpreferred:free",
        "alpha/mid-unpreferred:free",  # equal context: id order, so the pick is deterministic
        "beta/mid-unpreferred:free",
    ]


def test_prefer_patterns_match_like_variant_patterns_ignoring_case_but_not_glued():
    pick = pick_free_models(
        only_list(
            model("other/plain:free", context=1_000_000),
            model("google/Gemma-4-31B-IT:free", context=65536),
            model("google/xgemma-4-31b:free", context=65536),  # glued to a letter before
            model("google/gemma-4-31bx:free", context=65536),  # glued to a letter after
        )
    )
    assert picked_ids(pick) == [
        "google/Gemma-4-31B-IT:free",
        "other/plain:free",
        "google/gemma-4-31bx:free",
        "google/xgemma-4-31b:free",
    ]


def test_within_one_prefer_pattern_the_longer_context_goes_first():
    pick = pick_free_models(
        only_list(model("google/gemma-4-31b-it:free", context=65536), model("other/gemma-4-31b:free", context=131072))
    )
    assert picked_ids(pick) == ["other/gemma-4-31b:free", "google/gemma-4-31b-it:free"]


def test_answers_at_most_ten_models():
    many = [model(f"vendor/model-{n:02d}:free", context=40000 + n) for n in range(14)]
    pick = pick_free_models(only_list(*many))
    assert len(pick.models) == free_models.MAX_MODELS == 10
    assert picked_ids(pick)[0] == "vendor/model-13:free"


# ---- serving company -----------------------------------------------------------------------------


def test_reads_the_serving_companies_for_the_first_three_only_without_a_key():
    models = [model(f"vendor/model-{n}:free", context=100000 - n) for n in range(5)]
    transport = FakeAiTransport(
        json_responses=[
            listing(*models),
            endpoints("NVIDIA"),
            endpoints("Google AI Studio", "Chutes", "Google AI Studio"),
            endpoints(),
        ]
    )
    pick = pick_free_models(transport)
    assert [r["url"] for r in transport.get_requests] == [
        MODELS_URL,
        f"{MODELS_URL}/vendor/model-0:free/endpoints",
        f"{MODELS_URL}/vendor/model-1:free/endpoints",
        f"{MODELS_URL}/vendor/model-2:free/endpoints",
    ]
    assert all(r["headers"] == {} for r in transport.get_requests)  # no key, no sign-in token
    assert [m.providers for m in pick.models] == [
        ("NVIDIA",),
        ("Google AI Studio", "Chutes"),
        (),
        None,
        None,
    ]


def test_a_failed_endpoints_read_leaves_that_company_unknown_and_keeps_the_list():
    transport = FakeAiTransport(
        json_responses=[
            listing(model("a/first:free", context=90000), model("b/second:free", context=80000)),
            TransportError(404, BODY_MARKER),
            {"data": {"endpoints": "not a list", "note": BODY_MARKER}},
        ]
    )
    pick = pick_free_models(transport)
    assert pick.error is None
    assert [(m.id, m.providers) for m in pick.models] == [("a/first:free", None), ("b/second:free", None)]


def test_provider_names_are_bounded_and_printable():
    transport = FakeAiTransport(
        json_responses=[
            listing(model("a/only:free")),
            endpoints("Good Co", "bad\x00name", "x" * 500, 42, None, "", "  Spaced  "),
        ]
    )
    pick = pick_free_models(transport)
    assert pick.models[0].providers == ("Good Co", "Spaced")


def test_display_name_comes_from_the_list_and_bad_names_become_none():
    pick = pick_free_models(
        only_list(
            model("a/named:free", name="Vendor: Named (free)", context=90000),
            model("b/control:free", name="bad\nname", context=80000),
            model("c/missing:free", name=None, context=70000),
        )
    )
    assert [(m.id, m.display_name) for m in pick.models] == [
        ("a/named:free", "Vendor: Named (free)"),
        ("b/control:free", None),
        ("c/missing:free", None),
    ]


# ---- a failed list read --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (TransportError(429, BODY_MARKER), "provider_rate_limited"),
        (TransportError(None, BODY_MARKER), "provider_unavailable"),
        (TransportError(503, BODY_MARKER), "provider_unavailable"),
        (TransportError(403, BODY_MARKER), "provider_bad_response"),
        (TransportError(404, BODY_MARKER), "provider_bad_response"),
        ({"data": "not a list", "error": BODY_MARKER}, "provider_bad_response"),
        ({"error": {"message": BODY_MARKER}}, "provider_bad_response"),
    ],
)
def test_a_failed_list_read_is_a_fixed_code_never_openrouters_body(home, failure, code):
    transport = FakeAiTransport(json_responses=[failure])
    client = Client(home, transport)
    status, raw = client.call("GET", ROUTE)
    assert status == 502, raw
    body = json.loads(raw)
    assert body["ok"] is False
    assert body["effect"] == "refused"
    assert body["code"] == code
    assert body["models"] == []
    assert BODY_MARKER.encode() not in raw
    assert BODY_MARKER not in body["detail"]
    assert len(transport.get_requests) == 1  # no endpoints read after a failed list


# ---- the route -----------------------------------------------------------------------------------


def test_route_answers_the_pick_with_names_context_and_companies(home):
    transport = FakeAiTransport(
        json_responses=[
            listing(
                model("vendor/other:free", name="Vendor: Other (free)", context=262144),
                model(
                    "nvidia/nemotron-3-ultra-550b-a55b:free",
                    name="NVIDIA: Nemotron 3 Ultra (free)",
                    context=1048576,
                ),
                model("paid/model", prompt="0.000001"),
            ),
            endpoints("NVIDIA"),
            endpoints("Vendor Cloud"),
        ]
    )
    client = Client(home, transport)
    body = client.json("GET", ROUTE)
    assert body["ok"] is True
    assert body["effect"] == "unchanged"
    assert body["models"] == [
        {
            "id": "nvidia/nemotron-3-ultra-550b-a55b:free",
            "display_name": "NVIDIA: Nemotron 3 Ultra (free)",
            "context_window": 1048576,
            "providers": ["NVIDIA"],
        },
        {
            "id": "vendor/other:free",
            "display_name": "Vendor: Other (free)",
            "context_window": 262144,
            "providers": ["Vendor Cloud"],
        },
    ]
    assert client.last_headers["cache-control"] == "no-store"


def test_route_answers_an_empty_list_when_no_free_model_qualifies(home):
    transport = FakeAiTransport(json_responses=[listing(model("paid/model", prompt="0.000001"))])
    body = Client(home, transport).json("GET", ROUTE)
    assert body["ok"] is True
    assert body["models"] == []
    assert len(transport.get_requests) == 1


def test_route_is_behind_the_session_origin_and_host_gate_and_refusals_read_nothing(home):
    transport = FakeAiTransport(json_responses=[listing(model("a/b:free"))])
    client = Client(home, transport)
    assert client.call("GET", ROUTE, cookie=False)[0] == 403
    assert client.call("GET", ROUTE, origin="https://evil.example")[0] == 403
    status, _hdrs, _raw, _cookies = asgi_call(
        client.app,
        method="GET",
        path=ROUTE,
        headers=[("Host", "evil.example.com"), ("Cookie", f"krellbot_session={client.session}")],
    )
    assert status == 403
    status, _hdrs, _raw, _cookies = asgi_call(
        client.app,
        method="GET",
        path=ROUTE,
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), ("Cookie", "krellbot_session=invented")],
    )
    assert status == 403
    assert transport.get_requests == []


def test_nothing_reads_openrouter_until_the_free_route_is_called(home):
    transport = FakeAiTransport(json_responses=[listing(model("a/b:free")), endpoints("Co")])
    client = Client(home, transport)  # app start and session bootstrap
    for path in ("/api/v1/ai/providers", "/api/v1/ai/brain-guide", "/api/v1/ai/connections"):
        assert client.call("GET", path)[0] == 200
    assert transport.get_requests == []
    assert transport.requests == []

    client.json("GET", ROUTE)
    assert [r["url"] for r in transport.get_requests] == [MODELS_URL, f"{MODELS_URL}/a/b:free/endpoints"]
