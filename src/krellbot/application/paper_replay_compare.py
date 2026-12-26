"""Why a paper run differed from its backtest, bar by bar (M31.8). Read-only.

``project_replay_compare(home, venue=, pair=)`` takes the paper run armed on
one market and replays the bars its paper ticks evaluated since it was armed,
then lines each bar up with the run's journal tick and names what happened:

  * ``match``: paper and the backtest made the same decision. When both
    traded, the paper fill price is set beside the backtest's modelled fill
    price, as exact Decimal strings. An entry both held under the same rule
    (one of the pack's four protection locks, or no entry on a stop's bar)
    is a match too, and keeps paper's gate.
  * ``signal_gated``: both read a signal the other side acted on, and a gate
    held one side. On paper the gate is what the tick journaled (the kill
    switch, ``entries_paused``, the license gate, the daily loss limit, an
    ``intent_refused`` or ``metadata_refusal`` code, ``entry_skipped``, or a
    held exit); in the backtest it is its own rule of no entry on a stop bar,
    or the pack's entry protections.
  * ``signal_without_fill``: one side acted on the signal but no fill came of
    it (paper sent an entry the wallet did not fill, an exit sold nothing, or
    the backtest could not fund its entry).
  * ``bar_missing``: only one side has the bar, named by ``side``.
  * ``decision_differs``: the two read different signals, or held different
    positions coming into the bar; both decisions are shown.
  * ``unknown``: the journal cannot tell, and ``reason`` says why. The tick
    may predate recorded reconciliation holds and price references.
    A flat entry signal with nothing sent and no gate journaled is unknown.

The comparison starts where paper started. Its first bar is the first bar
the paper run was due to evaluate: the bar forming when it was armed, which
the first scheduled tick after the arm evaluates once it closes, or the run's
first evaluated bar when that is earlier (a tick at the arm itself, or a
replay of past candles). A bar after it that no tick evaluated reads
``bar_missing`` on the paper side.

A tick belongs to the run only when no verified evidence names another run
of it (``paper_tick_evidence.owner``): a strategy stopped and started again
in one second shares the second, so an earlier run's tick can follow the arm.
A bar whose tick could be another run's, and that no evidence ties to this
run, reads ``unknown`` with ``run_identity_unknown`` (ADR 1127). A paged
answer names its run as ``comparison.run_sha256``.

The replay is not a new engine. It runs the armed record's exact pack bytes
(checked against the sha256 the arm recorded, then checked as research checks
a pack: lint, market, timeframe, the strategy's locked holdout) through the
research backtest engine's own per-bar seam, as the shared-capital engine
drives it: ``Backtester.prepare_targets`` evaluates every bar with the pack
evaluator, then ``Backtester.step_bar`` steps each bar against a ``Ledger``.
Up to ``REPLAY_HISTORY_BARS`` bars before the first compared bar are
evaluated for indicator history but never traded, so the replay comes to that
bar flat with exactly the run's starting cash, as the paper run came to its
arm. From there it is ``Backtester.run`` bar for bar, at the paper venue's
own fee and slippage, one bar past the last evaluated bar to model its fill.

A dataset is a version of this market in the content-addressed dataset store
(a cache import, or a fetch that stores there), or a user CSV in
``datasets.json`` whose digest a stored research run of this market recorded
in its M29.2 coverage manifest (a user CSV names no market of its own). One
that misses the first or the last compared bar does not cover the run, and
the answer is ``no_covering_dataset``, never a partial replay. A paged read of
such a run still lists the blocks paper's own ticks recorded
(``journal_refusals``, ``_journal_refusals``), compared with nothing, unless the
strategy's locked holdout covers one of its bars or cannot be read; then
``journal_withheld`` says which of the two (ADR 1128). The M29.1
research run of these pack bytes on this market is linked by its run id,
preferring one on the same dataset.

Only Kraken and Coinbase arms are replayed (the venues research and the
scheduled public candle fetch both cover); any other arm reads 'venue not
supported for replay'. ``MODEL_DIFFERENCES`` lists, from the code, every way
the paper venue's model differs from the backtest fill model.

A recurring-buy plan (spot execution plan 1.1 with a budget schedule, the
only execution plan a paper arm runs) is never replayed: the single-entry
replay cannot model its installments, and replaying the pack without them
would compare another strategy. On any venue it reads ``scheduled_plan``,
and a paged read adds ``scheduled``, the arm's own schedule receipts bar by
bar (``scheduled_decisions.project``). A stop or bar-timing variant
(``variant``) still refuses it as research does.

Nothing is written: the config, journal, wallet, ``ops.sqlite``, datasets
and research results are only read (files with plain reads; no SQLite store
is opened). A live arm is never read: a market whose arm is live answers as
one with no paper run. Everything here is paper evidence or a backtest
replay, labelled so, and never live results or market performance.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import stat
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

from krellbot import __version__ as ENGINE_VERSION
from krellbot import config as kb_config
from krellbot import journal as kb_journal
from krellbot.api.jobs import DATASET_CATALOG_FILENAME, JOB_STATE_SUCCEEDED
from krellbot.application.comparison_attribution import attribute
from krellbot.application.comparison_history import HistoryReader, attach_history
from krellbot.application.comparison_markers import attach_markers
from krellbot.application.comparison_refusals import UNKNOWN, RefusalQuery, list_refusals, unreadable_since
from krellbot.application.paper import _PAPER_TAKER_BPS, _read_paper_wallet, _tick_mode, _wallet_decimal
from krellbot.application.research import (
    SOURCE_KIND_USER_CSV,
    _window_dropped_rows,
    coverage_manifest,
    holdout_lock_key,
)
from krellbot.backtest.engine import MAX_MONEY, Backtester, LoopState, NumericRangeExceeded
from krellbot.backtest.ledger import Ledger
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.data import TF_MS
from krellbot.data.cache import dataset_version_path, parse_csv_with_counts, sha256_bytes
from krellbot.pack import lint as kb_pack_lint
from krellbot.pack.model import Candle
from krellbot.pack.spot_plan import recurring_plan
from krellbot.research.holdout_locks import (
    HoldoutLockRefusal,
    HoldoutLocksUnreadable,
    check_holdout_lock,
    holdout_locks_path,
)

# Read-only imports from risk paths: the coid the tick gives an intent, its journaled codes,
# the digest it records for the protection rules it checked, and the paper venue's slippage.
from krellbot.run import OWNERSHIP_AMBIGUOUS, coid_for
from krellbot.run.daily_loss import CODE_DAILY_LOSS_LIMIT, CODE_LOSS_LIMIT_UNAVAILABLE
from krellbot.run.protections import protection_ref
from krellbot.storage import paper_tick_evidence
from krellbot.strategy_ir.v1 import strip_editor
from krellbot.venues.paper import SLIPPAGE_BPS

SCHEMA_VERSION = "1"
MODE = "paper"
BASIS = "paper evidence and backtest"
LABEL = (
    "Paper evidence beside a backtest replay of the same bars, both simulated on this machine: "
    "not live results and not market performance."
)

# The venues research and the scheduled public candle fetch both cover.
REPLAY_VENUES = frozenset({"kraken", "coinbase"})
# Bars of indicator history the replay evaluates, never trades, before the first
# compared bar: Kraken's public OHLC page, the most a paper tick's reader returns.
REPLAY_HISTORY_BARS = 720
# The paper venue's own costs: its taker fee per venue and its slippage, unscaled.
REPLAY_SLIPPAGE_MULT = 1.0
# Research's starting cash when a request names none; only an arm with no recorded balance uses it.
DEFAULT_STARTING_CASH = Decimal(10000)
# Maximum rows on any page. The legacy view lists the newest bars.
BARS_LISTED_MAX = 1000

STATUS_COMPARED = "compared"
STATUS_UNAVAILABLE = "unavailable"

CLASS_MATCH = "match"
CLASS_SIGNAL_GATED = "signal_gated"
CLASS_SIGNAL_WITHOUT_FILL = "signal_without_fill"
CLASS_BAR_MISSING = "bar_missing"
CLASS_DECISION_DIFFERS = "decision_differs"
CLASS_UNKNOWN = "unknown"
CLASSES: tuple[str, ...] = (
    CLASS_MATCH,
    CLASS_SIGNAL_GATED,
    CLASS_SIGNAL_WITHOUT_FILL,
    CLASS_BAR_MISSING,
    CLASS_DECISION_DIFFERS,
    CLASS_UNKNOWN,
)

SIDE_PAPER = "paper"
SIDE_REPLAY = "replay"

CODE_VENUE_NOT_SUPPORTED = "venue_not_supported_for_replay"
CODE_PACK_UNREADABLE = "pack_unreadable"
CODE_PACK_CHANGED = "pack_changed_since_arm"
CODE_NO_TICKS = "no_ticks_since_arm"
CODE_NO_COVERING_DATASET = "no_covering_dataset"
CODE_REPLAY_REFUSED = "replay_refused"
CODE_HOLDOUT_LOCKED = "holdout_locked"
CODE_SCHEDULED = "scheduled_plan"
# Why a paged read of a run no dataset covers lists no journal blocks (``journal_withheld``): only which of the two.
WITHHELD_HOLDOUT_LOCKED = "holdout_locked"
WITHHELD_HOLDOUT_UNREADABLE = "holdout_unreadable"
UNAVAILABLE_MESSAGES: dict[str, str] = {
    CODE_VENUE_NOT_SUPPORTED: "venue not supported for replay",
    CODE_PACK_UNREADABLE: "The armed pack file cannot be read, so its bars cannot be replayed.",
    CODE_PACK_CHANGED: (
        "The armed pack file has changed since it was armed, so the bytes the paper run used cannot be replayed."
    ),
    CODE_NO_TICKS: "No paper tick has evaluated a bar since this run was armed.",
    CODE_NO_COVERING_DATASET: (
        "No dataset covers every bar this paper run was due to evaluate. Import or fetch this market's candles "
        "from the first of those bars to its last evaluated bar."
    ),
    CODE_REPLAY_REFUSED: "The backtest cannot replay this pack on these bars; refusal_code says why.",
    CODE_HOLDOUT_LOCKED: (
        "This strategy's locked holdout covers bars this replay would trade, and replaying them would reveal it, "
        "so they are not compared."
    ),
    CODE_SCHEDULED: (
        "A replay comparison is not available for a scheduled (recurring-buy) plan: the replay models one entry at "
        "a time, and replaying this strategy without its schedule would compare a different one."
    ),
}

# The four decisions a tick journals as ``reason`` (``krellbot.pack.model.Target``);
# any other reason (``reconciled``, ``close``, refusals) is not an evaluation.
_DECISIONS = frozenset({"warmup", "exit", "entry", "flat"})

GATE_TEXT: dict[str, str] = {
    "kill_switch": "The kill switch held new paper entries.",
    "entries_paused": "New buys were paused (Pause new buys, or the hold after Close position).",
    "license": "The license gate held new entries.",
    "reconciliation": "An unresolved order or unreadable order state held new entries pending reconciliation.",
    "daily_loss": "The daily loss limit held new entries.",
    "ownership_ambiguous": "The run's holdings could not be attributed, so new entries were held.",
    "intent_refused": "The order was refused before the paper wallet filled it.",
    "instrument_metadata": "The market's instrument rules were not usable, so no entry was sized.",
    "entry_skipped": "The entry was skipped: not enough cash, or below the venue minimum.",
    "exits_held": "A sale on this market is not linked to an order, so exits were held until it is resolved.",
    "exit_pending": "An earlier exit's outcome was not settled, so exits were held.",
    "stop_bar": "The backtest takes no new entry on the bar its stop fills.",
    "protections": "The pack's entry protections held the backtest's new entry.",
}

REASON_TEXT: dict[str, str] = {
    "same_decision": "Paper and the backtest made the same decision on this bar.",
    "signals_differ": "Paper and the backtest read different signals on this bar.",
    "stop_unplaced_exit": "Paper sold because its protective stop could not be placed; the backtest has no such rule.",
    "paper_tick_missing": "No paper tick evaluated this bar, so the paper run did not act on it.",
    "replay_bar_missing": "The dataset has no bar at this time, so the backtest did not evaluate it.",
    "paper_entry_not_filled": (
        "The tick cleared every gate for an entry, but no paper fill came of it: the entry was not funded, "
        "was below the venue minimum, or was refused."
    ),
    "paper_exit_not_filled": "An exit was due, but the paper wallet recorded no sale for it.",
    "replay_entry_not_funded": "The backtest could not fund the entry: its sized quantity was zero.",
    "entry_hold_not_journaled": (
        "Paper sent no entry and recorded no gate explaining the hold. Earlier ticks can lack "
        "reconcile_blocked evidence, so the reason is unknown."
    ),
    "duplicate_ticks": "The journal has more than one paper tick for this bar, so which one acted is unknown.",
    "tick_unreadable": "This paper tick's quantities cannot be read.",
    "run_identity_unknown": "Another run may have journaled this tick, and no evidence ties it to this run.",
    "dataset_ends": "The dataset ends at this bar, so the backtest has no next bar to fill at.",
    "replay_fill_after_gap": (
        "Both traded, but the dataset has no next bar, so the backtest filled at its next bar after a gap; "
        "the fills cannot be compared."
    ),
}
# The rule each code a paper tick or the replay records as a hold stands for, one sentence per code whichever gate
# or direction held it, so a refusal marker, the refusal list and a held bar on a paged read say the same thing. A
# code reads its rule only from a field that can record it (``FIELD_CODES``); any other, as an older or newer journal
# can hold, reads as unknown (``UNKNOWN_CODE_TEXT``), never as its gate's text. The replay's holds say "the replay":
# on the comparison panel, "backtest" names the linked research run.
# tests/test_comparison_refusals.py derives every code this build can journal from its source and pins one rule each.
CODE_TEXT: dict[str, str] = {
    # Gates that hold one journaled key read the gate's own text.
    "kill_switch": GATE_TEXT["kill_switch"],
    "entries_paused": GATE_TEXT["entries_paused"],
    "entries_blocked": GATE_TEXT["license"],
    "reconcile_blocked": GATE_TEXT["reconciliation"],
    "exits_held_by": GATE_TEXT["exits_held"],
    "exits_pending": GATE_TEXT["exit_pending"],
    "stop_bar": "The replay takes no new entry on the bar its stop fills.",
    "entry_not_funded": "The replay could not fund the entry: its sized quantity was zero.",
    CODE_DAILY_LOSS_LIMIT: GATE_TEXT["daily_loss"],
    CODE_LOSS_LIMIT_UNAVAILABLE: "The daily loss limit could not be checked, so new entries were held.",
    # The pack's entry protections, and the tick's other entry holds.
    "cooldown": "The pack's cooldown after a closed trade held new entries.",
    "stoploss_guard": "Too many recent trades ended at their stop, so the pack's stop-loss guard held new entries.",
    "drawdown_lock": "Recent closed trades lost more than the pack's drawdown limit allows, so new entries were held.",
    "low_profit_lock": "Recent closed trades earned less than the pack's minimum profit, so new entries were held.",
    "protection_unavailable": "The pack's entry protections could not be checked, so new entries were held.",
    "closed_trade_unverified": (
        "A closed trade's result could not be confirmed from the records, so the pack's protections held new entries."
    ),
    "protection_state_unreadable": "The records the pack's protections read could not be read, so new entries were held.",
    "same_bar_stop": "The stop filled on this bar, and no new entry opens on the bar a stop fills.",
    "obligations_unavailable": (
        "The run's earlier buys could not be read or matched to their records, so new entries were held."
    ),
    "entry_bar_already_seen": "An entry for this bar was already decided, so no second one was sent.",
    OWNERSHIP_AMBIGUOUS: "The run's holdings could not be attributed, so this entry or exit was held.",
    "open_orders_unread": "The venue listed an open order that could not be read, so orders that could clash were held.",
    "plan_refused": "This run cannot follow its recurring plan, so the plan's buy was held.",
    "protection_mismatch": "The run's protective stop did not match what it holds, so its buys and profit sales were held.",
    "strategy_file_unreadable": (
        "The strategy file was missing or could not be read, so new buys were held. Exits and the stop "
        "followed the rules the run started with: an edit made to the file before it was lost no longer applied."
    ),
    "strategy_rules_unavailable": (
        "The strategy file and the copy of the rules the run started with could not be read, so no market "
        "prices were read for this run: new buys were held, and its stop could not be checked until the file was back."
    ),
    "profit_price_not_met": "The price was below the plan's profit target when the sale was placed, so it was refused.",
    # Cash and the market's minimums.
    "insufficient_cash": "The cash this run may use was below the market's smallest order, so no buy was sized.",
    "minimum_not_met": "The buy or its protective stop was below the market's minimum size or value, so nothing was sent.",
    "insufficient_funds": "There was not enough cash for the order at its price and fee, so it was refused.",
    "order_minimum_not_met": "The venue said the order was below its minimum, so it was refused.",
    # Only Kraken's refusal records it. The clock is one possible cause, and the record keeps only the code.
    "invalid_nonce": "The venue rejected the request number, so the order was refused. The record does not show why.",
    # The market's instrument rules.
    "metadata_unavailable": "The market's instrument rules were not available, so nothing was bought.",
    "metadata_stale": "The market's instrument rules were out of date, so nothing was bought.",
    "metadata_symbol_mismatch": "The market's instrument rules named a different market, so nothing was bought.",
    "metadata_invalid": "The market's instrument rules were not valid, so nothing was bought.",
    # Krellbot's own order records and stop cancels.
    "store_error": "Krellbot could not read or write its order records, so the order was held.",
    "store_busy": "Krellbot's order records were busy with another change, so the order was held.",
    "store_corrupt": "Krellbot's order records are damaged, so the order was held.",
    "store_full": "The disk was full, so the order could not be recorded and was held.",
    "stop_cancel_unwritable": "The protective stop's cancel could not be recorded, so nothing was cancelled or sold.",
    "stop_cancel_failed": "The protective stop could not be confirmed cancelled, so nothing was sold.",
    "stop_cancel_unreconciled": "An earlier cancel of the protective stop is not settled yet, so orders were held.",
    "live_marker_unwritable": "Krellbot could not record its live activity, so the order was held.",
    "live_state_needs_newer_build": "This home holds live records that need a newer Krellbot, so the order was held.",
}
UNKNOWN_CODE_TEXT = "This version of Krellbot does not know this code, so it cannot say which rule held the decision."
# The codes each journaled field can hold in this build, as the tick records them on a paper decision.
FIELD_CODES: dict[str, frozenset[str]] = {
    "intent_refused": frozenset(
        {
            # The daily loss limit, the pack's entry protections, and the tick's other entry holds.
            CODE_DAILY_LOSS_LIMIT,
            CODE_LOSS_LIMIT_UNAVAILABLE,
            "cooldown",
            "stoploss_guard",
            "drawdown_lock",
            "low_profit_lock",
            "protection_unavailable",
            "closed_trade_unverified",
            "protection_state_unreadable",
            "same_bar_stop",
            "obligations_unavailable",
            "entry_bar_already_seen",
            OWNERSHIP_AMBIGUOUS,
            "open_orders_unread",
            "plan_refused",
            "strategy_file_unreadable",
            "strategy_rules_unavailable",
            # The venue's refusals.
            "insufficient_funds",
            "order_minimum_not_met",
            "invalid_nonce",
            "profit_price_not_met",
            "protection_mismatch",
            # Krellbot's own order records and stop cancels.
            "store_error",
            "store_busy",
            "store_corrupt",
            "store_full",
            "stop_cancel_unwritable",
            "stop_cancel_failed",
            "stop_cancel_unreconciled",
            "live_marker_unwritable",
            "live_state_needs_newer_build",
        }
    ),
    "metadata_refusal": frozenset(
        {"metadata_unavailable", "metadata_stale", "metadata_symbol_mismatch", "metadata_invalid", "minimum_not_met"}
    ),
    "entry_skipped": frozenset({"insufficient_cash", "minimum_not_met"}),
}
# The journaled field each paper gate reads its code from. Every other gate records one key of its own as its code.
_GATE_FIELDS = {
    "daily_loss": "intent_refused",
    "ownership_ambiguous": "intent_refused",
    "intent_refused": "intent_refused",
    "instrument_metadata": "metadata_refusal",
    "entry_skipped": "entry_skipped",
}
# The pack's four protection rules, in the order the engine checks them (``domain.protections``).
_PROTECTION_RULES = ("cooldown", "stoploss_guard", "drawdown_lock", "low_profit_lock")
# Holds on protection evidence that could not be checked: every configured rule stands behind them.
_PROTECTION_EVIDENCE = frozenset({"protection_unavailable", "closed_trade_unverified", "protection_state_unreadable"})
# The paper code and the replay hold that name one rule, so an entry both held under it is one decision. Evidence
# the rules could not be checked never agrees with a lock.
_SAME_RULE = {**{name: name for name in _PROTECTION_RULES}, "same_bar_stop": "stop_bar"}
SETTINGS_UNKNOWN = (
    "Paper's record for this bar does not show that it checked these settings, so the settings it used are unknown."
)
_POSITIONS_PAPER_STOP = "Paper's stop filled on this bar and the backtest's did not, so they hold different positions."
_POSITIONS_EARLIER_STOP = (
    "Paper's stop filled on an earlier bar that no tick evaluated, and the backtest's did not, "
    "so they hold different positions."
)
_POSITIONS_FORMING_STOP = (
    "Paper's stop filled on the still-forming bar after this one, before the tick decided this bar; "
    "the backtest checks stops on closed bars only, so they hold different positions."
)
_POSITIONS_REPLAY_STOP = "The backtest's stop filled on this bar and paper's did not, so they hold different positions."

NOTE_MODELED_PX = (
    "When recorded, modeled_px is the paper order's decision price reference. "
    "The wallet fill and the backtest fill are separate prices. Earlier ticks may lack this reference."
)
NOTE_NO_RESEARCH_RUN = "No research run of these pack bytes on this market is on record."
NOTE_RUNS_NOT_READ = (
    "Stored research runs were not read, so no research run is linked and no user CSV is looked for: one is found "
    "only through a research run that used it. The dataset compared can differ from the one Why different? in the "
    "workstation compares."
)
# No covering dataset, and no stored research run read: a user CSV is found only through the runs that used it.
MESSAGE_NO_DATASET_FOUND = (
    "No dataset found covers every bar this paper run was due to evaluate. Stored research runs were not read, so "
    "no user CSV was looked for: Why different? in the workstation reads them and finds a CSV a research run used. "
    "Otherwise import or fetch this market's candles from the first of those bars to its last evaluated bar."
)
NOTE_HISTORY = (
    "The replay evaluates the bars before the first compared bar for indicator history and trades none of them, "
    "so it starts flat with the run's starting cash, as the paper run did."
)
NOTE_DEFAULT_CASH = "The arm records no starting cash, so the replay starts with research's default of 10000."

# Every way the paper venue's model differs from the backtest fill model, read
# from the code each side cites (a path, then the functions).
MODEL_DIFFERENCES: list[dict[str, str]] = [
    {
        "id": "fill_timing",
        "paper": (
            "A signal on the latest closed bar is filled by a market order in the same tick, at the forming "
            "bar's close when the candle reader includes it, else at that closed bar's close, plus or minus "
            "5 bps slippage."
        ),
        "backtest": "A signal on a bar's close fills at the next bar's open, plus or minus the slippage in force.",
        "paper_source": "src/krellbot/venues/paper.py PaperVenue.place_entry_with_stop, PaperVenue.place_exit",
        "backtest_source": "src/krellbot/backtest/engine.py Backtester.step_bar",
    },
    {
        "id": "price_rounding",
        "paper": "Fill prices, fees and resting stop prices are rounded down to the market's price step.",
        "backtest": "Fill prices and fees stay exact, unrounded.",
        "paper_source": "src/krellbot/venues/paper.py PaperVenue.place_entry_with_stop, _quantize",
        "backtest_source": "src/krellbot/backtest/engine.py Backtester._execute_pending",
    },
    {
        "id": "sizing",
        "paper": (
            "An entry spends the cap's share of the paper wallet's free quote cash (one wallet per venue, shared by "
            "every run armed on it), sized on the closed bar's close in the market's lot steps, and needs the "
            "venue's minimum quantity and notional; it then fills at the forming close when there is one."
        ),
        "backtest": (
            "An entry spends max_account_pct of this run's own cash, which starts at its paper balance, "
            "sized at the fill price in 8-decimal steps, with no venue minimum."
        ),
        "paper_source": "src/krellbot/run/__init__.py tick, _fundable_entry_qty",
        "backtest_source": "src/krellbot/backtest/engine.py _buy_qty",
    },
    {
        "id": "stop_raise",
        "paper": "While the entry signal holds, the tick raises the resting stop when the bar's stop is higher.",
        "backtest": "The stop set on entry is kept until it fills or the position exits; it is never raised.",
        "paper_source": "src/krellbot/run/__init__.py tick (raise_stop)",
        "backtest_source": "src/krellbot/backtest/engine.py Backtester.step_bar",
    },
    {
        "id": "stop_on_forming_bar",
        "paper": "A still-forming bar whose low reaches the stop fills it before that bar closes.",
        "backtest": "A stop is checked against closed bars only.",
        "paper_source": "src/krellbot/venues/paper.py PaperVenue._apply_triggered_stops",
        "backtest_source": "src/krellbot/backtest/engine.py Backtester.step_bar",
    },
    {
        "id": "entry_on_stop_bar",
        "paper": "A stop fills in the tick's snapshot, before the decision, so the same tick can buy again.",
        "backtest": "No new entry or exit is queued on the bar a stop fills.",
        "paper_source": "src/krellbot/run/__init__.py tick",
        "backtest_source": "src/krellbot/backtest/engine.py Backtester.step_bar",
    },
    {
        "id": "exit_or_stop",
        "paper": "An exit signal sells at once, in its own tick, and cancels the stop.",
        "backtest": "An exit signal sells at the next open, unless that bar's low reaches the stop; then the stop fills.",
        "paper_source": "src/krellbot/run/__init__.py tick",
        "backtest_source": "src/krellbot/backtest/engine.py Backtester.step_bar",
    },
    {
        "id": "missed_bars",
        "paper": "Each tick acts on the latest closed bar only, so a bar no tick evaluated is never acted on.",
        "backtest": "Every bar in the dataset is evaluated and acted on.",
        "paper_source": "src/krellbot/run/__init__.py tick",
        "backtest_source": "src/krellbot/backtest/engine.py Backtester.run",
    },
    {
        "id": "entry_gates",
        "paper": (
            "New entries can be held by Pause new buys, the kill switch, the license gate, the daily loss "
            "limit, unresolved orders, unattributed holdings or unusable instrument rules."
        ),
        "backtest": "No gate holds an entry.",
        "paper_source": "src/krellbot/run/__init__.py tick",
        "backtest_source": "src/krellbot/backtest/engine.py Backtester.step_bar",
    },
    {
        "id": "indicator_history",
        "paper": "Indicators are computed over the candles the tick's reader returned.",
        "backtest": (
            "Indicators are computed over the dataset from the replay's first history bar; the replay trades "
            "nothing before the first bar paper could act on."
        ),
        "paper_source": "src/krellbot/run/__init__.py tick",
        "backtest_source": "src/krellbot/backtest/engine.py Backtester.prepare_targets (pack/evaluate.py run_series)",
    },
]

# The entry gates of a pack with protections: both sides hold entries under them, each counting its own history.
# Paper reads every paper tick of this pack on this market (``run.protections``); the replay starts with none.
_PROTECTED_ENTRY_GATES = {
    "paper": (
        " The pack's entry protections hold entries too. They count every closed paper trade of this pack on this "
        "market, earlier runs included."
    ),
    "backtest": (
        "Only the pack's entry protections hold an entry. They count only the replay's own closed trades, and the "
        "replay starts with none at the arm."
    ),
}

RunReader = Callable[..., Iterable[dict]]


# ---- small readers ----------------------------------------------------------------


def _exact(value: Decimal | None) -> str | None:
    """A finite Decimal as plain text with its own digits (no exponent), else ``None``."""
    if value is None or not value.is_finite():
        return None
    return format(value, "f")


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _is_int(value: object) -> bool:
    return type(value) is int


def _paper_arm(home: Path, venue: str, pair: str) -> kb_config.ArmedPack | None:
    """The paper record armed on ``(venue, pair)``; ``None`` for none, or for a live one (never read)."""
    for armed in kb_config.load_config(home).armed:
        if armed.venue == venue and armed.pair == pair:
            return armed if armed.mode == MODE else None
    return None


# ---- the paper side -------------------------------------------------------------------


@dataclass
class _PaperBar:
    """One bar as the run's paper tick journaled it."""

    signal: str
    detail: dict
    # Why the tick cannot be read as one evaluation: ``duplicate_ticks`` or ``tick_unreadable``.
    unreadable: str | None = None
    position: str | None = None
    action: str | None = None
    stops: list[dict] = field(default_factory=list)
    fill: dict | None = None


