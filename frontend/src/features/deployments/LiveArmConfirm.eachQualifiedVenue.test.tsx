/**
 * Deploy's live arm offers each qualified live venue (QUALIFIED_LIVE_VENUES),
 * arms on the venue chosen, and asks for LIVE again when the venue changes.
 * While the release is paper-only, every venue is listed and none can be
 * chosen. Contract: KRELL-SIGNAL-20261010.
 *
 * Fake clients only: no network, no keys, no orders.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { QUALIFIED_LIVE_VENUES } from "../../markets/qualifiedLiveVenues";
import {
  LiveArmConfirm,
  type LiveArmConfirmAuthView,
  type LiveArmConfirmClient,
  type LiveArmConfirmResult,
} from "./LiveArmConfirm";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const PAPER_ONLY_VIEW: LiveArmConfirmAuthView = {
  release_policy: "paper_only",
  release_policy_code: "live_disabled_paper_only_release",
  release_policy_message:
    "v0.9.7 is a paper-only release: live order send is disabled regardless of environment, stored keys, or authorization.",
  confirmation_required: "LIVE",
};

const LIVE_ALLOWED_VIEW: LiveArmConfirmAuthView = {
  release_policy: "live_allowed",
  release_policy_code: "ok",
  confirmation_required: "LIVE",
};

function armed(venue: string, pair: string): LiveArmConfirmResult {
  return {
    schema_version: "1",
    code: "armed",
    ok: true,
    effect: "changed",
    message: `armed on ${venue} ${pair}`,
    venue,
    pair,
  };
}

function clientWith(view: LiveArmConfirmAuthView, armLive = vi.fn()): LiveArmConfirmClient {
  return { getLiveAuthorization: vi.fn().mockResolvedValue(view), armLive };
}

function venueSelect(): HTMLSelectElement {
  return screen.getByTestId("live-arm-confirm-venue") as HTMLSelectElement;
}

function offered(): string[] {
  return Array.from(venueSelect().options, (option) => option.value);
}

function submitButton(): HTMLButtonElement {
  return screen.getByTestId("live-arm-confirm-submit") as HTMLButtonElement;
}

function type(testId: string, value: string): void {
  fireEvent.change(screen.getByTestId(testId), { target: { value } });
}

/** The panel's read answered and its form is enabled. */
async function openOnLiveEngine(client: LiveArmConfirmClient): Promise<void> {
  render(<LiveArmConfirm client={client} />);
  await waitFor(() => expect(venueSelect().disabled).toBe(false));
}

describe("Deploy's live arm offers each qualified live venue", () => {
  it("lists exactly the qualified live venues, Kraken first and chosen", async () => {
    await openOnLiveEngine(clientWith(LIVE_ALLOWED_VIEW));

    expect(offered()).toEqual([...QUALIFIED_LIVE_VENUES]);
    expect(offered()).toContain("coinbase");
    expect(offered()).not.toContain("binance");
    expect(venueSelect().value).toBe("kraken");
  });

  it("names no venue in its title or its region", async () => {
    await openOnLiveEngine(clientWith(LIVE_ALLOWED_VIEW));

    const panel = screen.getByRole("region", { name: "Live arm" });
    expect(panel).toBe(screen.getByTestId("live-arm-confirm-panel"));
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Live arm");
  });

  it("arms on Coinbase when Coinbase is chosen", async () => {
    const armLive = vi.fn().mockResolvedValue(armed("coinbase", "BTC-USD"));
    await openOnLiveEngine(clientWith(LIVE_ALLOWED_VIEW, armLive));

    type("live-arm-confirm-venue", "coinbase");
    type("live-arm-confirm-revision", "rev-coinbase-1");
    type("live-arm-confirm-live", "LIVE");
    fireEvent.click(submitButton());

    await waitFor(() => {
      expect(armLive).toHaveBeenCalledWith("rev-coinbase-1", "coinbase", "LIVE");
    });
    expect(armLive).toHaveBeenCalledTimes(1);
    const result = await screen.findByTestId("live-arm-confirm-result");
    expect(result.textContent).toMatch(/code: armed/);
    expect(result.textContent).toMatch(/venue: coinbase/);
    expect(result.textContent).toMatch(/pair: BTC-USD/);
  });

  it("drops the typed LIVE and the last verdict when another venue is chosen", async () => {
    const armLive = vi.fn().mockResolvedValue(armed("kraken", "XXBTZUSD"));
    await openOnLiveEngine(clientWith(LIVE_ALLOWED_VIEW, armLive));
    type("live-arm-confirm-revision", "rev-1");
    type("live-arm-confirm-live", "LIVE");
    fireEvent.click(submitButton());
    expect((await screen.findByTestId("live-arm-confirm-result")).textContent).toMatch(
      /venue: kraken/,
    );

    type("live-arm-confirm-venue", "coinbase");

    expect(venueSelect().value).toBe("coinbase");
    expect(screen.queryByTestId("live-arm-confirm-result")).toBeNull();
    expect((screen.getByTestId("live-arm-confirm-live") as HTMLInputElement).value).toBe("");
    expect((screen.getByTestId("live-arm-confirm-revision") as HTMLInputElement).value).toBe(
      "rev-1",
    );
    expect(submitButton().disabled).toBe(true);

    // LIVE typed again arms on the venue now shown, never the one before.
    type("live-arm-confirm-live", "LIVE");
    expect(submitButton().disabled).toBe(false);
    fireEvent.click(submitButton());
    await waitFor(() => expect(armLive).toHaveBeenCalledTimes(2));
    expect(armLive).toHaveBeenLastCalledWith("rev-1", "coinbase", "LIVE");
  });

  it("ignores a venue it does not offer", async () => {
    const armLive = vi.fn().mockResolvedValue(armed("kraken", "XXBTZUSD"));
    await openOnLiveEngine(clientWith(LIVE_ALLOWED_VIEW, armLive));
    type("live-arm-confirm-revision", "rev-1");
    type("live-arm-confirm-live", "LIVE");

    type("live-arm-confirm-venue", "binance");

    expect(venueSelect().value).toBe("kraken");
    fireEvent.click(submitButton());
    await waitFor(() => expect(armLive).toHaveBeenCalledWith("rev-1", "kraken", "LIVE"));
  });

  it("lists every qualified venue but lets none be chosen while the release is paper-only", async () => {
    const armLive = vi.fn();
    render(<LiveArmConfirm client={clientWith(PAPER_ONLY_VIEW, armLive)} />);

    expect(await screen.findByTestId("live-arm-confirm-paper-only")).toBeDefined();
    expect(offered()).toEqual([...QUALIFIED_LIVE_VENUES]);
    expect(venueSelect().disabled).toBe(true);
    expect((screen.getByTestId("live-arm-confirm-live") as HTMLInputElement).disabled).toBe(true);
    expect(submitButton().disabled).toBe(true);

    // A submit that bypasses the disabled button is refused by the handler too.
    fireEvent.submit(submitButton().closest("form")!);
    expect(armLive).not.toHaveBeenCalled();
  });
});
