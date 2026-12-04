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

The first order, checked by the venue (M46.F10). After the permission and
balance reads, a venue-backed transport builds the exact first order the arm
would send, as ``run.tick`` builds it:

  * the strategy revision's pack and its market on the venue;
  * the venue's latest closed candles at the pack's timeframe;
  * the entry stop from the pack's stop rule (``pack.evaluate.stop_price``);
  * the size from the quote cash times the pack's cap, through
    ``run._fundable_entry_qty`` and the pair's minimums;
  * the entry coid ``run.coid_for`` names for that bar.

It then asks the venue to check that order without placing it. Kraken gets
the AddOrder form ``build_entry_with_stop_form`` builds, with
``validate=true``; Coinbase gets its Preview Order. The answer is in the
result's ``order_check``, in plain words: "Kraken accepts this order", or the
venue's reason, which makes the result ``order_refused``. When no order can be
built (no such revision, no market on the venue, no candles, no stop price, a
size under the minimum) or the venue does not answer, ``order_check`` says why
and the rest of the preflight stands. Neither check is an order send, so both
run while ``PAPER_ONLY_RELEASE`` is True; no order mutation is reachable.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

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
CODE_ORDER_REFUSED = "order_refused"

# ``OrderCheck.status``: the venue accepted the first order, refused it, or
# was not asked (``words`` says why).
ORDER_ACCEPTED = "accepted"
ORDER_REFUSED = "refused"
ORDER_NOT_CHECKED = "not_checked"

VENUE_NAMES = {"kraken": "Kraken", "coinbase": "Coinbase"}

MODE_SANDBOX = "sandbox"

SUPPORTED_PREFLIGHT_VENUES = frozenset({"kraken", "coinbase"})

# Workstation live arm (M20) is Kraken-only. Preflight may still probe
# coinbase for paper/readiness honesty, but Deploy live arm + confirm
# never offers a non-Kraken live path while PAPER_ONLY_RELEASE holds and
# until a later venue milestone expands WEB_LIVE_ARM_VENUES.
WEB_LIVE_ARM_PREFLIGHT_VENUE = "kraken"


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
class OrderCheck:
    """The venue's answer on the first order the arm would send.

    ``qty`` and ``stop`` are the order's size and stop as Krellbot built them,
    before the venue's own rounding; ``reasons`` are the venue's own refusal
    strings.
    """

    status: str
    words: str
    venue: str
    pair: str | None = None
    qty: str | None = None
    stop: str | None = None
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "words": self.words,
            "venue": self.venue,
            "pair": self.pair,
            "qty": self.qty,
            "stop": self.stop,
            "reasons": list(self.reasons),
        }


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
    order_check: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "code": self.code,
            "ok": self.ok,
            "message": self.message,
            "effect": self.effect,
        }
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
        if self.order_check is not None:
            out["order_check"] = self.order_check
        return out


