/**
 * Packs opens with one plain sentence (M41.16). The pack lanes, the source
 * legend and the catalogue's install notes sit in "How packs work", and a
 * catalogue that can't be reached says so plainly, with Try again and the
 * HTTP status in Details. Honesty copy moves; it is never removed (M41
 * owner decision 5).
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PacksView } from "./PacksView";
import { PackLibraryHttpError, type CatalogueDocument, type PacksClient } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const CATALOGUE: CatalogueDocument = {
  schema_version: "1",
  catalogue_version: "1",
  updated: "2026-11-17T00:00:00Z",
  packs: [
    {
      id: "free-dual-ma",
      tier: "free",
      label: "Free Dual MA",
      description: "Signed free pack",
      version: "1.0.0",
      permissions: [],
    },
  ],
};

function makeClient(listCatalogue: PacksClient["listCatalogue"]): PacksClient {
  const telemetry = {
    schema_version: "1",
    enabled: false,
    default_off: true,
    funnel_events: [],
    disclosure: "Telemetry is opt-in and off by default.",
  };
  return {
    listInstalled: vi.fn(async () => []),
    listCatalogue,
    listCommunityIndex: vi.fn(async () => ({
      schema_version: "1",
      index_url: "",
      packs: [],
      fetched_at: null,
    })),
    getTelemetryConsent: vi.fn(async () => telemetry),
    setTelemetryConsent: vi.fn(async () => telemetry),
  } as unknown as PacksClient;
}

/** Text a person sees without opening a disclosure. */
function visibleText(root: HTMLElement): string {
  const copy = root.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("details").forEach((details) => details.remove());
  return copy.textContent ?? "";
}

describe("Packs in plain words", () => {
  it("opens with one sentence and keeps the lanes and install notes in How packs work", async () => {
    render(<PacksView client={makeClient(vi.fn(async () => CATALOGUE))} />);
    await screen.findByTestId("pack-catalogue-list");

    const head = screen.getByRole("heading", { name: "Packs", level: 1 }).closest("header");
    expect(head).not.toBeNull();
    const shown = visibleText(head as HTMLElement);
    expect(shown).toContain(
      "Add ready-made strategies to your library from the signed catalogue or the community index.",
    );
    for (const jargon of ["pack lanes", "SKU", "fake processor", "ed25519"]) {
      expect(shown, jargon).not.toContain(jargon);
    }
    expect(visibleText(screen.getByTestId("pack-catalogue-panel"))).not.toContain(
      "fake processor",
    );

    const how = screen.getByTestId("packs-how-packs-work");
    expect(how.tagName).toBe("DETAILS");
    expect(how.hasAttribute("open")).toBe(false);
    expect(how.querySelector("summary")?.textContent).toBe("How packs work");
    expect(how.contains(screen.getByTestId("packs-lanes"))).toBe(true);
    expect(how.contains(screen.getByTestId("packs-source-legend"))).toBe(true);
    expect(how.contains(screen.getByTestId("pack-catalogue-honesty"))).toBe(true);
    expect(screen.getByTestId("packs-lanes").textContent).toMatch(
      /Community\s+entries are never paid SKUs\./,
    );
    expect(screen.getByTestId("pack-catalogue-honesty").textContent).toMatch(
      /fake processor in CI/,
    );
  });

  it("says the catalogue can't be reached, and Try again loads it", async () => {
    const listCatalogue = vi
      .fn<PacksClient["listCatalogue"]>()
      .mockRejectedValueOnce(new PackLibraryHttpError(503, "catalogue failed: 503"))
      .mockResolvedValueOnce(CATALOGUE);
    render(<PacksView client={makeClient(listCatalogue)} />);

    const error = await screen.findByTestId("pack-catalogue-error");
    expect(visibleText(error)).toContain(
      "Couldn't reach the pack catalogue. Packs you've installed still work.",
    );
    expect(visibleText(error)).not.toMatch(/HTTP|503/);
    expect(screen.getByTestId("pack-catalogue-error-detail").textContent).toBe(
      "Catalogue failed (HTTP 503)",
    );

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("pack-catalogue-list")).toBeDefined();
    await waitFor(() => {
      expect(screen.queryByTestId("pack-catalogue-error")).toBeNull();
    });
    expect(listCatalogue).toHaveBeenCalledTimes(2);
  });

  it("names a failure with no HTTP response in Details too", async () => {
    render(
      <PacksView client={makeClient(vi.fn(async () => Promise.reject(new TypeError("fetch"))))} />,
    );
    expect(await screen.findByTestId("pack-catalogue-error")).toBeDefined();
    expect(screen.getByTestId("pack-catalogue-error-detail").textContent).toBe(
      "Catalogue failed (no HTTP response)",
    );
  });
});
