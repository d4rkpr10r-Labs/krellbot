/**
 * Packs and Settings → Trust & billing in plain words, for a buyer (M46.A4).
 * Contract: KRELL-SIGNAL-20261010.
 *
 * What a buyer sees without opening a disclosure:
 * - the three lanes read "Krellbot packs", "Community packs (not reviewed)"
 *   and "Free starters";
 * - one price, the subscription's (M46 decision D2, "$39 a month"), and no
 *   second amount in any currency form;
 * - no "fake processor in CI", "ed25519", "SKU" or "packs/catalog" in the
 *   text, an `aria-label`, a `placeholder` or an `alt`;
 * - the catalogue says paid packs come with the subscription and, beside
 *   the paid rows, that a row's Checkout is a separate checkout for that one
 *   pack, not the subscription;
 * - the refund copy says it covers packs bought with Checkout, not the
 *   subscription, and names no refund window.
 *
 * States rendered here, with fake clients, under those checks:
 * - Packs, loading: the catalogue, the community index and the pack library
 *   still reading, with their refresh buttons busy.
 * - Packs, catalogue: loaded (free, paid and the launch family), empty, and
 *   failed with and without an HTTP response; each checkout outcome (paid,
 *   failed, unreachable, refused, HTTP error, no response) and its busy
 *   label; each free-pack install outcome (pending download, installed,
 *   activation refusal, a refusal with no message, HTTP error, no response)
 *   and its busy label.
 * - Packs, community index: loaded, empty, failed with and without an HTTP
 *   response; each install outcome (the five typed refusals, an unknown code
 *   with no message, success, HTTP error, no response) and its busy label.
 * - Packs, pack library: empty; rows in every bucket (deployed, configured,
 *   installed, download_pending, purchased) with each row's collapsed
 *   evidence toggle; a search that matches nothing; a failed copy; a
 *   refresh in flight; a failed read with and without an HTTP response.
 * - Trust & billing: all ten served rules; the facts for each license
 *   status (missing, active, past due, lapsed, dead, revoked, other); the
 *   card reading, failed, and with the session still starting; each refund
 *   outcome (recorded, failed, unreachable, two refusals, HTTP error, no
 *   response), an empty refund request and a refund in flight; an empty
 *   activation key, a redeem with and without an HTTP response, and a redeem
 *   in flight.
 *
 * Not rendered here: text the server writes and the screen shows as served
 * (an install or community refusal's own message, a redeem result's message,
 * the license card's read-error detail); a row's opened evidence panel; a
 * successful copy ("Copied"); the referral panel beyond a loaded status with
 * no receipts; and every other Settings section.
 *
 * The exact terms are not deleted: each one a screen used before stays
 * reachable in a Details element or a `title`. `SERVED_RULES` holds all ten
 * rules `GET /api/v1/entitlements` serves today, verbatim
 * (`_ENTITLEMENT_RULES` in `src/krellbot/api/app.py`).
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
  EntitlementLicense,
  EntitlementsClient,
} from "../settings/EntitlementsCard";
import { SettingsView } from "../settings/SettingsView";
import {
  PackLibraryHttpError,
  type ActivationRedeemResult,
  type CatalogueDocument,
  type CheckoutResult,
  type CommunityIndexDocument,
  type CommunityInstallResult,
  type PackEvidenceRecord,
  type PackInstallResult,
  type PackRow,
  type PacksClient,
  type RefundResult,
} from "./client";
import { PACK_SOURCES } from "./packSources";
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
  { name: "packs/catalog/", visible: /packs\/catalog\b/i, exact: /packs\/catalog\b/ },
];

function exactTerms(...names: string[]): typeof EXACT_TERMS {
  return EXACT_TERMS.filter((term) => names.includes(term.name));
}

/** Attributes a screen reader speaks or a field shows, read as visible text. */
const SPOKEN_ATTRIBUTES = ["aria-label", "placeholder", "alt"] as const;

/**
 * An element's text with a line break at every element boundary. Unlike
 * `textContent`, a word that opens an element stays a word: "gates" in one
 * heading and "SKU" in the next line read "gates\nSKU", not "gatesSKU".
 */
function textByElement(node: Node): string {
  let text = "";
  for (const child of Array.from(node.childNodes)) {
    text +=
      child instanceof Element ? `\n${textByElement(child)}\n` : (child.nodeValue ?? "");
  }
  return text;
}

/**
 * What a person sees or hears without opening a disclosure or hovering a
 * title: the text, plus every `aria-label`, `placeholder` and `alt`, of
 * everything not hidden and not inside a closed Details.
 */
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
  const parts = [textByElement(copy)];
  for (const el of [copy, ...Array.from(copy.querySelectorAll("*"))]) {
    for (const name of SPOKEN_ATTRIBUTES) {
      const value = el.getAttribute(name);
      if (value) {
        parts.push(value);
      }
    }
  }
  return parts.join("\n");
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

/** Currency codes a price can carry before or after its number. */
const CURRENCY_CODES = "USD|EUR|GBP|CAD|AUD|NZD|JPY|CHF|SEK|NOK|DKK|INR|CNY";

