import { expect, it } from "vitest";
import { emptyAlerts, observeRuns } from "./marketAlertState";

const start = { ...emptyAlerts, settings: { ...emptyAlerts.settings, runsSince: 1 } };
function summary(time: number, coid?: string) {
  return { run_id: "paper", market_id: "A", provider: "kalshi" as const, last_check_ms: time,
    last_decision: { status: "filled", intent: "buy_yes", order: coid ? { coid } : null } };
}

it("deduplicates a receipt across checks but distinguishes fills at the same millisecond", () => {
  const first = observeRuns(start, [summary(2, "one")]);
  expect(first.items).toHaveLength(1);
  const repeated = observeRuns(first, [summary(3, "one")]);
  expect(repeated).toBe(first);
  const second = observeRuns(repeated, [summary(3, "two")]);
  expect(second.items).toHaveLength(2);
  expect(second.items[0].id).not.toBe(second.items[1].id);
  expect(observeRuns({ ...second, items: [] }, [summary(4, "one")]).items).toHaveLength(0);
});

it("does not mint new fills from the observation clock on legacy summaries", () => {
  expect(observeRuns(start, [summary(2), summary(3)]).items).toHaveLength(1);
});
