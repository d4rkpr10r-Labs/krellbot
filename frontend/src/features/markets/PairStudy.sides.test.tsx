import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each(["yes", "no"])("rejects two %s legs even when Kalshi matches the request", async side => {
  const sha256 = "e".repeat(64);
  const item = {
    kalshi: "KX-1", polymarket: "123", shared_words: ["btc"], orientation: "same",
    review_sha256: sha256, review: "unreviewed", equivalent: false, blocked: [],
    quotes: { kalshi: null, polymarket: null },
  };
  const leg = { side, status: "filled", filled: "5", fee: "0.08", debit: "2.53", currency: "USD" };
  const request = vi.fn(async (path: string, _init: RequestInit) => {
    if (path.endsWith("candidates")) return Response.json({ pairs_considered: 1, candidates: [item] });
    if (path.endsWith("rule-review")) return Response.json({ sha256, equivalent: true, decision: "approve", blocked: [] });
    return Response.json({
      review_sha256: sha256, result_sha256: "a".repeat(64), matched: "0", basis: "unmatched",
      unmatched: { kalshi: "5", polymarket: "0" },
      legs: { kalshi: leg, polymarket: { side, status: "no_depth", filled: "0", fee: null, debit: null } },
    });
  });
  vi.stubGlobal("fetch", request);
  render(<PairStudy />);
  fireEvent.click(screen.getByRole("button", {name: "Compare two venues"}));
  fireEvent.click(screen.getByRole("button", {name: "Try synthetic example"}));
  fireEvent.click(await screen.findByRole("button", {name: /Review KX-1/}));
  fireEvent.click(screen.getByRole("checkbox", {name: /checked both/}));
  fireEvent.click(screen.getByRole("button", {name: "Approve exact terms"}));
  const simulate = await screen.findByRole("button", {name: "Simulate pair"});
  fireEvent.change(screen.getByRole("combobox"), {target: {value: side}});
  fireEvent.click(simulate);
  await screen.findByRole("alert");
  expect(JSON.parse(String(request.mock.calls[2][1].body)).kalshi_side).toBe(side);
  expect(screen.queryByRole("region", {name: "Paired simulation"})).toBeNull();
});
