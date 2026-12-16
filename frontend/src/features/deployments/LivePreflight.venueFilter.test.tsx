import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LivePreflight, LivePreflightForm, LivePreflightProvider } from "./LivePreflight";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("filters venues locally and preserves the selected account and the preflight answer", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json({
    code: "mode_not_sandbox",
    ok: false,
    message: "Sandbox required",
  }));
  vi.stubGlobal("fetch", fetch);
  render(
    <LivePreflightProvider>
      <LivePreflight formInPanel={false} />
      <LivePreflightForm />
    </LivePreflightProvider>,
  );
  const account = screen.getByTestId("live-preflight-account") as HTMLSelectElement;
  fireEvent.change(account, { target: { value: "coinbase" } });
  fireEvent.click(screen.getByRole("button", { name: "Run preflight" }));
  const answer = await screen.findByTestId("live-preflight-result");
  const search = screen.getByRole("searchbox", { name: /filter crypto venues/i });
  const filter = (value: string) => fireEvent.change(search, { target: { value } });
  filter(" krAken ");
  expect(screen.getByTestId("live-preflight-venue-kraken").textContent).toContain("paper-only");
  expect(screen.queryByTestId("live-preflight-venue-coinbase")).toBeNull();
  filter("btc/usdt");
  expect(screen.getByTestId("live-preflight-venue-binance").textContent).toContain("Paper only");
  filter("nonexistent");
  expect(screen.getByText(/no matching venues/i)).toBeDefined();
  filter("");
  expect(screen.getByTestId("live-preflight-venue-coinbase")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "View preflight result" }));
  expect(document.activeElement).toBe(answer);
  expect(answer.textContent).toContain("Sandbox required");
  expect(account.value).toBe("coinbase");
  expect(fetch).toHaveBeenCalledTimes(1);
});
