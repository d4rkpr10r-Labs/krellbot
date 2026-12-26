import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";
import { MarketsView } from "./MarketsView";
import { examples, field, fill, held, json, openEstimate, OTHER, reviewed, settle, TYPED, workstation } from "./forecastEstimateFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); history.replaceState({}, "", "/"); });

const FIELDS = ["provider", "contract", "cases", "yes", "source", "asOf", "expires"] as const;
const CONFIRM = { inputs: examples.inputs, confirm: examples.preview.sha256 };

it("keeps every value fixed while the estimate is worked out, and drops an answer for values that changed anyway", async () => {
  const slow = held();
  const server = workstation({ preview: () => slow.reply });
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  expect(screen.getByRole("status").textContent).toBe("Working out the estimate…");
  for (const name of FIELDS) expect(field(name).disabled).toBe(true);
  // Should an edit land all the same, the answer for the earlier values is never offered for review.
  fill({ provider: OTHER.provider, contract: OTHER.contract });
  slow.release(json(examples.preview));
  const notice = await screen.findByText(/^The values changed while the estimate was worked out\./);
  expect(document.activeElement).toBe(notice);
  expect(screen.queryByText(/^Register this forecast for/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Register forecast" })).toBeNull();
  expect(server.posts()).toEqual([{ inputs: examples.inputs }]);
});

it("registers only the contract last reviewed, whatever was reviewed before it", async () => {
  // As the workstation would list the other contract once registered.
  const listed = { forecasts: [{ ...examples.list_after.forecasts[0], ...examples.other_preview.forecast }] };
  const server = workstation({ list: (_, nth) => json(nth > 1 ? listed : examples.list_before) });
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  await reviewed();
  fill(OTHER);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  expect((await reviewed()).textContent).toMatch(/^Register this forecast for Kalshi · KXRATE-26JAN at resolution\?/);
  fireEvent.click(screen.getByRole("button", { name: "Register forecast" }));
  await screen.findByText(/^Registered the estimate for Kalshi KXRATE-26JAN at resolution\. It is listed/);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(server.posts()).toEqual([
    { inputs: examples.inputs },
    { inputs: examples.other_inputs },
    { inputs: examples.other_inputs, confirm: examples.other_preview.sha256 },
  ]);
});

it("sends the reviewed values while a registration is pending, whatever happens to the form meanwhile", async () => {
  const slow = held();
  const server = workstation({ confirm: () => slow.reply, list: (_, nth) => json(nth > 1 ? examples.list_after : examples.list_before) });
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  await reviewed();
  fireEvent.click(screen.getByRole("button", { name: "Register forecast" }));
  expect(screen.getByRole("status").textContent).toBe("Registering the forecast…");
  for (const name of FIELDS) expect(field(name).disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Review estimate" }) as HTMLButtonElement).disabled).toBe(true);
  fill(OTHER);
  slow.release(json(examples.registered));
  await screen.findByText(/^Registered the estimate for Polymarket 123 at resolution\. It is listed/);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(server.posts()).toEqual([{ inputs: examples.inputs }, CONFIRM]);
});

it("drops a registration's answer once the panel closes, and the reopened panel reads what is stored", async () => {
  const slow = held();
  const server = workstation({ confirm: () => slow.reply });
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  await reviewed();
  fireEvent.click(screen.getByRole("button", { name: "Register forecast" }));
  const toggle = screen.getByRole("button", { name: "Forecast evaluation" });
  fireEvent.click(toggle);
  slow.release(json(examples.registered));
  await settle();
  expect(screen.queryByText(/^Registered the estimate/)).toBeNull();
  fireEvent.click(toggle);
  await screen.findByRole("heading", { name: /Declare forecasts/ });
  // A fresh form, and nothing more was sent for any contract.
  fireEvent.click(screen.getByText("Estimate a forecast from past outcomes"));
  expect(field("contract").value).toBe("");
  expect(server.posts()).toEqual([{ inputs: examples.inputs }, CONFIRM]);
});

it("keeps the reviewed contract when Markets switches provider while the estimate is read and while it is saved", async () => {
  const reading = held();
  const saving = held();
  const server = workstation({
    preview: () => reading.reply,
    confirm: () => saving.reply,
    list: (_, nth) => json(nth > 1 ? examples.list_after : examples.list_before),
  }, () => json({ origin: "Fixture", observed_at_ms: 100, stale: false, markets: [], next_cursor: null }));
  render(<MarketsView />);
  await screen.findByText("No contracts on this page.");
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  // The Markets provider is not the estimate's: switching it changes nothing in the panel.
  const markets = screen.getByLabelText("Provider") as HTMLSelectElement;
  fireEvent.change(markets, { target: { value: "kalshi" } });
  reading.release(json(examples.preview));
  expect((await reviewed()).textContent).toMatch(/^Register this forecast for Polymarket · 123 at resolution\?/);
  fireEvent.click(screen.getByRole("button", { name: "Register forecast" }));
  fireEvent.change(markets, { target: { value: "polymarket" } });
  fireEvent.change(markets, { target: { value: "kalshi" } });
  saving.release(json(examples.registered));
  await screen.findByText(/^Registered the estimate for Polymarket 123 at resolution\. It is listed/);
  expect(markets.value).toBe("kalshi");
  expect(server.posts()).toEqual([{ inputs: examples.inputs }, CONFIRM]);
});
