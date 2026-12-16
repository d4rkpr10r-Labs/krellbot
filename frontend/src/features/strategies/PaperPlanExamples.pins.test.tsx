import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PaperPlanExamples } from "./PaperPlanExamples";
import examples from "./paperPlanExamples.json";

afterEach(cleanup);

it.each(Object.keys(examples))("compares two pinned runs for %s without modifying the original draft", key => {
  const pick = vi.fn();
  render(<PaperPlanExamples editor={{occupied:false,unsaved:null}} onPick={pick}/>);
  fireEvent.click(screen.getByText("Paper plan examples"));
  fireEvent.change(screen.getByLabelText("Example plan"), {target:{value:key}});
  fireEvent.click(screen.getByText("Compare two pinned runs"));
  const trial = within(screen.getByTestId("paper-plan-trial"));
  const size = trial.getByLabelText("Example size") as HTMLSelectElement;
  const before = trial.getByRole("status").textContent;
  expect(before).toContain("Original");
  expect(before).toMatch(/first (buy|sell)/i);
  expect(trial.getByText(/Synthetic hourly/i)).toBeTruthy();
  expect(trial.getAllByText(/^[0-9a-f]{64}$/)).toHaveLength(4);
  fireEvent.change(size,{target:{value:"1"}});
  expect(trial.getByRole("status").textContent).toContain("Smaller");
  expect(trial.getByRole("status").textContent).not.toBe(before);
  expect(pick).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"Use as new draft"}));
  expect(pick).toHaveBeenCalledWith(expect.objectContaining({pack:examples[key as keyof typeof examples]}));
});

it("resets a smaller trial when moving to a different product", () => {
  render(<PaperPlanExamples editor={{occupied:false,unsaved:null}} onPick={vi.fn()}/>);
  fireEvent.click(screen.getByText("Paper plan examples"));
  fireEvent.click(screen.getByText("Compare two pinned runs"));
  fireEvent.change(screen.getByLabelText("Example size"),{target:{value:"1"}});
  fireEvent.change(screen.getByLabelText("Example plan"), {target:{value:"basket"}});
  fireEvent.click(screen.getByText("Compare two pinned runs"));
  expect((screen.getByLabelText("Example size") as HTMLSelectElement).value).toBe("0");
  expect(screen.getByRole("status").textContent).toContain("BTC");
});
