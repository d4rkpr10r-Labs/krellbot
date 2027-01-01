export const PROVIDERS = {
  kalshi: "Kalshi",
  polymarket: "Polymarket",
} as const;

export type Provider = keyof typeof PROVIDERS;
export type Market = {
  provider: Provider;
  market_id: string;
  /** Polymarket's lowercase condition ID. */
  condition_id?: string;
  title: string;
  yes_label?: string;
  status: string;
  close_time: string | null;
  open_time?: string | null;
  created_time?: string;
  category?: string;
  /** Indicative public statistics only. Execution reads fresh native depth. */
  volume?: string;
  volume_24h?: string;
  liquidity?: string;
  spread?: string;
  yes_bid?: string;
  yes_ask?: string;
  last_price?: string;
  series_ticker?: string;
  event_ticker?: string;
};

export type Snapshot = {
  origin: string;
  observed_at_ms: number;
  stale: boolean;
};
/** `provider_busy`: the server answered with the last list a busy provider left. */
export type MarketSearch = { search: string; group: string; closes: string };
export type MarketPage = Snapshot & {
  markets: Market[];
  next_cursor: string | null;
  provider_busy?: boolean;
  search?: { pages_checked: number; contracts_checked: number; complete: boolean; cycle?: boolean; prior?: string; missing_close: number; groups: string[] };
};
export type OutcomeIdentity = {
  version?: string;
  condition_id?: string;
  yes_asset_id?: string;
  no_asset_id?: string;
};

export type MarketDetail = Market & Snapshot & OutcomeIdentity & {
  rules: string;
  eligible?: boolean;
  eligibility_reasons?: string[];
  settlement_sources?: { name: string; url: string }[];
  resolution_source?: string;
  expected_expiration_time?: string | null;
};
export type Level = { price: string; quantity: string };
export type Book = Snapshot & OutcomeIdentity & {
  provider?: Provider;
  market_id?: string;
  yes_bids: Level[];
  yes_asks: Level[];
  no_bids: Level[];
  no_asks: Level[];
};

export function marketPath(provider: Provider, market?: string, book = false, cursor?: string, filter?: MarketSearch, prior?: string): string {
  const query = new URLSearchParams({ provider });
  let path = "/api/v1/markets/prediction";
  if (market !== undefined) {
    path += "/" + encodeURIComponent(market);
    if (book) path += "/book";
  } else {
    query.set("limit", "20");
    if (cursor) query.set("cursor", cursor);
    if (cursor && filter && prior) query.set("prior", prior);
    if (filter?.search.trim()) query.set("q", filter.search.trim());
    if (filter?.group) query.set("group", filter.group);
    if (filter?.closes) query.set("closes", filter.closes);
  }
  return path + "?" + query.toString();
}

/** The provider answered with a rate limit (429). */
export class TemporaryReadError extends Error {}
export class ProviderBusy extends TemporaryReadError {}
/** The workstation refused a result over its size limit (413). */
export class TooLarge extends Error {}

/** The workstation refused the page's session (401 or 403). */
export class SessionEnded extends Error {}

export async function readJson<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, { credentials: "same-origin", cache: "no-store", signal });
  if (!response.ok) {
    if (response.status === 429) throw new ProviderBusy("The provider is receiving too many requests. Try again shortly.");
    if (response.status === 413) throw new TooLarge("This result is too large. Choose a smaller request.");
    if (response.status === 404) throw new Error("This market or data source is unavailable.");
    if (response.status === 401 || response.status === 403) throw new SessionEnded("Reconnect to the workstation and try again.");
    if (response.status >= 500) throw new TemporaryReadError("The data source is unavailable. Try again shortly.");
    throw new Error("The data source is unavailable. Try again shortly.");
  }
  return response.json() as Promise<T>;
}