/**
 * Every amount of money in `text`, in any form a price takes: a currency
 * sign on either side, with or without a prefix ("$39", "US$29", "29$",
 * "29 €"); a currency code or word on either side ("29 USD", "CHF 29",
 * "29 dollars"); or a number per period or once ("29 a month", "29/mo",
 * "99 monthly", "29 one-time").
 */
const MONEY = new RegExp(
  [
    String.raw`(?:\b(?:US|CA|AU|NZ))?[$€£¥]\s*\d[\d.,]*`,
    String.raw`\b(?:${CURRENCY_CODES})\s*\d[\d.,]*`,
    String.raw`\b\d[\d.,]*\s*(?:${CURRENCY_CODES}|dollars?|euros?|pounds?|francs?|bucks)\b`,
    String.raw`\b\d[\d.,]*\s*[$€£¥]`,
    String.raw`\b\d[\d.,]*\s*(?:a|per|\/)\s*(?:month|mo|year|yr|week|wk)\b`,
    String.raw`\b\d[\d.,]*\s*(?:one-time|once|monthly|yearly|annually|weekly)\b`,
  ].join("|"),
  "gi",
);

function amountsIn(text: string): string[] {
  return text.match(MONEY) ?? [];
}

/** No developer term, and one amount of money: the subscription's. */
function expectPlainWords(root: HTMLElement): void {
  const shown = visibleText(root);
  for (const term of EXACT_TERMS) {
    expect(shown, term.name).not.toMatch(term.visible);
  }
  expect(amountsIn(shown), "amounts of money shown").toEqual(["$39"]);
}

// ---- Packs -----------------------------------------------------------------

const FREE_PACK = {
  id: "free-dual-ma",
  tier: "free" as const,
  label: "Free Dual MA",
  description: "Two moving averages",
  version: "1.0.0",
  permissions: [],
};

const PAID_PACK = {
  id: "paid-triple-stack",
  tier: "paid" as const,
  label: "Triple Stack",
  description: "Three moving averages",
  version: "2.0.0",
  permissions: ["catalog"],
};

const LAUNCH_PACK = {
  id: "paid-launch-dca",
  tier: "paid" as const,
  label: "DCA mode",
  description: "Buys on a schedule",
  version: "1.0.0",
  permissions: [],
};

function catalogue(packs: CatalogueDocument["packs"]): CatalogueDocument {
  return {
    schema_version: "1",
    catalogue_version: "3",
    updated: "2026-12-01T00:00:00Z",
    packs,
  };
}

const CATALOGUE = catalogue([FREE_PACK, PAID_PACK]);

function communityIndex(packs: CommunityIndexDocument["packs"]): CommunityIndexDocument {
  return {
    schema_version: "1",
    index_url:
      "https://raw.githubusercontent.com/d4rk-pri0r/krellbot-community-packs/main/index.json",
    fetched_at: "2026-12-01T18:00:00.000Z",
    packs,
  };
}

const COMMUNITY = communityIndex([
  {
    id: "trend-follow",
    url: "https://raw.githubusercontent.com/d4rk-pri0r/krellbot-community-packs/main/packs/trend-follow.json",
    author: "community-example",
    label: "Trend follow",
  },
]);

/** One installed record in each bucket the pack library shows. */
const LIBRARY_ROWS: PackRow[] = (
  ["deployed", "configured", "installed", "download_pending", "purchased"] as const
).map((bucket, index) => ({
  bucket,
  pack_id: `library-${bucket.replace("_", "-")}`,
  version: index === 2 ? null : `1.${index}.0`,
  permissions: index % 2 === 0 ? ["catalog"] : [],
  rollback_ref:
    index === 0 ? { pack_id: "library-deployed", prior_revision_id: "rev-0001" } : null,
}));

const TELEMETRY = {
  schema_version: "1",
  enabled: false,
  default_off: true,
  funnel_events: [],
  disclosure: "Telemetry is opt-in and off by default.",
};

function checkoutResult(status: CheckoutResult["status"], message: string): CheckoutResult {
  return {
    schema_version: "1",
    status,
    message,
    sku: PAID_PACK.id,
    entitlements: status === "paid" ? [PAID_PACK.id] : [],
    session_id: status === "paid" ? "cs_fake" : null,
  };
}

type PacksFakes = Partial<
  Pick<
    PacksClient,
    | "listInstalled"
    | "listCatalogue"
    | "listCommunityIndex"
    | "install"
    | "startCheckout"
    | "installCommunity"
    | "getPackEvidence"
  >
>;

/** A request that is still in flight when the test reads the screen. */
function pending<T>(): Promise<T> {
  return new Promise<T>(() => {});
}

