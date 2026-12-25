"""Live preflight — sandbox-mode dry-run that never places an order.

The workstation runs ``live.preflight`` to confirm it can address a
candidate live deployment against an injectable venue transport seam
without ever sending a real order. The helper refuses *before* any
``transport.send`` call when the caller-provided ``account_id`` does
not match the transport's account, when ``revision_id`` is missing, or
when ``mode`` is not ``"sandbox"``. The wrong-mode refusal is typed as
``stored_mode_not_sandbox`` only when the stored deployment mode is
``live``; an omitted ``mode`` never overrides a stored live deployment
into sandbox.

On a successful sandbox path the helper checks trade-only permissions
and then reads balances. It never calls ``transport.send``. Production
wiring builds a venue-backed adapter over the injectable HTTP transport
(the same seam keys onboarding and web live-arm probes use). Tests
substitute either a spy ``LiveTransport`` or a fake venue HTTP transport
(``FakeKrakenTransport`` / ``FakeCoinbaseTransport``) under that adapter.

Contract:

  * ``evaluate(...)`` always returns a ``PreflightResult``; refusal
    codes never depend on order of input validation beyond what is
    documented below.
  * On any refusal ``transport.send`` is not called.
  * On success the result has ``ok=True`` and ``effect="unchanged"``;
    no state is mutated, no order is sent.
  * The stored-mode check is symmetric with ``stored_mode_not_paper``:
    a stored live deployment is preserved by any non-sandbox request.
"""

from __future__ import annotations

import http.client
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from krellbot.application.distribution_venues import QUALIFIED_LIVE_VENUES

SCHEMA_VERSION = "1"

# Stable refusal codes for the live-preflight closed set.
CODE_OK = "ok"
CODE_ACCOUNT_MISMATCH = "account_mismatch"
CODE_REVISION_ID_MISSING = "revision_id_missing"
CODE_MODE_NOT_SANDBOX = "mode_not_sandbox"
CODE_STORED_MODE_NOT_SANDBOX = "stored_mode_not_sandbox"
CODE_VENUE_UNREACHABLE = "venue_unreachable"
CODE_PREFLIGHT_BLOCKED = "preflight_blocked"
CODE_KEY_WITHDRAW_CAPABLE = "key_withdraw_capable"
CODE_KEY_UNKNOWN_PERMISSION = "key_unknown_permission"

MODE_SANDBOX = "sandbox"

SUPPORTED_PREFLIGHT_VENUES = frozenset({"kraken", "coinbase"})

# The venues whose preflight can lead to a workstation live arm: each
# qualified live venue, as ``live_gate.WEB_LIVE_ARM_VENUES`` takes them.
# Preflight itself never arms anything or sends an order.
WEB_LIVE_ARM_PREFLIGHT_VENUES = QUALIFIED_LIVE_VENUES


