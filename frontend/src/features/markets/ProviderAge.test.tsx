import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProviderAge } from "./ProviderAge";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const item = {
  market: "ABC",
  provider: "kalshi",
  at_ms: 1789999900000,
  identity: "a".repeat(64),
  scope: "local_receipt",
  mode: "rest",
  pairs: 1,
  paired_p95_ms: { rest: 10, stream: 5 },
  fallbacks: 1,
  stream: { attempts: 2, p95_ms: null, unknown: 1 },
  rest: { attempts: 2, p95_ms: 10, unknown: 0 },
};

function open(body: unknown) {
  const fetch = vi.fn().mockResolvedValue(Response.json(body));
  vi.stubGlobal("fetch", fetch);
  render(<ProviderAge />);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Local book age"));
  return fetch;
}

it("keeps the observed denominator, unknown deliveries and age scope visible", async () => {
  const fetch = open({ source: "public_worker_v1", items: [item] });
  const table = await screen.findByRole("table");
  expect(table.textContent).toContain("Local receipt");
  expect(table.textContent).toContain("unknown");
  expect(table.textContent).toContain("10 ms");
  expect(table.textContent).toContain("1 / 30");
  expect(fetch.mock.calls[0][0]).toBe("/api/v1/observation-age");
});

it("refuses a fixture report or contradictory automatic selection", async () => {
  open({ source: "fixture", items: [item] });
  expect((await screen.findByRole("alert")).textContent).toContain("unavailable");
  cleanup();
  open({ source: "public_worker_v1", items: [{ ...item, mode: "stream" }] });
  expect((await screen.findByRole("alert")).textContent).toContain("unavailable");
});
