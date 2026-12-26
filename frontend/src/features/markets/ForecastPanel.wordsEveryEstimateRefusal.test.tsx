import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";
import { examples, fill, json, openEstimate, refuse, reviewed, SERVER_TEXT, TYPED, workstation } from "./forecastEstimateFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

type Answer = () => Response | Promise<Response>;
const noAnswer: Answer = () => Promise.reject(new TypeError("Failed to fetch"));
const sessionGone: Answer = () => json({ detail: "csrf required" }, 403);
const serverError: Answer = () => new Response("Internal Server Error", { status: 500 });

async function preview() {
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
}

it("words each refusal of a preview itself, and keeps the list because a preview changes nothing", async () => {
  const cases: [Answer, string][] = [
    [() => refuse(examples.invalid), "The workstation refused these values, so nothing was registered. Check that Source of"
      + " these counts has no character it cannot store, that the counts' time is not in the future, and that the estimate"
      + " expires later than now and within 30 days of that time."],
    [sessionGone, "Reconnect to the workstation and try again."],
    [noAnswer, "The workstation did not answer, so there is nothing to review. Nothing was registered."],
    [serverError, "The estimate could not be worked out, so there is nothing to review. Nothing was registered."],
  ];
  for (const [answer, words] of cases) {
    const server = workstation({ preview: answer });
    render(<ForecastPanel />);
    await openEstimate();
    await preview();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(words);
    expect(document.activeElement).toBe(alert);
    for (const text of SERVER_TEXT) expect(alert.textContent).not.toContain(text);
    expect(screen.getByText(/^Declared forecasts/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Register forecast" })).toBeNull();
    expect(screen.getByRole("button", { name: "Review estimate" })).toBeTruthy();
    expect(server.posts()).toHaveLength(1);
    cleanup();
  }
});

it("words each refusal of a registration, and keeps the list only when the refusal came before any change", async () => {
  const cases: [Answer, string, boolean][] = [
    [() => refuse(examples.invalid), "The workstation no longer accepts this estimate, so nothing was registered. Its expiry"
      + " may have passed or the clock may have changed since the review. Review the estimate again.", true],
    [() => refuse(examples.changed),
      "These values no longer give the forecast you reviewed, so nothing was registered. Review the estimate again.", true],
    [() => refuse(examples.busy), "The local store is busy. Nothing was registered. Try again in 1 second.", true],
    [sessionGone, "Reconnect to the workstation and try again.", true],
    [() => refuse(examples.unavailable), "The local forecast records could not be read, so no forecasts or scores are"
      + " shown. Nothing was registered. They stay unreadable until they are repaired or restored from a backup.", false],
    [noAnswer, "The workstation did not answer, so it is unknown whether anything changed. Refresh to check.", false],
    [serverError, "The workstation could not complete this, so it is unknown whether anything changed. Refresh to check.", false],
    [() => json({ registered: "yes" }), "The answer did not match this request. Refresh to check what changed.", false],
  ];
  for (const [answer, words, kept] of cases) {
    const server = workstation({ confirm: answer });
    render(<ForecastPanel />);
    await openEstimate();
    await preview();
    await reviewed();
    fireEvent.click(screen.getByRole("button", { name: "Register forecast" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(words);
    expect(document.activeElement).toBe(alert);
    for (const text of SERVER_TEXT) expect(alert.textContent).not.toContain(text);
    // A refusal before any change keeps the list and the form. Otherwise the outcome is unknown, so nothing is offered.
    expect(Boolean(screen.queryByText(/^Declared forecasts/))).toBe(kept);
    expect(Boolean(screen.queryByRole("button", { name: "Review estimate" }))).toBe(kept);
    expect(screen.queryByRole("button", { name: "Register forecast" })).toBeNull();
    expect(server.posts()).toEqual([{ inputs: examples.inputs }, { inputs: examples.inputs, confirm: examples.preview.sha256 }]);
    cleanup();
  }
});

it("says a registration happened when the forecasts cannot be read afterwards, and offers nothing from stale state", async () => {
  for (const after of [() => refuse(examples.unavailable), noAnswer]) {
    let registered = false;
    workstation({
      confirm: () => { registered = true; return json(examples.registered); },
      scores: () => registered ? after() : json(examples.scores),
    });
    render(<ForecastPanel />);
    await openEstimate();
    await preview();
    await reviewed();
    fireEvent.click(screen.getByRole("button", { name: "Register forecast" }));
    const done = await screen.findByText(/^Registered the estimate for Polymarket 123 at resolution\.$/);
    expect(done.getAttribute("role")).toBe("status");
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toMatch(/^Reading the forecasts again failed\./);
    expect(alert.textContent).not.toMatch(/Nothing was registered|unknown whether anything changed/);
    expect(screen.queryByRole("button", { name: /Review estimate|Register forecast/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Refresh forecasts" })).toBeTruthy();
    cleanup();
  }
});
