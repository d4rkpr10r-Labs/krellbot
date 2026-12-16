import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import examples from "../strategies/paperPlanExamples.json";
import { explainPack } from "../strategies/explainPack";
import { SavedRunSummary, spotSummary } from "./RunSummary";

afterEach(cleanup);
const encode = JSON.stringify;
const { recurring, scaled, timed } = examples;

it.each([recurring, scaled, timed])("reviews the saved paper instructions for $id", pack => {
  const bytes = encode(pack);
  render(<SavedRunSummary revisionId="saved" market={pack.markets[0]}
    validated={{revision_id: "saved", state: "validated", bytes}} />);
  const fields = screen.getByTestId("paper-run-summary").querySelectorAll("dd");
  expect(fields).toHaveLength(5);
  expect(fields[0].textContent).toMatch(/Kraken.*SUI\/USD.*1h/);
  expect(fields[1].textContent).toMatch(/average.*2 bars.*0/);
  expect(fields[2].textContent).toContain(pack.execution.budget_schedule.installment_quote);
  expect(fields[2].textContent).toContain(pack.execution.budget_schedule.cap_quote);
  expect(fields[2].textContent).toContain("10% of starting cash");
  expect(fields[3].textContent).toMatch(/whole paper balance.*15%.*cannot guarantee/);
  expect(fields[4].textContent).toMatch(/freeze.*minimum.*cap/i);
  expect(explainPack(bytes, "saved").allocation.text).not.toContain("per entry");
});

it("displays the declared terms even if a familiar example has been edited", () => {
  const budget_schedule = {every_bars:3, installment_quote:"8.50", cap_quote:"34.000001"};
  const pack = {...recurring, execution: {...recurring.execution, budget_schedule}};
  const review = spotSummary(encode(pack));
  expect(review.trigger).toMatch(/every 3 bars/);
  expect(review.size).toMatch(/8\.50.*34\.000001/);
  expect(review.blocks).toMatch(/missed.*not.*back/i);
  expect(review.trigger).not.toMatch(/target|limit|trail/i);
  expect(spotSummary(encode(pack), {venue:"kraken",pair:"XBTUSD"}).size).toBe("Unknown");
});

it("shows a split cycle, price targets and the trailing distance", () => {
  const review = spotSummary(encode(scaled));
  expect(review.size).toMatch(/40%.*60%/);
  expect(review.trigger).toMatch(/30%.*5%.*70%.*10%.*average buy price/);
  expect(review.loss).toMatch(/trail.*2%/i);
});

it("distinguishes a limit deadline from the exit measured from the first fill", () => {
  const review = spotSummary(encode(timed));
  expect(review.trigger).toMatch(/every 5 bars.*limit.*10.*2 bars.*6 bars.*first fill/i);
  expect(review.blocks).toMatch(/modeled price/i);
});

const {entries, budget_schedule} = recurring.execution;
it.each([
  null, {}, {...recurring.execution, unknown:true},
  {entries, budget_schedule:{...budget_schedule, every_bars:0}},
  {entries, budget_schedule:{...budget_schedule, cap_quote:"24.999999999999"}},
  {entries, budget_schedule:{...budget_schedule, installment_quote:"1e1"}},
  {entries, budget_schedule:{...budget_schedule, cap_quote:"60\n"}},
  {entries:[null], budget_schedule},
  {...scaled.execution, take_profits:[{weight_bps:10000,gain_bps:0}]},
  {...scaled.execution, trailing_stop_bps:"2"},
  {...timed.execution, limit_model:"unknown"},
  {...timed.execution, entries:[{...timed.execution.entries[0], timeout_bars:null}]},
  {...timed.execution, time_exit_bars:-1},
  {...recurring.execution, entries:[{...entries[0],weight_bps:9999}]},
])("withholds unsupported or malformed schedule %j", execution => {
  const review = spotSummary(encode({...recurring, execution}));
  expect(review.size).toBe("Unknown");
  expect(review.trigger).toBe("Unknown");
  expect(review.blocks).toMatch(/could not be verified/);
});

it("limits the loss explanation to new purchases and never repeats limit instructions", () => {
  const preview = spotSummary(encode(timed));
  expect(preview.loss).toMatch(/lose all.*spent.*fees/i);
  expect(preview.loss).toContain("whole paper balance only");
  expect(preview.size).not.toContain("expires");
  expect(preview.size).toMatch(/including fees/);
});

it("preserves large budgets at the final decimal place", () => {
  const {execution} = timed;
  const budget_schedule = {every_bars:1, installment_quote:"999999999999.999999999998",
    cap_quote:"999999999999.999999999999"};
  const defined = {...execution,budget_schedule};
  expect(spotSummary(encode({...timed,execution:defined})).size).toContain(budget_schedule.cap_quote);
  const reverse = {...defined, budget_schedule:{...budget_schedule,cap_quote:"999999999999.999999999997"}};
  expect(spotSummary(encode({...timed,execution:reverse})).size).toBe("Unknown");
});

it("distinguishes a resting limit from an immediate attempt", () => {
  expect(spotSummary(encode(timed)).trigger).toMatch(/later closes.*between.*signal fades/);
  const immediate = {...timed.execution.entries[0],time_in_force:"ioc",timeout_bars:undefined};
  const next = {...timed, execution:{...timed.execution,entries:[immediate]}};
  expect(spotSummary(encode(next)).trigger).not.toContain("later closes");
  expect(spotSummary(encode(next)).trigger).toContain("this check only");
});

it.each([{cooldown_bars:2}, {version:1, cooldown:{lock_bars:2}}])(
  "names the source of the trailing high and never ignores protections %j", protections => {
  const pack = {...scaled,risk:{...scaled.risk,protections}};
  const review = spotSummary(encode(pack));
  expect(review.loss).toMatch(/entry close.*bar high.*cannot loosen/);
  expect(review.blocks).toMatch(/cash.*cooldown/i);
  if ("cooldown_bars" in protections) expect(review.blocks).toMatch(/unknown/i);
  else expect(review.blocks).toContain("cooldown of 2 bars");
  expect(spotSummary(encode(recurring)).blocks).not.toContain("cooldown");
});
