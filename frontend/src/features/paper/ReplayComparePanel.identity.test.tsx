import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReplayComparePanel } from "./ReplayComparePanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function serve(run: unknown) {
  vi.stubGlobal("fetch", async () => Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "demo",
    status: "compared", replay: {pack_sha256: "a".repeat(64), data_manifest_sha256: "b".repeat(64)},
    comparison: {
      version: "1", run_sha256: run, page: { start: 0, next: 1, previous: null }, rules: {},
      attribution: { coverage: { status: "observed" } },
    },
    bars: [{class:"match", reason:"Same action", bar_ts: 5000, paper:null, replay:null, gate:null, attribution:{}}],
    bar_count: 2, counts: {match: 2}, model_differences: [],
  }));
}

const panel = <ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="demo" />;

it("checks the run across pages even when the pack, dataset and window match", async () => {
  serve("c".repeat(64));
  render(panel);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  const next = await screen.findByRole("button", { name: "Later bars" });
  serve("d".repeat(64));
  fireEvent.click(next);
  expect((await screen.findByRole("alert")).textContent).toContain("evidence changed");
});

it("restores a journal link only for the same run", async () => {
  serve("c".repeat(64));
  const first = render(panel);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  const link = await screen.findByRole("link", {name:"Journal"});
  window.history.replaceState(null, "", link.getAttribute("href")!);
  first.unmount();
  const same = render(panel);
  expect(await screen.findByText("Same action")).toBeDefined();
  same.unmount();
  serve("d".repeat(64));
  render(panel);
  expect((await screen.findByRole("alert")).textContent).toContain("evidence changed");
});

it("refuses a run digest that is an array of strings", async () => {
  serve(["a".repeat(64)]);
  render(panel);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Cannot verify");
});
