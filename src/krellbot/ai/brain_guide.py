"""Brain guide: which providers suit Krell, plain-words notes on model types, free-model picks
and local-model picks.

The data lives in ``brain_guide.json`` next to this file and ships as package data.
It may hold operating thresholds (a context floor, memory needs), but still no prices,
scores or performance claims. A model's own context size comes from the provider's
model listing.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from typing import Any

from krellbot.ai.providers import PRESETS

SPEEDS = ("fast", "medium", "slow")
COSTS = ("low", "medium", "high")
TIER_ORDER = ("best", "good", "depends")


class GuideError(ValueError):
    """The guide data is malformed. Raised at load so a bad edit fails loudly."""


@dataclass(frozen=True)
class Variant:
    id: str
    label: str
    strengths: str
    tradeoffs: str
    speed: str
    cost: str
    as_of: str
    source_url: str
    patterns: tuple[str, ...]
    _regex: re.Pattern[str] | None

    def matches(self, model_id: str) -> bool:
        return self._regex is not None and self._regex.search(model_id) is not None

    def view(self) -> dict[str, str]:
        return {
            "id": self.id,
            "label": self.label,
            "strengths": self.strengths,
            "tradeoffs": self.tradeoffs,
            "speed": self.speed,
            "cost": self.cost,
            "as_of": self.as_of,
            "source_url": self.source_url,
        }


@dataclass(frozen=True)
class FreeModelsGuide:
    """How Krellbot picks a free OpenRouter model: preferred id patterns, ids to avoid, a context floor."""

    prefer: tuple[str, ...]
    avoid: frozenset[str]  # exact ids, lower case
    min_context: int
    as_of: str
    source_url: str
    _prefer_regexes: tuple[re.Pattern[str], ...]

    def prefer_rank(self, model_id: str) -> int:
        """Index of the first ``prefer`` pattern the id matches, as variant patterns match; ``len(prefer)`` if none."""

        for rank, regex in enumerate(self._prefer_regexes):
            if regex.search(model_id) is not None:
                return rank
        return len(self._prefer_regexes)

    def avoids(self, model_id: str) -> bool:
        return model_id.lower() in self.avoid


@dataclass(frozen=True)
class LocalModel:
    """A model Krellbot may recommend for Ollama next to Krellbot.

    ``tag`` is the Ollama library tag, checked against ``source_url`` on
    ``as_of``. ``memory_gb`` is Krellbot's operating threshold for the
    computer's total memory, in GB of 1,000,000,000 bytes (a computer sold as
    16 GB reports a little less than 16 GiB and still counts); the source
    lists the model's size, not this threshold.
    """

    label: str
    tag: str
    memory_gb: int
    as_of: str
    source_url: str


@dataclass(frozen=True)
class LocalContextGuide:
    """Ollama's default context window and how to raise it (``env_var``), from ``source_url`` on ``as_of``.

    ``min_context`` is Krellbot's floor, the free models' floor.
    """

    default_context: int
    default_text: str
    min_context: int
    env_var: str
    how_to_raise: str
    as_of: str
    source_url: str


@dataclass(frozen=True)
class LocalModelsGuide:
    """Local models, smallest memory need first, and the context how-to."""

    models: tuple[LocalModel, ...]
    context: LocalContextGuide


@dataclass(frozen=True)
class Guide:
    raw: dict[str, Any]
    variants: tuple[Variant, ...]
    tier_by_provider: dict[str, str]
    free_models: FreeModelsGuide
    local_models: LocalModelsGuide


def _require_str(obj: Any, key: str, where: str) -> str:
    value = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise GuideError(f"{where}: '{key}' must be a non-empty string")
    return value


def _require_https(obj: Any, where: str) -> str:
    url = _require_str(obj, "source_url", where)
    if not url.startswith("https://"):
        raise GuideError(f"{where}: source_url must be https")
    return url


def _compile(patterns: tuple[str, ...]) -> re.Pattern[str] | None:
    if not patterns:
        return None
    # A token matches on its own: not glued to a letter or digit before it, nor to a letter after it.
    body = "|".join(re.escape(p) for p in patterns)
    return re.compile(rf"(?<![a-z0-9])(?:{body})(?![a-z])", re.IGNORECASE)


def _validate_free_models(section: Any) -> FreeModelsGuide:
    where = "free_models"
    if not isinstance(section, dict):
        raise GuideError(f"{where}: missing or not an object")
    prefer = section.get("prefer")
    if not isinstance(prefer, list) or not prefer or not all(isinstance(p, str) and p.strip() for p in prefer):
        raise GuideError(f"{where}: prefer must be a non-empty list of strings")
    avoid = section.get("avoid")
    if not isinstance(avoid, list):
        raise GuideError(f"{where}: avoid must be a list")
    avoided: set[str] = set()
    for entry in avoid:
        avoided.add(_require_str(entry, "id", f"{where} avoid").lower())
        _require_str(entry, "reason", f"{where} avoid")
    min_context = section.get("min_context")
    if type(min_context) is not int or min_context <= 0:
        raise GuideError(f"{where}: min_context must be a positive integer")
    patterns = tuple(prefer)
    return FreeModelsGuide(
        prefer=patterns,
        avoid=frozenset(avoided),
        min_context=min_context,
        as_of=_require_str(section, "as_of", where),
        source_url=_require_https(section, where),
        _prefer_regexes=tuple(r for r in (_compile((p,)) for p in patterns) if r is not None),
    )


# name:tag, optionally namespace/name:tag, with an explicit tag. These characters only: the tag is
# shown in an ``ollama pull`` command, so nothing in it can read as shell syntax.
_OLLAMA_TAG = re.compile(r"[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)?:[a-z0-9][a-z0-9._-]*")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_ENV_VAR = re.compile(r"[A-Z][A-Z0-9_]*")


def _require_positive_int(obj: dict, key: str, where: str) -> int:
    value = obj.get(key)
    if type(value) is not int or value <= 0:
        raise GuideError(f"{where}: {key} must be a positive integer")
    return value


def _require_date(obj: dict, key: str, where: str) -> str:
    value = _require_str(obj, key, where)
    if _DATE.fullmatch(value) is None:
        raise GuideError(f"{where}: {key} must be a YYYY-MM-DD date")
    return value


def _validate_local_models(section: Any) -> LocalModelsGuide:
    where = "local_models"
    if not isinstance(section, dict):
        raise GuideError(f"{where}: missing or not an object")
    entries = section.get("models")
    if not isinstance(entries, list) or not entries:
        raise GuideError(f"{where}: models must be a non-empty list")
    models: list[LocalModel] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise GuideError(f"{where}: each model must be an object")
        tag = _require_str(entry, "tag", f"{where} model")
        if _OLLAMA_TAG.fullmatch(tag) is None:
            raise GuideError(f"{where}: tag {tag!r} is not an Ollama name:tag")
        model = LocalModel(
            label=_require_str(entry, "label", f"{where} {tag}"),
            tag=tag,
            memory_gb=_require_positive_int(entry, "memory_gb", f"{where} {tag}"),
            as_of=_require_date(entry, "as_of", f"{where} {tag}"),
            source_url=_require_https(entry, f"{where} {tag}"),
        )
        if models and (model.memory_gb <= models[-1].memory_gb or any(m.tag == tag for m in models)):
            raise GuideError(f"{where}: models must be distinct and ordered by memory need, smallest first")
        models.append(model)

    context = section.get("context")
    if not isinstance(context, dict):
        raise GuideError(f"{where}: context missing or not an object")
    cwhere = f"{where} context"
    env_var = _require_str(context, "env_var", cwhere)
    if _ENV_VAR.fullmatch(env_var) is None:
        raise GuideError(f"{cwhere}: env_var must be an environment variable name")
    min_context = _require_positive_int(context, "min_context", cwhere)
    how_to_raise = _require_str(context, "how_to_raise", cwhere)
    if f"{env_var}={min_context}" not in how_to_raise:
        raise GuideError(f"{cwhere}: how_to_raise must show {env_var}={min_context}")
    return LocalModelsGuide(
        models=tuple(models),
        context=LocalContextGuide(
            default_context=_require_positive_int(context, "default_context", cwhere),
            default_text=_require_str(context, "default_text", cwhere),
            min_context=min_context,
            env_var=env_var,
            how_to_raise=how_to_raise,
            as_of=_require_date(context, "as_of", cwhere),
            source_url=_require_https(context, cwhere),
        ),
    )


def _validate(raw: Any) -> Guide:
    if not isinstance(raw, dict) or raw.get("schema_version") != 1:
        raise GuideError("unsupported schema_version")
    _require_str(raw, "as_of", "guide")
    criteria = raw.get("criteria")
    if not isinstance(criteria, list) or len(criteria) != 3:
        raise GuideError("guide: expected three criteria")
    for c in criteria:
        for key in ("id", "label", "text"):
            _require_str(c, key, "criteria")

    tiers = raw.get("tiers")
    if not isinstance(tiers, list) or tuple(t.get("id") for t in tiers if isinstance(t, dict)) != TIER_ORDER:
        raise GuideError(f"tiers must be exactly {list(TIER_ORDER)} in order")
    tier_by_provider: dict[str, str] = {}
    for tier in tiers:
        where = f"tier {tier['id']}"
        _require_str(tier, "label", where)
        _require_str(tier, "reason", where)
        for pid in tier.get("providers") or []:
            if pid not in PRESETS:
                raise GuideError(f"{where}: unknown preset id '{pid}'")
            if pid in tier_by_provider:
                raise GuideError(f"preset '{pid}' is in more than one tier")
            tier_by_provider[pid] = tier["id"]
    missing = set(PRESETS) - set(tier_by_provider)
    if missing:
        raise GuideError(f"presets missing from the tiers: {sorted(missing)}")

    providers = raw.get("providers")
    if not isinstance(providers, dict) or set(providers) != set(PRESETS):
        raise GuideError("providers must have exactly one entry per preset id")
    for pid, entry in providers.items():
        if not isinstance(entry, dict) or entry.get("tier") != tier_by_provider[pid]:
            raise GuideError(f"provider '{pid}': tier does not match the tiers list")
        _require_str(entry, "one_liner", f"provider {pid}")
        _require_https(entry, f"provider {pid}")

    variants: list[Variant] = []
    for v in raw.get("variants") or []:
        vid = _require_str(v, "id", "variant")
        where = f"variant {vid}"
        if v.get("speed") not in SPEEDS or v.get("cost") not in COSTS:
            raise GuideError(f"{where}: bad speed or cost")
        patterns = v.get("patterns")
        if not isinstance(patterns, list) or not all(isinstance(p, str) and p for p in patterns):
            raise GuideError(f"{where}: patterns must be a list of strings")
        variants.append(
            Variant(
                id=vid,
                label=_require_str(v, "label", where),
                strengths=_require_str(v, "strengths", where),
                tradeoffs=_require_str(v, "tradeoffs", where),
                speed=v["speed"],
                cost=v["cost"],
                as_of=_require_str(v, "as_of", where),
                source_url=_require_https(v, where),
                patterns=tuple(patterns),
                _regex=_compile(tuple(patterns)),
            )
        )
    if not variants or variants[-1].id != "balanced" or variants[-1].patterns:
        raise GuideError("the last variant must be the default 'balanced' class with no patterns")
    free_models = _validate_free_models(raw.get("free_models"))
    local_models = _validate_local_models(raw.get("local_models"))
    return Guide(
        raw=raw,
        variants=tuple(variants),
        tier_by_provider=tier_by_provider,
        free_models=free_models,
        local_models=local_models,
    )


@lru_cache(maxsize=1)
def load_guide() -> Guide:
    text = resources.files("krellbot.ai").joinpath("brain_guide.json").read_text(encoding="utf-8")
    return _validate(json.loads(text))


def tier_for(preset_id: str) -> str | None:
    """Tier id (``best``, ``good`` or ``depends``) for a preset, or None if unknown."""

    return load_guide().tier_by_provider.get(preset_id)


def classify(model_id: str) -> Variant:
    """First variant class whose patterns match the id; the default class otherwise."""

    guide = load_guide()
    for variant in guide.variants:
        if variant.matches(model_id):
            return variant
    return guide.variants[-1]


def guide_view() -> dict[str, Any]:
    """The guide as the API serves it."""

    return load_guide().raw