function packsClient(fakes: PacksFakes = {}): PacksClient {
  return {
    listInstalled: fakes.listInstalled ?? vi.fn(async () => []),
    listCatalogue: fakes.listCatalogue ?? vi.fn(async () => CATALOGUE),
    install:
      fakes.install ?? vi.fn(async () => ({ ok: false, code: "unused", message: "unused" })),
    // The store refuses a checkout for an entry it does not sell.
    startCheckout:
      fakes.startCheckout ?? vi.fn(async () => checkoutResult("refused", "sku not paid")),
    requestRefund: vi.fn(),
    redeemActivation: vi.fn(),
    listCommunityIndex: fakes.listCommunityIndex ?? vi.fn(async () => COMMUNITY),
    installCommunity: fakes.installCommunity ?? vi.fn(),
    openCommunityPack: vi.fn(),
    getTelemetryConsent: vi.fn(async () => TELEMETRY),
    setTelemetryConsent: vi.fn(async () => TELEMETRY),
    ...(fakes.getPackEvidence ? { getPackEvidence: fakes.getPackEvidence } : {}),
  } as unknown as PacksClient;
}

/** Render Packs and wait until the catalogue, community index and library settle. */
async function renderPacks(fakes: PacksFakes = {}): Promise<HTMLElement> {
  render(<PacksView client={packsClient(fakes)} />);
  await waitFor(() => {
    expect(screen.queryByTestId("pack-catalogue-loading")).toBeNull();
    expect(screen.queryByTestId("community-index-loading")).toBeNull();
    expect(screen.queryByTestId("pack-library-loading")).toBeNull();
  });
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

    // Each lane's exact wording stays on its legend entry, starters included.
    for (const lane of ["signed_catalogue", "community", "starter"] as const) {
      expect(
        screen.getByTestId(`packs-source-legend-${lane}`).getAttribute("title"),
        lane,
      ).toBe(PACK_SOURCES[lane].exact);
    }
  });

  it("says free packs cost nothing and paid ones come with the subscription, without promising an install", async () => {
    await renderPacks();

    expect(screen.getByTestId("pack-catalogue-subscription").textContent).toBe(
      "Free packs cost nothing. Paid packs come with the Krellbot packs subscription: $39 a month.",
    );
    expect(
      screen.getByTestId("packs-source-legend-signed_catalogue").textContent,
    ).toBe(
      `${LANES.krellbot}Strategy packs Krellbot maintains and signs. Free ones cost nothing; paid ones come with the subscription.`,
    );
  });

  it("tells the subscription, at the one price, apart from a paid row's Checkout for that one pack", async () => {
    const view = await renderPacks();
    const catalogue = screen.getByRole("region", { name: LANES.krellbot });

    expect(within(catalogue).getByTestId("pack-catalogue-subscription").textContent).toBe(
      "Free packs cost nothing. Paid packs come with the Krellbot packs subscription: $39 a month.",
    );
    const note = within(catalogue).getByTestId("pack-catalogue-checkout-note");
    expect(note.textContent).toBe(
      "Checkout on a paid row is not the subscription. It is a separate checkout for that one pack, and it shows on every paid row, subscribers included. A pack bought this way still needs the subscription to open new positions.",
    );

    // The paid row below the note shows the Checkout button the note explains.
    const paidRow = within(catalogue).getByTestId("pack-catalogue-row-paid-triple-stack");
    const checkout = within(paidRow).getByRole("button", { name: "Checkout" });
    expect(checkout.getAttribute("data-testid")).toBe("pack-catalogue-checkout-paid-triple-stack");
    expect(note.compareDocumentPosition(paidRow) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);

    // Both sentences are on screen, and the subscription's is the only price.
    const shown = visibleText(view);
    expect(shown).toContain(note.textContent ?? "");
    expect(shown).toContain(SUBSCRIPTION_PRICE);
    expect(amountsIn(shown)).toEqual(["$39"]);
  });

  it("explains a row's Checkout only when the catalogue lists a paid row", async () => {
    await renderPacks({ listCatalogue: vi.fn(async () => catalogue([FREE_PACK])) });
    expect(screen.queryByTestId("pack-catalogue-checkout-note")).toBeNull();
    cleanup();

    await renderPacks({ listCatalogue: vi.fn(async () => catalogue([])) });
    expect(screen.queryByTestId("pack-catalogue-checkout-note")).toBeNull();
  });

  it("says community packs are free, not reviewed or signed by Krellbot, and to read one before installing it", async () => {
    const view = await renderPacks();

    const line = screen.getByTestId("community-index-honesty");
    expect(visibleText(view)).toContain(line.textContent ?? "");
    for (const copy of [
      line.textContent ?? "",
      screen.getByTestId("packs-source-legend-community").textContent ?? "",
    ]) {
      expect(copy).toMatch(/\bfree\b/i);
      expect(copy).toContain("Krellbot has not reviewed or signed them.");
      expect(copy).toContain("Read a pack before you install it.");
      // Never the Krellbot lane's words.
      expect(copy).not.toContain(LANES.krellbot);
      expect(copy).not.toMatch(/maintains and signs|reviewed and signed by/i);
    }
  });

  it("shows one price, the subscription's", async () => {
    const view = await renderPacks();
    const shown = visibleText(view);
    expect(shown).toContain(SUBSCRIPTION_PRICE);
    expect(amountsIn(shown)).toEqual(["$39"]);
  });

  it("keeps the developer terms out of what a buyer sees, and in Details or a title", async () => {
    const view = await renderPacks();

    // A refused checkout is part of what a buyer can see on this screen.
    fireEvent.click(screen.getByTestId("pack-catalogue-checkout-paid-triple-stack"));
    const refused = await screen.findByTestId(
      "pack-catalogue-checkout-status-paid-triple-stack",
    );
    expect(refused.textContent).toBe("Checkout is only for paid Krellbot packs.");

    expectPlainWords(view);
    for (const term of exactTerms("fake processor in CI", "ed25519", "SKU")) {
      expect(reachableInDetailsOrTitle(view, term.exact), term.name).toBe(true);
    }
  });

  it("counts a second amount in any currency form as a second price", () => {
    expect(amountsIn("Subscription: $39 a month. Single packs: 29 USD.")).toEqual([
      "$39",
      "29 USD",
    ]);
    expect(amountsIn("US$29 · €29 · USD 29 · 29 dollars · 29 a month · 29/mo")).toEqual([
      "US$29",
      "€29",
      "USD 29",
      "29 dollars",
      "29 a month",
      "29/mo",
    ]);
    expect(amountsIn("29$ · 29 € · CHF 29 · 29 one-time · 99 monthly")).toEqual([
      "29$",
      "29 €",
      "CHF 29",
      "29 one-time",
      "99 monthly",
    ]);
  });

  it("keeps the catalogue's failed, empty and launch-family states in plain words", async () => {
    let view: HTMLElement;
    for (const failure of [
      new PackLibraryHttpError(503, "catalogue offline"),
      new TypeError("Failed to fetch"),
    ]) {
      view = await renderPacks({
        listCatalogue: vi.fn(async () => {
          throw failure;
        }),
      });
      expect(screen.getByTestId("pack-catalogue-error")).toBeTruthy();
      expectPlainWords(view);
      cleanup();
    }

    view = await renderPacks({ listCatalogue: vi.fn(async () => catalogue([])) });
    expect(screen.getByTestId("pack-catalogue-empty")).toBeTruthy();
    expectPlainWords(view);
    cleanup();

    view = await renderPacks({
      listCatalogue: vi.fn(async () => catalogue([FREE_PACK, LAUNCH_PACK])),
    });
    expect(screen.getByTestId("pack-catalogue-launch-family-honesty")).toBeTruthy();
    expect(screen.getByTestId("pack-catalogue-launch-honesty-paid-launch-dca")).toBeTruthy();
    expectPlainWords(view);
  });

  const CHECKOUT_OUTCOMES: ReadonlyArray<[string, () => Promise<CheckoutResult>]> = [
    ["paid", async () => checkoutResult("paid", "paid")],
    ["failed", async () => checkoutResult("failed", "card declined")],
    ["unreachable", async () => checkoutResult("unreachable", "store offline")],
    ["refused", async () => checkoutResult("refused", "store closed")],
    [
      "HTTP error",
      async () => {
        throw new PackLibraryHttpError(502, "bad gateway");
      },
    ],
    [
      "network error",
      async () => {
        throw new TypeError("Failed to fetch");
      },
    ],
  ];

  it.each(CHECKOUT_OUTCOMES)("keeps a %s checkout's feedback in plain words", async (_name, outcome) => {
    const view = await renderPacks({ startCheckout: vi.fn(outcome) });
    fireEvent.click(screen.getByTestId("pack-catalogue-checkout-paid-triple-stack"));
    const status = await screen.findByTestId("pack-catalogue-checkout-status-paid-triple-stack");
    expect(status.textContent).not.toBe("");
    expectPlainWords(view);
  });

  const INSTALL_OUTCOMES: ReadonlyArray<[string, () => Promise<PackInstallResult>]> = [
    [
      "pending download",
      async () => ({
        ok: true,
        pack: {
          bucket: "download_pending",
          pack_id: FREE_PACK.id,
          version: "1.0.0",
          permissions: [],
          rollback_ref: null,
        },
      }),
    ],
    [
      "finished install",
      async () => ({
        ok: true,
        pack: {
          bucket: "installed",
          pack_id: FREE_PACK.id,
          version: "1.0.0",
          permissions: [],
          rollback_ref: null,
        },
      }),
    ],
    [
      "refused install",
      async () => ({ ok: false, code: "activation_required", message: "activation required" }),
    ],
    ["install refused with no message", async () => ({ ok: false, code: "pack_not_found" })],
    [
      "failed install",
      async () => {
        throw new PackLibraryHttpError(500, "install failed");
      },
    ],
    [
      "unanswered install",
      async () => {
        throw new TypeError("Failed to fetch");
      },
    ],
  ];

  it.each(INSTALL_OUTCOMES)("keeps a %s's feedback in plain words", async (_name, outcome) => {
    const view = await renderPacks({ install: vi.fn(outcome) });
    fireEvent.click(screen.getByTestId("pack-catalogue-install-free-dual-ma"));
    const status = await screen.findByTestId("pack-catalogue-install-status-free-dual-ma");
    expect(status.textContent).not.toBe("");
    expectPlainWords(view);
  });

  it("keeps the community index's failed and empty states in plain words", async () => {
    let view: HTMLElement;
    for (const failure of [
      new PackLibraryHttpError(503, "index offline"),
      new TypeError("Failed to fetch"),
    ]) {
      view = await renderPacks({
        listCommunityIndex: vi.fn(async () => {
          throw failure;
        }),
      });
      expect(screen.getByTestId("community-index-error")).toBeTruthy();
      expect(screen.getByTestId("community-index-failed")).toBeTruthy();
      expectPlainWords(view);
      cleanup();
    }

    view = await renderPacks({ listCommunityIndex: vi.fn(async () => communityIndex([])) });
    expect(screen.getByTestId("community-index-empty")).toBeTruthy();
    expectPlainWords(view);
  });

  const COMMUNITY_INSTALL_OUTCOMES: ReadonlyArray<
    [string, () => Promise<CommunityInstallResult>]
  > = [
    ...(
      ["foreign_url", "payload_refused", "pack_not_found", "index_rejected", "unreachable"] as const
    ).map((code): [string, () => Promise<CommunityInstallResult>] => [
      `${code} refusal`,
      async () => ({ ok: false, code, message: code }),
    ]),
    ["refusal with an unknown code and no message", async () => ({ ok: false, code: "rate_limited" })],
    [
      "finished install",
      async () => ({
        ok: true,
        pack: {
          id: "trend-follow",
          version: "1.0.0",
          label: "Trend follow",
          author: "community-example",
          origin: null,
        },
        path: "packs/community/trend-follow.json",
      }),
    ],
    [
      "failed install",
      async () => {
        throw new PackLibraryHttpError(502, "bad gateway");
      },
    ],
    [
      "unanswered install",
      async () => {
        throw new TypeError("Failed to fetch");
      },
    ],
  ];

  it.each(COMMUNITY_INSTALL_OUTCOMES)(
    "keeps a community %s in plain words",
    async (_name, outcome) => {
      const view = await renderPacks({ installCommunity: vi.fn(outcome) });
      fireEvent.click(screen.getByTestId("community-index-install-trend-follow"));
      const status = await screen.findByTestId("community-index-install-status-trend-follow");
      expect(status.textContent).not.toBe("");
      expectPlainWords(view);
    },
  );

  it("keeps the screen in plain words while the catalogue, index and library are still reading", () => {
    render(
      <PacksView
        client={packsClient({
          listCatalogue: vi.fn(() => pending<CatalogueDocument>()),
          listCommunityIndex: vi.fn(() => pending<CommunityIndexDocument>()),
          listInstalled: vi.fn(() => pending<PackRow[]>()),
        })}
      />,
    );
    expect(screen.getByTestId("pack-catalogue-loading")).toBeTruthy();
    expect(screen.getByTestId("community-index-loading")).toBeTruthy();
    expect(screen.getByTestId("pack-library-loading")).toBeTruthy();
    expect(screen.getByTestId("pack-catalogue-refresh").textContent).toBe("Refreshing…");
    expect(screen.getByTestId("community-index-refresh").textContent).toBe("Refreshing…");
    expectPlainWords(screen.getByTestId("packs-view"));
  });

  it("keeps checkout and install busy labels in plain words", async () => {
    const view = await renderPacks({
      startCheckout: vi.fn(() => pending<CheckoutResult>()),
      install: vi.fn(() => pending<PackInstallResult>()),
      installCommunity: vi.fn(() => pending<CommunityInstallResult>()),
    });

    fireEvent.click(screen.getByTestId("pack-catalogue-checkout-paid-triple-stack"));
    expect(screen.getByTestId("pack-catalogue-checkout-paid-triple-stack").textContent).toBe(
      "Checking out…",
    );
    expectPlainWords(view);

    fireEvent.click(screen.getByTestId("pack-catalogue-install-free-dual-ma"));
    expect(screen.getByTestId("pack-catalogue-install-free-dual-ma").textContent).toBe(
      "Installing…",
    );
    expectPlainWords(view);

    fireEvent.click(screen.getByTestId("community-index-install-trend-follow"));
    expect(screen.getByTestId("community-index-install-trend-follow").textContent).toBe(
      "Installing…",
    );
    expectPlainWords(view);
  });

  it("keeps the pack library's rows in every bucket, its search, copy and refresh in plain words", async () => {
    let reads = 0;
    const view = await renderPacks({
      // The first read lists the library; a refresh stays in flight.
      listInstalled: vi.fn(() =>
        reads++ === 0 ? Promise.resolve(LIBRARY_ROWS) : pending<PackRow[]>(),
      ),
      getPackEvidence: vi.fn(() => pending<PackEvidenceRecord>()),
    });

    for (const row of LIBRARY_ROWS) {
      expect(screen.getByTestId(`pack-library-row-${row.pack_id}`), row.bucket).toBeTruthy();
      expect(
        screen.getByTestId(`pack-evidence-disclosure-${row.pack_id}`),
        row.bucket,
      ).toBeTruthy();
    }
    expectPlainWords(view);

    fireEvent.change(screen.getByTestId("pack-library-search"), {
      target: { value: "no-such-pack" },
    });
    expect(screen.getByTestId("pack-library-no-matches")).toBeTruthy();
    expectPlainWords(view);
    fireEvent.click(screen.getByTestId("pack-library-clear-filters"));

    // No clipboard in this test environment, so the copy fails.
    fireEvent.click(screen.getByTestId(`pack-library-copy-${LIBRARY_ROWS[0].pack_id}`));
    expect(
      await within(screen.getByTestId(`pack-library-row-${LIBRARY_ROWS[0].pack_id}`)).findByRole(
        "alert",
      ),
    ).toBeTruthy();
    expectPlainWords(view);

    fireEvent.click(screen.getByTestId("pack-library-refresh"));
    expect(screen.getByTestId("pack-library-refresh").textContent).toBe("Refreshing…");
    expect(screen.getByTestId("pack-library-refresh-status").textContent).not.toBe("");
    expectPlainWords(view);
  });

  it("keeps a failed library read in plain words", async () => {
    for (const failure of [
      new PackLibraryHttpError(500, "library offline"),
      new TypeError("Failed to fetch"),
    ]) {
      const view = await renderPacks({
        listInstalled: vi.fn(async () => {
          throw failure;
        }),
      });
      expect(screen.getByTestId("pack-library-failed")).toBeTruthy();
      expect(screen.getByTestId("pack-library-error")).toBeTruthy();
      expectPlainWords(view);
      cleanup();
    }
  });
});

