import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { ForecastPanel } from "./ForecastPanel";
import { copy, examples, field, fill, json, openEstimate, reviewed, TYPED, workstation } from "./forecastEstimateFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const PREVIEW = { inputs: examples.inputs };
const CONFIRM = { inputs: examples.inputs, confirm: examples.preview.sha256 };
const declaredList = () => screen.getByText(/^Declared forecasts/).closest("details")!;

it("shows every value the registry will hold, then registers exactly what was reviewed", async () => {
  const server = workstation();
  render(<ForecastPanel />);
  await openEstimate();
  expect(server.posts()).toEqual([]);
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  const prompt = await reviewed();
  expect(document.activeElement).toBe(prompt);
  expect(prompt.textContent).toBe("Register this forecast for Polymarket · 123 at resolution? The first forecast for a"
    + " contract and horizon is kept and cannot be revised.");
  const review = within(screen.getByRole("group", { name: /^Register this forecast/ }));
  const fact = (term: string) => review.getByText(term).parentElement!.lastElementChild!.textContent;
  expect(fact("Contract")).toBe("Polymarket · 123");
  expect(fact("Horizon")).toBe("At resolution");
  expect(fact("YES probability")).toBe("75%, registered as 0.750000000000");
  expect(fact("Method")).toBe("(YES cases + 1) ÷ (all cases + 2), rounded half to even at 12 decimal places");
  expect(fact("Input version")).toBe("past-outcomes-v1/8-of-10");
  expect(fact("Source, in your words")).toBe("My list of ten comparable rulings");
  expect(fact("Counts as of")).toBe("1970-01-01T00:16:00Z");
  expect(fact("Expires")).toBe("1970-01-01T01:16:00Z");
  // The preview sent the typed counts and nothing else, and registered nothing.
  expect(server.posts()).toEqual([PREVIEW]);
  fireEvent.click(review.getByRole("button", { name: "Register forecast" }));
  const done = await screen.findByText(/^Registered the estimate for Polymarket 123 at resolution\./);
  expect(done.getAttribute("role")).toBe("status");
  expect(document.activeElement).toBe(done);
  expect(server.posts()).toEqual([PREVIEW, CONFIRM]);
  // The list read afterwards shows its identity and status beside the evidence it was declared with.
  const row = within(declaredList()).getByRole("listitem");
  expect(row.textContent).toContain("Polymarket · 123");
  expect(row.textContent).toContain("At resolution · YES 75% · declared 1970-01-01T00:16:40.017Z · Outcome pending");
  expect(row.textContent).toContain("Source: My list of ten comparable rulings · past-outcomes-v1/8-of-10"
    + " · as of 1970-01-01T00:16:00Z · expires 1970-01-01T01:16:00Z");
  expect(screen.queryByRole("group", { name: /^Register this forecast/ })).toBeNull();
});

it("registers nothing when the review is cancelled, and returns focus to the review button", async () => {
  const server = workstation();
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  const button = screen.getByRole("button", { name: "Review estimate" });
  fireEvent.click(button);
  await reviewed();
  expect(button.getAttribute("aria-expanded")).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(document.activeElement).toBe(button);
  expect(screen.queryByRole("button", { name: "Register forecast" })).toBeNull();
  expect(server.posts()).toEqual([PREVIEW]);
});