def _market_tick(record: dict, armed: kb_config.ArmedPack) -> bool:
    """Whether a journal record is a paper tick, with a time, that names the run's venue, pack and pair: any run's."""
    detail = record.get("detail")
    if record.get("kind") != "tick" or record.get("venue") != armed.venue or record.get("pack") != armed.pack_id:
        return False
    if not isinstance(detail, dict) or detail.get("pair") != armed.pair or _tick_mode(detail) != MODE:
        return False
    return _is_int(record.get("ts"))


def _run_tick(record: dict, armed: kb_config.ArmedPack) -> bool:
    """Whether a journal record is a tick of this run of a closed bar: it names the run's venue, pack, pair and
    paper mode, and was journaled at or after the arm."""
    bar_ts = record.get("bar_ts")
    return _market_tick(record, armed) and record["ts"] >= armed.armed_at_ts and _is_int(bar_ts) and bar_ts > 0


def _evaluation_ticks(records: list[dict], armed: kb_config.ArmedPack) -> dict[int, list[dict]]:
    """The run's tick records that evaluated a bar since it was armed, by ``bar_ts``.

    A tick counts when it names the run's venue, pack, pair and paper mode, was
    journaled at or after the arm, and carries a closed bar and one of the four
    decisions (``_run_tick``). Reconciled outcomes, operator closes and refusals
    are not evaluations of a bar.
    """
    out: dict[int, list[dict]] = {}
    for record in records:
        if _run_tick(record, armed) and record["detail"].get("reason") in _DECISIONS:
            out.setdefault(record["bar_ts"], []).append(record)
    return out