// ---- Settings → Trust & billing ---------------------------------------------

/** All ten rules `GET /api/v1/entitlements` serves today, verbatim and in order. */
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
    key: "nothing_force_closed",
    group: "continues",
    text: "A lapse never closes a position. Positions are sold only by the pack's exit rule or its stop protection, as before the lapse.",
  },
  {
    key: "export_continues",
    group: "continues",
    text: "Export does not read the license. Home export and the journal keep working after a lapse.",
  },
  {
    key: "diagnostics_continue",
    group: "continues",
    text: "Diagnostics do not read the license. The diagnostic report keeps working after a lapse.",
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

/** The served rules a buyer reads in other words; every other rule reads as served. */
const PLAIN_RULES: Readonly<Record<string, string>> = {
  paid_catalogue_entries_need_license:
    "In the tick, the license decides one thing: whether packs installed from the paid catalogue may open new positions.",
  paid_install_needs_sku_entitlement:
    "Installing a paid catalogue entry from Packs needs its purchase recorded on this computer as a pack entitlement. Checkout records it; a refund removes it.",
  records_can_disagree:
    "The license status decides new entries. The pack entitlements decide paid installs. They are separate records on this computer and can disagree. A refund removes the pack entitlement but does not change the license status, so a refunded pack that is already running keeps opening new positions until the license lapses.",
};

const NO_LICENSE: EntitlementLicense = {
  status: "missing",
  period_end: null,
  grace_until: null,
  paid_catalogue_entries_allowed: false,
};

function entitlementsClient(
  skus: string[],
  license: EntitlementLicense = NO_LICENSE,
  rules: EntitlementDisclosure["rules"] = SERVED_RULES,
): EntitlementsClient {
  return {
    getEntitlements: vi.fn(async () => ({
      schema_version: "1",
      license,
      license_gated_packs: skus,
      sku_entitlements: skus,
      records_can_disagree: true,
      rules,
    })),
  };
}

type TrustOptions = {
  skus?: string[];
  requestRefund?: (sku: string) => Promise<RefundResult>;
  redeemActivation?: (key: string) => Promise<ActivationRedeemResult>;
  entitlements?: EntitlementsClient;
  sessionPending?: boolean;
};

function renderTrust(opts: TrustOptions = {}): HTMLElement {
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
    redeemActivation: opts.redeemActivation ?? vi.fn(),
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
      sessionPending={opts.sessionPending}
      keysClient={keys}
      trustClient={trust}
      referralClient={referral}
      versionClient={version}
      packsClient={packs}
      entitlementsClient={opts.entitlements ?? entitlementsClient(opts.skus ?? [])}
    />,
  );
  return screen.getByTestId("settings-section-trust");
}

