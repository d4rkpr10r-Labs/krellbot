import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import plans from "../strategies/paperPlanExamples.json";
import { SavedRunSummary, SpotSummary, spotSummary } from "./RunSummary";

afterEach(cleanup);

it.each([plans.recurring, plans.scaled, plans.timed])(
  "distinguishes new limits from carried spending before starting $id", plan => {
    const bytes = JSON.stringify(plan);
    render(<SavedRunSummary revisionId="saved" market={plan.markets[0]}
      validated={{revision_id:"saved", state:"validated", bytes}} />);
    const panel = screen.getByTestId("paper-run-summary");
    const size = panel.querySelectorAll("dd")[2];
    expect(size.textContent).toMatch(/starting flat.*fresh budget/i);
    expect(size.textContent).toMatch(/keep an open position.*earlier purchases.*lower.*old.*new/i);
    expect(spotSummary(bytes).size).not.toMatch(/you (have|hold|own)|remaining cash/i);
    const more = panel.querySelector("details");
    expect(more?.querySelector("summary")?.textContent).toMatch(/open position/i);
    expect(more?.textContent).toMatch(/first fill.*average buy price.*completed sales/i);
    expect(more?.textContent).toMatch(/partial sale.*cannot add.*closed/i);
    expect(more?.textContent).toMatch(/waiting.*cancel/i);
    expect(more?.textContent).toMatch(/missing.*buy.*exit/i);
  });

it("resets the explanation when the selected plan, saved bytes or market become unusable", () => {
  const original = JSON.stringify(plans.timed);
  const view = render(<SpotSummary bytes={original} />);
  expect(screen.getByTestId("paper-run-summary").querySelector("details")).not.toBeNull();
  for (const bytes of [JSON.stringify(plans.grid), undefined, "{", original.replace('"every_bars":5', '"every_bars":0')]) {
    view.rerender(<SpotSummary bytes={bytes} />);
    expect(screen.getByTestId("paper-run-summary").querySelector("details")).toBeNull();
  }
  view.rerender(<SpotSummary bytes={original} market={{venue:"other",pair:"BTC-USD"}} />);
  expect(screen.getByTestId("paper-run-summary").querySelector("details")).toBeNull();
});
