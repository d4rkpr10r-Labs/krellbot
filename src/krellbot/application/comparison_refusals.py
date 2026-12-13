"""Collect evidenced blockers by global input bar, independently of replay attribution."""

PROTECTIONS = {
    "cooldown": "The cooldown after a closed trade held new entries. Check the most recent exit bar and the cooldown length.",
    "stoploss_guard": "The number of recent stop exits reached the configured limit. Check which stop exits fell within the lookback window.",
    "drawdown_lock": "The drawdown on recent closed trades reached the configured limit. Check the closed trade sequence and drawdown limit.",
    "low_profit_lock": "Net profit across the required closed trades fell below the configured minimum. Check the recent closed trades including fees.",
    "protection_unavailable": "The prior evidence needed to evaluate entry protections was unavailable. Check for missing or incomplete trade history.",
    "same_bar_stop": "A stop already fired on this paper bar. New entries were held. Check the stop fill and the next completed bar.",
}

PAPER_RULE_HOLDS = {
    "pinned_exits_only": "New buys were held. Only the verified exit rules were available. Check the original strategy file against the armed revision.",
    "paper_rules_unavailable": "New buys were held and verified exit rules were unavailable. Check the original strategy file and any open positions.",
}


def paper_rule_hold(detail: dict) -> str | None:
    if detail.get("entries_paused") is True:
        if detail.get("paper_rules") == "pinned_exits_only":
            return "pinned_exits_only"
        if detail.get("paper_rules") == "unavailable":
            return "paper_rules_unavailable"
    return None


RULES = {
    **PAPER_RULE_HOLDS,
    "invalid_nonce": "The request sequence number was rejected. Check the recorded order status and request sequence.",
    **PROTECTIONS,
    "kill_switch": "The kill switch held new paper entries. Check the freeze reason and open positions before considering any change.",
    "entries_paused": "New buys were paused when this entry signal fired. Check the run status and recent pause or close commands.",
    "entries_blocked": "The license gate held new entries. Check the license status for this run.",
    "reconcile_blocked": "Order reconciliation must finish before another entry. Check unresolved orders and their reconciliation status.",
    "daily_loss_limit": "The daily loss limit held new entries. Check the day’s loss and configured limit.",
    "loss_limit_unavailable": "The daily loss calculation was unavailable, so new entries were held. Check the starting balance and the day’s fill history.",
    "ownership_ambiguous": "This run's holdings could not be attributed safely. Check this arm’s receipts against the wallet balance.",
    "exits_held_by": "An unlinked sale on this market must be resolved before another exit. Check the sale receipt and order identity.",
    "exits_pending": "An earlier exit was still pending. Check the earlier exit’s final status.",
    "insufficient_cash": "The available quote cash could not fund this entry. Check available cash after fees and earlier fills.",
    "minimum_not_met": "The sized order fell below the instrument minimum. Check the rounded quantity and notional against the market minimums.",
    "metadata_unavailable": "The instrument rules needed to size this entry were unavailable. Check whether rules are available for this venue and pair.",
    "metadata_stale": "The instrument rules were stale at this entry. Check when the venue rules were last refreshed.",
    "metadata_symbol_mismatch": "The instrument rules identified a different market. Check the venue and pair on the instrument snapshot.",
    "metadata_invalid": "The instrument rules could not be validated. Check the instrument snapshot before relying on its limits.",
    "stop_cancel_failed": "The protective stop could not be cancelled before selling. Check whether the protective stop is still open.",
    "stop_cancel_unreconciled": "A prior stop cancellation must be reconciled before another order. Check the recorded cancellation and remaining stop quantity.",
    "stop_cancel_unwritable": "The pending stop cancellation could not be recorded. Check local storage and the current stop status.",
    "store_full": "Local storage was full. The order could not be recorded safely. Check available disk space.",
    "store_busy": "The local order store was busy. Check for another active writer.",
    "store_corrupt": "The local order store failed its integrity checks. Check the last verified backup before using the store.",
    "store_error": "The local order store could not complete the operation. Check the local storage error in diagnostics.",
    "insufficient_funds": "The order exceeded the available balance. Check the spendable balance and order fees.",
    "order_minimum_not_met": "The order fell below the accepted minimum. Check the accepted size and value limits for this market.",
    "rate_limit": "The request exceeded the allowed rate. Check the request cadence and retry delay.",
    "entry_not_funded": "Replay cash could not fund an entry at the modeled price and costs. Check the next open, replay balance and modeled costs.",
    "stop_bar": "Replay does not re-enter on a bar where its stop filled. Check the replay stop and the next eligible bar.",
    "unknown": "The journal recorded a refusal, but its precise rule is unknown. Check the original journal record for this bar.",
}


def collect(report: dict, *, index: int, stamp: int, paper, replay, entry_gate, exit_gate) -> None:
    def emit(source, signal, code):
        known = code if code in RULES else "unknown"
        report["rules"][known] = RULES[known]
        report["events"].append(
            {
                "index": index,
                "bar_ts": stamp,
                "signal": signal,
                "source": source,
                "code": known,
            }
        )

    if paper and paper.unreadable is None and paper.action == "none":
        gate = None
        if paper.signal == "entry" and paper.position == "flat":
            gate = entry_gate(paper.detail)
        if paper.signal == "exit" and paper.position == "long":
            gate = exit_gate(paper.detail)
        if gate:
            emit("paper", paper.signal, gate[1])
    if replay and replay.action == "entry_not_funded":
        emit("replay", "entry", "entry_not_funded")
    if replay and (replay.held_by == "stop_bar" or replay.held_by in PROTECTIONS):
        emit("replay", "entry", replay.held_by)
