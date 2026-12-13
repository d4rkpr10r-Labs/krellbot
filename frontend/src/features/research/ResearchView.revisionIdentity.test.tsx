import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

afterEach(cleanup);

it("keeps exactly one revision and equity panel when a window correction is refused", async () => {
  const job = "saved-revision";
  const submit = vi.fn(async () => ({ id: job, state: "queued" as const }));
  const client: ResearchClient = {
    submitRun: submit,
    cancelJob: async () => undefined,
    getJob: async () => ({ id: job, state: "succeeded" }),
    getResultDownload: async () => new Response("{}"),
    getTimedEquity: async () => ({}),
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({ length: 8 }, (_, index) => ({
        bar_ts: 10000 + index, input: { close: 10 + index }, conditions: [],
      })),
    }),
  };
  render(<ResearchView client={client} />);
  for (const [label, value] of [[/dataset path/i, "fixture.csv"], [/fee basis points/i, "10"], [/^from$/i, "0"], [/^to$/i, "100000"]] as const) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  const run = screen.getByRole("button", {name:/^run$/i});
  fireEvent.click(run);
  const trace = await screen.findByTestId("research-trace-scroll");
  fireEvent.click(within(trace).getByRole("button", { name: "10000" }));
  const result = screen.getByTestId("research-result");
  const original = result.textContent;
  fireEvent.change(screen.getByLabelText(/^from$/i), {target:{value:"100000"}});
  fireEvent.change(screen.getByLabelText(/^to$/i), {target:{value:"0"}});
  fireEvent.click(run);
  await screen.findByRole("alert");
  expect(submit).toHaveBeenCalledTimes(1);
  expect(within(result).getAllByRole("button", {name:"Compare saved revisions"})).toHaveLength(1);
  expect(within(result).getAllByRole("button", {name:"Load timed equity"})).toHaveLength(1);
  expect(result.textContent).toBe(original);
});
