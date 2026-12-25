/**
 * What 'Stop paper run', 'Pause new buys' and 'Close position' do today, said
 * the same way beside every such control (StatusPanel, FleetArmedList,
 * ArmedRecordsList). Button labels and aria-labels stay as they are; controls
 * point at this text with `aria-describedby`.
 *
 * Engine evidence:
 * - Stop paper run is `paper.disarm`: `PaperService.disarm` removes the armed
 *   record and keeps an exit-only manager for a held position until flat.
 * - Close position is `positions.close`: `run.close_position` (the pair typed
 *   back) cancels the pair's stop, sells only the quantity this strategy owns
 *   and holds new entries with `closed_by_operator_at` until resume.
 * - Pause new buys sets `entries_paused`: `run.tick` suppresses the entry
 *   branch while the exit, stop-repair and `raise_stop` branches still run.
 */

export const STOP_RUN_DISCLOSURE =
  "Stop paper run keeps managed exits by default. New buys end. On each paper tick, the strategy manages exits and stops until its position is sold. To sell now, use Close position in Paper controls first. Stop the run after the sale is confirmed.";

export const PAUSE_NEW_BUYS_DISCLOSURE =
  "Pause new buys stops new entries only. Exits, stop repair and stop raises keep running.";

export const CLOSE_POSITION_DISCLOSURE =
  "Close position cancels the resting stop, then sells only the quantity this strategy owns on this pair, never other holdings of the same coin. New buys stay paused until you resume them.";

export const LIVE_CLOSE_POSITION_DISCLOSURE =
  "Close position sells real coins at your exchange. It first cancels this run's own stop, then sends a market sell for only the quantity this strategy owns on this pair, never other holdings of the same coin. If the exchange refuses the sell, the position has no stop. Krellbot tries to replace it at the next check of this run. Check the stop at the exchange. After a close this run buys nothing more until it is stopped and armed again, and Krellbot cannot stop a live run yet.";
