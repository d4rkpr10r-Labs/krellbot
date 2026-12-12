/**
 * Packs and Settings → Trust & billing in plain words, for a buyer (M46.A4).
 * Contract: KRELL-SIGNAL-20261010.
 *
 * What a buyer sees without opening a disclosure:
 * - the three lanes read "Krellbot packs", "Community packs (not reviewed)"
 *   and "Free starters";
 * - one price, the subscription's (M46 decision D2, "$39 a month today"),
 *   on both screens;
 * - no "fake processor in CI", "ed25519", "SKU" or "packs/catalog/".
 *
 * The exact terms are not deleted: each one stays reachable in a Details
 * element or a `title`. The entitlement rules below are the copy the backend
 * serves today (`_ENTITLEMENT_RULES` in `src/krellbot/api/app.py`).
 */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { VersionClient } from "../../api/version";
import type { KeysClient } from "../keys/client";
import type { TrustClient } from "../onboarding/client";
import type { ReferralClient } from "../referral/client";
import type {
  EntitlementDisclosure,
  EntitlementsClient,
} from "../settings/EntitlementsCard";
import { SettingsView } from "../settings/SettingsView";
import type {
  CatalogueDocument,
  CommunityIndexDocument,
  PacksClient,
  RefundResult,
} from "./client";
import { PacksView } from "./PacksView";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

const LANES = {
  krellbot: "Krellbot packs",
  community: "Community packs (not reviewed)",
  starters: "Free starters",
} as const;

/** D2: one subscription, at the price the owner sets; the site says the same. */
const SUBSCRIPTION_PRICE = "$39 a month";