class PreflightTransportError(Exception):
    """Typed transport failure mapped to a preflight refusal code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PreflightUnreachableError(PreflightTransportError):
    def __init__(self, message: str = "venue unreachable") -> None:
        super().__init__(CODE_VENUE_UNREACHABLE, message)


class PreflightBlockedError(PreflightTransportError):
    def __init__(
        self,
        message: str = "preflight blocked",
        *,
        code: str = CODE_PREFLIGHT_BLOCKED,
    ) -> None:
        super().__init__(code, message)


@dataclass(frozen=True)
class PreflightPermissions:
    """Secret-free permission snapshot returned on a successful preflight."""

    can_trade: bool
    can_withdraw: bool

    def to_dict(self) -> dict[str, bool]:
        return {"can_trade": self.can_trade, "can_withdraw": self.can_withdraw}


class LiveTransport(Protocol):
    """The minimum surface the helper requires from any transport.

    ``send`` is the only call that could mutate venue state. The helper
    never invokes it; tests substitute a spy to assert the same.
    ``permissions`` and ``balances`` are read-only calls the helper
    makes on the sandbox success path.
    """

    account: str

    def send(self, *args: Any, **kwargs: Any) -> Any: ...

    def permissions(self) -> PreflightPermissions: ...

    def balances(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class PreflightResult:
    """Versioned preflight result.

    ``schema_version`` is the literal ``"1"``. ``effect`` is one of
    ``"unchanged"`` (success — preflight ran, no state mutation) or
    ``"refused"`` (one of the refusal codes fired). On success the
    ``balances`` and ``permissions`` fields carry the read-only status.
    """

    schema_version: str
    code: str
    ok: bool
    message: str
    effect: str
    account_id: str | None = None
    revision_id: str | None = None
    stored_mode: str | None = None
    balances: dict[str, Any] | None = None
    permissions: dict[str, bool] | None = None
    order_checked: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "code": self.code,
            "ok": self.ok,
            "message": self.message,
            "effect": self.effect,
        }
        if self.order_checked is not None:
            out["order_checked"] = self.order_checked
        if self.account_id is not None:
            out["account_id"] = self.account_id
        if self.revision_id is not None:
            out["revision_id"] = self.revision_id
        if self.stored_mode is not None:
            out["stored_mode"] = self.stored_mode
        if self.balances is not None:
            out["balances"] = self.balances
        if self.permissions is not None:
            out["permissions"] = self.permissions
        return out


def evaluate(
    *,
    account_id: str,
    revision_id: str | None,
    mode: str | None,
    transport: LiveTransport,
    stored_mode: str | None = None,
    read_pack: Callable[[str], dict | None] | None = None,
    read_bars: Callable | None = None,
) -> PreflightResult:
    """Run a sandbox-only live preflight against ``transport``.

    Validation order is fixed so codes are stable for callers:

      1. ``revision_id`` present and non-empty — else
         ``CODE_REVISION_ID_MISSING``.
      2. ``account_id == transport.account`` — else
         ``CODE_ACCOUNT_MISMATCH``.
      3. ``mode == "sandbox"`` — else, when ``stored_mode == "live"``,
         ``CODE_STORED_MODE_NOT_SANDBOX``; otherwise
         ``CODE_MODE_NOT_SANDBOX``.
      4. ``transport.permissions()`` must be trade-only — else
         ``CODE_KEY_WITHDRAW_CAPABLE``, ``CODE_KEY_UNKNOWN_PERMISSION``,
         ``CODE_PREFLIGHT_BLOCKED``, or ``CODE_VENUE_UNREACHABLE``.
      5. ``transport.balances()`` — else ``CODE_VENUE_UNREACHABLE``.

    On success the helper returns balances and permissions. It never
    calls ``transport.send``.
    """

    if not revision_id:
        return PreflightResult(
            schema_version=SCHEMA_VERSION,
            code=CODE_REVISION_ID_MISSING,
            ok=False,
            message="revision_id is required",
            effect="refused",
            account_id=account_id,
            revision_id=revision_id,
            stored_mode=stored_mode,
        )

    if account_id != transport.account:
        return PreflightResult(
            schema_version=SCHEMA_VERSION,
            code=CODE_ACCOUNT_MISMATCH,
            ok=False,
            message=f"account_id {account_id!r} does not match transport.account {transport.account!r}",
            effect="refused",
            account_id=account_id,
            revision_id=revision_id,
            stored_mode=stored_mode,
        )

    if mode != MODE_SANDBOX:
        if stored_mode == "live":
            return PreflightResult(
                schema_version=SCHEMA_VERSION,
                code=CODE_STORED_MODE_NOT_SANDBOX,
                ok=False,
                message="stored deployment is live; live.preflight requires mode=sandbox",
                effect="refused",
                account_id=account_id,
                revision_id=revision_id,
                stored_mode=stored_mode,
            )
        return PreflightResult(
            schema_version=SCHEMA_VERSION,
            code=CODE_MODE_NOT_SANDBOX,
            ok=False,
            message=f"mode {mode!r} is not sandbox",
            effect="refused",
            account_id=account_id,
            revision_id=revision_id,
            stored_mode=stored_mode,
        )

    try:
        perms = transport.permissions()
    except PreflightTransportError as exc:
        return PreflightResult(
            schema_version=SCHEMA_VERSION,
            code=exc.code,
            ok=False,
            message=exc.message,
            effect="refused",
            account_id=account_id,
            revision_id=revision_id,
            stored_mode=stored_mode,
        )

    if perms.can_withdraw:
        return PreflightResult(
            schema_version=SCHEMA_VERSION,
            code=CODE_KEY_WITHDRAW_CAPABLE,
            ok=False,
            message="key has withdraw rights; live preflight refused",
            effect="refused",
            account_id=account_id,
            revision_id=revision_id,
            stored_mode=stored_mode,
            permissions=perms.to_dict(),
        )
    if not perms.can_trade:
        return PreflightResult(
            schema_version=SCHEMA_VERSION,
            code=CODE_PREFLIGHT_BLOCKED,
            ok=False,
            message="key is not trade-only; live preflight refused",
            effect="refused",
            account_id=account_id,
            revision_id=revision_id,
            stored_mode=stored_mode,
            permissions=perms.to_dict(),
        )

    try:
        balances = transport.balances()
    except PreflightTransportError as exc:
        return PreflightResult(
            schema_version=SCHEMA_VERSION,
            code=exc.code,
            ok=False,
            message=exc.message,
            effect="refused",
            account_id=account_id,
            revision_id=revision_id,
            stored_mode=stored_mode,
            permissions=perms.to_dict(),
        )

    order_checked = None
    message = "sandbox preflight ok"
    if read_pack is not None and isinstance(transport, VenueBackedPreflightTransport):
        try:
            pack = read_pack(revision_id)
            order_checked = pack is not None
            if pack is None:
                message = "Account checks passed. Order not checked. Select a runnable strategy revision."
            else:
                message = transport.check_entry(pack, balances, read_bars)
        except (
            PreflightTransportError,
            http.client.HTTPException,
            IndexError,
            AttributeError,
            ArithmeticError,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
        ) as exc:
            return PreflightResult(
                schema_version=SCHEMA_VERSION,
                code=CODE_PREFLIGHT_BLOCKED,
                ok=False,
                message=exc.message
                if isinstance(exc, PreflightBlockedError)
                else "The exchange could not confirm this order. No order was placed.",
                effect="refused",
                account_id=account_id,
                revision_id=revision_id,
                stored_mode=stored_mode,
                permissions=perms.to_dict(),
                balances=balances,
            )

    return PreflightResult(
        schema_version=SCHEMA_VERSION,
        code=CODE_OK,
        ok=True,
        message=message,
        order_checked=order_checked,
        effect="unchanged",
        account_id=account_id,
        revision_id=revision_id,
        stored_mode=stored_mode,
        balances=balances,
        permissions=perms.to_dict(),
    )


@dataclass(frozen=True)
class SandboxTransport:
    """Legacy stub transport. Not used as the production default.

    Kept for unit spies that still want a deterministic in-memory
    balances map. Production wiring uses
    ``build_venue_preflight_transport`` instead.
    """

    account: str
    _balances: dict[str, Any] = field(default_factory=lambda: {"USD": 0.0})
    _can_trade: bool = True
    _can_withdraw: bool = False

    def send(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - never called from preflight
        raise RuntimeError("SandboxTransport.send is never invoked by live.preflight")

    def permissions(self) -> PreflightPermissions:
        return PreflightPermissions(can_trade=self._can_trade, can_withdraw=self._can_withdraw)

    def balances(self) -> dict[str, Any]:
        return dict(self._balances)


@dataclass
class VenueBackedPreflightTransport:
    """Read-only preflight adapter over a live venue client.

    ``account`` is the venue id (e.g. ``"kraken"``). ``send`` is never
    called by ``evaluate``; calling it raises. Permissions and balances
    are read through the venue's ``check_key`` / ``snapshot`` surface,
    which itself uses the injectable HTTP transport.
    """

    account: str
    _venue: Any

    def check_entry(self, pack: dict, balances: dict, read_bars: Callable | None) -> str:
        """Use the tick's first-entry sizing and stop rule, without arming or sending."""
        from krellbot import run
        from krellbot.pack.evaluate import stop_price
        from krellbot.venues.base import VenueRejectedError
        from krellbot.venues.coinbase import CoinbaseVenue
        from krellbot.venues.kraken import KrakenVenue, balance_assets

        terms = run.arm_terms_from_pack(pack, venue=self.account, mode="live")
        if isinstance(terms, int) or read_bars is None:
            raise PreflightBlockedError("This strategy cannot run on the selected exchange.")
        pair = terms.pair
        bars = list(read_bars(self.account, pair, pack["timeframe"]))
        stop = stop_price(pack, bars)
        if stop is None or stop <= 0:
            raise PreflightBlockedError("There are not enough closed bars to price the protective stop.")
        close = Decimal(str(bars[-1].close))
        if not close.is_finite() or close <= stop:
            raise PreflightBlockedError("The protective stop must be below the last close.")
        funds = {asset: Decimal(str(amount)) for asset, amount in balances.items()}
        base, quote = run._base_quote(pair)
        if isinstance(self._venue, KrakenVenue):
            _, quote = balance_assets(pair, (base, quote), funds)
        cash = funds.get(quote, Decimal(0))
        if not cash.is_finite() or cash <= 0:
            raise PreflightBlockedError("No available quote balance for this order.")
        rules = self._venue.rules(pair)
        qty = run._fundable_entry_qty(
            cash * terms.cap / 100, close_price=close, rules=rules, fee_bps=run._fee_bps_for_venue(self.account)
        )
        if qty <= 0 or qty < rules.ordermin or qty * close < rules.costmin:
            raise PreflightBlockedError("The first buy is below the exchange minimum.")
        if isinstance(self._venue, KrakenVenue):
            client = run.coid_for(
                pack_id=terms.pack_id,
                pack_version=terms.pack_version,
                venue=self.account,
                pair=pair,
                bar_ts=int(bars[-1].ts_ms),
                intent="entry",
            )
            try:
                reply = self._venue.validate_entry_with_stop(client, qty, stop, pair=pair)
            except VenueRejectedError as exc:
                reasons = {
                    "insufficient_funds": "Kraken reports there is not enough available cash for this buy.",
                    "order_minimum_not_met": "The buy is below Kraken’s order minimum.",
                    "invalid_nonce": "Kraken rejected the request number. Check the computer clock.",
                }
                raise PreflightBlockedError(reasons.get(exc.code, "Kraken refused the order check.")) from None
            result = reply.get("result") if isinstance(reply, dict) and reply.get("error") == [] else None
            description = result.get("descr") if isinstance(result, dict) and not result.get("txid") else None
            order = description.get("order") if isinstance(description, dict) else None
            if not isinstance(order, str) or not order.strip():
                raise PreflightBlockedError("Kraken did not confirm the order check.")
            return "Kraken accepts this order at the current size, including its stop. No order was placed."
        if isinstance(self._venue, CoinbaseVenue):
            reply = self._venue.preview_entry(qty, pair=pair, rules=rules)
            if isinstance(reply, dict) and reply.get("errs") == ["PREVIEW_INSUFFICIENT_FUND"]:
                raise PreflightBlockedError("Coinbase reports there is not enough available cash for this buy.")
            preview = reply.get("preview_id") if isinstance(reply, dict) else None
            if not isinstance(preview, str) or not preview.strip() or reply.get("errs") != []:
                raise PreflightBlockedError("Coinbase did not confirm the buy preview.")
            return "Coinbase accepts this order at the current size. Only the buy was checked. The stop depends on the fill. No order was placed."
        raise PreflightBlockedError("This exchange has no order preview.")

    def send(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("VenueBackedPreflightTransport.send is never invoked by live.preflight")

    def permissions(self) -> PreflightPermissions:
        from krellbot.venues.base import (
            KeyUnknownPermissionError,
            WithdrawCapableError,
        )

        try:
            perms = self._venue.check_key()
        except KeyUnknownPermissionError:
            raise PreflightBlockedError(
                "key grants unrecognized permission; live preflight refused",
                code=CODE_KEY_UNKNOWN_PERMISSION,
            ) from None
        except WithdrawCapableError as exc:
            # Bare withdraw confirmation vs other typed refusals
            # (trade-off / invalid / malformed). Withdraw gets its own
            # code so Deploy/Operations can show an honest typed error.
            if type(exc) is WithdrawCapableError:
                raise PreflightBlockedError(
                    "key has withdraw rights; live preflight refused",
                    code=CODE_KEY_WITHDRAW_CAPABLE,
                ) from None
            raise PreflightBlockedError("key permissions refuse live preflight") from None
        except (http.client.HTTPException, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            raise PreflightUnreachableError("venue unreachable; cannot verify permissions") from None
        return PreflightPermissions(can_trade=bool(perms.can_trade), can_withdraw=bool(perms.can_withdraw))

    def balances(self) -> dict[str, Any]:
        try:
            truth = self._venue.snapshot()
        except (http.client.HTTPException, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            raise PreflightUnreachableError("venue unreachable; cannot read balances") from None
        out: dict[str, Any] = {}
        for bal in getattr(truth, "balances", ()) or ():
            asset = getattr(bal, "asset", None)
            free = getattr(bal, "free", None)
            if not isinstance(asset, str) or not asset or free is None:
                continue
            out[asset] = format(free, "f")
        return out


@dataclass
class _BlockedPreflightTransport:
    """Transport that refuses permissions when no usable key is present."""

    account: str
    message: str = "no key stored for venue"

    def send(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("_BlockedPreflightTransport.send is never invoked by live.preflight")

    def permissions(self) -> PreflightPermissions:
        raise PreflightBlockedError(self.message)

    def balances(self) -> dict[str, Any]:
        raise PreflightUnreachableError("venue unreachable; cannot read balances")


def build_venue_preflight_transport(
    *,
    venue: str,
    http_transport: Any | None = None,
) -> LiveTransport:
    """Build the production preflight transport for ``venue``.

    Uses stored credentials and an injectable HTTP transport (or the
    venue's real ``HttpTransport`` when none is provided). Never returns
    ``SandboxTransport``. Missing or unreadable keys yield a blocked
    transport that refuses on the permissions check.
    """
    if venue not in SUPPORTED_PREFLIGHT_VENUES:
        return _BlockedPreflightTransport(
            account=venue,
            message=f"unsupported preflight venue {venue!r}",
        )

    from krellbot import secrets as kb_secrets

    try:
        api_key, api_secret = kb_secrets.get(venue)
    except (FileNotFoundError, ValueError, PermissionError):
        return _BlockedPreflightTransport(account=venue, message="no key stored for venue")

    if venue == "kraken":
        from krellbot.venues.kraken import HttpTransport, KrakenVenue

        venue_obj = KrakenVenue(
            api_key,
            api_secret,
            http_transport or HttpTransport(),
            min_interval_ms=0,
        )
        return VenueBackedPreflightTransport(account=venue, _venue=venue_obj)

    if venue == "coinbase":
        from krellbot.venues.coinbase import CoinbaseVenue, HttpTransport

        venue_obj = CoinbaseVenue(
            api_key,
            api_secret,
            http_transport or HttpTransport(),
        )
        return VenueBackedPreflightTransport(account=venue, _venue=venue_obj)

    return _BlockedPreflightTransport(
        account=venue,
        message=f"unsupported preflight venue {venue!r}",
    )
