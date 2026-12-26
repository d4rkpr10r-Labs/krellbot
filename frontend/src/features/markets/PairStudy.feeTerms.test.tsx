import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";
import { answer, openExample, serve, UNREADABLE } from "./pairStudyFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

type Terms = Record<string, string>;
type Shortlist = ReturnType<typeof answer<"candidates">>;
const schedules = (body: Shortlist, venue: "kalshi" | "polymarket") => (["yes", "no"] as const).map(side =>
  (body.candidates[0].quotes as unknown as Record<string, Record<string, { fee_schedule: Terms }>>)[venue][side].fee_schedule);

// The server writes fee terms with Python's str(Decimal), so a rate below 0.000001 has an exponent and a zero keeps its sign.
it.each([["1E-7", "0.0000001"], ["1.2E-7", "0.00000012"], ["0E-8", "0.00000000"], ["-0E-7", "0.0000000"], ["-0", "0"]])(
  "reads the fee rate %s exactly and shows it as %s", async (rate, shown) => {
    const body = answer("approved");
    for (const terms of schedules(body, "polymarket")) terms.rate = rate;
    for (const terms of schedules(body, "kalshi")) terms.multiplier = "-0.000";
    const study = answer("study");
    study.legs.polymarket.fee_schedule.rate = rate;
    study.legs.kalshi.fee_schedule.multiplier = "-0";
    serve({ candidates: [body], "paired-simulation": [study] });
    render(<PairStudy />);
    fireEvent.click(await openExample());
    const polymarket = screen.getByRole("region", { name: "Polymarket terms" }).textContent!;
    expect(polymarket).toContain(`fee 0.0589 pUSD · fee rate ${shown}NO · ask`);
    expect(polymarket.endsWith(`fee 0.06 pUSD · fee rate ${shown}`)).toBe(true);
    expect(polymarket).not.toContain("fee rate " + rate);
    fireEvent.click(screen.getByRole("button", { name: "Simulate pair" }));
    const result = (await screen.findByRole("region", { name: "Paired simulation" })).textContent!;
    expect(result).toContain(`Cost 2.06 pUSD, fee 0.06 pUSD · fee rate ${shown}2 Polymarket contracts`);
    expect(screen.queryByRole("alert")).toBeNull();
  });

it.each(["1e-7", "1E-6", "10E-7", "0.0E-7", "1E+2", "-0.05", "-1E-7", " 0.05", "0.05 "])(
  "shows nothing from a shortlist answer whose fee rate is %j, which the server never writes", async rate => {
    const body = answer("candidates");
    schedules(body, "polymarket")[1].rate = rate;
    serve({ candidates: [body] });
    render(<PairStudy />);
    fireEvent.click(screen.getByRole("button", { name: "Compare two venues" }));
    fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
    expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
    expect(screen.queryByRole("button", { name: /^Review / })).toBeNull();
  });

it("shows nothing from a shortlist answer with a negative Kalshi fee multiplier", async () => {
  const body = answer("candidates");
  schedules(body, "kalshi")[0].multiplier = "-0.5";
  serve({ candidates: [body] });
  render(<PairStudy />);
  fireEvent.click(screen.getByRole("button", { name: "Compare two venues" }));
  fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
  expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
});
