import type { Market, MarketSearch } from "./client";

export type BrowseState = MarketSearch & {
  history?: string[];
  applied?: MarketSearch;
  pages: string[];
  volume: string;
  spread: string;
  liquidity: string;
  opened: string;
  closing: string;
  sort: string;
};

export const firstPage: BrowseState = {
  search: "", group: "", closes: "", pages: [""], volume: "", spread: "", liquidity: "", opened: "", closing: "", sort: "",
};

export function groupNames(market: Market): string[] {
  return [market.category, market.series_ticker, market.event_ticker].filter((name): name is string => Boolean(name));
}

// The API bounds unsigned amounts at 18 integer digits and 12 places.
// Fixed-width decimal keys preserve exact ordering, including beyond 2^53.
function decimalKey(text: string | undefined) {
  if (!text || !/^(?:[0-9]{1,18}(?:\.[0-9]{0,12})?|\.[0-9]{1,12})$/.test(text)) return undefined;
  const [whole, fraction = ""] = text.split(".");
  return whole.padStart(18, "0") + fraction.padEnd(12, "0");
}

export const thresholds = ["volume", "liquidity", "spread"] as const;

export function validLimit(name: typeof thresholds[number], text: string): boolean {
  if (!text) return true;
  const key = decimalKey(text);
  return key !== undefined && (name !== "spread" || key <= decimalKey("1")!);
}

function timestamp(text?: string | null) {
  const ms = text ? Date.parse(text) : NaN;
  return Number.isFinite(ms) ? ms : undefined;
}

function listedAt(m: Market) {
  return timestamp(m.created_time ?? m.open_time);
}

function sortKey(m: Market, sort: string): string | number | undefined {
  switch (sort) {
    case "closing": return timestamp(m.close_time);
    case "opened": return listedAt(m);
    case "volume":
    case "volume_24h":
    case "liquidity":
    case "spread":
    case "yes_ask": return decimalKey(m[sort]);
  }
}

export function discover(markets: Market[], filters: BrowseState, now: number): Market[] {
  if (thresholds.some(key => !validLimit(key, filters[key]))) return [];
  const needle = filters.search.trim().toLowerCase();
  const results = markets.filter(m => {
    const groups = groupNames(m);
    if (filters.group && !groups.includes(filters.group)) return false;
    if (needle && ![m.title, m.yes_label, m.market_id, ...groups].some(text => text?.toLowerCase().includes(needle))) return false;
    for (const key of thresholds) {
      const limit = decimalKey(filters[key]);
      if (!limit) continue;
      const value = decimalKey(m[key]);
      if (!value || (key === "spread" ? value > limit : value < limit)) return false;
    }
    if (filters.opened) {
      const start = listedAt(m);
      if (start === undefined || start > now || now - start > Number(filters.opened) * 3_600_000) return false;
    }
    if (filters.closing) {
      const end = timestamp(m.close_time);
      if (end === undefined || end <= now || end - now > Number(filters.closing) * 3_600_000) return false;
    }
    return true;
  });
  const { sort } = filters;
  if (!sort) return results;
  const descending = ["volume", "volume_24h", "liquidity", "opened"].includes(sort);
  return results.sort((a, b) => {
    const left = sortKey(a, sort), right = sortKey(b, sort);
    if (left === right) return 0;
    if (left === undefined) return 1;
    if (right === undefined) return -1;
    return (left < right ? -1 : 1) * (descending ? -1 : 1);
  });
}
