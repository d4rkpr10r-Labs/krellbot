"""Operator-owned user policy file under ``$KRELLBOT_HOME``.

The policy is a closed JSON schema the operator controls. MCP and the
workstation consult it before paper-arm, live, or key-export actions.
Hard product boundaries still apply: MCP never live-arms or reads keys,
and ``PAPER_ONLY_RELEASE`` still blocks live regardless of this file.

Missing file → safe defaults (allow paper-arm, allow live at the policy
layer, deny key export). Live remains blocked by ``PAPER_ONLY_RELEASE``
and the MCP hard refuse until the operator writes an explicit policy.
Malformed file → fail closed (deny all three). Writes go through
:func:`save_policy` and append a journal audit record. Enforce seams
call :func:`ensure_allowed`, which journals a refuse row with a reason
code when denied; :func:`check` stays silent for probes.

Schema "2" adds an ``agents`` object: the hard limits on what agents (Krell
and external MCP clients) may paper-arm or change (:class:`AgentLimits`).
Agents can only be more restricted than the human. A v1 file, or no file,
gets :data:`DEFAULT_AGENT_LIMITS`. A v2 file must carry exactly the
:data:`AGENT_LIMIT_KEYS` with their exact JSON types (Decimals as plain
decimal strings, ``None`` as null); anything else is malformed, which
denies all three actions and locks agents out (:data:`LOCKED_AGENT_LIMITS`).
:func:`save_policy` takes v1 or v2 payloads and always writes v2. The agent
tool core enforces the limits (:mod:`krellbot.agent.limits`).

An editor reads the policy with :func:`read_policy`, which also returns the
file's digest, and passes it back to :func:`save_policy` as
``expected_digest``. The save is then refused (:data:`CODE_POLICY_CHANGED`)
if the file changed since that read, so an editor showing an old read can
never write it back over a policy the operator changed since.

A save that names its read (``expected_digest``) writes only what the person
changed: a flag that read gave from the defaults, sent back unchanged, stays
unset. So the first save from Settings on a home with no file never writes an
explicit ``"allow_live": true`` (D17). A file that leaves any of the three
top-level flags (``allow_paper_arm``, ``allow_live``, ``allow_key_export``)
unset is written as schema "3": a v2 file in which those flags may be
absent, each then reading as its no-file default. Every other save, and every
save without a digest, writes schema "2" with every flag, as before.

Schema "3" is only a file format; save payloads and the API stay v1 or v2. A
v2 file must still set every flag: one that leaves a flag out is malformed
and fails closed, as it always did, so no file written before schema "3"
changes meaning. A build from before schema "3" reads a "3" file as
malformed and fails closed in the same way (all three actions denied, agents
locked out) until the policy is saved again from that build.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from krellbot.paths import atomic_write

SCHEMA_VERSION = "2"
POLICY_FILENAME = "user-policy.json"

_V1_VERSIONS: tuple[object, ...] = (1, "1")
_V2_VERSIONS: tuple[object, ...] = (2, "2")
# A v2 file that leaves top-level flags unset: written only by a save that
# kept a flag at its no-file default (D17), and accepted only from the file.
SPARSE_FILE_VERSION = "3"
_SPARSE_VERSIONS: tuple[object, ...] = (3, SPARSE_FILE_VERSION)
_V2_KEYS: frozenset[str] = frozenset({"schema_version", "allow_paper_arm", "allow_live", "allow_key_export", "agents"})
# The top-level flags a schema "3" file may leave unset (each then reads as
# its no-file default), and the keys it must always carry.
_FLAGS: tuple[str, ...] = ("allow_paper_arm", "allow_live", "allow_key_export")
_V2_REQUIRED_KEYS: frozenset[str] = _V2_KEYS - frozenset(_FLAGS)

ACTION_PAPER_ARM = "paper_arm"
ACTION_LIVE = "live"
ACTION_KEY_EXPORT = "key_export"

ACTIONS: tuple[str, ...] = (ACTION_PAPER_ARM, ACTION_LIVE, ACTION_KEY_EXPORT)

CODE_OK = "ok"
CODE_POLICY_DENIED = "user_policy_denied"
CODE_POLICY_INVALID = "user_policy_invalid"
CODE_POLICY_UPDATED = "user_policy_updated"
CODE_BAD_INPUT = "user_policy_bad_input"
CODE_POLICY_CHANGED = "user_policy_changed"

MESSAGE_DENY_PAPER_ARM = "user policy denies paper-arm"
MESSAGE_DENY_LIVE = "user policy denies live"
MESSAGE_DENY_KEY_EXPORT = "user policy denies key export"
MESSAGE_INVALID = "user policy file is invalid; fail closed"
MESSAGE_UPDATED = "user policy updated"
MESSAGE_CHANGED = "user policy changed since it was read; read it again before saving"

# The digest of a missing file, and of one that exists but cannot be read.
# Any other digest is the sha256 hex of the file's exact bytes.
DIGEST_ABSENT = "absent"
DIGEST_UNREADABLE = "unreadable"

_IS_WINDOWS = sys.platform == "win32"

_DENY_MESSAGES: dict[str, str] = {
    ACTION_PAPER_ARM: MESSAGE_DENY_PAPER_ARM,
    ACTION_LIVE: MESSAGE_DENY_LIVE,
    ACTION_KEY_EXPORT: MESSAGE_DENY_KEY_EXPORT,
}


def plain_decimal(value: Decimal) -> str:
    """A Decimal as a plain decimal string, with no exponent (``0.0000001``, ``10000.50``)."""
    return format(value, "f")


@dataclass(frozen=True)
class AgentLimits:
    """Hard limits the operator sets on every agent (schema "2" ``agents``).

    ``allowed_venues`` / ``allowed_pairs``: ``None`` allows every supported
    one, a tuple allows only those (an empty tuple allows none).
    ``max_paper_balance`` and ``max_risk_cap_pct`` bound an agent paper arm's
    starting cash and its pack's ``risk.max_account_pct``.
    ``require_daily_loss_limit`` makes agent arms carry a daily loss limit
    (M28.31). ``max_agent_arms`` bounds the agent arms running at once. The
    ``*_allow_pause_resume`` / ``*_allow_disarm`` flags gate the paper change
    tools per actor kind. The token budgets bound Krell's model usage.
    """

    allowed_venues: tuple[str, ...] | None
    allowed_pairs: tuple[str, ...] | None
    max_paper_balance: Decimal
    max_risk_cap_pct: Decimal
    require_daily_loss_limit: bool
    max_agent_arms: int
    krell_allow_pause_resume: bool
    krell_allow_disarm: bool
    mcp_allow_pause_resume: bool
    mcp_allow_disarm: bool
    token_budget_per_conversation: int
    token_budget_per_month: int

    def to_dict(self) -> dict[str, object]:
        """The on-disk form: Decimals as plain strings, ``None`` as null.

        Decimals are written with ``format(value, "f")``, never ``str``, so a
        value such as ``0.0000001`` is not written as ``1E-7``, which the
        loader would reject.
        """
        return {
            "allowed_venues": None if self.allowed_venues is None else list(self.allowed_venues),
            "allowed_pairs": None if self.allowed_pairs is None else list(self.allowed_pairs),
            "max_paper_balance": plain_decimal(self.max_paper_balance),
            "max_risk_cap_pct": plain_decimal(self.max_risk_cap_pct),
            "require_daily_loss_limit": self.require_daily_loss_limit,
            "max_agent_arms": self.max_agent_arms,
            "krell_allow_pause_resume": self.krell_allow_pause_resume,
            "krell_allow_disarm": self.krell_allow_disarm,
            "mcp_allow_pause_resume": self.mcp_allow_pause_resume,
            "mcp_allow_disarm": self.mcp_allow_disarm,
            "token_budget_per_conversation": self.token_budget_per_conversation,
            "token_budget_per_month": self.token_budget_per_month,
        }


AGENT_LIMIT_KEYS: tuple[str, ...] = tuple(field.name for field in dataclasses.fields(AgentLimits))

# The spec's defaults (M38 Global Constraints): every supported venue and
# pair, a 10000 paper balance, a 100% risk cap (paper money is pretend; owner decision 10), a daily loss limit required,
# three agent arms; Krell may pause, resume and disarm (with confirm),
# external MCP agents may not.
DEFAULT_AGENT_LIMITS = AgentLimits(
    allowed_venues=None,
    allowed_pairs=None,
    max_paper_balance=Decimal(10000),
    max_risk_cap_pct=Decimal(100),
    require_daily_loss_limit=True,
    max_agent_arms=3,
    krell_allow_pause_resume=True,
    krell_allow_disarm=True,
    mcp_allow_pause_resume=False,
    mcp_allow_disarm=False,
    token_budget_per_conversation=250_000,
    token_budget_per_month=2_500_000,
)

# Agents locked out: what a malformed policy file gives.
LOCKED_AGENT_LIMITS = AgentLimits(
    allowed_venues=(),
    allowed_pairs=(),
    max_paper_balance=Decimal(0),
    max_risk_cap_pct=Decimal(0),
    require_daily_loss_limit=True,
    max_agent_arms=0,
    krell_allow_pause_resume=False,
    krell_allow_disarm=False,
    mcp_allow_pause_resume=False,
    mcp_allow_disarm=False,
    token_budget_per_conversation=0,
    token_budget_per_month=0,
)


@dataclass(frozen=True)
class UserPolicy:
    """Closed operator policy snapshot."""

    schema_version: str
    allow_paper_arm: bool
    allow_live: bool
    allow_key_export: bool
    agents: AgentLimits = DEFAULT_AGENT_LIMITS

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "allow_paper_arm": self.allow_paper_arm,
            "allow_live": self.allow_live,
            "allow_key_export": self.allow_key_export,
            "agents": self.agents.to_dict(),
        }

    def allows(self, action: str) -> bool:
        if action == ACTION_PAPER_ARM:
            return self.allow_paper_arm
        if action == ACTION_LIVE:
            return self.allow_live
        if action == ACTION_KEY_EXPORT:
            return self.allow_key_export
        return False


# Safe defaults when the operator has not written a file yet.
# ``allow_live`` defaults True at this layer so release-policy / MCP hard
# gates remain the sole live blockers until the operator writes a file;
# a written ``allow_live: false`` is still enforced.
DEFAULT_POLICY = UserPolicy(
    schema_version=SCHEMA_VERSION,
    allow_paper_arm=True,
    allow_live=True,
    allow_key_export=False,
)

# Fail-closed snapshot when the on-disk file is present but unusable.
_INVALID_POLICY = UserPolicy(
    schema_version=SCHEMA_VERSION,
    allow_paper_arm=False,
    allow_live=False,
    allow_key_export=False,
    agents=LOCKED_AGENT_LIMITS,
)


@dataclass(frozen=True)
class PolicyDecision:
    """Outcome of a single policy check or save."""

    code: str
    ok: bool
    message: str
    action: str | None = None
    policy: UserPolicy | None = None
    # Set by a successful :func:`save_policy`: the digest of the bytes it wrote.
    digest: str | None = None

    def to_dict(self) -> dict[str, object]:
        body: dict[str, object] = {
            "schema_version": SCHEMA_VERSION,
            "code": self.code,
            "ok": self.ok,
            "message": self.message,
            "effect": "refused" if not self.ok else "unchanged",
        }
        if self.action is not None:
            body["action"] = self.action
        if self.policy is not None:
            body["policy"] = self.policy.to_dict()
        return body


def policy_path(home: Path) -> Path:
    """Return the path to the operator-owned user policy JSON."""
    return Path(home) / POLICY_FILENAME


def _parse_bool(raw: object) -> bool | None:
    if type(raw) is bool:
        return raw
    return None


class _Malformed(ValueError):
    """A v2 ``agents`` value that does not have its exact type."""


# A plain decimal: digits and an optional fraction; no sign, exponent or spaces.
_PLAIN_DECIMAL = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")


def _names(raw: object) -> tuple[str, ...] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(item, str) and item for item in raw):
        raise _Malformed
    return tuple(raw)


def _decimal(raw: object, *, at_most: Decimal | None = None) -> Decimal:
    if not isinstance(raw, str) or not _PLAIN_DECIMAL.fullmatch(raw):
        raise _Malformed
    value = Decimal(raw)
    if at_most is not None and value > at_most:
        raise _Malformed
    return value


def _flag(raw: object) -> bool:
    if type(raw) is not bool:
        raise _Malformed
    return raw


def _count(raw: object) -> int:
    if type(raw) is not int or raw < 0:
        raise _Malformed
    return raw


def _parse_agents(raw: object) -> AgentLimits | None:
    """Parse a v2 ``agents`` object: exactly :data:`AGENT_LIMIT_KEYS`, exact types."""
    if not isinstance(raw, dict) or set(raw) != set(AGENT_LIMIT_KEYS):
        return None
    try:
        return AgentLimits(
            allowed_venues=_names(raw["allowed_venues"]),
            allowed_pairs=_names(raw["allowed_pairs"]),
            max_paper_balance=_decimal(raw["max_paper_balance"]),
            max_risk_cap_pct=_decimal(raw["max_risk_cap_pct"], at_most=Decimal(100)),
            require_daily_loss_limit=_flag(raw["require_daily_loss_limit"]),
            max_agent_arms=_count(raw["max_agent_arms"]),
            krell_allow_pause_resume=_flag(raw["krell_allow_pause_resume"]),
            krell_allow_disarm=_flag(raw["krell_allow_disarm"]),
            mcp_allow_pause_resume=_flag(raw["mcp_allow_pause_resume"]),
            mcp_allow_disarm=_flag(raw["mcp_allow_disarm"]),
            token_budget_per_conversation=_count(raw["token_budget_per_conversation"]),
            token_budget_per_month=_count(raw["token_budget_per_month"]),
        )
    except _Malformed:
        return None


def _parse_payload(
    data: object,
    *,
    v1_agents: AgentLimits = DEFAULT_AGENT_LIMITS,
    from_file: bool = False,
) -> UserPolicy | None:
    """Parse a v1 or v2 payload; ``None`` when malformed.

    A v1 payload has no ``agents`` object and gets ``v1_agents``. A v2 payload
    has exactly the v2 top-level keys and a well-formed ``agents`` object.
    With ``from_file`` (the file being read, never a payload being saved), a
    schema "3" payload is accepted too: the v2 keys, of which any of
    :data:`_FLAGS` may be left out and then take their :data:`DEFAULT_POLICY`
    values.
    """
    if not isinstance(data, dict):
        return None
    version = data.get("schema_version")
    agents: AgentLimits | None
    defaults: dict[str, object] = {}
    if version in _V1_VERSIONS:
        if "agents" in data:
            return None
        agents = v1_agents
    elif version in _V2_VERSIONS:
        if set(data) != _V2_KEYS:
            return None
        agents = _parse_agents(data["agents"])
    elif from_file and version in _SPARSE_VERSIONS:
        if not _V2_REQUIRED_KEYS <= set(data) <= _V2_KEYS:
            return None
        defaults = {flag: getattr(DEFAULT_POLICY, flag) for flag in _FLAGS if flag not in data}
        agents = _parse_agents(data["agents"])
    else:
        return None
    paper = _parse_bool(data.get("allow_paper_arm", defaults.get("allow_paper_arm")))
    live = _parse_bool(data.get("allow_live", defaults.get("allow_live")))
    keys = _parse_bool(data.get("allow_key_export", defaults.get("allow_key_export")))
    if paper is None or live is None or keys is None or agents is None:
        return None
    return UserPolicy(
        schema_version=SCHEMA_VERSION,
        allow_paper_arm=paper,
        allow_live=live,
        allow_key_export=keys,
        agents=agents,
    )


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _encode(policy: UserPolicy, *, unset: frozenset[str] = frozenset()) -> bytes:
    """The exact bytes :func:`save_policy` writes for ``policy``.

    With ``unset`` flags, those are left out and the file is schema "3", so
    no reader that predates it can take the file for a complete v2 file.
    """
    payload = policy.to_dict()
    if unset:
        payload = {key: value for key, value in payload.items() if key not in unset}
        payload["schema_version"] = SPARSE_FILE_VERSION
    return (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


@dataclass(frozen=True)
class _LoadResult:
    policy: UserPolicy
    invalid: bool
    # The digest of the bytes ``policy`` was read from.
    digest: str = DIGEST_ABSENT
    # The flags the file does not set, so ``policy`` gives them their
    # defaults: every flag when there is no file, none when it is invalid.
    unset: frozenset[str] = frozenset()


def _load(home: Path) -> _LoadResult:
    path = policy_path(home)
    if not path.exists():
        return _LoadResult(DEFAULT_POLICY, False, unset=frozenset(_FLAGS))
    try:
        raw_bytes = path.read_bytes()
    except OSError:
        return _LoadResult(_INVALID_POLICY, True, DIGEST_UNREADABLE)
    digest = _digest(raw_bytes)
    try:
        raw = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _LoadResult(_INVALID_POLICY, True, digest)
    parsed = _parse_payload(raw, from_file=True)
    if parsed is None:
        return _LoadResult(_INVALID_POLICY, True, digest)
    unset = frozenset(flag for flag in _FLAGS if flag not in raw)
    return _LoadResult(parsed, False, digest, unset)


@dataclass(frozen=True)
class PolicyRead:
    """The policy as an editor reads it: one read of the file.

    ``policy`` is what the engine enforces (the fail-closed snapshot when
    ``invalid``). ``digest`` names the exact bytes it came from
    (:data:`DIGEST_ABSENT` for no file); pass it to :func:`save_policy` as
    ``expected_digest``.
    """

    policy: UserPolicy
    invalid: bool
    digest: str


def read_policy(home: Path) -> PolicyRead:
    """Read the policy once, with whether the file is invalid and its digest."""
    loaded = _load(home)
    return PolicyRead(loaded.policy, loaded.invalid, loaded.digest)


def load_policy(home: Path) -> UserPolicy:
    """Load the operator policy, or return defaults / fail-closed.

    Missing file → :data:`DEFAULT_POLICY`. Unreadable or malformed file →
    deny all three actions (fail closed).
    """
    return _load(home).policy


def check(home: Path, action: str) -> PolicyDecision:
    """Return whether ``action`` is allowed under the operator policy."""
    if action not in ACTIONS:
        return PolicyDecision(
            CODE_BAD_INPUT,
            False,
            f"unknown policy action: {action}",
            action=action,
        )
    loaded = _load(home)
    if loaded.invalid:
        return PolicyDecision(
            CODE_POLICY_INVALID,
            False,
            MESSAGE_INVALID,
            action=action,
            policy=loaded.policy,
        )
    if loaded.policy.allows(action):
        return PolicyDecision(
            CODE_OK,
            True,
            "allowed",
            action=action,
            policy=loaded.policy,
        )
    return PolicyDecision(
        CODE_POLICY_DENIED,
        False,
        _DENY_MESSAGES[action],
        action=action,
        policy=loaded.policy,
    )


def ensure_allowed(
    home: Path,
    action: str,
    *,
    clock: Any | None = None,
) -> PolicyDecision:
    """Enforce ``action`` and journal a refuse row when denied.

    Call this at seams that actually attempt the action (paper-arm, live
    arm, key export). Probes and agent ``policy_check`` should use
    :func:`check` so they do not flood the journal.
    """
    decision = check(home, action)
    if not decision.ok:
        now = int((clock or time.time)())
        _append_policy_refuse(
            home,
            ts=now,
            action=action,
            code=decision.code,
            message=decision.message,
        )
    return decision


def save_policy(
    home: Path,
    policy: UserPolicy | dict[str, Any],
    *,
    clock: Any | None = None,
    expected_digest: str | None = None,
) -> PolicyDecision:
    """Persist the operator policy (as schema "2", or "3" with flags unset) and audit the change.

    ``policy`` is a :class:`UserPolicy` or a v1 or v2 payload dict. A v1
    payload keeps the agent limits already on disk (the defaults when the
    file is missing or malformed), because a v1 writer knows nothing about
    them. No-op writes (byte-identical payload) still return ok but do not
    append a second audit row.

    With ``expected_digest``, the save writes only what the person changed:
    a flag the file does not set (so the read gave its default), sent back
    with that default, stays unset, and the file is then schema "3". The
    first save over no file therefore writes no ``allow_live`` (D17).
    Without a digest every flag is written, as schema "2".

    With ``expected_digest`` (from :func:`read_policy`), the save is refused
    with :data:`CODE_POLICY_CHANGED`, writing and journaling nothing, unless
    the file still has exactly the bytes that digest names. The file is
    checked when it is read here and again just before the write. There is
    no lock: a write by another process in between those last two steps
    is not detected.
    """
    home = Path(home)
    current = _load(home)
    if expected_digest is not None and current.digest != expected_digest:
        return PolicyDecision(CODE_POLICY_CHANGED, False, MESSAGE_CHANGED)
    if isinstance(policy, UserPolicy):
        parsed = dataclasses.replace(policy, schema_version=SCHEMA_VERSION)
    else:
        v1_agents = DEFAULT_AGENT_LIMITS if current.invalid else current.policy.agents
        parsed = _parse_payload(policy, v1_agents=v1_agents)
        if parsed is None:
            return PolicyDecision(CODE_BAD_INPUT, False, "invalid user policy payload")

    # Policy cannot loosen hard product invariants via this API — callers
    # may set allow_live / allow_key_export True for a future release, but
    # MCP / PAPER_ONLY_RELEASE still refuse those surfaces today.
    before = current.policy
    # When the file was missing, before is DEFAULT; still audit the write.
    path = policy_path(home)
    home.mkdir(parents=True, exist_ok=True)
    # The save names its read, so a flag that read gave from the defaults and
    # that comes back unchanged is not the person's change: it stays unset.
    keep_unset: frozenset[str] = frozenset()
    if expected_digest is not None:
        keep_unset = frozenset(flag for flag in current.unset if getattr(parsed, flag) == getattr(DEFAULT_POLICY, flag))
    encoded = _encode(parsed, unset=keep_unset)

    previous_bytes: bytes | None
    previous_digest = DIGEST_ABSENT
    if path.exists():
        try:
            previous_bytes = path.read_bytes()
            previous_digest = _digest(previous_bytes)
        except OSError:
            previous_bytes = None
            previous_digest = DIGEST_UNREADABLE
    else:
        previous_bytes = None

    if expected_digest is not None and previous_digest != expected_digest:
        return PolicyDecision(CODE_POLICY_CHANGED, False, MESSAGE_CHANGED)
    atomic_write(path, encoded, mode=0o600)

    changed = previous_bytes != encoded
    if changed:
        now = int((clock or time.time)())
        _append_policy_audit(
            home,
            ts=now,
            before=before.to_dict(),
            after=parsed.to_dict(),
        )

    return PolicyDecision(
        CODE_POLICY_UPDATED if changed else CODE_OK,
        True,
        MESSAGE_UPDATED if changed else "user policy unchanged",
        policy=parsed,
        digest=_digest(encoded),
    )


def _append_user_policy_record(home: Path, *, ts: int, detail: dict[str, object]) -> None:
    """Append a ``kind=user_policy`` journal row under ``home/journal``.

    Uses an explicit home (not process ``KRELLBOT_HOME``) so tests and
    multi-home callers audit the correct tree. Failures are swallowed so
    a read-only journal cannot block a successful policy write or refuse.
    """
    record = {
        "ts": int(ts),
        "kind": "user_policy",
        "venue": "-",
        "pack": "-",
        "bar_ts": 0,
        "detail": detail,
    }
    journal_dir = Path(home) / "journal"
    try:
        journal_dir.mkdir(parents=True, exist_ok=True)
        if not _IS_WINDOWS:
            os.chmod(journal_dir, 0o700)
        import datetime

        utc_ts = datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc)
        file_path = journal_dir / f"{utc_ts:%Y-%m}.jsonl"
        line = json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n"
        fd = os.open(str(file_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            with os.fdopen(fd, "a", encoding="utf-8", newline="\n", closefd=False) as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fd)
        finally:
            os.close(fd)
        if not _IS_WINDOWS:
            os.chmod(file_path, 0o600)
    except OSError:
        return


def _append_policy_audit(
    home: Path,
    *,
    ts: int,
    before: dict[str, object],
    after: dict[str, object],
) -> None:
    """Append a policy-change audit row under ``home/journal``."""
    _append_user_policy_record(
        home,
        ts=ts,
        detail={
            "event": "changed",
            "before": before,
            "after": after,
        },
    )


def _append_policy_refuse(
    home: Path,
    *,
    ts: int,
    action: str,
    code: str,
    message: str,
    actor: str | None = None,
) -> None:
    """Append a policy-refuse receipt under ``home/journal``.

    ``actor`` (an agent's actor label) is recorded when an agent limit refused.
    """
    detail: dict[str, object] = {
        "event": "refused",
        "reason": code,
        "code": code,
        "action": action,
        "message": message,
    }
    if actor is not None:
        detail["actor"] = actor
    _append_user_policy_record(home, ts=ts, detail=detail)


__all__ = [
    "ACTIONS",
    "ACTION_KEY_EXPORT",
    "ACTION_LIVE",
    "ACTION_PAPER_ARM",
    "AGENT_LIMIT_KEYS",
    "CODE_BAD_INPUT",
    "CODE_OK",
    "CODE_POLICY_CHANGED",
    "CODE_POLICY_DENIED",
    "CODE_POLICY_INVALID",
    "CODE_POLICY_UPDATED",
    "DEFAULT_AGENT_LIMITS",
    "DEFAULT_POLICY",
    "DIGEST_ABSENT",
    "DIGEST_UNREADABLE",
    "LOCKED_AGENT_LIMITS",
    "MESSAGE_CHANGED",
    "MESSAGE_DENY_KEY_EXPORT",
    "MESSAGE_DENY_LIVE",
    "MESSAGE_DENY_PAPER_ARM",
    "MESSAGE_INVALID",
    "MESSAGE_UPDATED",
    "POLICY_FILENAME",
    "SCHEMA_VERSION",
    "AgentLimits",
    "PolicyDecision",
    "PolicyRead",
    "UserPolicy",
    "check",
    "ensure_allowed",
    "load_policy",
    "plain_decimal",
    "policy_path",
    "read_policy",
    "save_policy",
]