def evaluate(
    *,
    account_id: str,
    revision_id: str | None,
    mode: str | None,
    transport: LiveTransport,
    stored_mode: str | None = None,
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
      6. A transport that can (``check_first_order``) asks the venue to
         check the first order for ``revision_id`` without placing it — a
         refusal is ``CODE_ORDER_REFUSED``.

    On success the helper returns balances, permissions and the order
    check. It never calls ``transport.send``.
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

    order_check: OrderCheck | None = None
    check_first_order = getattr(transport, "check_first_order", None)
    if callable(check_first_order):
        order_check = check_first_order(revision_id)
    if order_check is not None and order_check.status == ORDER_REFUSED:
        return PreflightResult(
            schema_version=SCHEMA_VERSION,
            code=CODE_ORDER_REFUSED,
            ok=False,
            message=order_check.words,
            effect="refused",
            account_id=account_id,
            revision_id=revision_id,
            stored_mode=stored_mode,
            balances=balances,
            permissions=perms.to_dict(),
            order_check=order_check.to_dict(),
        )

    return PreflightResult(
        schema_version=SCHEMA_VERSION,
        code=CODE_OK,
        ok=True,
        message="sandbox preflight ok",
        effect="unchanged",
        account_id=account_id,
        revision_id=revision_id,
        stored_mode=stored_mode,
        balances=balances,
        permissions=perms.to_dict(),
        order_check=order_check.to_dict() if order_check is not None else None,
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

    With ``home``, ``check_first_order`` builds the first order a revision's
    arm would send and asks the venue to check it: Kraken's
    ``validate_entry_with_stop`` (AddOrder with ``validate=true``) or
    Coinbase's ``preview_entry`` (Preview Order). Those are the only order
    calls it makes. ``candle_reader(venue, pair, timeframe)`` reads the
    closed candles; by default, the venue's public candles, as the tick's.
    """

    account: str
    _venue: Any
    home: Path | None = None
    candle_reader: Callable[[str, str, str], list] | None = None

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
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            raise PreflightUnreachableError("venue unreachable; cannot verify permissions") from None
        return PreflightPermissions(can_trade=bool(perms.can_trade), can_withdraw=bool(perms.can_withdraw))

    def balances(self) -> dict[str, Any]:
        try:
            truth = self._venue.snapshot()
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            raise PreflightUnreachableError("venue unreachable; cannot read balances") from None
        out: dict[str, Any] = {}
        for bal in getattr(truth, "balances", ()) or ():
            asset = getattr(bal, "asset", None)
            free = getattr(bal, "free", None)
            if not isinstance(asset, str) or not asset or free is None:
                continue
            out[asset] = format(free, "f")
        return out

    def check_first_order(self, revision_id: str) -> OrderCheck | None:
        """The venue's answer on the first order ``revision_id``'s arm would send."""
        if self.home is None:
            return None
        return _check_first_order(
            self.home,
            revision_id=revision_id,
            venue=self.account,
            venue_obj=self._venue,
            candle_reader=self.candle_reader or _public_candles,
        )


def _public_candles(venue: str, pair: str, timeframe: str) -> list:
    """The venue's latest closed candles, from the public fetch the live tick uses."""
    from krellbot.data import scheduled_venues
    from krellbot.data.spot_public import public_transport_for

    return list(scheduled_venues.fetch_public_candles(venue, pair, timeframe, public_transport_for(venue)) or [])


def _not_checked(venue: str, words: str, *, pair: str | None = None) -> OrderCheck:
    return OrderCheck(status=ORDER_NOT_CHECKED, words=f"No order was checked: {words}", venue=venue, pair=pair)


def _plain_reason(venue: str, reason: str) -> str:
    """A venue's refusal string in plain words: ``EOrder:Insufficient funds`` → ``Insufficient funds``."""
    text = reason.strip()
    if venue == "kraken" and ":" in text and text[:1] == "E":
        text = text.split(":", 1)[1].strip()
    if venue == "coinbase":
        text = text.removeprefix("PREVIEW_").replace("_", " ").strip().lower()
    return text[:1].upper() + text[1:] if text else reason


def _check_first_order(
    home: Path,
    *,
    revision_id: str,
    venue: str,
    venue_obj: Any,
    candle_reader: Callable[[str, str, str], list],
) -> OrderCheck:
    """Build the first order ``revision_id``'s arm would send on ``venue`` and ask the venue to check it.

    Each value comes from the code ``run.tick`` uses for a live entry, so the
    order is the one the arm would send on the latest closed bar. Nothing is
    placed: the only order call is the venue's check.
    """
    from krellbot import run as kb_run
    from krellbot.application.strategy import DraftNotRunnable, RevisionNotFound, StrategyDraftService
    from krellbot.pack import evaluate as kb_evaluate

    name = VENUE_NAMES.get(venue, venue)
    try:
        _path, pack = StrategyDraftService(home=home).pack_for_arm(revision_id)
    except (RevisionNotFound, DraftNotRunnable, OSError, ValueError):
        return _not_checked(venue, "Krellbot found no runnable strategy revision with this id.")
    markets = pack.get("markets") if isinstance(pack, dict) else None
    market = next((m for m in markets or [] if isinstance(m, dict) and m.get("venue") == venue), None)
    pair = str(market.get("pair") or "") if market is not None else ""
    if not pair:
        return _not_checked(venue, f"this strategy has no market on {name}.")
    timeframe = str(pack.get("timeframe") or "")
    try:
        candles = list(candle_reader(venue, pair, timeframe) or [])
    except Exception:  # noqa: BLE001 - any read failure is reported, never raised
        candles = []
    if not candles:
        return _not_checked(venue, f"Krellbot could not read {name}'s candles for {pair}.", pair=pair)
    stop = kb_evaluate.stop_price(pack, candles)
    if stop is None or stop <= 0:
        return _not_checked(venue, "the strategy's stop rule gives no price on the latest candles.", pair=pair)
    try:
        rules = venue_obj.rules(pair)
        cash = kb_run._cash_for(venue_obj, pair)
        cap = Decimal(str(pack["risk"]["max_account_pct"]))
    except (
        OSError,
        RuntimeError,
        ValueError,
        TypeError,
        KeyError,
        ArithmeticError,
    ):  # InstrumentMetadataError is a RuntimeError
        return _not_checked(venue, f"Krellbot could not read {name}'s trading rules or balance for {pair}.", pair=pair)
    close_price = Decimal(str(candles[-1].close))
    cash_for_cap = cash * cap / Decimal(100)
    qty = Decimal(0)
    if cash_for_cap >= rules.costmin and close_price > 0:
        qty = kb_run._fundable_entry_qty(
            cash_for_cap, close_price=close_price, rules=rules, fee_bps=kb_run._fee_bps_for_venue(venue)
        )
    if qty < rules.ordermin or qty * close_price < rules.costmin:
        return _not_checked(
            venue,
            f"at this balance and the strategy's cap, the first buy would be under {name}'s minimum, "
            "so the run would not buy.",
            pair=pair,
        )
    coid = kb_run.coid_for(
        pack_id=str(pack.get("id", "")),
        pack_version=str(pack.get("version", "")),
        venue=venue,
        pair=pair,
        bar_ts=int(candles[-1].ts_ms),
        intent="entry",
    )
    built = {"pair": pair, "qty": format(qty, "f"), "stop": format(stop, "f")}
    try:
        if venue == "kraken":
            accepted, reasons = venue_obj.validate_entry_with_stop(coid, qty, stop, pair=pair)
        elif venue == "coinbase":
            accepted, reasons = venue_obj.preview_entry(qty, pair=pair)
        else:
            return _not_checked(venue, f"Krellbot cannot ask {name} to check an order.", pair=pair)
    except ValueError as exc:
        # The adapters refuse before sending: a size under the pair's minimum
        # at the venue's own price, or a Kraken form without ``validate=true``.
        if "below" in str(exc):
            return _not_checked(
                venue, f"the first buy would be under {name}'s minimum, so the run would not buy.", pair=pair
            )
        return _not_checked(venue, f"Krellbot did not send the check to {name}.", pair=pair)
    except Exception:  # noqa: BLE001 - an unanswered check is reported, never raised
        return _not_checked(venue, f"Krellbot could not get an answer from {name}.", pair=pair)
    if accepted:
        return OrderCheck(status=ORDER_ACCEPTED, words=f"{name} accepts this order", venue=venue, **built)
    plain = "; ".join(_plain_reason(venue, reason) for reason in reasons) or "no reason given"
    return OrderCheck(
        status=ORDER_REFUSED,
        words=f"{name} refused this order: {plain}",
        venue=venue,
        reasons=tuple(reasons),
        **built,
    )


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
    home: Path | None = None,
    candle_reader: Callable[[str, str, str], list] | None = None,
) -> LiveTransport:
    """Build the production preflight transport for ``venue``.

    Uses stored credentials and an injectable HTTP transport (or the
    venue's real ``HttpTransport`` when none is provided). Never returns
    ``SandboxTransport``. Missing or unreadable keys yield a blocked
    transport that refuses on the permissions check. With ``home``, the
    transport also has the venue check the first order (``check_first_order``).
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
            home=home,
            min_interval_ms=0,
        )
        return VenueBackedPreflightTransport(account=venue, _venue=venue_obj, home=home, candle_reader=candle_reader)

    if venue == "coinbase":
        from krellbot.venues.coinbase import CoinbaseVenue, HttpTransport

        venue_obj = CoinbaseVenue(
            api_key,
            api_secret,
            http_transport or HttpTransport(),
        )
        return VenueBackedPreflightTransport(account=venue, _venue=venue_obj, home=home, candle_reader=candle_reader)

    return _BlockedPreflightTransport(
        account=venue,
        message=f"unsupported preflight venue {venue!r}",
    )
