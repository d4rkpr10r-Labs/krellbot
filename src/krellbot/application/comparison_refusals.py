"""Collect evidenced blockers by global input bar, independently of replay attribution."""

PROTECTIONS = {
    "cooldown": "The cooldown after a closed trade held new entries.",
    "stoploss_guard": "The number of recent stop exits reached the configured limit.",
    "drawdown_lock": "The drawdown on recent closed trades reached the configured limit.",
    "low_profit_lock": "Net profit across the required closed trades fell below the configured minimum.",
    "protection_unavailable": "The prior evidence needed to evaluate entry protections was unavailable.",
    "same_bar_stop": "A stop already fired on this paper bar. New entries were held.",
}

RULES = {
    **PROTECTIONS,
    "kill_switch": "The kill switch held new paper entries.",
    "entries_paused": "New buys were paused when this entry signal fired.",
    "entries_blocked": "The license gate held new entries.",
    "reconcile_blocked": "Order reconciliation must finish before another entry.",
    "daily_loss_limit": "The daily loss limit held new entries.",
    "loss_limit_unavailable": "The daily loss calculation was unavailable, so new entries were held.",
    "ownership_ambiguous": "This run's holdings could not be attributed safely.",
    "exits_held_by": "An unlinked sale on this market must be resolved before another exit.",
    "exits_pending": "An earlier exit was still pending.",
    "insufficient_cash": "The available quote cash could not fund this entry.",
    "minimum_not_met": "The sized order fell below the instrument minimum.",
    "metadata_unavailable": "The instrument rules needed to size this entry were unavailable.",
    "metadata_stale": "The instrument rules were stale at this entry.",
    "metadata_symbol_mismatch": "The instrument rules identified a different market.",
    "metadata_invalid": "The instrument rules could not be validated.",
    "stop_cancel_failed": "The protective stop could not be cancelled before selling.",
    "stop_cancel_unreconciled": "A prior stop cancellation must be reconciled before another order.",
    "stop_cancel_unwritable": "The pending stop cancellation could not be recorded.",
    "store_full": "Local storage was full. The order could not be recorded safely.",
    "store_busy": "The local order store was busy.",
    "store_corrupt": "The local order store failed its integrity checks.",
    "store_error": "The local order store could not complete the operation.",
    "insufficient_funds": "The order exceeded the available balance.",
    "order_minimum_not_met": "The order fell below the accepted minimum.",
    "rate_limit": "The request exceeded the allowed rate.",
    "entry_not_funded": "Replay cash could not fund an entry at the modeled price and costs.",
    "stop_bar": "Replay does not re-enter on a bar where its stop filled.",
    "unknown": "The journal recorded a refusal, but its precise rule is unknown.",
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
