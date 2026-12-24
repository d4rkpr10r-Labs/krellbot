/**
 * Catalogue browse + one-click install / subscription offer (M5.2 + M21.1).
 * Contract: KRELL-SIGNAL-20261010.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PackCatalogue } from "./PackCatalogue";
import type {
  CatalogueDocument,
  CheckoutResult,
  PackInstallResult,
  PackRow,
  PacksClient,
} from "./client";
import { PackLibraryHttpError } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const FREE: CatalogueDocument = {
  schema_version: "1",
  catalogue_version: "1",
  updated: "2026-11-16T00:00:00Z",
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
      description: "Paid catalog pack",
      version: "2.1.0",
      permissions: ["catalog"],
    },
  ],
};

function installedRow(pack_id: string, version: string): PackRow {
  return {
    bucket: "download_pending",
    pack_id,
    version,
    permissions: [],
    rollback_ref: null,
  };
}

function makeClient(overrides: Partial<PacksClient> = {}): PacksClient {
  return {
    listInstalled: vi.fn(async () => []),
    redeemActivation: vi.fn(async () => ({
      schema_version: "1",
      status: "dead" as const,
      message: "license not accepted",
      catalog_downloaded: false,
    })),
    listCatalogue: vi.fn(async () => FREE),
    install: vi.fn(async (pack_id: string): Promise<PackInstallResult> => ({
      ok: true,
      pack: installedRow(pack_id, "1.0.0"),
    })),
    startCheckout: vi.fn(async (sku: string): Promise<CheckoutResult> => ({
      schema_version: "1",
      status: "paid",
      message: "checkout paid",
      sku,
      entitlements: [sku],
      session_id: `cs_fake_${sku}`,
    })),
    requestRefund: vi.fn(async (sku: string) => ({
      schema_version: "1",
      status: "refunded" as const,
      message: "refund completed",
      sku,
      entitlements: [],
      refund_id: `re_fake_${sku}`,
    })),
    listCommunityIndex: vi.fn(async () => ({
      schema_version: "1",
      index_url: "",
      packs: [],
      fetched_at: null,
    })),
    installCommunity: vi.fn(async () => ({
      ok: false,
      code: "unused",
      message: "unused",
    })),
    openCommunityPack: vi.fn(async () => ({
      schema_version: "1",
      source: "community" as const,
      path: "",
      pack: {},
    })),
    getTelemetryConsent: vi.fn(async () => ({
      schema_version: "1",
      enabled: false,
      default_off: true,
      funnel_events: [
        "view",
        "checkout_start",
        "checkout_success",
        "checkout_fail",
        "install",
        "arm",
      ],
      disclosure:
        "Telemetry is opt-in and off by default. Funnel events cover catalogue view, checkout start/success/fail, install, and arm.",
    })),
    setTelemetryConsent: vi.fn(async (enabled: boolean) => ({
      schema_version: "1",
      enabled,
      default_off: true,
      funnel_events: [
        "view",
        "checkout_start",
        "checkout_success",
        "checkout_fail",
        "install",
        "arm",
      ],
      disclosure:
        "Telemetry is opt-in and off by default. Funnel events cover catalogue view, checkout start/success/fail, install, and arm.",
    })),
    ...overrides,
  };
}

describe("PackCatalogue browse and one-click install", () => {
  it("loads free and paid catalogue rows with version and tier", async () => {
    render(<PackCatalogue client={makeClient()} />);
    expect(await screen.findByTestId("pack-catalogue-list")).toBeDefined();
    expect(screen.getByTestId("pack-catalogue-version").textContent).toContain(
      "catalogue 1",
    );
    expect(screen.getByTestId("pack-catalogue-id-free-dual-ma").textContent).toBe(
      "free-dual-ma",
    );
    expect(screen.getByTestId("pack-catalogue-tier-free-dual-ma").textContent).toBe(
      "free",
    );
    expect(
      screen.getByTestId("pack-catalogue-version-free-dual-ma").textContent,
    ).toBe("1.0.0");
    expect(screen.getByTestId("pack-catalogue-tier-paid-triple-stack").textContent).toBe(
      "paid",
    );
  });

  it("one-click installs a free pack and reports bucket/version", async () => {
    const onInstalled = vi.fn();
    const install = vi.fn(async (): Promise<PackInstallResult> => ({
      ok: true,
      pack: installedRow("free-dual-ma", "1.0.0"),
    }));
    render(
      <PackCatalogue
        client={makeClient({ install })}
        onInstalled={onInstalled}
      />,
    );
    await screen.findByTestId("pack-catalogue-list");
    fireEvent.click(screen.getByTestId("pack-catalogue-install-free-dual-ma"));
    await waitFor(() => {
      expect(
        screen.getByTestId("pack-catalogue-install-status-free-dual-ma").textContent,
      ).toMatch(/Not installed · 1\.0\.0 · pack file not downloaded/);
    });
    expect(install).toHaveBeenCalledWith("free-dual-ma");
    expect(onInstalled).toHaveBeenCalledOnce();
  });

  it("offers the subscription and keeps individual paid packs read-only", async () => {
    const client = makeClient();
    render(<PackCatalogue client={client} />);
    const row = await screen.findByTestId("pack-catalogue-row-paid-triple-stack");
    expect(screen.getByTestId("pack-catalogue-subscription").textContent).toContain(
      "Paid packs come with the Krellbot packs subscription: $39 a month.",
    );
    expect(within(row).getByText("Included with the subscription")).toBeDefined();
    expect(within(row).queryByRole("button")).toBeNull();
    expect(within(row).queryByRole("link")).toBeNull();
    expect(client.startCheckout).not.toHaveBeenCalled();
  });

  it("never starts a separate checkout on refresh or when installing a free pack", async () => {
    const client = makeClient();
    const onInstalled = vi.fn();
    render(<PackCatalogue client={client} onInstalled={onInstalled} />);
    await screen.findByTestId("pack-catalogue-list");
    fireEvent.click(screen.getByRole("button", { name: "Refresh catalogue" }));
    await waitFor(() => expect(client.listCatalogue).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByTestId("pack-catalogue-install-free-dual-ma"));
    await waitFor(() => expect(onInstalled).toHaveBeenCalledOnce());
    expect(client.install).toHaveBeenCalledWith("free-dual-ma");
    expect(screen.queryByRole("button", { name: /checkout|buy/i })).toBeNull();
    expect(client.startCheckout).not.toHaveBeenCalled();
  });

  it("shows a truthful catalogue failure instead of inventing rows", async () => {
    const listCatalogue = vi.fn(async () => {
      throw new PackLibraryHttpError(502, "catalogue failed: 502");
    });
    render(<PackCatalogue client={makeClient({ listCatalogue })} />);
    expect(await screen.findByTestId("pack-catalogue-error")).toBeDefined();
    expect(screen.getByTestId("pack-catalogue-error").textContent).toMatch(
      /Couldn't reach the pack catalogue\. Packs you've installed still work\./,
    );
    expect(screen.getByTestId("pack-catalogue-error-detail").textContent).toBe(
      "Catalogue failed (HTTP 502)",
    );
    expect(screen.queryByTestId("pack-catalogue-list")).toBeNull();
  });

  it.each(["paid", "free"] as const)("keeps a stale %s DCA launch row unavailable with honest copy", async (tier) => {
    const launchDoc: CatalogueDocument = {
      schema_version: "1",
      catalogue_version: "1",
      updated: "2026-11-18T00:00:00Z",
      packs: [
        {
          id: "paid-launch-dca",
          tier,
          label: "Launch DCA",
          description:
            "Launch DCA pack family. Tools only — not personalized advice. Research/fixture results are backtest or pinned fixture — not live market performance. No returns promises.",
          version: "1.0.0",
          permissions: ["catalog"],
        },
      ],
    };
    render(
      <PackCatalogue
        client={makeClient({ listCatalogue: vi.fn(async () => launchDoc) })}
      />,
    );
    expect(
      await screen.findByTestId("pack-catalogue-launch-family-honesty"),
    ).toBeDefined();
    const familyHonesty =
      screen.getByTestId("pack-catalogue-launch-family-honesty").textContent ?? "";
    expect(familyHonesty.toLowerCase()).toContain("not personalized advice");
    expect(familyHonesty.toLowerCase()).toMatch(/fixture/);
    expect(familyHonesty.toLowerCase()).toMatch(/backtest/);
    expect(familyHonesty.toLowerCase()).not.toMatch(/guaranteed\s+returns?/);
    expect(
      screen.getByTestId("pack-catalogue-launch-honesty-paid-launch-dca").textContent,
    ).toMatch(/not personalized advice/i);
    expect(screen.queryByTestId("pack-catalogue-install-paid-launch-dca")).toBeNull();
    expect(screen.queryByTestId("pack-catalogue-checkout-paid-launch-dca")).toBeNull();
    const row = within(screen.getByTestId("pack-catalogue-row-paid-launch-dca"));
    expect(row.getByText("Unavailable")).toBeDefined();
    expect(row.queryByRole("button")).toBeNull();
    expect(row.queryByRole("link")).toBeNull();
  });

  it("does not duplicate the opt-in telemetry checkbox on the catalogue (lives in Settings → Privacy)", async () => {
    render(<PackCatalogue client={makeClient()} />);
    await screen.findByTestId("pack-catalogue-list");
    expect(screen.queryByTestId("pack-catalogue-telemetry-consent")).toBeNull();
    expect(screen.queryByTestId("pack-catalogue-telemetry-opt-in")).toBeNull();
  });
});

describe("hosted subscription", () => {
  const session_id = "cs_test_abc123";
  const url = "https://checkout.stripe.com/c/pay/" + session_id + "#fragment";
  const pending = { status: "pending", session_id, url };

  it("opens one test session, leaving the same link if popups are blocked", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    const client = makeClient({
      subscriptionAvailable: async () => true,
      startSubscription: vi.fn(async () => pending),
    });
    render(<PackCatalogue client={client} />);
    const buy = await screen.findByRole("button", { name: /buy subscription/i });
    fireEvent.click(buy);
    fireEvent.click(buy);
    const link = await screen.findByRole("link", { name: "Open test checkout" });
    expect(link.getAttribute("href")).toBe(url);
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(open).toHaveBeenCalledWith(url, "_blank", "noopener,noreferrer");
    expect(client.startSubscription).toHaveBeenCalledTimes(1);
    expect(client.startCheckout).not.toHaveBeenCalled();
    expect(client.install).not.toHaveBeenCalled();
    expect(screen.getByText(/Finish paying in your browser/)).toBeTruthy();
  });

  it.each([
    { ...pending, status: "paid" },
    { ...pending, url: "javascript:alert(1)" },
    { ...pending, session_id: "cs_test_other" },
    { ...pending, url: url.replace(".com/", ".com.evil.invalid/") },
    { ...pending, session_id: "cs_live_abc123", url: url.replace("test_", "live_") },
  ])("refuses unsafe or mismatched checkout replies %j", async (reply) => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    const client = makeClient({
      subscriptionAvailable: async () => true,
      startSubscription: async () => reply,
    });
    render(<PackCatalogue client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: /buy subscription/i }));
    expect(await screen.findByText(/Could not open checkout/)).toBeTruthy();
    expect(open).not.toHaveBeenCalled();
    expect(screen.queryByText("Open test checkout")).toBeNull();
    expect(client.install).not.toHaveBeenCalled();
  });
});

it("requests only a subscription with the workstation session and CSRF header", async () => {
  const { createHttpClient } = await import("./client");
  const client = createHttpClient();
  const request = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ subscription: true }),
  });
  vi.stubGlobal("fetch", request);
  try {
    expect(await client.subscriptionAvailable?.()).toBe(true);
    await client.startSubscription?.();
    expect(request).toHaveBeenLastCalledWith("/api/v1/checkout/start", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": expect.any(String) },
      body: JSON.stringify({ subscription: true }),
    });
  } finally {
    vi.unstubAllGlobals();
  }
});
