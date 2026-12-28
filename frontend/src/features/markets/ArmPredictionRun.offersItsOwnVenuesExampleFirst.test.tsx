/**
 * An event setup offers the made-up waiting example of its own venue, above
 * the setup fields, before a forecast or pack starts a run. The example has no
 * venue choice. Its replay steps reach only the isolated replay route, with
 * that venue's recording, and leave the operator's inputs as they were.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ArmPredictionRun } from "./PaperMarkets";
import { PROVIDERS } from "./client";
import examples from "./waitExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each(["kalshi", "polymarket"] as const)("offers only the %s example, above the setup fields", provider => {
  const send = vi.fn(async () => Response.json({}, { status: 503 }));
  vi.stubGlobal("fetch", send);
  render(<ArmPredictionRun provider={provider} market="other-market" canArm onStarted={vi.fn()} closeTime={null} />);
  fireEvent.click(screen.getByText("Paper trade this market"));
  const toggle = screen.getByText("Try a made-up " + PROVIDERS[provider] + " example first");
  const guide = toggle.closest("details")!;
  expect(within(guide).queryByLabelText("Example venue")).toBeNull();
  expect(guide.compareDocumentPosition(screen.getByLabelText("Strategy setup")) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(screen.queryByText("Why is the paper run waiting?")).toBeNull();
  expect(send).not.toHaveBeenCalled();
});

it.each(["kalshi", "polymarket"] as const)("replays the %s example without touching the setup, and offers it above a pack import too", async provider => {
  const send = vi.fn(async (_url: string, _init: RequestInit) => Response.json({}, { status: 503 }));
  vi.stubGlobal("fetch", send);
  const started = vi.fn();
  render(<ArmPredictionRun provider={provider} market="other-market" canArm onStarted={started} closeTime={null} />);
  fireEvent.click(screen.getByText("Paper trade this market"));
  const estimate = screen.getByLabelText(/YES probability/) as HTMLInputElement;
  fireEvent.change(estimate, { target: { value: "0.33" } });
  const guide = within(screen.getByText(/^Try a made-up/).closest("details")!);
  fireEvent.click(guide.getByRole("button", { name: "Replay the repeated book" }));
  expect((await guide.findByRole("alert")).textContent).toContain("Example unavailable");
  expect(send.mock.calls.map(([url]) => url)).toEqual(["/api/v1/prediction-replay"]);
  const body = JSON.parse(String(send.mock.calls[0][1].body));
  expect(body.recording.provider).toBe(provider);
  expect(body.recording.market_id).toBe(examples[provider].recording.market_id);
  expect(estimate.value).toBe("0.33");
  fireEvent.change(screen.getByLabelText("Strategy setup"), { target: { value: "pack" } });
  const offered = screen.getByText("Try a made-up " + PROVIDERS[provider] + " example first").closest("details")!;
  expect(offered.compareDocumentPosition(screen.getByLabelText("Strategy pack JSON")) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(within(offered).getByRole("button", { name: "Replay the repeated book" })).toBeDefined();
  expect(started).not.toHaveBeenCalled();
});