/** Terms a buyer must not read; each stays reachable in Details or a title. */
const EXACT_TERMS: ReadonlyArray<{ name: string; visible: RegExp; exact: RegExp }> = [
  { name: "fake processor in CI", visible: /fake processor/i, exact: /fake processor in CI/ },
  { name: "ed25519", visible: /ed25519/i, exact: /ed25519/ },
  { name: "SKU", visible: /\bSKUs?\b/i, exact: /\bSKUs?\b/ },
  { name: "packs/catalog/", visible: /packs\/catalog\//i, exact: /packs\/catalog\// },
];

/** Text a person sees without opening a disclosure or hovering a title. */
function visibleText(root: HTMLElement): string {
  const copy = root.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("[hidden]").forEach((el) => el.remove());
  copy.querySelectorAll("details:not([open])").forEach((details) => {
    Array.from(details.childNodes).forEach((child) => {
      if (!(child instanceof HTMLElement && child.tagName === "SUMMARY")) {
        child.remove();
      }
    });
  });
  return copy.textContent ?? "";
}

/** True when `term` sits in a Details element or a `title` under `root`. */
function reachableInDetailsOrTitle(root: HTMLElement, term: RegExp): boolean {
  const inDetails = Array.from(root.querySelectorAll("details")).some((details) =>
    term.test(details.textContent ?? ""),
  );
  const inTitle = Array.from(root.querySelectorAll("[title]")).some((el) =>
    term.test(el.getAttribute("title") ?? ""),
  );
  return inDetails || inTitle;
}

function pricesIn(text: string): string[] {
  return text.match(/[$€£¥]\s*\d[\d.,]*/g) ?? [];
}

// ---- Packs -----------------------------------------------------------------

const CATALOGUE: CatalogueDocument = {
  schema_version: "1",
  catalogue_version: "3",
  updated: "2026-12-01T00:00:00Z",
  packs: [
    {
      id: "free-dual-ma",
      tier: "free",
      label: "Free Dual MA",
      description: "Two moving averages",
      version: "1.0.0",
      permissions: [],
    },
    {
      id: "paid-triple-stack",
      tier: "paid",
      label: "Triple Stack",
      description: "Three moving averages",
      version: "2.0.0",
      permissions: ["catalog"],
    },
  ],
};

const COMMUNITY: CommunityIndexDocument = {
  schema_version: "1",
  index_url:
    "https://raw.githubusercontent.com/d4rk-pri0r/krellbot-community-packs/main/index.json",
  fetched_at: "2026-12-01T18:00:00.000Z",
  packs: [
    {
      id: "trend-follow",
      url: "https://raw.githubusercontent.com/d4rk-pri0r/krellbot-community-packs/main/packs/trend-follow.json",
      author: "community-example",
      label: "Trend follow",
    },
  ],
};

const TELEMETRY = {
  schema_version: "1",
  enabled: false,
  default_off: true,
  funnel_events: [],
  disclosure: "Telemetry is opt-in and off by default.",
};

function packsClient(): PacksClient {
  return {
    listInstalled: vi.fn(async () => []),
    listCatalogue: vi.fn(async () => CATALOGUE),
    install: vi.fn(async () => ({ ok: false, code: "unused", message: "unused" })),
    // The store refuses a checkout for an entry it does not sell.
    startCheckout: vi.fn(async (sku: string) => ({
      schema_version: "1",
      status: "refused" as const,
      message: "sku not paid",
      sku,
      entitlements: [],
      session_id: null,
    })),
    requestRefund: vi.fn(),
    redeemActivation: vi.fn(),
    listCommunityIndex: vi.fn(async () => COMMUNITY),
    installCommunity: vi.fn(),
    openCommunityPack: vi.fn(),
    getTelemetryConsent: vi.fn(async () => TELEMETRY),
    setTelemetryConsent: vi.fn(async () => TELEMETRY),
  } as unknown as PacksClient;
}

async function renderPacks(): Promise<HTMLElement> {
  render(<PacksView client={packsClient()} />);
  await screen.findByTestId("pack-catalogue-list");
  await screen.findByTestId("community-index-list");
  return screen.getByTestId("packs-view");
}

describe("Packs in plain words", () => {
  it("names the three lanes Krellbot packs, Community packs (not reviewed) and Free starters", async () => {
    await renderPacks();

    const krellbot = screen.getByRole("region", { name: LANES.krellbot });
    expect(krellbot.getAttribute("data-pack-source")).toBe("signed_catalogue");
    expect(screen.getByTestId("pack-catalogue-source-badge").textContent).toBe(LANES.krellbot);

    const community = screen.getByRole("region", { name: LANES.community });
    expect(community.getAttribute("data-pack-source")).toBe("community");
    expect(screen.getByTestId("community-index-source-badge").textContent).toBe(
      LANES.community,
    );
    expect(screen.getByTestId("community-index-source-trend-follow").textContent).toBe(
      LANES.community,
    );

    const legend = screen.getByTestId("packs-source-legend");
    const badges = Array.from(
      legend.querySelectorAll(".kbot-packs-view__source-badge"),
    ).map((badge) => badge.textContent);
    expect(badges).toEqual([LANES.krellbot, LANES.community, LANES.starters]);
  });

  it("shows one price, the subscription's", async () => {
    const view = await renderPacks();
    const shown = visibleText(view);
    expect(shown).toContain(SUBSCRIPTION_PRICE);
    expect(pricesIn(shown)).toEqual(["$39"]);
  });

  it("keeps the four developer terms out of what a buyer sees, and in Details or a title", async () => {
    const view = await renderPacks();

    // A refused checkout is part of what a buyer can see on this screen.
    fireEvent.click(screen.getByTestId("pack-catalogue-checkout-paid-triple-stack"));
    const refused = await screen.findByTestId(
      "pack-catalogue-checkout-status-paid-triple-stack",
    );
    expect(refused.textContent).toBe("Checkout is only for paid Krellbot packs.");

    const shown = visibleText(view);
    for (const term of EXACT_TERMS) {
      expect(shown, term.name).not.toMatch(term.visible);
      expect(reachableInDetailsOrTitle(view, term.exact), term.name).toBe(true);
    }
  });
});

// ---- Settings → Trust & billing ---------------------------------------------

/** The rules `GET /api/v1/entitlements` serves today, verbatim. */
const SERVED_RULES: EntitlementDisclosure["rules"] = [
  {
    key: "paid_catalogue_entries_need_license",
    group: "gated",
    text: "In the tick, the license decides one thing: whether packs installed from the paid catalogue (packs/catalog/) may open new positions.",
  },
  {
    key: "grace_keeps_entries",
    group: "gated",
    text: "While the license is active or past due, those packs keep opening positions until the grace date last verified on this computer. The tick does not go online to check.",
  },
  {
    key: "after_grace_entries_stop",
    group: "gated",
    text: "After that grace date, or if the license has any other status or was never verified on this computer, paid catalogue packs open no new positions.",
  },
  {
    key: "exits_and_stops_continue",
    group: "continues",
    text: "Exits and protective stops keep running for every pack, paid catalogue packs included.",
  },
  {
    key: "own_and_community_packs_never_gated",
    group: "never_gated",
    text: "Packs you write and community packs never need a license. A lapse does not change how they run.",
  },
  {
    key: "paid_install_needs_sku_entitlement",
    group: "records",
    text: "Installing a paid catalogue entry from Packs needs its purchase recorded on this computer as a SKU entitlement. Checkout records it; a refund removes it.",
  },
  {
    key: "records_can_disagree",
    group: "records",
    text: "The license status decides new entries. The SKU entitlements decide paid installs. They are separate records on this computer and can disagree. A refund removes the SKU entitlement but does not change the license status, so a refunded pack that is already running keeps opening new positions until the license lapses.",
  },
];

function entitlementsClient(skus: string[]): EntitlementsClient {
  return {
    getEntitlements: vi.fn(async () => ({
      schema_version: "1",
      license: {
        status: "missing",
        period_end: null,
        grace_until: null,
        paid_catalogue_entries_allowed: false,
      },
      license_gated_packs: skus,
      sku_entitlements: skus,
      records_can_disagree: true,
      rules: SERVED_RULES,
    })),
  };
}

function renderTrust(opts: {
  skus: string[];
  requestRefund?: (sku: string) => Promise<RefundResult>;
}): HTMLElement {
  const keys: KeysClient = {
    getStatus: vi.fn().mockResolvedValue({
      schema_version: "1",
      venue: "kraken",
      present: false,
      corrupt: false,
      message: "no key stored",
      backend_label: null,
      balances: null,
      balances_available: false,
    }),
    probeAndStore: vi.fn(),
    remove: vi.fn(),
  };
  const trust: TrustClient = { getTrust: vi.fn().mockRejectedValue(new Error("unused")) };
  const referral: ReferralClient = {
    getStatus: vi.fn().mockResolvedValue({
      schema_version: "1",
      headline: "Exchange fee share / referral",
      body: "Exchange referral disclosure.",
      packs_body: "Packs referral disclosure.",
      earn_rule: "Disclosed attribution.",
      source: "local",
      receipt_count: 0,
      receipts: [],
    }),
    attribute: vi.fn(),
  };
  const version: VersionClient = {
    getVersion: vi.fn().mockResolvedValue({
      schema_version: "1",
      version: "0.9.7",
      channel: "prerelease",
      artifacts_signed: false,
    }),
  };
  const packs = {
    getTelemetryConsent: vi.fn(async () => TELEMETRY),
    setTelemetryConsent: vi.fn(async () => TELEMETRY),
    redeemActivation: vi.fn(),
    requestRefund:
      opts.requestRefund ??
      vi.fn(async (sku: string): Promise<RefundResult> => ({
        schema_version: "1",
        status: "refused",
        message: "sku not entitled",
        sku,
        entitlements: [],
        refund_id: null,
      })),
  } as unknown as PacksClient;
  render(
    <SettingsView
      section="trust"
      onSectionChange={() => {}}
      onNavigate={() => {}}
      keysClient={keys}
      trustClient={trust}
      referralClient={referral}
      versionClient={version}
      packsClient={packs}
      entitlementsClient={entitlementsClient(opts.skus)}
    />,
  );
  return screen.getByTestId("settings-section-trust");
}

describe("Settings → Trust & billing in plain words", () => {
  it("shows one price, the subscription's, outside the license card", async () => {
    const section = renderTrust({ skus: [] });
    await within(section).findByTestId("entitlements-rules");
    const shown = visibleText(section);
    expect(shown).toContain(SUBSCRIPTION_PRICE);
    expect(pricesIn(shown)).toEqual(["$39"]);
    expect(visibleText(within(section).getByTestId("settings-entitlements"))).not.toMatch(
      /[$€£¥]/,
    );
  });

  it("keeps the served rules' meaning, with the exact wording in a title", async () => {
    const section = renderTrust({ skus: ["paid-sma"] });
    const rules = await within(section).findByTestId("entitlements-rules");

    const gate = within(rules).getByTestId("entitlements-rule-paid_catalogue_entries_need_license");
    expect(gate.textContent).toBe(
      "In the tick, the license decides one thing: whether packs installed from the paid catalogue may open new positions.",
    );
    expect(gate.getAttribute("title")).toBe(SERVED_RULES[0].text);

    const install = within(rules).getByTestId("entitlements-rule-paid_install_needs_sku_entitlement");
    expect(install.textContent).toBe(
      "Installing a paid catalogue entry from Packs needs its purchase recorded on this computer as a per-pack purchase. Checkout records it; a refund removes it.",
    );
    expect(install.getAttribute("title")).toBe(SERVED_RULES[5].text);

    // A rule with no developer term renders exactly as served, with no title.
    const exits = within(rules).getByTestId("entitlements-rule-exits_and_stops_continue");
    expect(exits.textContent).toBe(SERVED_RULES[3].text);
    expect(exits.hasAttribute("title")).toBe(false);

    const records = within(section).getByTestId("entitlements-sku");
    expect(records.textContent).toBe("Per-pack purchases recorded here: paid-sma.");
    expect(records.getAttribute("title")).toMatch(/SKU entitlements/);
  });

  it("keeps SKU and packs/catalog/ out of what a buyer sees, refund form errors included, and in a title", async () => {
    const section = renderTrust({ skus: ["paid-sma"] });
    await within(section).findByTestId("entitlements-rules");

    const refund = within(section).getByTestId("pack-library-refund");
    expect(within(refund).getByLabelText("Pack ID")).toBe(
      within(refund).getByTestId("pack-library-refund-input"),
    );

    // An empty request, then one the store refuses as not bought here.
    fireEvent.click(within(refund).getByTestId("pack-library-refund-submit"));
    expect((await within(refund).findByTestId("pack-library-refund-error")).textContent).toBe(
      "Enter a pack ID to request a refund.",
    );
    let shown = visibleText(section);
    for (const term of EXACT_TERMS) {
      expect(shown, term.name).not.toMatch(term.visible);
    }

    fireEvent.change(within(refund).getByTestId("pack-library-refund-input"), {
      target: { value: "paid-sma" },
    });
    fireEvent.click(within(refund).getByTestId("pack-library-refund-submit"));
    await waitFor(() => {
      expect(within(refund).getByTestId("pack-library-refund-error").textContent).toBe(
        "This computer has no purchase recorded for that pack.",
      );
    });
    shown = visibleText(section);
    for (const term of EXACT_TERMS) {
      expect(shown, term.name).not.toMatch(term.visible);
    }

    for (const term of EXACT_TERMS.filter((t) => t.name === "SKU" || t.name === "packs/catalog/")) {
      expect(reachableInDetailsOrTitle(section, term.exact), term.name).toBe(true);
    }
  });
});
