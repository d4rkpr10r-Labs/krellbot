/**
 * The two engine calls Guided makes beyond the paper client (M39.13), both
 * on existing routes with the loopback session (cookie + CSRF header), as
 * the Advanced panel and the first-run wizard make them:
 *
 * - `risk.set_daily_loss_limit` through `POST /api/v1/commands`, sent once
 *   after a confirmed arm when the person chose a limit (`paper.arm` takes
 *   none). Never retried.
 * - the armed run's timeframe from `GET /api/v1/paper/assumptions`.
 */
import { getCsrf } from "../../session";
import type { PaperCommandResult, PaperStatusSelect } from "../paper/client";

export type SetDailyLossLimit = (venue: string, pair: string, pct: string) => Promise<PaperCommandResult>;

export type LoadTimeframe = (select: PaperStatusSelect) => Promise<string | null>;

export const setDailyLossLimit: SetDailyLossLimit = async (venue, pair, pct) => {
  const response = await fetch("/api/v1/commands", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command: "risk.set_daily_loss_limit",
      payload: { venue, pair, pct },
    }),
  });
  if (!response.ok) {
    throw new Error(`risk.set_daily_loss_limit failed: ${response.status}`);
  }
  return (await response.json()) as PaperCommandResult;
};

/** The armed record's pack timeframe, or null when the engine gives none. */
export const loadTimeframe: LoadTimeframe = async (select) => {
  const params = new URLSearchParams({ venue: select.venue, pair: select.pair });
  const response = await fetch(`/api/v1/paper/assumptions?${params.toString()}`, {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    throw new Error(`paper assumptions failed: ${response.status}`);
  }
  const body = (await response.json()) as { timeframe?: unknown };
  return typeof body.timeframe === "string" && body.timeframe !== "" ? body.timeframe : null;
};
