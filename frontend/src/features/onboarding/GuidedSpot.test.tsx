import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AppHome } from "../../shell/AppHome";
import example from "./ethStopExample.json";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("lets a fresh home explore the real ETH stop divergence without a session or access to paper", () => {
  const navigate = vi.fn();
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const store = vi.spyOn(Storage.prototype, "setItem");
  render(<AppHome sessionFailed onNavigate={navigate} />);
  fetch.mockClear();
  store.mockClear();
  const open = screen.getByRole("button", { name: "Try an ETH stop example" });
  fireEvent.click(open);
  const trial = screen.getByRole("region", { name: "ETH stop example" });
  expect(trial.textContent).toContain("24 synthetic hourly bars");
  expect(trial.textContent).toContain("2963.885");
  expect(trial.textContent).toContain("3403.1130127");
  expect(trial.textContent).toContain("3059.98924");
  expect(trial.textContent).toContain("2652.403135");
  expect(trial.textContent).toContain("Only the ratcheted stop sold on bar 11");
  const widths = screen.getByLabelText("Stop distance");
  for (const { pack, fixed, ratchet } of example.scenarios) {
    fireEvent.change(widths, { target: { value: String(pack.risk.stop.mult) } });
    expect(trial.textContent).toContain(fixed.scenario_sha256);
    expect(trial.textContent).toContain(ratchet.scenario_sha256);
  }
  expect(trial.textContent).toContain("Both rules kept holding on bar 11");
  fireEvent.click(screen.getByRole("button", { name: "Reset stop distance" }));
  expect(trial.textContent).toContain("Only the ratcheted stop sold on bar 11");
  fireEvent.click(open);
  expect(screen.queryByRole("region", { name: "ETH stop example" })).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
  expect(navigate).not.toHaveBeenCalled();
  expect(store).not.toHaveBeenCalled();
});