def _own_ticks(
    home: Path, records: list[dict], ticks: dict[int, list[dict]], armed: kb_config.ArmedPack
) -> tuple[dict[int, list[dict]], set[int]]:
    """``ticks`` less those verified evidence ties to another run, and the bars that cannot be told apart (ADR 1127).

    A journal time is a whole second, and a strategy stopped and started again can share one, so a tick at or after
    the arm can be an earlier run's. A tick whose evidence names another run or pack is left out. One no evidence
    ties to this run stays, but its bar is unknown when it was journaled while another run may have been ticking:
    in the arm's second, when an earlier run of this pack on this market can have ticked then, or up to the latest
    tick evidence ties to another run (a clock set back). Ticks journaled alike share one record that names only
    its last writer, so none of them is left out on its word.
    """
    listed = [tick for bar in ticks.values() for tick in bar]
    keys = [paper_tick_evidence.key_of(tick) for tick in listed]
    shared = {key for key, count in Counter(keys).items() if key is not None and count > 1}
    own: dict[int, list[dict]] = {}
    unproven: list[dict] = []
    others: list[int] = []
    for tick, key in zip(listed, keys):
        found = paper_tick_evidence.owner(home, tick)
        theirs = found is not None and found != (armed.pack_sha256, armed.arm_id) and found != (armed.pack_sha256, None)
        if theirs:
            others.append(tick["ts"])
            if key not in shared:
                continue
        elif found is None or found[1] is None:
            unproven.append(tick)
        own.setdefault(tick["bar_ts"], []).append(tick)
    latest = max(others, default=None)
    if armed.arm_id not in (None, "1") or any(
        _market_tick(record, armed) and record["ts"] < armed.armed_at_ts for record in records
    ):
        latest = armed.armed_at_ts if latest is None else max(latest, armed.armed_at_ts)
    uncertain = {tick["bar_ts"] for tick in unproven if latest is not None and tick["ts"] <= latest}
    return own, uncertain


def _run_sha256(armed: kb_config.ArmedPack) -> str:
    """Which run a paged answer reads: its market, armed pack, start second and number, as one digest."""
    run = [armed.venue, armed.pair, armed.pack_sha256, armed.armed_at_ts, armed.arm_id]
    return hashlib.sha256(json.dumps(run).encode("utf-8")).hexdigest()


def _wallet_fills(home: Path, venue: str, pair: str) -> tuple[dict[str, dict], dict[str, dict]]:
    """The pair's paper wallet fills: market fills by coid, stop fills by fill id."""
    state = _read_paper_wallet(home, venue)
    fills = state.get("recent_fills")
    by_coid: dict[str, dict] = {}
    stops: dict[str, dict] = {}
    for fill in fills if isinstance(fills, list) else []:
        if not isinstance(fill, dict) or fill.get("pair") != pair:
            continue
        if fill.get("kind") == "stop":
            fill_id = _text(fill.get("id"))
            if fill_id is not None:
                stops.setdefault(fill_id, fill)
            continue
        coid = _text(fill.get("coid"))
        if coid is not None:
            by_coid.setdefault(coid, fill)
    return by_coid, stops


