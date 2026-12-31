"""Execution-layer reservations: cash, restart blocks, action codes.

This module is the single owner of three things used by
``PaperService.arm`` and ``run.tick``:

1. **Cash reservation.** Each paper-armed pack reserves
   ``starting_cash * cap / 100`` cash from the paper account pool. The
   pool is the smallest ``starting_cash`` across all paper-armed packs.
   A new arm that would push the combined reservation above the pool is
   refused before any config byte changes — the second arm sees a typed
   ``over_reserved`` code and ``revision_after == revision_before``. The
   rule is enforced through ``PaperService.arm`` so the service remains
   the single application boundary; tick does not call this code.

2. **Restart block.** ``Outbox.dispatch`` returns ``"needs_reconcile"``
   when a paper order intent was committed but the send did not
   complete; ``audit_needs_reconcile`` records the row. ``tick`` must
   not submit a new entry on the same venue while a reconcile is
   outstanding. ``should_block_for_reconcile(home)`` is the gate; it is
   called from tick immediately before the entry block. Exits and the
   paid-expiry exit path stay unaffected — the existing ``blocked``
   flag check is untouched.

3. **Action codes.** Four distinct result codes — ``pause``,
   ``cancel_opening``, ``manage_exits``, ``flatten`` — for the
   lifecycle actions tick performs against an open or about-to-open
   position. ``flatten`` additionally has a refusal code
   (``flatten_not_owned``) for the case where the journal says the
   pack does not own the qty being sold; the journal is the source of
   truth, so venue balances for external holdings are never sold.

Money is ``Decimal`` throughout. No HTTP. No secret in any log line.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from krellbot import config as kb_config

# ---- Result codes ---------------------------------------------------------

# Typed refusal code used by PaperService.arm when the new arm would
# push the combined paper reservation above the account pool.
CODE_OVER_RESERVED = "over_reserved"

# Distinct action codes for the four lifecycle actions tick performs
# against a position. They are deliberately short strings with no
# overlap with the paper-command v1 codes ("armed", "disarmed", …).
CODE_PAUSE = "pause"
CODE_CANCEL_OPENING = "cancel_opening"
CODE_MANAGE_EXITS = "manage_exits"
CODE_FLATTEN = "flatten"

# Refusal code for flatten: the journal says the pack does not own the
# quantity being sold. The journal projection is authoritative for
# what this pack may exit; venue balances for external holdings stay
# untouched.
CODE_FLATTEN_NOT_OWNED = "flatten_not_owned"


# ---- Cash reservation -----------------------------------------------------


def paper_account_cash(home: Path, *, new_starting_cash: Decimal | None = None) -> Decimal:
    """Return the paper account's available cash pool.

    The pool is the largest ``starting_cash`` across paper-armed packs
    (the biggest deposit defines the account). When ``new_starting_cash``
    is supplied, it joins the max so a first arm on an empty home has
    its own deposit count toward the pool; a later arm may also raise
    the pool up to its deposit. With no paper packs and no proposed
    deposit, the pool is 0.
    """
    config = kb_config.load_config(home)
    candidates: list[Decimal] = [
        Decimal(str(a.starting_cash)) for a in config.armed if a.mode == "paper" and a.starting_cash is not None
    ]
    if new_starting_cash is not None:
        candidates.append(Decimal(str(new_starting_cash)))
    if not candidates:
        return Decimal(0)
    return max(candidates)


def reserved_cash(home: Path) -> Decimal:
    """Return the total cash reserved across all paper-armed packs.

    Each paper pack reserves ``starting_cash * cap / 100``. The value is
    a ``Decimal``; an empty ledger returns 0.
    """
    config = kb_config.load_config(home)
    total = Decimal(0)
    for a in config.armed:
        if a.mode == "paper" and a.starting_cash is not None:
            total += Decimal(str(a.starting_cash)) * Decimal(str(a.cap)) / Decimal(100)
    return total


def would_over_reserve(
    home: Path,
    *,
    new_starting_cash: Decimal,
    new_cap: Decimal,
) -> bool:
    """Return True if a new arm with these parameters would exceed the pool.

    ``PaperService.arm`` calls this before any byte change to the
    on-disk config. An unread run on the same market takes precedence
    as ``already_armed``. Otherwise True gives the typed ``over_reserved``
    refusal with ``revision_after == revision_before``.
    """
    # Value the pool and its commitments from the same snapshot. A run
    # omitted by the decoder cannot be counted as free paper cash.
    try:
        config = kb_config.load_config(home)
    except (OSError, ArithmeticError, ValueError, TypeError, RecursionError):
        return True
    return over_reserved_in(config, new_starting_cash=new_starting_cash, new_cap=new_cap)


def over_reserved_in(
    config: kb_config.Config,
    *,
    new_starting_cash: Decimal,
    new_cap: Decimal,
    replacing: kb_config.ArmedPack | None = None,
) -> bool:
    """Check one snapshot, omitting only the exact run being replaced by Apply."""
    try:
        if config.loaded is None or not isinstance(config.loaded.raw.get("armed", []), list):
            return True
        if any(not isinstance(row, dict) or row.get("mode") != "live" for row in config.unread):
            return True
        cash, cap = Decimal(str(new_starting_cash)), Decimal(str(new_cap))
        if not cash.is_finite() or not cap.is_finite() or cash < 0 or cap < 0:
            return True
        pool = cash
        reserved = Decimal(0)
        for arm in config.armed:
            if arm is replacing or arm.mode != "paper":
                continue
            if not arm.cap.is_finite() or arm.cap < 0:
                return True
            deposit = arm.starting_cash
            if deposit is None:
                # Like reserved_cash, count no deposit for a readable legacy run.
                continue
            if not deposit.is_finite() or deposit < 0:
                return True
            pool = max(pool, deposit)
            reserved += deposit * arm.cap / 100
        return reserved + cash * cap / 100 > pool
    except (OSError, ArithmeticError, ValueError, TypeError, RecursionError):
        return True


# ---- Restart block --------------------------------------------------------


def should_block_for_reconcile(home: Path) -> bool:
    """Return True if any intent anywhere is unresolved, or the store is unreadable.

    This is the home-wide view. The tick gates each arm with the scoped
    ``ObligationsView.blocks_entries(venue=..., mode=...)`` from
    :mod:`krellbot.execution.obligations`; both read the same durable
    interpretation: ``sent: false`` Outbox intents and ``needs_reconcile``
    markers without an ``intent_resolved`` row. Exits are never gated.
    """
    from krellbot.execution.obligations import read_obligations

    view = read_obligations(home)
    return not view.available or bool(view.unresolved)


# ---- Flatten ownership rule -----------------------------------------------


def _journal_owned_qty(home: Path, *, pack_id: str, venue: str, pair: str, mode: str) -> Decimal | None:
    """Return the attributable journal qty for one ownership identity.

    Returns ``None`` when journal history that may belong to the identity
    cannot be attributed: ownership is then unknown, not zero. The reconcile
    module owns the projection; it is imported locally to avoid a cycle.
    """
    from krellbot.run.reconcile import OwnershipIdentity, project_ownership

    projection = project_ownership(
        home,
        OwnershipIdentity(pack_id=pack_id, venue=venue, pair=pair, mode=mode),
    )
    return None if projection.ambiguous else projection.attributable_qty


def flatten_result(home: Path, *, pack_id: str, venue: str, pair: str, mode: str, qty: Decimal) -> str:
    """Return the typed result of a flatten of ``qty`` for one arm's identity.

    Returns ``CODE_FLATTEN`` when the journal projection of owned qty for
    ``(pack_id, venue, pair, mode)`` covers ``qty``. Returns
    ``CODE_FLATTEN_NOT_OWNED`` when it covers less, or when ambiguous history
    leaves ownership unknown — the venue's free balance for the base asset
    may be larger (external holdings or another venue's position) and must
    not be sold. ``qty`` of zero is treated as not-owned to make the test for
    "do not sell external inventory" explicit.
    """
    if qty <= Decimal(0):
        return CODE_FLATTEN_NOT_OWNED
    owned = _journal_owned_qty(home, pack_id=pack_id, venue=venue, pair=pair, mode=mode)
    if owned is not None and owned >= Decimal(str(qty)):
        return CODE_FLATTEN
    return CODE_FLATTEN_NOT_OWNED
