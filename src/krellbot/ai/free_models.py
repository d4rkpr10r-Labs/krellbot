"""Free OpenRouter models Krell can use, picked live from OpenRouter's public model list.

One keyless read of ``GET {openrouter}/models`` through the ``HttpTransport`` seam,
then, for the first three picks, ``GET {openrouter}/models/{id}/endpoints`` for the
companies serving them. Nothing here runs at startup or in the background: the only
caller is the route the person reaches by picking the free choice.

* **Keep:** ids ending in ``:free`` whose prompt and completion prices are exactly zero
  (compared as ``Decimal``; OpenRouter sends prices as strings), whose
  ``supported_parameters`` include ``tools`` and ``tool_choice``, and whose top-level
  ``context_length`` reaches the brain guide's ``min_context``.
* **Drop:** router models (``openrouter/*``) and ids on the guide's ``avoid`` list.
* **Order:** by the guide's ``prefer`` patterns, then by context length, longest first,
  then by id, so the same list always gives the same pick.

OpenRouter's answer is untrusted: ids must look like ``author/slug:free`` before one goes
into an endpoints URL, and names are bounded and printable. A failed read is a fixed
code and message; OpenRouter's body is never echoed, logged or stored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

from krellbot.ai.brain_guide import FreeModelsGuide, load_guide
from krellbot.ai.http import HttpTransport, TransportError
from krellbot.ai.providers import PRESETS
from krellbot.ai.types import ProviderError

MODELS_URL = PRESETS["openrouter"].base_url + "/models"
MAX_MODELS = 10
WITH_PROVIDERS = 3

_TIMEOUT = 15.0
_MAX_ENTRIES = 5000
_MAX_ID = 256
_MAX_NAME = 200
_MAX_ENDPOINTS = 100
_MAX_PROVIDERS = 20
_MAX_CONTEXT = 100_000_000
_ROUTER_PREFIX = "openrouter/"
_REQUIRED_PARAMETERS = frozenset({"tools", "tool_choice"})
# author/slug:free and nothing else: no extra path segment, query, fragment or escape can reach a URL.
_FREE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*:free")

_UNREADABLE = ProviderError("provider_bad_response", "OpenRouter sent a model list Krellbot could not read.")


@dataclass(frozen=True)
class FreeModel:
    id: str
    display_name: str | None
    context_window: int
    # The companies serving the model, for the first three picks; None when not read or the read failed.
    providers: tuple[str, ...] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "context_window": self.context_window,
            "providers": None if self.providers is None else list(self.providers),
        }


@dataclass(frozen=True)
class FreeModelPick:
    """The picked models, best first; or ``error`` (a fixed code and message) when the list read failed."""

    models: list[FreeModel]
    error: ProviderError | None = None


def _clean_text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and len(value) <= limit and value.isprintable() else None


def _is_zero_price(value: Any) -> bool:
    """True only for an exact zero. Strings (OpenRouter's shape) and integers; never a float or a bool."""

    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return False
    try:
        price = Decimal(value)
    except (InvalidOperation, ValueError):
        return False
    return price.is_finite() and price == 0


def _context(item: dict) -> int | None:
    value = item.get("context_length")
    if type(value) is not int or not 0 < value <= _MAX_CONTEXT:
        return None
    return value


def _accepts_tools(item: dict) -> bool:
    params = item.get("supported_parameters")
    if not isinstance(params, list):
        return False
    return _REQUIRED_PARAMETERS <= {p for p in params if isinstance(p, str)}


def _is_free(item: dict) -> bool:
    pricing = item.get("pricing")
    if not isinstance(pricing, dict):
        return False
    return _is_zero_price(pricing.get("prompt")) and _is_zero_price(pricing.get("completion"))


def is_free_model_id(model_id: object) -> bool:
    """Syntax check only. Eligibility also requires verified pricing and tool support."""
    return (
        isinstance(model_id, str)
        and len(model_id) <= _MAX_ID
        and _FREE_ID.fullmatch(model_id) is not None
        and not model_id.lower().startswith(_ROUTER_PREFIX)
    )


def _candidate(item: Any, guide: FreeModelsGuide) -> FreeModel | None:
    if not isinstance(item, dict):
        return None
    model_id = item.get("id")
    if not is_free_model_id(model_id):
        return None
    if guide.avoids(model_id):
        return None
    context = _context(item)
    if context is None or context < guide.min_context:
        return None
    if not _is_free(item) or not _accepts_tools(item):
        return None
    return FreeModel(model_id, _clean_text(item.get("name"), _MAX_NAME), context)


def select_free_models(payload: Any, guide: FreeModelsGuide) -> list[FreeModel] | None:
    """Filter and order OpenRouter's model list, up to ``MAX_MODELS``. None when it is not a model list."""

    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return None
    found: dict[str, FreeModel] = {}
    for item in data[:_MAX_ENTRIES]:
        model = _candidate(item, guide)
        if model is not None and model.id not in found:
            found[model.id] = model
    ordered = sorted(found.values(), key=lambda m: (guide.prefer_rank(m.id), -m.context_window, m.id))
    return ordered[:MAX_MODELS]


def _endpoints_url(model_id: str) -> str:
    return f"{MODELS_URL}/{quote(model_id, safe='/:')}/endpoints"


def catalog_pause(exc: TransportError) -> ProviderError | None:
    """A catalog throttle applies to the setup attempt, never to just one model."""
    if exc.retry_after:
        return ProviderError("provider_retry_later", "OpenRouter asked for a pause. Wait before trying again.")
    if exc.status == 429:
        return ProviderError("provider_rate_limited", "OpenRouter is rate limiting requests.")
    return None


def serving_providers(model_id: str, transport: HttpTransport) -> tuple[str, ...] | None:
    """The companies serving a model, in OpenRouter's order and deduplicated. Propagate throttles."""

    try:
        payload = transport.get_json(_endpoints_url(model_id), {}, _TIMEOUT)
    except TransportError as exc:
        if catalog_pause(exc):
            raise
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    endpoints = data.get("endpoints") if isinstance(data, dict) else None
    if not isinstance(endpoints, list):
        return None
    names: list[str] = []
    for endpoint in endpoints[:_MAX_ENDPOINTS]:
        name = _clean_text(endpoint.get("provider_name"), _MAX_NAME) if isinstance(endpoint, dict) else None
        if name is not None and name not in names:
            names.append(name)
            if len(names) >= _MAX_PROVIDERS:
                break
    return tuple(names)


def _list_failure(exc: TransportError) -> ProviderError:
    # A keyless read: a 401 or 403 is a refusal, not a rejected credential.
    if pause := catalog_pause(exc):
        return pause
    if exc.status is None or exc.status >= 500:
        return ProviderError("provider_unavailable", "OpenRouter could not be reached.")
    return ProviderError("provider_bad_response", "OpenRouter refused the model list request.")


def pick_free_models(transport: HttpTransport, *, guide: FreeModelsGuide | None = None) -> FreeModelPick:
    """Read OpenRouter's list and pick the free models Krell can use. No key is sent. Never raises."""

    guide = guide or load_guide().free_models
    try:
        payload = transport.get_json(MODELS_URL, {}, _TIMEOUT)
    except TransportError as exc:
        return FreeModelPick([], _list_failure(exc))
    models = select_free_models(payload, guide)
    if models is None:
        return FreeModelPick([], _UNREADABLE)
    try:
        with_providers = [
            FreeModel(m.id, m.display_name, m.context_window, serving_providers(m.id, transport))
            for m in models[:WITH_PROVIDERS]
        ]
    except TransportError as exc:
        # Do not start sign-in even if an earlier candidate was usable.
        return FreeModelPick([], _list_failure(exc))
    return FreeModelPick(with_providers + models[WITH_PROVIDERS:])
