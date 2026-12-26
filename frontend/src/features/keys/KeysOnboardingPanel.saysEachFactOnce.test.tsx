/**
 * A keys panel says each fact once: an absent key reads "no key stored" in
 * its status line and nowhere else, and the release's key note shows in the
 * panel unless the screen around it already says it (Settings → Exchange
 * keys says it once for both panels). Fake clients only.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { releaseCopy } from "../../release/releaseCopy";
import { KeysOnboardingPanel } from "./KeysOnboardingPanel";
import type { KeysClient, KeysStatus, KeysVenue } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function absentClient(venue: KeysVenue): KeysClient {
  const status: KeysStatus = {
    schema_version: "1",
    venue,
    present: false,
    corrupt: false,
    message: "no key stored",
    backend_label: null,
    balances: null,
    balances_available: false,
  };
  return {
    getStatus: vi.fn().mockResolvedValue(status),
    probeAndStore: vi.fn(),
    remove: vi.fn(),
  };
}

const NO_KEY = /no key stored|key is stored/gi;

describe.each(["kraken", "coinbase"] as const)("the %s keys panel says each fact once", (venue) => {
  it("says an absent key is not stored once, in its status line", async () => {
    render(<KeysOnboardingPanel client={absentClient(venue)} venue={venue} />);
    const status = await screen.findByTestId(`keys-status-${venue}`);
    expect(status.textContent).toMatch(/no key stored/i);
    const panel = screen.getByTestId(`keys-onboarding-${venue}`);
    expect((panel.textContent ?? "").match(NO_KEY)).toHaveLength(1);
    expect(screen.getByTestId(`keys-absent-${venue}`).textContent).toBe(
      "Enter trade-only key material below.",
    );
  });

  it("shows the release's key note by default, as a panel on its own", async () => {
    render(<KeysOnboardingPanel client={absentClient(venue)} venue={venue} />);
    await screen.findByTestId(`keys-status-${venue}`);
    expect(screen.getByTestId(`keys-paper-only-${venue}`).textContent).toBe(releaseCopy(true).keysNote);
  });

  it("leaves the note to the screen around it when told the screen says it", async () => {
    render(<KeysOnboardingPanel client={absentClient(venue)} venue={venue} showReleaseNote={false} />);
    await screen.findByTestId(`keys-status-${venue}`);
    expect(screen.queryByTestId(`keys-paper-only-${venue}`)).toBeNull();
    expect(screen.getByTestId(`keys-onboarding-${venue}`).textContent).not.toMatch(/needs no exchange key/i);
  });
});
