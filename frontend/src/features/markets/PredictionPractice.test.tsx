import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionPractice } from "./PredictionPractice";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("requires a click and leaves a local retry when the example cannot run", async () => {
  const fetch = vi.fn(async () => Response.json({}, { status: 503 }));
  vi.stubGlobal("fetch", fetch);
  render(<PredictionPractice />);
  fireEvent.click(screen.getByText("Try an offline replay"));
  expect(fetch).not.toHaveBeenCalled();
  const run = screen.getByRole("button", { name: "Compare example strategies" });
  fireEvent.click(run);
  expect((await screen.findByRole("alert")).textContent).toContain("local workstation");
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("/api/v1/prediction-replay", expect.objectContaining({
    method: "POST", credentials: "same-origin", headers: expect.objectContaining({ "X-Krellbot-CSRF": expect.any(String) }),
  }));
  expect((run as HTMLButtonElement).disabled).toBe(false);
  expect(screen.queryByRole("region", { name: "Replay result" })).toBeNull();
});
