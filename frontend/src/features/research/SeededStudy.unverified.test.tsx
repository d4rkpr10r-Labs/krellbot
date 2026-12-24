import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SeededStudy } from "./SeededStudy";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("tells an older run how to get a study without submitting another job", async () => {
  const fetch = vi.fn(async () => Response.json({ code: "statistics_unavailable" }, { status: 404 }));
  vi.stubGlobal("fetch", fetch);
  render(<SeededStudy jobId="legacy" />);
  fireEvent.click(screen.getByText("Seeded backtest study"));
  fireEvent.click(screen.getByRole("button", { name: "Run study" }));
  const message = await screen.findByText(/Study unavailable/);
  expect(message.textContent).toBe(
    "Study unavailable. Check your connection. If this run is from an earlier version or its saved files " +
      "changed, start a new development backtest.",
  );
  expect(fetch).toHaveBeenCalledTimes(1);
});
