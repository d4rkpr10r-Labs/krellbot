/**
 * Packs destination source honesty — three lanes, never conflated.
 * Contract: KRELL-SIGNAL-20261010. Community is unpaid/unverified and is
 * never presented as an ed25519-signed catalogue SKU (M5) or a starter.
 *
 * A buyer reads the lane names and one plain sentence (M46.A4). The exact
 * technical wording stays in `exact`, which the UI puts in a `title` or in
 * "How packs work", never in visible text.
 */

export type PackSourceId = "signed_catalogue" | "community" | "starter";

export type PackSourceMeta = {
  id: PackSourceId;
  /** Lane name, shown as the badge. */
  badge: string;
  /** One plain sentence for helpers / legends. */
  honesty: string;
  /** The earlier honesty sentence with the exact terms, for a `title` or Details only. */
  exact: string;
};

export const PACK_SOURCES: Record<PackSourceId, PackSourceMeta> = {
  signed_catalogue: {
    id: "signed_catalogue",
    badge: "Krellbot packs",
    honesty:
      "Strategy packs Krellbot maintains and signs. Free ones cost nothing; paid ones come with the subscription.",
    exact:
      "Free and paid Strategy Packs verified with an ed25519 catalogue signature. Paid rows need activation.",
  },
  community: {
    id: "community",
    badge: "Community packs (not reviewed)",
    honesty:
      "Free packs other people share through the community index. Krellbot has not reviewed or signed them. Read a pack before you install it.",
    exact:
      "Unpaid community index from krellbot-community-packs. Not ed25519-signed. Not a paid SKU. Read before install.",
  },
  starter: {
    id: "starter",
    badge: "Free starters",
    honesty:
      "Read-only examples that come with Krellbot, on Strategies. They are not Krellbot packs or community packs.",
    exact:
      "Shipped read-only starter examples on the Strategies editor. Not the signed catalogue and not community.",
  },
};

/** Closed badge strings used by unit tests for honesty distinction. */
export const SIGNED_CATALOGUE_BADGE = PACK_SOURCES.signed_catalogue.badge;
export const COMMUNITY_BADGE = PACK_SOURCES.community.badge;
export const STARTER_BADGE = PACK_SOURCES.starter.badge;

export function isCommunitySource(source: PackSourceId): boolean {
  return source === "community";
}

export function isSignedCatalogueSource(source: PackSourceId): boolean {
  return source === "signed_catalogue";
}
