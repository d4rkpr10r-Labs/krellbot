"""Classify OpenRouter refusals without exposing response text or identifiers."""

from __future__ import annotations

import json

from krellbot.ai.free_models import is_free_model_id
from krellbot.ai.http import TransportError, error_from_transport
from krellbot.ai.types import ProviderError


def from_http(model: str, exc: TransportError) -> ProviderError:
    try:
        body = json.loads(exc.body)
    except (ValueError, RecursionError):
        body = None
    error = body.get("error") if isinstance(body, dict) else None
    return classify(model, error, transport=exc)


def classify(model: str, error: object, *, transport: TransportError | None = None) -> ProviderError:
    """Prefer the HTTP status. A stream can carry the numeric code inside error."""
    data = error if isinstance(error, dict) else {}
    code = data.get("code")
    if transport is None:
        if type(code) is not int or not 400 <= code <= 599:
            return ProviderError("provider_bad_response", "OpenRouter reported an error. Try again later.")
        transport = TransportError(code)
    status = transport.status
    message = data.get("message")
    text = message.casefold() if isinstance(message, str) else ""
    if status == 429 and text.split(".", 1)[0].rstrip() == "rate limit exceeded: free-models-per-day":
        # The explicit daily bucket is stronger evidence than a model suffix
        # or a bare 429. Never call an arbitrary typed model free.
        if is_free_model_id(model):
            return ProviderError(
                "provider_free_limit", "OpenRouter reports a daily free request limit on this account. Try again later."
            )
        return error_from_transport(transport)
    if status in (403, 404) and text.startswith("no endpoints found matching your data policy"):
        return ProviderError(
            "provider_data_policy_refused",
            "OpenRouter could not serve this model under your privacy settings. Choose another model.",
        )
    if status in (400, 404) and (
        text.startswith(("no endpoints found for ", "unknown model:")) or text.endswith(" is not a valid model id")
    ):
        return ProviderError(
            "provider_model_unavailable",
            "OpenRouter could not find this model. Check the model ID or choose another model.",
        )
    if status in (429, 502, 503):
        meta = data.get("metadata")
        raw = meta.get("raw") if isinstance(meta, dict) else None
        headers = meta.get("headers") if isinstance(meta, dict) else None
        if transport.retry_after or (
            isinstance(headers, dict)
            and any(
                k.casefold() == "retry-after" or (k.casefold() == "x-ratelimit-remaining" and v in ("0", 0))
                for k, v in headers.items()
                if isinstance(k, str)
            )
        ):
            return ProviderError("provider_retry_later", "OpenRouter asked for a pause. Wait before trying again.")
        if status != 429:
            return ProviderError(
                "provider_upstream_busy", "OpenRouter could not get a response from a provider. Try again later."
            )
        if text.startswith("model temporarily rate-limited") or (
            text == "provider returned error"
            and isinstance(raw, str)
            and "temporarily rate-limited upstream" in raw.casefold()
        ):
            return ProviderError(
                "provider_model_busy", "The provider is temporarily limiting this model. Try again later."
            )
    return error_from_transport(transport)
