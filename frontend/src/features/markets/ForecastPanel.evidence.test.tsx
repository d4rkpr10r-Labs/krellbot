import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const local = {
  provider:"kalshi", market_id:"BINARY", horizon:"resolution", outcome:"pending",
  probability_yes:"0.750000000000", source:"Local Beta-Bernoulli v1", input_version:"operator-counts-v1/8/10",
  as_of_ms:1000, expires_at_ms:2000,
};

async function open(rows:object[]) {
  vi.stubGlobal("fetch", vi.fn(async (url:string) => {
    if (url.endsWith("/assessment/scores")) return Response.json({state:"unlocked"});
    if (url.endsWith("/observe")) return new Response(null,{status:400});
    return Response.json({forecasts:rows});
  }));
  render(<ForecastPanel />);
  fireEvent.click(screen.getByText("Forecast evaluation"));
  fireEvent.click(await screen.findByText(/Local declarations/));
}

it("separates reviewed model calculations from source-only claims", async () => {
  await open([{...local,model_review_sha256:"a".repeat(64)}, {...local,market_id:"CLAIM"},
    {...local,market_id:"BAD",model_review_sha256:"garbled"}]);
  expect(screen.getAllByText(/Reviewed local calculation/)).toHaveLength(1);
  expect(screen.getAllByText(/Model origin unverified/)).toHaveLength(2);
  expect(screen.getByText(/Reviewed local calculation/).textContent).toContain("75");
});

it("explains failed public checks without reporting a settlement", async () => {
  await open([local]);
  fireEvent.click(screen.getByText("Check outcome for BINARY"));
  expect((await screen.findByRole("alert")).textContent).toMatch(/fresh public outcome/i);
  expect(screen.queryByText(/settled/)).toBeNull();
});

it("permits a last public check of a settled contract before lock", async () => {
  await open([{...local,outcome:"settled"}]);
  fireEvent.click(screen.getByText("Recheck outcome for BINARY"));
  await screen.findByRole("alert");
  expect(screen.getByText(/BINARY · resolution · settled/)).toBeTruthy();
});
