// The viewer's zone and "now" are pinned, so the saved time below never depends on the host.
process.env.TZ = "America/New_York";

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PackCatalogue, savedListSentence } from "./PackCatalogue";
import type { CatalogueDocument, CheckoutResult, PackInstallResult, PacksClient } from "./client";
import { PackLibraryHttpError } from "./client";

/**
 * When the pack store can't be reached, the engine serves the list Krellbot
 * saved the last time it reached the store (M46.A5). Packs says so in one
 * plain note above that list: the store can't be reached right now, this is
 * the list Krellbot saved and when, in the person's own time, and installed
 * packs keep working. A list from the store itself carries no note.
 * Contract: KRELL-SIGNAL-20261010. Fixture data only.
 */

const NOW = Date.UTC(2027, 0, 20, 12, 0, 0);
const SAVED_AT = "2027-01-15T08:00:00Z"; // 3:00 AM in New York, 5:00 PM in Tokyo

const SAVED_ON =
  "Krellbot can't reach the pack store right now, so this is the list it saved on Jan 15, 3:00 AM. " +
  "Your installed packs keep working.";
const SAVED_EARLIER =
  "Krellbot can't reach the pack store right now, so this is the list it saved earlier. " +
  "Your installed packs keep working.";
const JARGON = /stale|cache|verified|envelope|\b502\b|HTTP/i;

const FROM_THE_STORE: CatalogueDocument = {
  schema_version: "1",
  catalogue_version: "1",
  updated: "2026-11-15T00:00:00Z",
  packs: [
    {
      id: "free-dual-ma",
      tier: "free",
      label: "Free Dual MA",
      description: "Educational free pack",
      version: "1.0.0",
      permissions: [],
    },
    {
      id: "paid-triple-stack",
      tier: "paid",
      label: "Triple Stack",
      description: "Paid catalogue pack",
      version: "2.1.0",
      permissions: ["catalog"],
    },
  ],
};

const SAVED_LIST: CatalogueDocument = { ...FROM_THE_STORE, stale: true, verified_at: SAVED_AT };

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  cleanup();
  vi.restoreAllMocks();
});

const CONSENT = {
  schema_version: "1",
  enabled: false,
  default_off: true,
  funnel_events: ["view", "checkout_start", "checkout_success", "checkout_fail", "install", "arm"],
  disclosure: "Telemetry is opt-in and off by default.",
};

function makeClient(listCatalogue: PacksClient["listCatalogue"]): PacksClient {
  return {
    listInstalled: vi.fn(async () => []),
    redeemActivation: vi.fn(async () => ({
      schema_version: "1",
      status: "dead" as const,
      message: "license not accepted",
      catalog_downloaded: false,
    })),
    listCatalogue,
    install: vi.fn(async (): Promise<PackInstallResult> => ({ ok: false, code: "unused", message: "unused" })),
    startCheckout: vi.fn(
      async (sku: string): Promise<CheckoutResult> => ({
        schema_version: "1",
        status: "unreachable",
        message: "unused",
        sku,
        entitlements: [],
        session_id: null,
      }),
    ),
    requestRefund: vi.fn(async (sku: string) => ({
      schema_version: "1",
      status: "refused" as const,
      message: "unused",
      sku,
      entitlements: [],
      refund_id: null,
    })),
    listCommunityIndex: vi.fn(async () => ({ schema_version: "1", index_url: "", packs: [], fetched_at: null })),
    installCommunity: vi.fn(async () => ({ ok: false, code: "unused", message: "unused" })),
    openCommunityPack: vi.fn(async () => ({ schema_version: "1", source: "community" as const, path: "", pack: {} })),
    getTelemetryConsent: vi.fn(async () => CONSENT),
    setTelemetryConsent: vi.fn(async (enabled: boolean) => ({ ...CONSENT, enabled })),
  };
}

function savedListNote(): HTMLElement | null {
  return screen.queryByTestId("pack-catalogue-saved-list-note");
}

