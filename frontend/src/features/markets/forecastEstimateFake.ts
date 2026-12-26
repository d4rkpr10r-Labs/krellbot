/** A fake workstation for an estimate in Forecast evaluation, replaying the estimate route's recorded answers. */
import { act, fireEvent, screen } from "@testing-library/react";
import { expect, vi } from "vitest";
// The workstation's own answers, pinned by tests/test_forecast_estimate_page_examples.py.
import recorded from "./forecastEstimateExamples.json";

export const examples = recorded;
const BASE = "/api/v1/prediction-forecasts";
type Route = "scores" | "list" | "preview" | "confirm";
export type Call = { method: string; path: string; body?: Record<string, unknown> };
export type Refusal = { status: number; retry_after: string | null; body: unknown };

export const copy = <T,>(value: T): T => JSON.parse(JSON.stringify(value));
export function json(body: unknown, status = 200, retry: string | null = null) {
  return new Response(JSON.stringify(body), { status, headers: retry ? { "Retry-After": retry } : {} });
}
export const refuse = (r: Refusal) => json(r.body, r.status, r.retry_after);
/** Text from the workstation's refusals. The page never shows it. */
export const SERVER_TEXT = [recorded.invalid, recorded.changed, recorded.busy, recorded.unavailable]
  .map(r => r.body.error.message);

/**
 * An unlocked home with no forecasts until the reviewed estimate is registered. A preview answers for the contract asked,
 * and a confirmation registers once, as the recorded answers do. Any route can answer otherwise.
 */
export function workstation(change: Partial<Record<Route, (call: Call, nth: number) => Response | Promise<Response>>> = {},
  elsewhere?: (url: string) => Response) {
  let registered = false;
  const calls: Call[] = [];
  const seen: Record<string, number> = {};
  const fetch = vi.fn(async (url: string, init: RequestInit = {}) => {
    // Another panel's read, such as the Markets search, when the whole view is rendered.
    if (elsewhere && !url.startsWith(BASE)) return elsewhere(url);
    const method = init.method ?? "GET";
    const call: Call = { method, path: url.slice(BASE.length), ...(init.body ? { body: JSON.parse(String(init.body)) } : {}) };
    calls.push(call);
    if (method === "POST") {
      expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
      expect(call.path).toBe("/estimate");
    }
    const route: Route = method !== "POST" ? (call.path === "/scores" ? "scores" : "list")
      : "confirm" in call.body! ? "confirm" : "preview";
    seen[route] = (seen[route] ?? 0) + 1;
    const special = change[route];
    if (special) return special(call, seen[route]);
    if (route === "scores") return json(recorded.scores);
    if (route === "list") return json(registered ? recorded.list_after : recorded.list_before);
    if (route === "preview") {
      return json((call.body!.inputs as { provider: string }).provider === "kalshi" ? recorded.other_preview : recorded.preview);
    }
    const first = !registered;
    registered = true;
    return json(first ? recorded.registered : recorded.not_registered);
  });
  vi.stubGlobal("fetch", fetch);
  return { calls, posts: () => calls.filter(c => c.method === "POST").map(c => c.body) };
}

const LABELS = {
  provider: "Contract provider", contract: "Contract ID", cases: "Comparable resolved cases", yes: "Of those, resolved YES",
  source: "Source of these counts", asOf: "Counts as of (UTC)", expires: "Estimate expires (UTC)",
};
export type Typed = Record<keyof typeof LABELS, string>;
/** What a person types for the recorded inputs. The UTC fields take whole minutes. */
export const TYPED: Typed = {
  provider: "polymarket", contract: "123", cases: "10", yes: "8", source: "My list of ten comparable rulings",
  asOf: "1970-01-01T00:16", expires: "1970-01-01T01:16",
};
export const OTHER: Typed = { ...TYPED, provider: "kalshi", contract: "KXRATE-26JAN", cases: "3", yes: "0" };

export const field = (name: keyof Typed) => screen.getByLabelText(LABELS[name]) as HTMLInputElement | HTMLSelectElement;

export function fill(values: Partial<Typed>) {
  for (const [name, value] of Object.entries(values)) fireEvent.change(field(name as keyof Typed), { target: { value } });
}

export async function openEstimate() {
  fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
  await screen.findByRole("heading", { name: /Declare forecasts/ });
  fireEvent.click(screen.getByText("Estimate a forecast from past outcomes"));
}

/** The review's prompt, once the workstation's preview has arrived and been checked. */
export const reviewed = () => screen.findByText(/^Register this forecast for/);

export async function settle() {
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
}

/** A reply that waits until the test releases it. */
export function held() {
  let release: (response: Response) => void = () => {};
  const reply = new Promise<Response>(resolve => { release = resolve; });
  return { reply, release: (response: Response) => release(response) };
}
