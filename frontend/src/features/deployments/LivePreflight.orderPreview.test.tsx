import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LivePreflight } from "./LivePreflight";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("distinguishes successful account checks from an order preview", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
    ok: true,
    code: "ok",
    order_checked: false,
    message: "Select a runnable strategy revision.",
  })));
  render(<LivePreflight />);
  fireEvent.click(screen.getByTestId("live-preflight-submit"));
  const result = await screen.findByTestId("live-preflight-result");
  expect(within(result).getByRole("status").textContent).toContain("The order was not checked");
  expect(screen.queryByText(/Preflight passed/)).toBeNull();
});