function refundResult(status: RefundResult["status"], message: string): RefundResult {
  return {
    schema_version: "1",
    status,
    message,
    sku: "paid-sma",
    entitlements: [],
    refund_id: status === "refunded" ? "rf_fake" : null,
  };
}

async function requestRefundFor(section: HTMLElement, packId: string): Promise<HTMLElement> {
  const refund = within(section).getByTestId("pack-library-refund");
  fireEvent.change(within(refund).getByTestId("pack-library-refund-input"), {
    target: { value: packId },
  });
  fireEvent.click(within(refund).getByTestId("pack-library-refund-submit"));
  await waitFor(() => {
    expect(
      within(refund).queryByTestId("pack-library-refund-feedback") ??
        within(refund).queryByTestId("pack-library-refund-error"),
    ).not.toBeNull();
  });
  return refund;
}

describe("Settings → Trust & billing in plain words", () => {
  it("shows one price, the subscription's, outside the license card", async () => {
    const section = renderTrust();
    await within(section).findByTestId("entitlements-rules");
    const shown = visibleText(section);
    expect(shown).toContain(SUBSCRIPTION_PRICE);
    expect(amountsIn(shown)).toEqual(["$39"]);
    const card = visibleText(within(section).getByTestId("settings-entitlements"));
    expect(card).not.toMatch(/[$€£¥]/);
    expect(amountsIn(card)).toEqual([]);
  });

  it("keeps every served rule's meaning, with the exact wording in a title", async () => {
    const section = renderTrust({ skus: ["paid-sma"] });
    const rules = await within(section).findByTestId("entitlements-rules");

    expect(SERVED_RULES).toHaveLength(10);
    for (const rule of SERVED_RULES) {
      const row = within(rules).getByTestId(`entitlements-rule-${rule.key}`);
      const plain = PLAIN_RULES[rule.key];
      if (plain === undefined) {
        // A rule with no developer phrase renders exactly as served, with no title.
        expect(row.textContent, rule.key).toBe(rule.text);
        expect(row.hasAttribute("title"), rule.key).toBe(false);
      } else {
        expect(row.textContent, rule.key).toBe(plain);
        expect(row.getAttribute("title"), rule.key).toBe(rule.text);
      }
    }

    const records = within(section).getByTestId("entitlements-sku");
    expect(records.textContent).toBe("Pack entitlements recorded here: paid-sma.");
    expect(records.getAttribute("title")).toMatch(/SKU entitlements/);
  });

  it("swaps only the phrases it was written for, so no other sentence changes meaning", async () => {
    const rules: EntitlementDisclosure["rules"] = [
      { key: "article", group: "records", text: "Checkout records an SKU entitlement." },
      { key: "bare", group: "records", text: "Each SKU maps to one pack." },
    ];
    const section = renderTrust({ entitlements: entitlementsClient([], NO_LICENSE, rules) });
    const list = await within(section).findByTestId("entitlements-rules");

    const article = within(list).getByTestId("entitlements-rule-article");
    expect(article.textContent).toBe("Checkout records a pack entitlement.");
    expect(article.getAttribute("title")).toBe(rules[0].text);

    const bare = within(list).getByTestId("entitlements-rule-bare");
    expect(bare.textContent).toBe(rules[1].text);
    expect(bare.hasAttribute("title")).toBe(false);
  });

  it("keeps SKU and packs/catalog/ out of what a buyer sees, refund form errors included, and in a title", async () => {
    const section = renderTrust({ skus: ["paid-sma"] });
    await within(section).findByTestId("entitlements-rules");

    const refund = within(section).getByTestId("pack-library-refund");
    expect(within(refund).getByLabelText("Pack ID")).toBe(
      within(refund).getByTestId("pack-library-refund-input"),
    );

    // An empty request, then one the store refuses as not recorded here.
    fireEvent.click(within(refund).getByTestId("pack-library-refund-submit"));
    expect((await within(refund).findByTestId("pack-library-refund-error")).textContent).toBe(
      "Enter a pack ID to request a refund.",
    );
    expectPlainWords(section);

    await requestRefundFor(section, "paid-sma");
    await waitFor(() => {
      expect(within(refund).getByTestId("pack-library-refund-error").textContent).toBe(
        "This computer has no pack entitlement for that pack.",
      );
    });
    expectPlainWords(section);

    for (const term of exactTerms("SKU", "packs/catalog/")) {
      expect(reachableInDetailsOrTitle(section, term.exact), term.name).toBe(true);
    }
  });

  const REFUND_OUTCOMES: ReadonlyArray<[string, () => Promise<RefundResult>]> = [
    ["recorded", async () => refundResult("refunded", "refunded")],
    ["failed", async () => refundResult("failed", "processor declined")],
    ["unreachable", async () => refundResult("unreachable", "store offline")],
    ["refused", async () => refundResult("refused", "window closed")],
    [
      "network error",
      async () => {
        throw new TypeError("Failed to fetch");
      },
    ],
    [
      "HTTP error",
      async () => {
        throw new PackLibraryHttpError(502, "bad gateway");
      },
    ],
  ];

  it.each(REFUND_OUTCOMES)("keeps a %s refund's feedback in plain words", async (_name, outcome) => {
    const section = renderTrust({ skus: ["paid-sma"], requestRefund: vi.fn(outcome) });
    await within(section).findByTestId("entitlements-rules");
    await requestRefundFor(section, "paid-sma");
    expectPlainWords(section);
  });

  it.each([
    ["unanswered", new TypeError("Failed to fetch")],
    ["refused", new PackLibraryHttpError(502, "bad gateway")],
  ])("keeps the activation key form's errors in plain words, an %s redeem included", async (_name, failure) => {
    const section = renderTrust({
      redeemActivation: vi.fn(async () => {
        throw failure;
      }),
    });
    await within(section).findByTestId("entitlements-rules");
    const redeem = within(section).getByTestId("pack-library-redeem");

    // Nothing entered.
    fireEvent.click(within(redeem).getByTestId("pack-library-redeem-submit"));
    expect(await within(redeem).findByTestId("pack-library-redeem-error")).toBeTruthy();
    expectPlainWords(section);

    // A key whose request fails.
    fireEvent.change(within(redeem).getByTestId("pack-library-redeem-input"), {
      target: { value: "KRELL-TEST-KEY" },
    });
    fireEvent.click(within(redeem).getByTestId("pack-library-redeem-submit"));
    await waitFor(() => {
      expect(within(redeem).getByTestId("pack-library-redeem-error").textContent).toMatch(
        /failed/i,
      );
    });
    expectPlainWords(section);
  });

  const LICENSES: ReadonlyArray<[string, EntitlementLicense]> = [
    ["missing", NO_LICENSE],
    [
      "active",
      {
        status: "active",
        period_end: 1_798_675_200,
        grace_until: 1_799_280_000,
        paid_catalogue_entries_allowed: true,
      },
    ],
    [
      "past_due",
      {
        status: "past_due",
        period_end: 1_798_675_200,
        grace_until: 1_799_280_000,
        paid_catalogue_entries_allowed: false,
      },
    ],
    ["lapsed", { ...NO_LICENSE, status: "lapsed" }],
    ["dead", { ...NO_LICENSE, status: "dead" }],
    ["revoked", { ...NO_LICENSE, status: "revoked" }],
    ["other", { ...NO_LICENSE, status: "other" }],
  ];

  it.each(LICENSES)("keeps a %s license's facts in plain words", async (_name, license) => {
    const section = renderTrust({
      entitlements: entitlementsClient(["paid-sma"], license),
    });
    expect(await within(section).findByTestId("entitlements-license-status")).toBeTruthy();
    expectPlainWords(section);
  });

  it("keeps an unreadable license card and a starting session in plain words", async () => {
    let section = renderTrust({
      entitlements: {
        getEntitlements: vi.fn(async () => {
          throw new Error("entitlements read refused");
        }),
      },
    });
    expect(await within(section).findByTestId("entitlements-error")).toBeTruthy();
    expectPlainWords(section);
    cleanup();

    section = renderTrust({ sessionPending: true });
    expect(within(section).getByTestId("entitlements-loading")).toBeTruthy();
    expectPlainWords(section);
  });

  it("says the activation key comes with the subscription and refreshes the license and the library", async () => {
    const section = renderTrust();
    await within(section).findByTestId("entitlements-rules");
    const helper = within(section)
      .getByTestId("pack-library-redeem")
      .querySelector(".kbot-pack-library__redeem-helper")?.textContent;
    expect(helper).toBe(
      "Redeem the activation key from your Krellbot packs subscription to refresh the license and the pack library on this machine. The key is never stored or echoed.",
    );
  });

  it("says a refund covers a pack bought with Checkout, not the subscription, and names no refund window", async () => {
    const section = renderTrust();
    await within(section).findByTestId("entitlements-rules");

    expect(within(section).getByTestId("paid-disclosures-lede").textContent).toBe(
      "What Krellbot packs cost, and what stays true when you pay: fee share / referral when shown, packs are not advice, refunds for packs bought with Checkout, and opt-in telemetry.",
    );
    const line = within(section).getByTestId("paid-disclosures-refund").textContent;
    expect(line).toBe(
      "Refunds: request a refund for a pack bought with Checkout in Settings → Trust & billing. On success the local entitlement is revoked. A pack refund does not refund or cancel the subscription. See docs/refunds.md.",
    );
    const helper = within(section)
      .getByTestId("pack-library-refund")
      .querySelector(".kbot-pack-library__refund-helper")?.textContent;
    expect(helper).toBe(
      "Request a refund for a pack bought with Checkout, by its pack ID. This does not refund or cancel the subscription. On success the local entitlement is revoked and journaled. Billing failure cannot block exits or export. See docs/refunds.md.",
    );
    for (const copy of [line, helper]) {
      expect(copy).toMatch(/a pack bought with Checkout/);
      expect(copy).toMatch(/does not refund or cancel the subscription/);
    }

    const shown = visibleText(section);
    expect(shown).not.toMatch(/refund window/i);
    expect(shown).not.toMatch(/where to ask for a refund/i);
    expect(within(section).getByTestId("paid-disclosures-links").textContent).toContain("Refunds");
  });

  it("keeps the license card reading and the refund and redeem forms busy in plain words", async () => {
    const section = renderTrust({
      entitlements: { getEntitlements: vi.fn(() => pending<EntitlementDisclosure>()) },
      requestRefund: vi.fn(() => pending<RefundResult>()),
      redeemActivation: vi.fn(() => pending<ActivationRedeemResult>()),
    });
    expect(within(section).getByTestId("entitlements-loading").textContent).toMatch(/Reading/);
    expectPlainWords(section);

    const refund = within(section).getByTestId("pack-library-refund");
    fireEvent.change(within(refund).getByTestId("pack-library-refund-input"), {
      target: { value: "paid-sma" },
    });
    fireEvent.click(within(refund).getByTestId("pack-library-refund-submit"));
    expect(
      (await within(refund).findByText("Requesting…")).getAttribute("data-testid"),
    ).toBe("pack-library-refund-submit");
    expectPlainWords(section);

    const redeem = within(section).getByTestId("pack-library-redeem");
    fireEvent.change(within(redeem).getByTestId("pack-library-redeem-input"), {
      target: { value: "KRELL-TEST-KEY" },
    });
    fireEvent.click(within(redeem).getByTestId("pack-library-redeem-submit"));
    expect(
      (await within(redeem).findByText("Redeeming…")).getAttribute("data-testid"),
    ).toBe("pack-library-redeem-submit");
    expectPlainWords(section);
  });
});