it("withdraws the review as soon as any value is edited", async () => {
  for (const [name, value] of Object.entries({ contract: "124", cases: "11", source: "Other notes", provider: "kalshi" })) {
    const server = workstation();
    render(<ForecastPanel />);
    await openEstimate();
    fill(TYPED);
    fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
    await reviewed();
    fill({ [name]: value });
    expect(screen.queryByText(/^Register this forecast for/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Register forecast" })).toBeNull();
    expect(server.posts()).toEqual([PREVIEW]);
    cleanup();
  }
});

it("says the earlier record stays when the workstation registers nothing new", async () => {
  const server = workstation({ confirm: () => json(examples.not_registered), list: (_, nth) => json(nth > 1
    ? examples.list_after : examples.list_before) });
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  await reviewed();
  fireEvent.click(screen.getByRole("button", { name: "Register forecast" }));
  const done = await screen.findByText(/^Nothing new was registered for Polymarket 123\./);
  expect(done.textContent).toContain("so the earlier record stays");
  expect(document.activeElement).toBe(done);
  expect(within(declaredList()).getByRole("listitem").textContent).toContain("past-outcomes-v1/8-of-10");
  expect(server.posts()).toEqual([PREVIEW, CONFIRM]);
});

it("never shows a preview that is not exactly the forecast the typed counts give", async () => {
  const forecast = examples.preview.forecast;
  const wrong = {
    "another probability": { ...examples.preview, forecast: { ...forecast, probability_yes: "0.750000000001" } },
    "a rounded probability": { ...examples.preview, forecast: { ...forecast, probability_yes: "0.75" } },
    "another method": { ...examples.preview, forecast: { ...forecast, input_version: "past-outcomes-v2/8-of-10" } },
    "another source": { ...examples.preview, forecast: { ...forecast, source: "Checked evidence" } },
    "another contract": { ...examples.preview, forecast: { ...forecast, market_id: "124" } },
    "another horizon": { ...examples.preview, forecast: { ...forecast, horizon: "1h" } },
    "an extra field": { ...examples.preview, forecast: { ...forecast, skill: "high" } },
    "a missing digest": { forecast },
    "a malformed digest": { ...examples.preview, sha256: "0" },
  };
  for (const answer of Object.values(wrong)) {
    const server = workstation({ preview: () => json(answer) });
    render(<ForecastPanel />);
    await openEstimate();
    fill(TYPED);
    fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("The answer did not match these values, so there is nothing to review. Nothing was registered.");
    expect(screen.queryByRole("button", { name: "Register forecast" })).toBeNull();
    // A preview changes nothing, so the list stays and the form can be sent again.
    expect(screen.getByText(/^Declared forecasts/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Review estimate" })).toBeTruthy();
    expect(server.posts()).toEqual([PREVIEW]);
    cleanup();
  }
});

it("shows nothing when the forecasts read after a registration do not hold exactly what was reviewed", async () => {
  const listed = copy(examples.list_after);
  listed.forecasts[0].source = "Someone else's notes";
  for (const after of [examples.list_before, listed]) {
    workstation({ list: (_, nth) => json(nth > 1 ? after : examples.list_before) });
    render(<ForecastPanel />);
    await openEstimate();
    fill(TYPED);
    fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
    await reviewed();
    fireEvent.click(screen.getByRole("button", { name: "Register forecast" }));
    expect((await screen.findByRole("alert")).textContent)
      .toBe("The forecasts read afterwards did not match this request, so nothing is shown. Refresh to check.");
    expect(screen.getByRole("status").textContent).toBe("Registered the estimate for Polymarket 123 at resolution.");
    expect(screen.queryByRole("button", { name: "Review estimate" })).toBeNull();
    expect(screen.queryByText(/^Declared forecasts/)).toBeNull();
    cleanup();
  }
});

it("refuses values the method cannot take before sending anything", async () => {
  const cases: [Partial<typeof TYPED>, string][] = [
    [{ contract: "not a ticker" }, "Enter the Kalshi contract ticker."],
    [{ provider: "polymarket", contract: "KXRATE" }, "Enter the Polymarket market ID, in digits only."],
    [{ cases: "0" }, "Enter whole numbers: from 1 to 1,000,000 comparable cases, and no more YES cases than that."],
    [{ cases: "1000001", yes: "1" }, "Enter whole numbers: from 1 to 1,000,000 comparable cases, and no more YES cases than that."],
    [{ cases: "10", yes: "11" }, "Enter whole numbers: from 1 to 1,000,000 comparable cases, and no more YES cases than that."],
    [{ cases: "2.5" }, "Enter whole numbers: from 1 to 1,000,000 comparable cases, and no more YES cases than that."],
    [{ source: "   " }, "Name where these counts come from, in up to 200 plain characters."],
    [{ source: "bell\u0007" }, "Name where these counts come from, in up to 200 plain characters."],
    [{ source: "right\u202eleft" }, "Name where these counts come from, in up to 200 plain characters."],
    [{ expires: "1970-01-01T00:16" }, "Enter both times in UTC, with the expiry after the counts' time and no more than 30 days after it."],
    [{ expires: "1970-01-31T00:17" }, "Enter both times in UTC, with the expiry after the counts' time and no more than 30 days after it."],
  ];
  for (const [change, words] of cases) {
    const server = workstation();
    render(<ForecastPanel />);
    await openEstimate();
    fill({ ...TYPED, provider: "kalshi", contract: "KXRATE-26JAN", ...change });
    fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toBe(words);
    expect(document.activeElement).toBe(alert);
    expect(server.posts()).toEqual([]);
    cleanup();
  }
});

it("sends the source as plain text: each run of spaces becomes one, and the ends are trimmed", async () => {
  const server = workstation();
  render(<ForecastPanel />);
  await openEstimate();
  fill({ ...TYPED, source: "  My list of\u00a0ten   comparable rulings " });
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  await reviewed();
  expect(server.posts()).toEqual([PREVIEW]);
  expect((field("source") as HTMLInputElement).maxLength).toBe(200);
});

it("says the counts are the owner's own claim, and claims no skill, accuracy or edge for the estimate", async () => {
  workstation();
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  await reviewed();
  const section = screen.getByText("Estimate a forecast from past outcomes").closest("details")!;
  expect(section.textContent).toContain("The counts and their source are your own claim. Krellbot does not check them.");
  expect(section.textContent).toContain("Nothing is sent to another service, and no order or paper run is prepared.");
  expect(section.textContent).not.toMatch(/\b(AI|LLM|model|skill|skilled|accura\w*|edge|beat\w*|profit\w*|predict\w*)\b/i);
});

it("shows the estimate's times in this browser's time zone too, as the lock review does", async () => {
  workstation();
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  await reviewed();
  const review = screen.getByRole("group", { name: /^Register this forecast/ });
  expect(review.textContent).toContain(`In this browser's time zone the counts are as of ${plainTime(960_000).text}`
    + ` and the estimate expires ${plainTime(4_560_000).text}.`);
});

it("keeps the source's text direction to itself, in the review and in the list", async () => {
  workstation({ list: (_, nth) => json(nth > 1 ? examples.list_after : examples.list_before) });
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  await reviewed();
  const review = within(screen.getByRole("group", { name: /^Register this forecast/ }));
  expect(review.getByText("My list of ten comparable rulings").tagName).toBe("BDI");
  fireEvent.click(review.getByRole("button", { name: "Register forecast" }));
  await screen.findByText(/^Registered the estimate for Polymarket 123 at resolution\. It is listed/);
  const row = within(declaredList()).getByRole("listitem");
  expect([...row.querySelectorAll("bdi")].map(item => item.textContent))
    .toEqual(["My list of ten comparable rulings", "past-outcomes-v1/8-of-10"]);
});

it("promises no score, since a late, void or held-back forecast never gets one", async () => {
  workstation();
  render(<ForecastPanel />);
  await openEstimate();
  fill(TYPED);
  fireEvent.click(screen.getByRole("button", { name: "Review estimate" }));
  await reviewed();
  const review = screen.getByRole("group", { name: /^Register this forecast/ });
  expect(review.textContent).toContain("Registering saves this forecast and nothing else. The same rules as for any other"
    + " forecast decide whether it is ever scored.");
  expect(review.textContent).not.toMatch(/score comes later/);
});
