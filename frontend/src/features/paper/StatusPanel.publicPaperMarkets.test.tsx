/**
 * Registry v2 public paper markets in Run's arm form: Hyperliquid and
 * HollaEx appear only beside a saved draft that names them, and the venue
 * the form sends is always the one it shows. Fake clients only.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperArmDraftSummary, PaperClient, PaperCommandResult } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const armed: PaperCommandResult = {
  schema_version: "1",
  code: "armed",
  ok: true,
  message: "armed",
  effect: "changed",
  revision_before: null,
  revision_after: null,
};

function draft(revision: string, markets?: Array<{ venue: string; pair: string }>): PaperArmDraftSummary {
  return {
    revision_id: revision,
    strategy_id: `strategy-${revision}`,
    state: "validated",
    runnable: true,
    label: revision,
    pair: markets?.[0]?.pair ?? "",
    timeframe: "1h",
    ...(markets === undefined ? {} : { markets }),
  };
}

function client(drafts: PaperArmDraftSummary[]): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue(drafts),
    arm: vi.fn().mockResolvedValue(armed),
  };
}

function venues(): string[] {
  return Array.from((screen.getByTestId("paper-arm-venue") as HTMLSelectElement).options).map((option) => option.value);
}

it.each([
  ["hyperliquid", "UBTC-USDC"],
  ["hollaex", "BTC-USDT"],
])("offers %s only beside the saved draft that names it, and starts it on paper", async (venue, pair) => {
  const paper = client([draft("rev-kraken", [{ venue: "kraken", pair: "XXBTZUSD" }]), draft("rev-public", [{ venue, pair }])]);
  render(<StatusPanel client={paper} />);
  const revision = await screen.findByTestId("paper-arm-revision");
  await waitFor(() => expect((screen.getByTestId("paper-arm-venue") as HTMLSelectElement).value).toBe("kraken"));
  expect(venues()).toHaveLength(24);
  expect(venues()).not.toContain("hyperliquid");
  expect(venues()).not.toContain("hollaex");

  fireEvent.change(revision, { target: { value: "rev-public" } });
  const select = screen.getByTestId("paper-arm-venue") as HTMLSelectElement;
  expect(select.value).toBe(venue);
  expect(venues()).toHaveLength(25);
  expect(venues()[24]).toBe(venue);
  expect(Array.from(select.options).filter((option) => !option.disabled).map((option) => option.value)).toEqual([venue]);
  expect(screen.getByTestId("paper-market-availability").textContent).toMatch(/scheduled public prices/i);

  fireEvent.click(screen.getByRole("button", { name: /start paper run/i }));
  await waitFor(() => expect(paper.arm).toHaveBeenCalledWith(expect.objectContaining({ venue, mode: "paper" })));

  fireEvent.change(revision, { target: { value: "rev-kraken" } });
  expect(select.value).toBe("kraken");
  expect(venues()).not.toContain(venue);
});

it("never sends a public venue the selector no longer shows", async () => {
  const paper = client([draft("rev-public", [{ venue: "hyperliquid", pair: "UBTC-USDC" }]), draft("rev-unlisted")]);
  render(<StatusPanel client={paper} />);
  const revision = await screen.findByTestId("paper-arm-revision");
  await waitFor(() => expect((screen.getByTestId("paper-arm-venue") as HTMLSelectElement).value).toBe("hyperliquid"));

  // A draft whose markets the server did not list names no venue to follow.
  fireEvent.change(revision, { target: { value: "rev-unlisted" } });
  const select = screen.getByTestId("paper-arm-venue") as HTMLSelectElement;
  expect(venues()).not.toContain("hyperliquid");
  expect(select.value).toBe("kraken");

  fireEvent.click(screen.getByRole("button", { name: /start paper run/i }));
  await waitFor(() => expect(paper.arm).toHaveBeenCalled());
  expect(paper.arm).toHaveBeenCalledWith(expect.objectContaining({ revision_id: "rev-unlisted", venue: "kraken" }));
});