def _paper_fill(kind: str, coid: str | None, qty: Decimal, by_coid: dict[str, dict], side: str) -> dict:
    """A paper market fill as the wallet recorded it; its price is ``None`` when the wallet has no such fill."""
    fill = by_coid.get(coid) if coid is not None else None
    if fill is None or fill.get("side") != side:
        return {"kind": kind, "coid": coid, "price": None, "qty": _exact(qty)}
    return {
        "kind": kind,
        "coid": coid,
        "price": _exact(_wallet_decimal(fill.get("price"))),
        "qty": _exact(_wallet_decimal(fill.get("qty"))),
    }


def _paper_stops(detail: dict, stop_qty: Decimal, pair: str, stops: dict[str, dict]) -> list[dict]:
    """The stop fills this tick accounted (``stop_fill_ids``), with the price and trigger the wallet records.

    ``trigger_bar_ts`` is the bar whose low fired the stop, from the paper
    venue's fill id (``stop-<pair>-<bar_ts>``, and ``-<n>`` after it for a
    later stop fill on that pair and bar): this tick's bar, an earlier bar no
    tick evaluated, or the forming bar after it. A stop quantity the tick
    journaled without fill ids has no price, never a guessed one.
    """
    ids = detail.get("stop_fill_ids")
    named = [i for i in ids if isinstance(i, str) and i] if isinstance(ids, list) else []
    pattern = re.compile(rf"stop-{re.escape(pair)}-([0-9]+)(?:-[0-9]+)?")
    out: list[dict] = []
    for fill_id in named:
        fill = stops.get(fill_id)
        match = pattern.fullmatch(fill_id)
        out.append(
            {
                "price": _exact(_wallet_decimal(fill.get("price"))) if fill else None,
                "qty": _exact(_wallet_decimal(fill.get("qty"))) if fill else None,
                "trigger": _exact(_wallet_decimal(fill.get("stop_price"))) if fill else None,
                "trigger_bar_ts": int(match.group(1)) if match else None,
            }
        )
    if not out and stop_qty > 0:
        out.append({"price": None, "qty": _exact(stop_qty), "trigger": None, "trigger_bar_ts": None})
    return out


def _paper_bar(
    records: list[dict],
    armed: kb_config.ArmedPack,
    bar_ts: int,
    by_coid: dict[str, dict],
    stops: dict[str, dict],
) -> _PaperBar:
    """Read one bar's paper tick: the signal, the position it decided on, what it did and filled."""
    record = records[0]
    detail = record["detail"]
    bar = _PaperBar(signal=detail["reason"], detail=detail)
    if len(records) > 1:
        bar.unreadable = "duplicate_ticks"
        return bar
    entry, sold, stopped, owned = (
        _wallet_decimal(detail.get(key)) for key in ("entry_qty", "exit_qty", "stop_qty", "owned_qty_after")
    )
    if entry is None or sold is None or stopped is None or owned is None:
        bar.unreadable = "tick_unreadable"
        return bar
    # A sale on a bar the pack does not exit is the tick's own protection: it
    # could not place a stop, so it sold what it held, before any decision.
    stop_unplaced = sold > 0 and bar.signal != "exit"
    held = owned - entry + sold
    bar.position = "long" if stop_unplaced or held > 0 else "flat"
    bar.stops = _paper_stops(detail, stopped, armed.pair, stops)
    exit_coid = coid_for(
        pack_id=armed.pack_id,
        pack_version=armed.pack_version,
        venue=armed.venue,
        pair=armed.pair,
        bar_ts=bar_ts,
        intent="exit",
    )
    if entry > 0:
        bar.action = "entered"
        bar.fill = _paper_fill("entry", _text(detail.get("entry_coid")), entry, by_coid, "buy")
    elif stop_unplaced:
        bar.action = "sold_stop_unplaced"
        bar.fill = _paper_fill("exit", exit_coid, sold, by_coid, "sell")
    elif sold > 0:
        bar.action = "exited"
        bar.fill = _paper_fill("exit", exit_coid, sold, by_coid, "sell")
    else:
        bar.action = "none"
    return bar


def _read_paper(
    home: Path,
    records: list[dict],
    armed: kb_config.ArmedPack,
    bar_ts: int,
    by_coid: dict[str, dict],
    stops: dict[str, dict],
) -> _PaperBar:
    """One bar's paper tick (``_paper_bar``) with what its verified evidence adds (``paper_tick_evidence.read``).

    Only that evidence sets a reconciliation hold, a price reference or a stop change: the journal's own record never
    does, so a tick without evidence names none of them.
    """
    return _with_evidence(home, _paper_bar(records, armed, bar_ts, by_coid, stops), records[0], armed)


def _with_evidence(home: Path, paper: _PaperBar, record: dict, armed: kb_config.ArmedPack) -> _PaperBar:
    """``paper`` with the fields its tick's verified evidence sets, and none the journal record names."""
    if paper.unreadable is None:
        supplement = paper_tick_evidence.read(home, record, armed.pack_sha256)
        paper.detail = {
            **paper.detail,
            "reconcile_blocked": None,
            "modeled_px": None,
            "stop_change": None,
            **supplement,
        }
    return paper


def _entry_gate(detail: dict) -> tuple[str, str] | None:
    """The gate a tick journaled on a new entry, as ``(gate, journaled key or code)``; ``None`` for none."""
    if detail.get("kill_switch") is True:
        return "kill_switch", "kill_switch"
    if detail.get("entries_paused") is True:
        return "entries_paused", "entries_paused"
    if detail.get("entries_blocked") is True:
        return "license", "entries_blocked"
    if detail.get("reconcile_blocked") is True:
        return "reconciliation", "reconcile_blocked"
    refused = _text(detail.get("intent_refused"))
    if refused in (CODE_DAILY_LOSS_LIMIT, CODE_LOSS_LIMIT_UNAVAILABLE):
        return "daily_loss", refused
    if refused == OWNERSHIP_AMBIGUOUS:
        return "ownership_ambiguous", refused
    if refused is not None:
        return "intent_refused", refused
    metadata = _text(detail.get("metadata_refusal"))
    if metadata is not None:
        return "instrument_metadata", metadata
    # Journaled once M30.6 lands: an entry not sized for cash or the venue minimum.
    skipped = _text(detail.get("entry_skipped"))
    if skipped is not None:
        return "entry_skipped", skipped
    return None


def _exit_gate(detail: dict) -> tuple[str, str] | None:
    """The hold a tick journaled on an exit, as ``(gate, journaled key or code)``; ``None`` for none."""
    if detail.get("exits_held_by"):
        return "exits_held", "exits_held_by"
    if detail.get("exits_pending"):
        return "exit_pending", "exits_pending"
    refused = _text(detail.get("intent_refused"))
    if refused is not None:
        return "intent_refused", refused
    return None


def _paper_hold(paper: _PaperBar) -> tuple[str, str] | None:
    """The gate a readable tick journaled on the order it was due to send and did not, read from that tick.

    ``_classify`` names a gate only where both runs agree on signal and position. A refusal marker
    reads the paper tick alone, so the hold stays visible where the runs already differ.
    """
    if paper.unreadable is not None or paper.action != "none":
        return None
    if paper.signal == "entry" and paper.position == "flat":
        return _entry_gate(paper.detail)
    if paper.signal == "exit" and paper.position == "long":
        return _exit_gate(paper.detail)
    return None


def _stop_missing(paper: _PaperBar | None) -> bool:
    """Whether a readable tick journaled that it found the stop missing or could not confirm one placed.

    ``no_double_order`` is set only when the tick's repair sent a new stop (``entry_coid`` names it),
    and ``ensure_stop_failed`` when a repair or an entry's stop failed. Neither records a level.
    """
    if paper is None or paper.unreadable is not None:
        return False
    return paper.detail.get("no_double_order") is True or paper.detail.get("ensure_stop_failed") is True


# ---- the replay side ---------------------------------------------------------------


@dataclass
class _ReplayBar:
    """One bar as the backtest replayed it."""

    signal: str
    position: str
    # A stop that filled on this bar on its own, not as the fill of an exit queued the bar before.
    stop: dict | None
    action: str = "none"
    # Why an actionable signal was not queued: ``stop_bar``, ``dataset_ends``, or the code of the pack
    # protection that held an entry (the engine's report for the bar names it).
    held_by: str | None = None
    # The modelled fill of this bar's decision, on the next bar.
    fill: dict | None = None


def _replay(
    pack: dict, candles: list[Candle], start: int, *, starting_cash: Decimal, fee_bps: int
) -> dict[int, _ReplayBar]:
    """Replay ``candles`` in the backtest engine: every bar evaluated, bars from ``start`` traded.

    It drives the engine's own per-bar seam, as the shared-capital engine
    (``backtest/portfolio.py``) does: ``Backtester.prepare_targets`` evaluates
    every bar once, then ``Backtester.step_bar`` steps each bar from ``start``
    against a fresh ``Ledger``. The bars before ``start`` are indicator history
    only: none is stepped, so the replay comes to ``start`` flat with exactly
    ``starting_cash``. From ``start`` it is ``Backtester.run``, bar for bar.
    Like ``run`` it refuses money beyond ``MAX_MONEY`` (``NumericRangeExceeded``),
    never rounding it.

    Each bar's decision is read from what the engine queued at its close
    (``LoopState.pending``) and its modelled fill from the leg that executed it
    on the next bar: a buy (quantity 0 when the engine could not fund it), a
    sale, or a stop that filled first. A stop that filled on a bar with no
    queued sale is that bar's own stop.
    """
    if starting_cash > MAX_MONEY:
        raise NumericRangeExceeded(f"starting_cash exceeds {MAX_MONEY}")
    engine = Backtester(
        pack,
        candles,
        starting_cash=starting_cash,
        fee_bps=fee_bps,
        slippage_bps=SLIPPAGE_BPS,
        slippage_mult=REPLAY_SLIPPAGE_MULT,
    )
    targets = engine.prepare_targets()
    ledger = Ledger(cash=starting_cash)
    state = LoopState()
    out: dict[int, _ReplayBar] = {}
    decided: _ReplayBar | None = None
    for t in range(start, len(candles)):
        queued = state.pending
        legs = engine.step_bar(t, targets[t], ledger, state)
        bar_ts = candles[t].ts_ms
        executed: dict | None = None
        stop: dict | None = None
        for leg in legs:
            # A buy or a sale fills the decision queued at the last close; so does a stop that filled
            # before a queued sale could. Any other stop is this bar's own.
            stop_first = queued is not None and queued.side == "sell" and executed is None
            if leg["side"] == "buy" or not leg["is_stop"] or stop_first:
                executed = leg
            else:
                stop = {"price": _exact(leg["price"]), "qty": _exact(leg["qty"])}
        if decided is not None and executed is not None:
            if executed["side"] == "buy" and executed["qty"] == 0:
                decided.action = "entry_not_funded"
            else:
                decided.action = "entered" if executed["side"] == "buy" else "exited"
                decided.fill = {
                    "kind": "entry" if executed["side"] == "buy" else ("stop" if executed["is_stop"] else "exit"),
                    "price": _exact(executed["price"]),
                    "qty": _exact(executed["qty"]),
                    "bar_ts": bar_ts,
                }
        if ledger.cash + ledger.qty * candles[t].close > MAX_MONEY:
            raise NumericRangeExceeded(f"value exceeded {MAX_MONEY} at ts_ms={bar_ts}")
        signal = targets[t].reason
        bar = _ReplayBar(signal=signal, position="long" if ledger.qty > 0 else "flat", stop=stop)
        decided = bar if state.pending is not None else None
        if decided is None and ((signal == "entry" and ledger.qty == 0) or (signal == "exit" and ledger.qty > 0)):
            if any(leg["is_stop"] for leg in legs):
                bar.held_by = "stop_bar"
            elif t + 1 >= len(candles):
                bar.held_by = "dataset_ends"
            elif signal == "entry" and engine.protections and engine.protections[-1]["status"] != "clear":
                # A pack with protections gets one report per stepped bar: this bar's names the rule that held it.
                bar.held_by = engine.protections[-1]["reason"]
        out[bar_ts] = bar
    return out


