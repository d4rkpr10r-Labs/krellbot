import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { createHttpClient } from "./client";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("keeps extended limits opt-in and sends the declared cost pairs", async () => {
  const client: ResearchClient = {
    submitRun: vi.fn(),
    cancelJob: vi.fn(),
    getResult: vi.fn(),
    getResultDownload: vi.fn(),
    getJob: vi.fn().mockResolvedValue({ id: "wf", state: "succeeded" }),
    getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "SUIUSD" }]),
    submitWalkForward: vi.fn().mockResolvedValue({ id: "wf", state: "running" }),
    getWalkForward: vi.fn().mockResolvedValue(null),
  };
  render(<ResearchView client={client} revisionId="rev" />);
  await waitFor(() => expect(client.getPackMarkets).toHaveBeenCalled());
  fireEvent.change(screen.getByLabelText(/dataset path/i), { target: { value: "synthetic.csv" } });
  fireEvent.click(screen.getByTestId("research-walk-forward-disclosure-toggle"));
  fireEvent.change(screen.getByLabelText("In-sample bars"), { target: { value: "8" } });
  fireEvent.change(screen.getByLabelText("Out-of-sample bars"), { target: { value: "2" } });
  fireEvent.click(screen.getByLabelText("Expanded walk-forward"));
  const costs = screen.getByLabelText("Fee and slippage pairs in basis points");
  fireEvent.change(costs, { target: { value: "10/5,10/5" } });
  fireEvent.click(screen.getByTestId("research-walk-forward-run"));
  expect(client.submitWalkForward).not.toHaveBeenCalled();
  fireEvent.change(costs, { target: { value: "10/5,10/10,20/5,20/10" } });
  fireEvent.click(screen.getByTestId("research-walk-forward-run"));
  await waitFor(() => expect(client.submitWalkForward).toHaveBeenCalledOnce());
  const request = vi.mocked(client.submitWalkForward!).mock.calls[0][0];
  expect(request.profile).toBe("expanded_v1");
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: "wf", state: "running" })));
  vi.stubGlobal("fetch", fetcher);
  await createHttpClient().submitWalkForward!(request);
  const body = JSON.parse(fetcher.mock.calls[0][1].body);
  expect(body.profile).toBe("expanded_v1");
  expect(body.cost_scenarios).toHaveLength(4);
  expect(body.cost_scenarios[3]).toEqual({ fee_bps: 20, slippage_bps: 10 });
  expect(body).not.toHaveProperty("fee_bps");
});
