import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SeededStudy } from "./SeededStudy";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("explains how to get a verified study without submitting another job", async () => {
  const fetch = vi.fn(async () => Response.json({ code: "statistics_unavailable" }, { status: 404 }));
  vi.stubGlobal("fetch", fetch);
  render(<SeededStudy jobId="legacy" />);
  fireEvent.click(screen.getByText("Seeded backtest study"));
  fireEvent.click(screen.getByRole("button", { name: "Run study" }));
  const message = await screen.findByText(/Study unavailable/);
  expect(message.textContent).toContain("trade and trace evidence");
  expect(message.textContent).toContain("new development backtest");
  expect(fetch).toHaveBeenCalledTimes(1);
});