# ---- datasets ----------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayInputs:
    """A validated paper replay window. Earlier candles supply indicator history only.

    A candle from ``end`` on comes after the window: it lets the window's
    last decision fill and a resting stop trigger or rise, but no trade
    starts from its own signal.
    ``None`` means the window runs to the last candle.
    """

    venue: str
    pair: str
    pack: dict
    pack_sha256: str
    data_manifest_sha256: str
    candles: list[Candle]
    start: int
    starting_cash: Decimal
    fee_bps: int
    end: int | None = None


@dataclass
class _Dataset:
    path: Path
    digest: str
    dataset_id: str | None
    candles: list[Candle]
    dropped_at: tuple[int, ...]
    # Kept in the content-addressed store under this market.
    stored: bool
    # A linked research run of these pack bytes scored it.
    linked: bool = False


def _read_dataset(
    path: Path, *, dataset_id: str | None, stored: bool, wanted: set[str] | None = None
) -> _Dataset | None:
    """A dataset file's candles, in time order; ``None`` when unreadable, unordered or not a ``wanted`` digest.

    The bytes are hashed before they are parsed, so a file whose digest is not
    wanted is never parsed.
    """
    try:
        body = path.read_bytes()
    except OSError:
        return None
    digest = sha256_bytes(body)
    if wanted is not None and digest not in wanted:
        return None
    try:
        parsed = parse_csv_with_counts(body)
    except ValueError:
        return None
    candles = parsed.candles
    if not candles or any(a.ts_ms > b.ts_ms for a, b in pairwise(candles)):
        return None
    return _Dataset(
        path=path,
        digest=digest,
        dataset_id=dataset_id,
        candles=candles,
        dropped_at=parsed.dropped_at,
        stored=stored,
    )