describe("Packs says when the list it shows is the one Krellbot saved", () => {
  it("says the store can't be reached, when the list was saved in the person's own time, and that installed packs keep working", async () => {
    const before = document.activeElement;
    render(<PackCatalogue client={makeClient(vi.fn(async () => SAVED_LIST))} />);

    const note = await screen.findByTestId("pack-catalogue-saved-list-note");
    const list = screen.getByTestId("pack-catalogue-list");

    expect(note.textContent).toBe(SAVED_ON);
    expect(note.querySelector("time")?.getAttribute("datetime")).toBe("2027-01-15T08:00:00.000Z");
    // Announced the way the panel's other non-error messages are, without taking focus.
    expect(note.getAttribute("role")).toBe("status");
    expect(note.hasAttribute("tabindex")).toBe(false);
    expect(document.activeElement).toBe(before);
    // One note, above the list.
    expect(screen.getAllByTestId("pack-catalogue-saved-list-note")).toHaveLength(1);
    expect(note.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("keeps the rest of the panel as it is: the catalogue line, the rows and their actions", async () => {
    render(<PackCatalogue client={makeClient(vi.fn(async () => SAVED_LIST))} />);
    await screen.findByTestId("pack-catalogue-saved-list-note");

    expect(screen.getByTestId("pack-catalogue-version").textContent).toBe(
      "catalogue 1 · updated 2026-11-15T00:00:00Z",
    );
    expect(screen.getByTestId("pack-catalogue-label-free-dual-ma").textContent).toBe("Free Dual MA");
    expect(screen.getByTestId("pack-catalogue-version-paid-triple-stack").textContent).toBe("2.1.0");
    expect((screen.getByTestId("pack-catalogue-install-free-dual-ma") as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByTestId("pack-catalogue-checkout-paid-triple-stack") as HTMLButtonElement).disabled).toBe(
      false,
    );
    expect((screen.getByTestId("pack-catalogue-refresh") as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByTestId("pack-catalogue-error")).toBeNull();
    expect(screen.getByTestId("pack-catalogue-panel").textContent).not.toMatch(JARGON);
  });

  it.each([
    { label: "no time", verified_at: null },
    { label: "a time that is not a date", verified_at: "yesterday" },
    { label: "an empty time", verified_at: "" },
  ])("leaves the time out when the engine sent $label", async ({ verified_at }) => {
    const saved = { ...SAVED_LIST, verified_at } as CatalogueDocument;
    render(<PackCatalogue client={makeClient(vi.fn(async () => saved))} />);

    const note = await screen.findByTestId("pack-catalogue-saved-list-note");

    expect(note.textContent).toBe(SAVED_EARLIER);
    expect(note.querySelector("time")).toBeNull();
    expect(note.getAttribute("role")).toBe("status");
  });

  it.each([
    { label: "no marker", doc: FROM_THE_STORE },
    { label: "stale false", doc: { ...FROM_THE_STORE, stale: false, verified_at: null } },
    { label: 'stale "true"', doc: { ...FROM_THE_STORE, stale: "true", verified_at: SAVED_AT } },
    { label: "stale 1", doc: { ...FROM_THE_STORE, stale: 1, verified_at: SAVED_AT } },
  ])("shows a list from the store with $label and no note", async ({ doc }) => {
    render(<PackCatalogue client={makeClient(vi.fn(async () => doc as CatalogueDocument))} />);

    await screen.findByTestId("pack-catalogue-list");

    expect(savedListNote()).toBeNull();
    expect(screen.getByTestId("pack-catalogue-panel").textContent).not.toMatch(/saved|can't reach the pack store/);
  });

  it("takes the note away when Refresh brings the list from the store", async () => {
    const listCatalogue = vi
      .fn<PacksClient["listCatalogue"]>()
      .mockResolvedValueOnce(SAVED_LIST)
      .mockResolvedValueOnce(FROM_THE_STORE);
    render(<PackCatalogue client={makeClient(listCatalogue)} />);
    await screen.findByTestId("pack-catalogue-saved-list-note");

    fireEvent.click(screen.getByTestId("pack-catalogue-refresh"));

    await waitFor(() => {
      expect(savedListNote()).toBeNull();
    });
    expect(screen.getByTestId("pack-catalogue-list")).toBeDefined();
    expect(listCatalogue).toHaveBeenCalledTimes(2);
  });

  it("shows the note after Try again brings the saved list, and takes it away when the store answers", async () => {
    const listCatalogue = vi
      .fn<PacksClient["listCatalogue"]>()
      .mockRejectedValueOnce(new PackLibraryHttpError(502, "catalogue failed: 502"))
      .mockResolvedValueOnce(SAVED_LIST)
      .mockResolvedValueOnce(FROM_THE_STORE);
    render(<PackCatalogue client={makeClient(listCatalogue)} />);
    await screen.findByTestId("pack-catalogue-error");
    expect(savedListNote()).toBeNull();

    fireEvent.click(screen.getByTestId("pack-catalogue-retry"));
    const note = await screen.findByTestId("pack-catalogue-saved-list-note");
    expect(note.textContent).toBe(SAVED_ON);
    await waitFor(() => {
      expect(screen.queryByTestId("pack-catalogue-error")).toBeNull();
    });

    fireEvent.click(screen.getByTestId("pack-catalogue-refresh"));
    await waitFor(() => {
      expect(savedListNote()).toBeNull();
    });
    expect(listCatalogue).toHaveBeenCalledTimes(3);
  });

  it("keeps the note while a refresh that fails leaves the saved list on screen", async () => {
    const listCatalogue = vi
      .fn<PacksClient["listCatalogue"]>()
      .mockResolvedValueOnce(SAVED_LIST)
      .mockRejectedValueOnce(new PackLibraryHttpError(502, "catalogue failed: 502"));
    render(<PackCatalogue client={makeClient(listCatalogue)} />);
    await screen.findByTestId("pack-catalogue-saved-list-note");

    fireEvent.click(screen.getByTestId("pack-catalogue-refresh"));
    await screen.findByTestId("pack-catalogue-error");

    expect(savedListNote()?.textContent).toBe(SAVED_ON);
    expect(screen.getByTestId("pack-catalogue-list")).toBeDefined();
  });
});

describe("the saved list's time reads in the person's own zone", () => {
  it("names the day and time where the person is", () => {
    expect(savedListSentence(SAVED_AT, { timeZone: "America/New_York", now: NOW })).toBe(SAVED_ON);
    expect(savedListSentence(SAVED_AT, { timeZone: "Asia/Tokyo", now: NOW })).toBe(
      "Krellbot can't reach the pack store right now, so this is the list it saved on Jan 15, 5:00 PM. " +
        "Your installed packs keep working.",
    );
  });

  it("adds the year when the list was saved in another year", () => {
    expect(savedListSentence(SAVED_AT, { timeZone: "America/New_York", now: Date.UTC(2028, 5, 1) })).toBe(
      "Krellbot can't reach the pack store right now, so this is the list it saved on Jan 15, 2027, 3:00 AM. " +
        "Your installed packs keep working.",
    );
  });

  it.each([null, undefined, "", "yesterday"])("says earlier when the time is %j", (verifiedAt) => {
    expect(savedListSentence(verifiedAt, { timeZone: "America/New_York", now: NOW })).toBe(SAVED_EARLIER);
  });
});
