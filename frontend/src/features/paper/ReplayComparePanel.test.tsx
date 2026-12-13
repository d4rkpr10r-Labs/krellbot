import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReplayComparePanel } from "./ReplayComparePanel";

const market = { venue: "coinbase", pair: "ETH-USD", pack: "sample" };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("reads on demand and explains a refused comparison", async () => {
  const read = vi.fn(async (_url: string) => Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "sample",
    status: "unavailable", unavailable: { message: "No dataset covers this interval." },
  }));
  vi.stubGlobal("fetch", read);
  render(<ReplayComparePanel {...market} />);
  expect(read).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  expect(await screen.findByText(/No dataset/)).toBeDefined();
  expect(read.mock.calls[0][0]).toContain("start=first");
});

it("rejects evidence returned for a different active pack", async () => {
  vi.stubGlobal("fetch", async () => Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "another",
    status: "unavailable", unavailable: { message: "Wrong pack." },
  }));
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  expect(await screen.findByText(/cannot verify/i)).toBeDefined();
  expect(screen.queryByText(/Wrong pack/)).toBeNull();
});
