/**
 * Deploy's guardrails say, in one plain sentence, how the venue's protective
 * stop works and that it is not yet proven on the real venue. The engine's
 * mechanism id stays in the closed Details. Contract: KRELL-SIGNAL-20261010.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  LiveGuardrails,
  type LiveGuardrailsClient,
  type LiveGuardrailsView,
  type ProtectiveStopView,
} from "./LiveGuardrails";

afterEach(() => {
  cleanup();
});

const PAPER_ONLY: LiveGuardrailsView = {
  venue: "kraken",
  ok: false,
  code: "live_disabled_paper_only_release",
  message: "live guardrails blocking: live_disabled_paper_only_release",
  blocking_codes: ["live_disabled_paper_only_release"],
  rails: [
    {
      id: "paper_only_rail",
      active: true,
      blocking: true,
      code: "live_disabled_paper_only_release",
      message: "v0.9.7 is a paper-only release: live order send is disabled",
    },
    { id: "kill_switch", active: true, blocking: false, code: null, message: "kill switch clear" },
  ],
};

const KRAKEN_STOP: ProtectiveStopView = {
  venue: "kraken",
  mechanism: "attached_stop_loss",
  qualification: "unqualified",
  limit_buffer_bps: null,
  expiry_seconds: null,
};

function withStop(stop: ProtectiveStopView | null | undefined): LiveGuardrailsView {
  return { ...PAPER_ONLY, protective_stop: stop };
}

function clientReturning(view: LiveGuardrailsView): LiveGuardrailsClient {
  return { getLiveGuardrails: vi.fn().mockResolvedValue(view) };
}

/** Text a person sees without opening Details. */
function visibleText(root: HTMLElement): string {
  const copy = root.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("details").forEach((details) => details.remove());
  return copy.textContent ?? "";
}

async function shownStop(stop: ProtectiveStopView): Promise<string> {
  render(<LiveGuardrails client={clientReturning(withStop(stop))} />);
  const line = await screen.findByTestId("live-guardrails-protective-stop");
  const text = line.textContent ?? "";
  cleanup();
  return text;
}

describe("Live guardrails name the venue's protective stop", () => {
  it("says how Kraken's stop works and that it is unproven, in plain words", async () => {
    render(<LiveGuardrails client={clientReturning(withStop(KRAKEN_STOP))} />);
    const line = await screen.findByTestId("live-guardrails-protective-stop");
    expect(line.textContent).toBe(
      "Protective stop: the buy order carries the stop, and the venue sells at market once the price falls to it." +
        "This hasn't been proven on the real venue yet.",
    );
    const text = visibleText(screen.getByTestId("live-guardrails-result"));
    expect(text).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
    expect(text).not.toContain("unqualified");
    // It is information, not a rail: it adds no rail and no blocking reason.
    expect(screen.getByTestId("live-guardrails-rails").querySelectorAll("li")).toHaveLength(2);
    expect(screen.getByTestId("live-guardrails-ok").textContent).toBe(
      "Not ready: live trading is off in this release.",
    );
  });

  it("keeps the engine's mechanism id and qualification in the closed Details", async () => {
    render(
      <LiveGuardrails
        client={clientReturning(
          withStop({
            venue: "gate",
            mechanism: "trigger_order",
            qualification: "unqualified",
            limit_buffer_bps: 50,
            expiry_seconds: 2_592_000,
          }),
        )}
      />,
    );
    const details = await screen.findByTestId("live-guardrails-details");
    expect(details.hasAttribute("open")).toBe(false);
    expect(screen.getByTestId("live-guardrails-protective-stop-code").textContent).toBe(
      "trigger_order · unqualified · limit_buffer_bps=50 · expiry_seconds=2592000",
    );
  });

  it("gives every declared mechanism its own sentence, with the buffer and expiry in words", async () => {
    const unqualified = { qualification: "unqualified" } as const;
    const sentences = {
      attached_stop_loss: await shownStop({ ...unqualified, mechanism: "attached_stop_loss" }),
      stop_limit_with_buffer: await shownStop({
        ...unqualified,
        mechanism: "stop_limit_with_buffer",
        limit_buffer_bps: 50,
      }),
      trigger_order_with_expiry: await shownStop({
        ...unqualified,
        mechanism: "trigger_order",
        limit_buffer_bps: 50,
        expiry_seconds: 2_592_000,
      }),
      trigger_order_at_market: await shownStop({ ...unqualified, mechanism: "trigger_order" }),
      resting_limit_sell: await shownStop({
        ...unqualified,
        mechanism: "resting_limit_sell",
        limit_buffer_bps: 50,
      }),
      orders_disabled: await shownStop({ ...unqualified, mechanism: "orders_disabled" }),
      emulated_bar_low: await shownStop({ ...unqualified, mechanism: "emulated_bar_low" }),
    };

    expect(sentences.stop_limit_with_buffer).toContain("stop-limit sell");
    expect(sentences.stop_limit_with_buffer).toContain("0.5% under it");
    expect(sentences.stop_limit_with_buffer).toContain("can pass the limit unfilled");
    expect(sentences.trigger_order_with_expiry).toContain("a limit sell 0.5% under the stop");
    expect(sentences.trigger_order_with_expiry).toContain("The trigger expires after 30 days.");
    expect(sentences.trigger_order_at_market).toContain("sells at market");
    expect(sentences.trigger_order_at_market).not.toContain("expires");
    expect(sentences.resting_limit_sell).toContain("has no stop order");
    expect(sentences.resting_limit_sell).toContain("can fill straight away");
    expect(sentences.orders_disabled).toContain("no stop is placed there");
    expect(sentences.emulated_bar_low).toContain("simulated");

    const all = Object.values(sentences);
    expect(new Set(all).size).toBe(all.length);
    for (const sentence of all) {
      expect(sentence).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
      expect(sentence).toContain("This hasn't been proven on the real venue yet.");
    }
  });

  it("never reads an unknown mechanism or qualification as a working, proven stop", async () => {
    const text = await shownStop({ mechanism: "brand_new_way", qualification: "brand_new_state" });
    expect(text).toBe(
      "Protective stop: how this venue's stop works isn't known." +
        "Whether this was proven on the real venue isn't known.",
    );
  });

  it("shows no stop line when the engine sends none", async () => {
    render(<LiveGuardrails client={clientReturning(withStop(undefined))} />);
    await screen.findByTestId("live-guardrails-result");
    expect(screen.queryByTestId("live-guardrails-protective-stop")).toBeNull();
    expect(screen.queryByTestId("live-guardrails-protective-stop-code")).toBeNull();
  });
});
