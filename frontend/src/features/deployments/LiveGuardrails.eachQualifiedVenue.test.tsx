/**
 * Deploy's live guardrails offer each qualified live venue
 * (QUALIFIED_LIVE_VENUES), as the live arm does. Choosing a venue drops the
 * rails shown for the last one, reads the chosen venue's, and evaluates on
 * it. Contract: KRELL-SIGNAL-20261010.
 *
 * Fake clients only: no network, no keys, no orders.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { QUALIFIED_LIVE_VENUES } from "../../markets/qualifiedLiveVenues";
import {
  LiveGuardrails,
  type LiveGuardrailsClient,
  type LiveGuardrailsView,
  type ProtectiveStopView,
} from "./LiveGuardrails";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const STOPS: Record<string, ProtectiveStopView> = {
  kraken: { venue: "kraken", mechanism: "attached_stop_loss", qualification: "unqualified" },
  coinbase: {
    venue: "coinbase",
    mechanism: "stop_limit_with_buffer",
    qualification: "unqualified",
    limit_buffer_bps: 50,
  },
};

const STOP_SENTENCES: Record<string, string> = {
  kraken: "the buy order carries the stop",
  coinbase: "a stop-limit sell waits at the stop with its limit 0.5% under it",
};

/** What the engine answers for one venue while the release is paper-only. */
function paperOnlyView(venue: string): LiveGuardrailsView {
  return {
    schema_version: "1",
    venue,
    pair: null,
    pack: null,
    ok: false,
    code: "live_disabled_paper_only_release",
    effect: "refused",
    message: "live guardrails blocking: live_disabled_paper_only_release",
    blocking_codes: ["live_disabled_paper_only_release"],
    rails: [
      {
        id: "paper_only_rail",
        active: true,
        blocking: true,
        code: "live_disabled_paper_only_release",
        message: "paper-only release",
        detail: { release_policy: "paper_only" },
      },
      {
        id: "kill_switch",
        active: true,
        blocking: false,
        code: null,
        message: "kill switch clear",
        detail: { engaged: false },
      },
    ],
    protective_stop: STOPS[venue],
  };
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function venueSelect(): HTMLSelectElement {
  return screen.getByTestId("live-guardrails-venue") as HTMLSelectElement;
}

function offered(): string[] {
  return Array.from(venueSelect().options, (option) => option.value);
}

function shownStop(): string {
  return screen.getByTestId("live-guardrails-protective-stop").textContent ?? "";
}

/** A fake engine that answers each venue with that venue's rails. */
function clientAnsweringEachVenue() {
  return {
    getLiveGuardrails: vi.fn((venue: string) => Promise.resolve(paperOnlyView(venue))),
    evaluateLiveGuardrails: vi.fn((venue: string) =>
      Promise.resolve({
        ...paperOnlyView(venue),
        journaled_codes: ["live_disabled_paper_only_release"],
      }),
    ),
  };
}

async function openPanel(client: LiveGuardrailsClient): Promise<void> {
  render(<LiveGuardrails client={client} />);
  await screen.findByTestId("live-guardrails-result");
  await waitFor(() => expect(venueSelect().disabled).toBe(false));
}

describe("Deploy's live guardrails offer each qualified live venue", () => {
  it("lists exactly the qualified live venues and reads Kraken's rails first", async () => {
    const client = clientAnsweringEachVenue();
    await openPanel(client);

    expect(offered()).toEqual([...QUALIFIED_LIVE_VENUES]);
    expect(offered()).toContain("coinbase");
    expect(offered()).not.toContain("binance");
    expect(venueSelect().value).toBe("kraken");
    expect(client.getLiveGuardrails).toHaveBeenCalledTimes(1);
    expect(client.getLiveGuardrails).toHaveBeenCalledWith("kraken", "");
    expect(shownStop()).toContain(STOP_SENTENCES.kraken);
  });

  it("reads and evaluates Coinbase's rails once Coinbase is chosen", async () => {
    const client = clientAnsweringEachVenue();
    await openPanel(client);
    fireEvent.change(screen.getByTestId("live-guardrails-revision"), {
      target: { value: "rev-1" },
    });

    fireEvent.change(venueSelect(), { target: { value: "coinbase" } });

    await waitFor(() => expect(client.getLiveGuardrails).toHaveBeenLastCalledWith("coinbase", "rev-1"));
    await waitFor(() => expect(shownStop()).toContain(STOP_SENTENCES.coinbase));
    expect(shownStop()).not.toContain(STOP_SENTENCES.kraken);

    fireEvent.click(screen.getByTestId("live-guardrails-refresh"));
    await waitFor(() => expect(client.getLiveGuardrails).toHaveBeenCalledTimes(3));
    expect(client.getLiveGuardrails).toHaveBeenLastCalledWith("coinbase", "rev-1");

    await waitFor(() => expect(venueSelect().disabled).toBe(false));
    fireEvent.click(screen.getByTestId("live-guardrails-evaluate"));
    await waitFor(() => {
      expect(client.evaluateLiveGuardrails).toHaveBeenCalledWith("coinbase", "rev-1", true);
    });
    expect(client.evaluateLiveGuardrails).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId("live-guardrails-journaled")).toBeDefined();
  });

  it("drops the last venue's rails at once and shows the chosen venue's when they answer", async () => {
    const coinbaseRead = deferred<LiveGuardrailsView>();
    const getLiveGuardrails = vi.fn((venue: string) =>
      venue === "coinbase" ? coinbaseRead.promise : Promise.resolve(paperOnlyView(venue)),
    );
    await openPanel({ getLiveGuardrails });
    expect(shownStop()).toContain(STOP_SENTENCES.kraken);

    fireEvent.change(venueSelect(), { target: { value: "coinbase" } });

    expect(screen.queryByTestId("live-guardrails-result")).toBeNull();
    expect(venueSelect().value).toBe("coinbase");
    expect(venueSelect().disabled).toBe(true);

    await act(async () => {
      coinbaseRead.resolve(paperOnlyView("coinbase"));
    });
    expect(shownStop()).toContain(STOP_SENTENCES.coinbase);
    expect(venueSelect().disabled).toBe(false);
  });

  it("says live trading is off on Coinbase too while the release is paper-only", async () => {
    const client = clientAnsweringEachVenue();
    await openPanel(client);

    fireEvent.change(venueSelect(), { target: { value: "coinbase" } });

    await waitFor(() => expect(client.getLiveGuardrails).toHaveBeenLastCalledWith("coinbase", ""));
    await waitFor(() => expect(shownStop()).toContain(STOP_SENTENCES.coinbase));
    expect(screen.getByTestId("live-guardrails-ok").textContent).toBe(
      "Not ready: live trading is off in this release.",
    );
    expect(screen.getByTestId("live-guardrails-rail-paper_only_rail").getAttribute("data-state")).toBe(
      "blocking",
    );
  });
});