def _market_datasets(home: Path, armed: kb_config.ArmedPack, tf: str, recorded: set[str]) -> list[_Dataset]:
    """Every dataset this market can be replayed on.

    The content-addressed store keeps each version of the market under its
    own directory, named by its digest. A user CSV in ``datasets.json`` names
    no market, so only one whose digest a stored research run of this market
    recorded (``recorded``, from their M29.2 coverage manifests) is a dataset
    of this market. No path comes from a request.
    """
    found: list[_Dataset] = []
    try:
        store = dataset_version_path(home, armed.venue, armed.pair, tf, "0" * 64).parent
        versions = sorted(store.glob("*.csv")) if store.is_dir() else []
    except (OSError, ValueError):
        versions = []
    for path in versions:
        dataset = _read_dataset(path, dataset_id=None, stored=True)
        # The store names each version by its digest; a file that disagrees is not that version.
        if dataset is not None and dataset.digest == path.stem:
            found.append(dataset)
    try:
        catalog = json.loads((home / DATASET_CATALOG_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        catalog = None
    for dataset_id, value in sorted(catalog.items()) if isinstance(catalog, dict) else []:
        if not isinstance(value, str) or not value:
            continue
        dataset = _read_dataset(Path(value), dataset_id=dataset_id, stored=False, wanted=recorded)
        if dataset is not None:
            found.append(dataset)
    return found


def _source_kind(dataset: _Dataset, armed: kb_config.ArmedPack, tf: str) -> str:
    """Where the candles came from, in research's words (``ResearchService._source_kind``)."""
    if dataset.stored:
        return f"content-addressed cache {armed.venue}/{armed.pair}/{tf}"
    return SOURCE_KIND_USER_CSV


def _replay_range(dataset: _Dataset, window: tuple[int, int], tf_ms: int) -> tuple[list[Candle], int]:
    """The candles the replay evaluates, and the index of the first one it trades.

    History reaches back up to ``REPLAY_HISTORY_BARS`` bars before the window;
    the range ends one bar after the window, so the last compared decision can
    fill.
    """
    history_from = window[0] - REPLAY_HISTORY_BARS * tf_ms
    after = next((c.ts_ms for c in dataset.candles if c.ts_ms > window[1]), None)
    last = window[1] if after is None else after
    candles = [c for c in dataset.candles if history_from <= c.ts_ms <= last]
    start = next(index for index, c in enumerate(candles) if c.ts_ms >= window[0])
    return candles, start


def _covering(datasets: list[_Dataset], window: tuple[int, int], tf: str) -> _Dataset | None:
    """The dataset to replay on: one whose bars span the window, with no repeated bar in the replay.

    Preferred: one a linked research run of these pack bytes used, then the
    fewest missing bars inside the window (M29.2 coverage), then the store,
    then digest and id, so the choice never depends on file order.
    """
    tf_ms = TF_MS[tf]
    ranked: list[tuple[tuple, _Dataset]] = []
    for dataset in datasets:
        if dataset.candles[0].ts_ms > window[0] or dataset.candles[-1].ts_ms < window[1]:
            continue
        replayed = [c.ts_ms for c in _replay_range(dataset, window, tf_ms)[0]]
        if len(replayed) != len(set(replayed)):
            continue
        inside = [c for c in dataset.candles if window[0] <= c.ts_ms <= window[1]]
        missing = (window[1] - window[0]) // tf_ms + 1 - len(inside)
        key = (not dataset.linked, missing, not dataset.stored, dataset.digest, dataset.dataset_id or "")
        ranked.append((key, dataset))
    return min(ranked, key=lambda pair: pair[0])[1] if ranked else None


def _window_coverage(
    dataset: _Dataset, window: tuple[int, int], *, tf: str, armed: kb_config.ArmedPack, source_kind: str
):
    """The M29.2 coverage manifest of the dataset's bars inside the window."""
    inside = [c for c in dataset.candles if window[0] <= c.ts_ms <= window[1]]
    if not inside:
        return None
    return coverage_manifest(
        inside,
        tf=tf,
        venue=armed.venue,
        pair=armed.pair,
        data_manifest_sha256=dataset.digest,
        source_kind=source_kind,
        dropped_rows=_window_dropped_rows(dataset.candles, inside, dataset.dropped_at),
    )


# ---- research runs -------------------------------------------------------------------


def _inputs(row: dict) -> dict:
    run = row.get("run")
    inputs = run.get("inputs") if isinstance(run, dict) else None
    return inputs if isinstance(inputs, dict) else {}


def _market_runs(rows: Iterable[dict], armed: kb_config.ArmedPack, tf: str) -> list[dict]:
    """Stored research runs of this market (venue, pair and timeframe), oldest first."""
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        inputs = _inputs(row)
        if (inputs.get("venue"), inputs.get("pair"), inputs.get("tf")) == (armed.venue, armed.pair, tf):
            out.append(row)
    return out


def _recorded_digests(runs: list[dict], armed: kb_config.ArmedPack, tf: str) -> set[str]:
    """The dataset digests the M29.2 coverage manifests of this market's research runs recorded."""
    out: set[str] = set()
    for row in runs:
        coverage = row.get("coverage")
        if not isinstance(coverage, dict):
            continue
        if (coverage.get("venue"), coverage.get("pair"), coverage.get("tf")) != (armed.venue, armed.pair, tf):
            continue
        digest = _text(coverage.get("data_manifest_sha256"))
        if digest is not None:
            out.add(digest)
    return out


def _linked_runs(runs: list[dict], identity: str) -> list[dict]:
    """Succeeded research runs of these pack bytes (their receipt identity) with a run id."""
    return [
        row
        for row in runs
        if _inputs(row).get("pack_sha256") == identity
        and row.get("state") == JOB_STATE_SUCCEEDED
        and _text((row.get("run") or {}).get("run_id")) is not None
    ]


def _research_link(linked: list[dict], digest: str | None) -> dict | None:
    """The newest linked run on the replayed dataset, else the newest linked run."""
    if not linked:
        return None
    same = [row for row in linked if _inputs(row).get("data_manifest_sha256") == digest]
    row = (same or linked)[-1]
    inputs = _inputs(row)
    return {
        "run_id": row["run"]["run_id"],
        "data_manifest_sha256": inputs.get("data_manifest_sha256"),
        "same_dataset": bool(same),
        "fee_bps": inputs.get("fee_bps"),
        "slippage_bps": inputs.get("slippage_bps"),
        "slippage_mult": inputs.get("slippage_mult"),
    }


# ---- classification ---------------------------------------------------------------


def _paper_view(bar: _PaperBar) -> dict:
    return {
        # A tick that cannot be read as one evaluation decided nothing this read can name, so not its first signal.
        "signal": None if bar.unreadable is not None else bar.signal,
        "position": bar.position,
        "action": bar.action,
        "stops": copy.deepcopy(bar.stops),
        "fill": copy.deepcopy(bar.fill),
    }


def _replay_view(bar: _ReplayBar) -> dict:
    return {
        "signal": bar.signal,
        "position": bar.position,
        "action": bar.action,
        # Why an actionable signal was not queued: ``stop_bar``, ``dataset_ends`` or a protection's code; else ``None``.
        "held_by": bar.held_by,
        "stop": copy.deepcopy(bar.stop),
        "fill": copy.deepcopy(bar.fill),
    }


def _row(
    bar_ts: int,
    cls: str,
    reason_code: str,
    *,
    side: str | None = None,
    reason: str | None = None,
    gate: tuple[str, str | None] | None = None,
    paper: _PaperBar | None = None,
    replay: _ReplayBar | None = None,
    comparisons: list[dict] | None = None,
) -> dict:
    return {
        "bar_ts": bar_ts,
        "class": cls,
        "side": side,
        "reason_code": reason_code,
        "reason": reason
        if reason is not None
        else REASON_TEXT.get(reason_code, GATE_TEXT.get(gate[0]) if gate else None),
        "gate": None if gate is None else {"code": gate[0], "journaled": gate[1], "text": GATE_TEXT[gate[0]]},
        "paper": None if paper is None else _paper_view(paper),
        "replay": None if replay is None else _replay_view(replay),
        "fill_comparisons": comparisons or [],
    }


def _comparisons(paper: _PaperBar, replay: _ReplayBar, bar_ts: int) -> list[dict]:
    """Paper fill beside modelled fill, for each kind of fill both sides made on this bar, in execution order."""
    out: list[dict] = []
    if len(paper.stops) == 1 and replay.stop is not None:
        stop = paper.stops[0]
        out.append(
            {
                "kind": "stop",
                "paper_price": stop["price"],
                "paper_qty": stop["qty"],
                "modelled_kind": "stop",
                "modelled_price": replay.stop["price"],
                "modelled_qty": replay.stop["qty"],
                "modelled_bar_ts": bar_ts,
            }
        )
    for action, kind in (("entered", "entry"), ("exited", "exit")):
        if paper.action == action and replay.action == action and paper.fill and replay.fill:
            out.append(
                {
                    "kind": kind,
                    "paper_price": paper.fill["price"],
                    "paper_qty": paper.fill["qty"],
                    "modelled_kind": replay.fill["kind"],
                    "modelled_price": replay.fill["price"],
                    "modelled_qty": replay.fill["qty"],
                    "modelled_bar_ts": replay.fill["bar_ts"],
                }
            )
    return out


def _replay_protection(replay: _ReplayBar) -> str | None:
    """The code of the pack protection that held the replay's entry on this bar; ``None`` for any other hold."""
    return None if replay.held_by in (None, "stop_bar", "dataset_ends") else replay.held_by


def _classify(bar_ts: int, paper: _PaperBar | None, replay: _ReplayBar | None, *, tf_ms: int) -> dict:
    """One bar's class, the side it applies to, and why."""
    if paper is None:
        return _row(bar_ts, CLASS_BAR_MISSING, "paper_tick_missing", side=SIDE_PAPER, replay=replay)
    if replay is None:
        return _row(bar_ts, CLASS_BAR_MISSING, "replay_bar_missing", side=SIDE_REPLAY, paper=paper)
    if paper.unreadable is not None:
        return _row(bar_ts, CLASS_UNKNOWN, paper.unreadable, side=SIDE_PAPER, paper=paper, replay=replay)
    both = {"paper": paper, "replay": replay}
    if paper.signal != replay.signal:
        return _row(bar_ts, CLASS_DECISION_DIFFERS, "signals_differ", **both)
    if paper.action == "sold_stop_unplaced":
        return _row(bar_ts, CLASS_DECISION_DIFFERS, "stop_unplaced_exit", **both)
    if paper.position != replay.position:
        fired = [stop["trigger_bar_ts"] for stop in paper.stops if stop["trigger_bar_ts"] is not None]
        if any(at > bar_ts for at in fired):
            reason = _POSITIONS_FORMING_STOP
        elif any(at < bar_ts for at in fired) and replay.stop is None:
            reason = _POSITIONS_EARLIER_STOP
        elif paper.stops and replay.stop is None:
            reason = _POSITIONS_PAPER_STOP
        elif replay.stop is not None and not paper.stops:
            reason = _POSITIONS_REPLAY_STOP
        else:
            reason = (
                f"Paper and the backtest came into this bar holding different positions "
                f"(paper {paper.position}, backtest {replay.position})."
            )
        return _row(bar_ts, CLASS_DECISION_DIFFERS, "positions_differ", reason=reason, **both)
    comparisons = _comparisons(paper, replay, bar_ts)
    actionable = (paper.signal == "entry" and paper.position == "flat") or (
        paper.signal == "exit" and paper.position == "long"
    )
    paper_acted = paper.action in ("entered", "exited")
    replay_acted = replay.action in ("entered", "exited")
    if paper_acted and replay_acted and replay.fill is not None and replay.fill["bar_ts"] != bar_ts + tf_ms:
        # The modelled fill is at the open of the dataset's next bar, after a gap: not the paper's next bar.
        return _row(
            bar_ts,
            CLASS_UNKNOWN,
            "replay_fill_after_gap",
            side=SIDE_REPLAY,
            comparisons=[c for c in comparisons if c["kind"] == "stop"],
            **both,
        )
    if not actionable or (paper_acted and replay_acted):
        return _row(bar_ts, CLASS_MATCH, "same_decision", comparisons=comparisons, **both)
    if not paper_acted:
        gate = _entry_gate(paper.detail) if paper.signal == "entry" else _exit_gate(paper.detail)
        if gate is not None:
            # Both held the entry under one rule: one decision, with paper's gate. Both holds stay listed.
            same = gate[0] == "intent_refused" and replay.held_by is not None
            same = same and _SAME_RULE.get(gate[1]) == replay.held_by
            return _row(
                bar_ts,
                CLASS_MATCH if same else CLASS_SIGNAL_GATED,
                "gated",
                side=SIDE_PAPER,
                gate=gate,
                comparisons=comparisons,
                **both,
            )
        if paper.signal == "exit":
            code, cls = "paper_exit_not_filled", CLASS_SIGNAL_WITHOUT_FILL
        elif _text(paper.detail.get("entry_coid")) is not None:
            # Only an entry past every gate, reconcile_blocked included, is given a coid.
            code, cls = "paper_entry_not_filled", CLASS_SIGNAL_WITHOUT_FILL
        else:
            code, cls = "entry_hold_not_journaled", CLASS_UNKNOWN
        return _row(bar_ts, cls, code, side=SIDE_PAPER, comparisons=comparisons, **both)
    if replay.held_by == "stop_bar":
        return _row(
            bar_ts,
            CLASS_SIGNAL_GATED,
            "gated",
            side=SIDE_REPLAY,
            gate=("stop_bar", None),
            comparisons=comparisons,
            **both,
        )
    if _replay_protection(replay) is not None:
        return _row(
            bar_ts,
            CLASS_SIGNAL_GATED,
            "gated",
            side=SIDE_REPLAY,
            gate=("protections", None),
            comparisons=comparisons,
            **both,
        )
    if replay.action == "entry_not_funded":
        return _row(
            bar_ts,
            CLASS_SIGNAL_WITHOUT_FILL,
            "replay_entry_not_funded",
            side=SIDE_REPLAY,
            comparisons=comparisons,
            **both,
        )
    return _row(bar_ts, CLASS_UNKNOWN, "dataset_ends", side=SIDE_REPLAY, comparisons=comparisons, **both)


def _hold(source: str, signal: str, code: str, rule: str, known: bool = True) -> dict:
    """A held decision: ``action`` is its code and ``text`` the rule it stands for. A code its field cannot
    record in this build reads ``unknown`` and is never echoed."""
    return {
        "source": source,
        "signal": signal,
        "action": code if known else UNKNOWN,
        "rule": rule,
        "text": CODE_TEXT[code] if known else UNKNOWN_CODE_TEXT,
    }


def _shown(row: dict) -> dict:
    """``row`` as the answer shows it: its gate names the code its tick journaled only when the gate's field can record
    that code in this build, and ``unknown`` otherwise, as the bar's hold does.

    ``_classify`` compares the journaled value itself, so an unknown code never agrees with the replay's rule. Any text
    an older, newer or damaged record holds there stays in the journal and never reaches an answer.
    """
    gate = row["gate"]
    field = _GATE_FIELDS.get(gate["code"]) if gate is not None else None
    if field is not None and gate["journaled"] not in FIELD_CODES[field]:
        gate["journaled"] = UNKNOWN
    return row


@dataclass(frozen=True)
class _ArmedRules:
    """The armed pack's entry protections, and the digest a paper tick that checked exactly them recorded.

    The pack is the armed bytes (the arm's sha256 is checked first), so these are the rules the replay ran. A tick
    reads the pack file as it finds it, so only its recorded ``protection_ref`` shows that it checked these.
    """

    rules: dict
    ref: str | None


def _whole(value: object) -> int | None:
    """A setting's whole number (the schema's integers, written ``2`` or ``2.0``); ``None`` for anything else."""
    if type(value) is float and value.is_integer():
        value = int(value)
    return value if type(value) is int else None


def _capital(bps: int | None) -> str | None:
    """Basis points of starting capital, exactly: ``10% of starting capital (1000 basis points)``."""
    if bps is None:
        return None
    whole, part = divmod(abs(bps), 100)
    percent = ("-" if bps < 0 else "") + str(whole) + (f".{part:02d}".rstrip("0") if part else "")
    return f"{percent}% of starting capital ({bps} basis point{'' if abs(bps) == 1 else 's'})"


def _setting(name: str, rule: object) -> str | None:
    """One configured protection in words, with the armed pack's own numbers; ``None`` when one cannot be read.

    Each says what ``domain.protections.assess`` does: a rule that triggers holds new entries on the bar of the
    last close and the next ``lock_bars`` bars. Money is fee-inclusive and measured against starting capital.
    """
    if not isinstance(rule, dict):
        return None
    lock, trades = _whole(rule.get("lock_bars")), _whole(rule.get("trades"))
    if lock is None:
        return None
    after = "the next bar" if lock == 1 else f"the next {lock} bars"
    if name == "cooldown":
        return f"holds new entries on the bar each trade closed on and {after}"
    if name == "stoploss_guard":
        stops = _whole(rule.get("stops"))
        if None in (trades, stops):
            return None
        when = (
            "the last trade ended at a stop"
            if trades == stops == 1
            else f"at least {stops} of the last {trades} trades ended at a stop"
        )
    elif name == "drawdown_lock":
        limit = _capital(_whole(rule.get("max_drawdown_bps")))
        if None in (trades, limit):
            return None
        # The window's running total starts at zero, so one trade is a drawdown only when it lost.
        when = (
            f"the net result on the last trade is a loss of at least {limit}"
            if trades == 1
            else f"the last {trades} trades' net results, added up in order from zero, end at least {limit} below "
            "their highest running total"
        )
    elif name == "low_profit_lock":
        floor = _capital(_whole(rule.get("min_profit_bps")))
        if None in (trades, floor):
            return None
        # Only a full window counts.
        when = (
            f"the net result on the last trade is below {floor}"
            if trades == 1
            else f"{trades} trades or more have closed and the net results of the last {trades} add up to less "
            f"than {floor}"
        )
    else:
        return None
    return f"holds new entries on the bar the last trade closed on and {after} when {when}"


def _settings(rules: dict, code: str) -> str | None:
    """The armed pack's settings behind a protection hold's ``code``, in words; ``None`` when none stands behind it.

    A lock names its own rule. A hold on evidence the rules could not check names every configured rule.
    """
    names = (code,) if code in _PROTECTION_RULES else _PROTECTION_RULES if code in _PROTECTION_EVIDENCE else ()
    parts = [_setting(name, rules[name]) for name in names if name in rules]
    if not parts or None in parts:
        return None
    return "As armed, this strategy " + "; ".join(parts) + "."


def _refusals(paper: _PaperBar | None, replay: _ReplayBar | None, armed: _ArmedRules | None = None) -> list[dict]:
    """What each side was due to do on this bar and recorded as held or unfunded, each from its own evidence.

    With the armed pack's protections (``armed``), a protection hold adds the settings behind it: the replay's
    always, since it ran the armed bytes; a paper tick's only when its record shows it checked those, and
    otherwise a sentence that says they are unknown.
    """
    out = []
    hold = _paper_hold(paper) if paper is not None else None
    if paper is not None and hold is not None:
        gate, code = hold
        field = _GATE_FIELDS.get(gate)
        held = _hold(SIDE_PAPER, paper.signal, code, gate, known=field is None or code in FIELD_CODES[field])
        if armed is not None and held["action"] in (*_PROTECTION_RULES, *_PROTECTION_EVIDENCE):
            checked = armed.ref is not None and paper.detail.get("protection_ref") == armed.ref
            held["text"] += " " + ((_settings(armed.rules, code) if checked else None) or SETTINGS_UNKNOWN)
        out.append(held)
    if replay is not None and replay.held_by == "stop_bar":
        out.append(_hold(SIDE_REPLAY, replay.signal, "stop_bar", "stop_bar"))
    protection = _replay_protection(replay) if replay is not None else None
    if protection is not None:
        held = _hold(SIDE_REPLAY, "entry", protection, "protections", known=protection in CODE_TEXT)
        settings = _settings(armed.rules, protection) if armed is not None and protection in CODE_TEXT else None
        if settings is not None:
            held["text"] += " " + settings
        out.append(held)
    if replay is not None and replay.action == "entry_not_funded":
        out.append(_hold(SIDE_REPLAY, "entry", "entry_not_funded", "entry"))
    return out


def _journal_refusals(
    home: Path,
    ticks: dict[int, list[dict]],
    uncertain: set[int],
    armed: kb_config.ArmedPack,
    armed_rules: _ArmedRules | None,
    query: RefusalQuery,
    journal: dict[str, int],
) -> dict:
    """The blocks this run's paper ticks recorded, listed as ``comparison.refusals`` lists them, when no replay ran.

    Each bar's paper holds are ``_refusals`` with no replay, read from the ticks a comparison reads and their verified
    evidence: no replay, wallet, candle or research result is read. Nothing is compared, so an item names no class and
    no comparison index. ``unknown`` counts the bars a comparison reads as unknown on paper's side (another run may
    have journaled the tick, more than one tick, quantities that cannot be read): a hold on them is not listed.
    """
    # Imported here: it imports this module. Its label says what both lists are: this run's own paper records.
    from krellbot.application.scheduled_decisions import LABEL as PAPER_RECORDS

    rows: list[dict] = []
    holds: list[list[dict]] = []
    unknown = 0
    for stamp in sorted(ticks):
        paper = None if stamp in uncertain else _paper_bar(ticks[stamp], armed, stamp, {}, {})
        if paper is None or paper.unreadable is not None:
            unknown += 1
        elif (paper.signal, paper.position, paper.action) == ("entry", "flat", "none"):
            # Evidence sets one hold, a reconciliation hold on an entry that did not happen (``_entry_gate``). No
            # other tick can hold on it, so only these ticks read it.
            paper = _with_evidence(home, paper, ticks[stamp][0], armed)
        rows.append({"bar_ts": stamp, "class": None})
        holds.append(_refusals(paper, None, armed_rules))
    listed = list_refusals(rows, holds, query, journal)
    for item in listed["items"]:
        del item["index"], item["class"]
    return {
        **listed,
        "label": PAPER_RECORDS,
        "bar_count": len(rows),
        "unknown": unknown,
        "run_sha256": _run_sha256(armed),
    }


def _holdout_withholds(
    home: Path, pack: dict, armed: kb_config.ArmedPack, tf: str, window: tuple[int, int]
) -> str | None:
    """Why no journal block of ``window`` may be listed: the strategy's locked holdout covers one of its bars
    (``WITHHELD_HOLDOUT_LOCKED``), or its lock store cannot be read (``WITHHELD_HOLDOUT_UNREADABLE``); else ``None``.

    A block on a holdout bar would show what the strategy did there, as a comparison of those bars reads
    ``holdout_locked``. Only a regular file is read, so a pipe or device at the store's path cannot block this read,
    and any failure to read it withholds the list: the answer keeps its notice.
    """
    key = holdout_lock_key(pack, venue=armed.venue, pair=armed.pair, timeframe=tf)
    if key is None:
        return None
    try:
        if not stat.S_ISREG(holdout_locks_path(home).stat().st_mode):
            return WITHHELD_HOLDOUT_UNREADABLE
    except FileNotFoundError:
        pass
    except OSError:
        return WITHHELD_HOLDOUT_UNREADABLE
    try:
        check_holdout_lock(
            home, key, declared=None, scored_from_ms=window[0], scored_to_ms=window[1], confirmation=False
        )
    except HoldoutLocksUnreadable:
        return WITHHELD_HOLDOUT_UNREADABLE
    except HoldoutLockRefusal:
        return WITHHELD_HOLDOUT_LOCKED
    except Exception:  # noqa: BLE001 - a store nested past the recursion limit, or any other failure to read it
        return WITHHELD_HOLDOUT_UNREADABLE
    return None


# ---- the projection ---------------------------------------------------------------


def _skeleton(armed: kb_config.ArmedPack) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": MODE,
        "basis": BASIS,
        "label": LABEL,
        "venue": armed.venue,
        "pair": armed.pair,
        "pack_id": armed.pack_id,
        "timeframe": None,
        "status": STATUS_UNAVAILABLE,
        "unavailable": None,
        "window": None,
        "dataset": None,
        "research_run": None,
        "replay": None,
        "counts": None,
        "bar_count": None,
        "bars": [],
        "bars_omitted": None,
        "model_differences": copy.deepcopy(MODEL_DIFFERENCES),
        "notes": [NOTE_MODELED_PX],
    }


def _tick_count(ticks: dict[int, list[dict]]) -> int:
    return sum(len(records) for records in ticks.values())


def _first_bar(armed: kb_config.ArmedPack, first_tick: int, tf_ms: int) -> int:
    """The first bar the paper run was due to evaluate: the bar forming at its arm, or its first tick's if earlier.

    A scheduled tick evaluates the latest closed bar, so the first one after
    the arm evaluates the bar that was forming at the arm (it starts at the
    arm time rounded down to the timeframe's grid), once it closes. A tick
    on an earlier bar (one run at the arm itself, or a replay of past candles)
    starts the comparison there instead. An arm with no recorded time starts
    it at the first tick.
    """
    if armed.armed_at_ts <= 0:
        return first_tick
    forming_at_arm = armed.armed_at_ts * 1000 // tf_ms * tf_ms
    return min(first_tick, forming_at_arm)


def _armed_pack(armed: kb_config.ArmedPack) -> tuple[dict | None, str | None]:
    """The armed pack, checked against the sha256 the arm recorded, or ``None`` and the code that says why not."""
    try:
        pack_bytes = Path(armed.pack_path).read_bytes()
    except OSError:
        return None, CODE_PACK_UNREADABLE
    if hashlib.sha256(pack_bytes).hexdigest() != armed.pack_sha256:
        return None, CODE_PACK_CHANGED
    try:
        pack = json.loads(pack_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        pack = None
    return (pack, None) if isinstance(pack, dict) else (None, CODE_PACK_UNREADABLE)


def _on_schedule(pack: dict, armed: kb_config.ArmedPack) -> bool:
    """Whether the armed pack is a recurring plan for this market that passes the plan check, as the tick runs one.

    ``recurring_plan`` first, as ``run.tick`` asks it: it claims nothing for a document it cannot read as a plan.
    """
    return (
        recurring_plan(pack)
        and not kb_pack_lint.check_document(pack)
        and any(market.get("venue") == armed.venue and market.get("pair") == armed.pair for market in pack["markets"])
    )


def _pack_refusal(pack: dict, armed: kb_config.ArmedPack) -> str | None:
    """Why the backtest cannot run this pack, as research refuses it (``ResearchService.run``); ``None`` if it can."""
    if kb_pack_lint.is_legacy(pack):
        return "legacy_pack_not_runnable"
    if kb_pack_lint.check(pack):
        return "invalid_pack"
    markets = pack.get("markets")
    if not any(
        isinstance(m, dict) and m.get("venue") == armed.venue and m.get("pair") == armed.pair
        for m in (markets if isinstance(markets, list) else [])
    ):
        return "pack_has_no_market"
    return None


def _unavailable(body: dict, code: str, *, refusal_code: str | None = None) -> dict:
    body["status"] = STATUS_UNAVAILABLE
    body["unavailable"] = {"code": code, "message": UNAVAILABLE_MESSAGES[code], "refusal_code": refusal_code}
    return body


@dataclass(frozen=True)
class ComparisonPage:
    """A zero-based window, or center the window on the first differing decision."""

    start: int | None
    limit: int

    def __post_init__(self) -> None:
        if self.start is not None and (type(self.start) is not int or self.start < 0):
            raise ValueError("Invalid start")
        if type(self.limit) is not int or not 1 <= self.limit <= BARS_LISTED_MAX:
            raise ValueError("Invalid limit")


def comparison_page(starts: list[str], limits: list[str]) -> ComparisonPage | None:
    """Validate query fields without opening any paper evidence. No fields keeps the v1 shape."""
    if not starts and not limits:
        return None
    if len(starts) > 1 or len(limits) > 1:
        raise ValueError("Repeated comparison parameter")

    def number(text: str) -> int:
        if not re.fullmatch(r"[0-9]{1,10}", text):
            raise ValueError("Invalid page parameter")
        return int(text)

    start = None if not starts or starts[0] == "first" else number(starts[0])
    return ComparisonPage(start, number(limits[0]) if limits else BARS_LISTED_MAX)


def _publish_rows(body: dict, rows: list[dict], page: ComparisonPage | None) -> None:
    counts = dict.fromkeys(CLASSES, 0)
    first = unknown = None
    for index, row in enumerate(rows):
        key = row["class"]
        counts[key] += 1
        if key == CLASS_MATCH:
            continue
        ref = {"index": index, "bar_ts": row["bar_ts"], "class": key, "reason_code": row["reason_code"]}
        if key == CLASS_UNKNOWN:
            unknown = unknown or ref
        else:
            first = first or ref

    total = len(rows)
    body.update(status=STATUS_COMPARED, counts=counts, bar_count=total)
    if page is None:
        body["bars"] = rows[-BARS_LISTED_MAX:]
    else:
        limit = page.limit
        latest = max(0, total - limit)
        focus = first or unknown
        if page.start is None:
            start = min(latest, max(0, focus["index"] - limit // 2)) if focus else latest
        else:
            start = min(total, page.start)
        body["comparison"] = {
            "version": "1",
            "attribution": attribute(rows, TF_MS[body["timeframe"]], body["window"]["from_bar_ms"]),
            "first_divergence": first,
            "first_unknown": unknown,
            "page": {
                "start": start,
                "limit": limit,
                "previous": max(0, start - limit) if start else None,
                "next": start + limit if start + limit < total else None,
            },
        }
        body["bars"] = rows[start : start + limit]
    body["bars_omitted"] = total - len(body["bars"])


def project_replay_compare(
    home: Path,
    *,
    venue: str,
    pair: str,
    page: ComparisonPage | None = None,
    read_runs: RunReader | None = None,
    variant: Callable[[ReplayInputs], dict] | None = None,
    read_history: HistoryReader | None = None,
    refusal_query: RefusalQuery | None = None,
) -> dict | None:
    """Classify every bar the paper run armed on ``(venue, pair)`` evaluated since arm; ``None`` for no paper arm.

    ``read_runs()`` returns the stored research runs' evidence rows
    (``JobManager.run_evidence``: each run record with its M29.2 coverage);
    without it no research run is linked and no user CSV is found, as the notes
    and a ``no_covering_dataset`` refusal say. A paged
    read also asks ``read_history`` (``JobManager.stored_backtest``) for the
    linked run's stored backtest, joined on the listed bars' times
    (``comparison_history.attach_history``), and one page of the decisions
    either side held across the whole interval that ``refusal_query``
    selects (``comparison_refusals.list_refusals``, every one when
    ``None``). A recurring-buy plan reads ``scheduled_plan``; its paged
    read lists the arm's schedule receipts instead, filtered by
    ``refusal_query.code`` alone. When no dataset covers the run, a paged
    read lists, as ``journal_refusals``, the decisions paper alone held,
    selected by ``refusal_query`` in the same way, or names in
    ``journal_withheld`` why the holdout hides them. See the module
    docstring. Read-only.
    """
    home = Path(home)
    armed = _paper_arm(home, venue, pair)
    if armed is None:
        return None
    body = _skeleton(armed)
    pack, unreadable = _armed_pack(armed)
    # A schedule's receipts need no replay, so on any venue it reads as one. A variant replays, so never.
    scheduled = variant is None and pack is not None and _on_schedule(pack, armed)
    if armed.venue not in REPLAY_VENUES and not scheduled:
        return _unavailable(body, CODE_VENUE_NOT_SUPPORTED)
    if pack is None:
        return _unavailable(body, unreadable)
    tf = pack.get("timeframe")
    body["timeframe"] = tf if isinstance(tf, str) else None

    skipped = kb_journal.Skipped()
    records = kb_journal.read_records_lenient(home, skipped)
    ticks = _evaluation_ticks(records, armed)
    if not ticks:
        return _unavailable(body, CODE_NO_TICKS)
    if not isinstance(tf, str) or tf not in TF_MS:
        body["window"] = {"from_bar_ms": min(ticks), "to_bar_ms": max(ticks), "paper_ticks": _tick_count(ticks)}
        return _unavailable(body, CODE_REPLAY_REFUSED, refusal_code="unsupported_timeframe")
    tf_ms = TF_MS[tf]
    window = (_first_bar(armed, min(ticks), tf_ms), max(ticks))
    body["window"] = {"from_bar_ms": window[0], "to_bar_ms": window[1], "paper_ticks": _tick_count(ticks)}
    if scheduled:
        _unavailable(body, CODE_SCHEDULED)
        if page is not None:
            # Imported here: it reads this module's codes and their rules.
            from krellbot.application.scheduled_decisions import project as project_schedule

            code = refusal_query.code if refusal_query is not None else None
            journal = unreadable_since(skipped, armed.armed_at_ts)
            body["scheduled"] = project_schedule(ticks, armed, pack, page, code, journal, records)
        return body
    refusal = _pack_refusal(pack, armed)
    if refusal is not None:
        return _unavailable(body, CODE_REPLAY_REFUSED, refusal_code=refusal)
    # Every typed reason above reads the ticks since the arm. A schedule's receipts carry their own arm number.
    ticks, uncertain = _own_ticks(home, records, ticks, armed)
    if not ticks:
        body["window"] = None
        return _unavailable(body, CODE_NO_TICKS)
    window = (_first_bar(armed, min(ticks), tf_ms), max(ticks))
    body["window"] = {"from_bar_ms": window[0], "to_bar_ms": window[1], "paper_ticks": _tick_count(ticks)}
    rules = pack.get("risk", {}).get("protections")
    armed_rules = _ArmedRules(rules, protection_ref(armed, rules)) if rules else None
    if armed_rules is not None:
        # Both sides hold entries under the pack's protections, so the backtest's entry gates are not none.
        for item in body["model_differences"]:
            if item["id"] == "entry_gates":
                item["paper"] += _PROTECTED_ENTRY_GATES["paper"]
                item["backtest"] = _PROTECTED_ENTRY_GATES["backtest"]

    identity = receipt_pack_sha256(strip_editor(pack))
    runs = _market_runs(read_runs(), armed, tf) if read_runs is not None else []
    linked = _linked_runs(runs, identity)
    linked_digests = {_inputs(row).get("data_manifest_sha256") for row in linked}
    datasets = _market_datasets(home, armed, tf, _recorded_digests(runs, armed, tf))
    for dataset in datasets:
        dataset.linked = dataset.digest in linked_digests
    chosen = _covering(datasets, window, tf)
    body["research_run"] = _research_link(linked, chosen.digest if chosen else None)
    if read_runs is None:
        body["notes"].append(NOTE_RUNS_NOT_READ)
    elif body["research_run"] is None:
        body["notes"].append(NOTE_NO_RESEARCH_RUN)
    if chosen is None:
        withheld = _holdout_withholds(home, pack, armed, tf, window) if page is not None else None
        if withheld is not None:
            body["journal_withheld"] = withheld
        elif page is not None:
            # No replay can run, so a paged read lists the blocks paper's own ticks recorded, and compares nothing.
            journal = unreadable_since(skipped, armed.armed_at_ts)
            body["journal_refusals"] = _journal_refusals(
                home, ticks, uncertain, armed, armed_rules, refusal_query or RefusalQuery(), journal
            )
        _unavailable(body, CODE_NO_COVERING_DATASET)
        if read_runs is None:
            body["unavailable"]["message"] = MESSAGE_NO_DATASET_FOUND
        return body

    candles, start = _replay_range(chosen, window, tf_ms)
    key = holdout_lock_key(pack, venue=armed.venue, pair=armed.pair, timeframe=tf)
    if key is not None:
        # The traded bars are scored, as a research run's are; history bars are only evaluated.
        try:
            check_holdout_lock(
                home,
                key,
                declared=None,
                scored_from_ms=candles[start].ts_ms,
                scored_to_ms=candles[-1].ts_ms,
                confirmation=False,
            )
        except HoldoutLockRefusal as exc:
            return _unavailable(body, CODE_HOLDOUT_LOCKED, refusal_code=exc.code)
    starting_cash = armed.starting_cash if armed.starting_cash is not None and armed.starting_cash > 0 else None
    if starting_cash is None:
        starting_cash = DEFAULT_STARTING_CASH
        body["notes"].append(NOTE_DEFAULT_CASH)
    fee_bps = _PAPER_TAKER_BPS[armed.venue]
    try:
        # A variant must pass every original pack, data and holdout check.
        if variant is not None:
            end = next((index for index, c in enumerate(candles) if c.ts_ms > window[1]), len(candles))
            inputs = ReplayInputs(
                venue, pair, strip_editor(pack), identity, chosen.digest, candles, start, starting_cash, fee_bps, end
            )
            return variant(inputs)
        replayed = _replay(strip_editor(pack), candles, start, starting_cash=starting_cash, fee_bps=fee_bps)
    except (ArithmeticError, OverflowError):
        return _unavailable(body, CODE_REPLAY_REFUSED, refusal_code="numeric_out_of_range")

    source_kind = _source_kind(chosen, armed, tf)
    body["dataset"] = {
        "data_manifest_sha256": chosen.digest,
        "source_kind": source_kind,
        "dataset_id": chosen.dataset_id,
        "coverage": _window_coverage(chosen, window, tf=tf, armed=armed, source_kind=source_kind),
    }
    history = candles[:start]
    body["replay"] = {
        "engine": "backtest",
        "engine_version": ENGINE_VERSION,
        "pack_sha256": identity,
        "data_manifest_sha256": chosen.digest,
        "history_from_ms": history[0].ts_ms if history else None,
        "history_bars": len(history),
        # Derived: grid slots between the first history bar and the first traded bar that the dataset lacks.
        "history_missing_count": ((candles[start].ts_ms - history[0].ts_ms) // tf_ms - len(history)) if history else 0,
        "trade_from_ms": candles[start].ts_ms,
        "to_ms": candles[-1].ts_ms,
        "fee_bps": fee_bps,
        "slippage_bps": SLIPPAGE_BPS,
        "slippage_mult": REPLAY_SLIPPAGE_MULT,
        "starting_cash": _exact(starting_cash),
    }
    body["notes"].append(NOTE_HISTORY)

    by_coid, stops = _wallet_fills(home, armed.venue, armed.pair)
    inside = {ts for ts in replayed if window[0] <= ts <= window[1]}
    rows = []
    refusals: list[list[dict]] = []
    missing: list[bool] = []
    for bar_ts in sorted(set(ticks) | inside):
        known = bar_ts in ticks and bar_ts not in uncertain
        paper = _read_paper(home, ticks[bar_ts], armed, bar_ts, by_coid, stops) if known else None
        replay = replayed.get(bar_ts) if bar_ts in inside else None
        if bar_ts in uncertain:
            row = _row(bar_ts, CLASS_UNKNOWN, "run_identity_unknown", side=SIDE_PAPER, replay=replay)
        else:
            row = _shown(_classify(bar_ts, paper, replay, tf_ms=tf_ms))
        if page is not None and paper is not None:
            detail = paper.detail if paper.unreadable is None else {}
            gate = detail.get("reconcile_blocked")
            price = _wallet_decimal(detail.get("modeled_px")) if paper.fill else None
            row["paper"]["reconcile_blocked"] = gate if type(gate) is bool else None
            row["paper"]["modeled_px"] = _exact(price) if price is not None and price > 0 else None
            row["paper"]["stop_change"] = detail.get("stop_change")
        if page is not None:
            refusals.append(_refusals(paper, replay, armed_rules))
            missing.append(_stop_missing(paper))
        rows.append(row)
    _publish_rows(body, rows, page)
    if page is not None:
        # A link or a later page checks that the run it was made for is still the one read.
        body["comparison"]["run_sha256"] = _run_sha256(armed)
        # Only expose the rules and evidence for the listed bars. No
        # descriptions, operator notes, pack paths or raw journal payloads.
        body["comparison"]["rules"] = {
            "timeframe": tf,
            "entry": pack.get("entry"),
            "exit": pack.get("exit"),
            "risk": {"stop": pack.get("risk", {}).get("stop")},
            "indicators": pack.get("indicators", {}),
        }
        listed = {row["bar_ts"]: row for row in body["bars"]}
        first = body["comparison"]["page"]["start"]
        attach_markers(rows, refusals, missing, first, first + len(body["bars"]))
        # A held bar says what its marker and the refusal list say: its own side's hold, in its code's sentence.
        for row, held in zip(body["bars"], refusals[first:]):
            own = [hold["text"] for hold in held if hold["source"] == row["side"]]
            if own:
                row["reason"] = own[0]
                if row["gate"] is not None:
                    row["gate"]["text"] = own[0]
        for stamp, row in listed.items():
            row["input"] = None
            if row["paper"] is not None:
                records = ticks[stamp]
                row["paper"]["journal_ms"] = records[0]["ts"] * 1000 if len(records) == 1 else None
        for candle in candles[start:]:
            if candle.ts_ms in listed:
                listed[candle.ts_ms]["input"] = {
                    key: _exact(getattr(candle, key)) for key in ("open", "high", "low", "close", "volume")
                }
        # The linked run's stored backtest, on the listed bars only, after every pack, data and holdout check.
        attach_history(body, listed, read_history)
        # The holds the markers show, across every bar, with what the journal read had to skip.
        journal = unreadable_since(skipped, armed.armed_at_ts)
        body["comparison"]["refusals"] = list_refusals(rows, refusals, refusal_query or RefusalQuery(), journal)
    return body


__all__ = [
    "BARS_LISTED_MAX",
    "BASIS",
    "CLASSES",
    "LABEL",
    "MODEL_DIFFERENCES",
    "REPLAY_HISTORY_BARS",
    "REPLAY_VENUES",
    "ComparisonPage",
    "comparison_page",
    "project_replay_compare",
]
