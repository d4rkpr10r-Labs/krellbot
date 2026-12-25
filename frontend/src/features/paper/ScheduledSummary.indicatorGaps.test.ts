/**
 * A scheduled plan's exit rule is read only on bars where every indicator in
 * its rules has a value (`pack/evaluate` calls any other bar warm-up, even
 * mid-run). tests/test_scheduled_bar_without_an_indicator_value.py proves the
 * sentence with the real offline tick.
 */
import { expect, it } from "vitest";
import crossover from "../../../../src/krellbot/packs/examples/starter-dual-ma-crossover.json";
import { spotSummary } from "./RunSummary";

const SENTENCE = "On a closed bar where an indicator in the rules has no value, no buy is placed and the exit rule " +
  "cannot sell; the stop still can.";
const market = { order_type: "market", time_in_force: "ioc", weight_bps: 10000 };
const plan = (execution: object) => JSON.stringify({ ...crossover, schema_version: 1.1, id: "gaps", execution });

it("says every scheduled plan's bars without an indicator value place no buy and cannot sell by the exit rule", () => {
  const schedule = { every_bars: 2, installment_quote: "25", cap_quote: "60" };
  for (const execution of [
    { entries: [market], budget_schedule: schedule },
    { entries: [market], budget_schedule: schedule, take_profits: [{ gain_bps: 500, weight_bps: 10000 }], trailing_stop_bps: 200 },
    { entries: [market], budget_schedule: schedule, time_exit_bars: 6 },
  ]) {
    const { blocks } = spotSummary(plan(execution), crossover.markets[0]);
    expect(blocks).toContain(`A run started while this strategy holds a position buys nothing until it sells. ${SENTENCE}`);
  }
});
