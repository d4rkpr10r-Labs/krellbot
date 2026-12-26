/**
 * A scheduled plan's bar where an indicator in its rules has no value is
 * warm-up in `pack/evaluate`, even mid-run. scheduledNoValueExamples.json
 * lists the sentence the review shows for each kind of plan, once;
 * tests/test_scheduled_bar_without_an_indicator_value.py proves each part
 * of each sentence with the real offline tick.
 */
import { expect, it } from "vitest";
import crossover from "../../../../src/krellbot/packs/examples/starter-dual-ma-crossover.json";
import { spotSummary } from "./RunSummary";
import examples from "./scheduledNoValueExamples.json";

const WAITING = "While a limit waits, due bars place no other, and it can still buy after the rule stops holding.";
const plan = (execution: object) => JSON.stringify({ ...crossover, schema_version: 1.1, id: "gaps", execution });

it("says what a bar without an indicator value does, right after what a waiting limit does and before the exit rule", () => {
  for (const { id, execution, sentence } of examples.plans) {
    const { trigger } = spotSummary(plan(execution), crossover.markets[0]);
    const resting = execution.entries.some(row => row.order_type === "limit" && row.time_in_force !== "ioc");
    expect([id, trigger.split(sentence).length]).toEqual([id, 2]);
    expect([id, trigger.includes(`${resting ? `${WAITING} ` : ""}${sentence} Sell when `)]).toEqual([id, true]);
  }
});
