import { formatPrice } from "../../components/format/decimalFormat";
import { PROVIDERS, type Market, type Provider } from "./client";

// Local notifications carry public IDs and small summaries only. Never store
// the server response, the strategy pack, its inputs, or an account snapshot.
type Notice = { id: string; time: number; text: string; read: boolean };
type Quote = { id: string; time: number; ask: string };
export type Settings = { cents: number; newSince: number; runsSince: number; auto: boolean };
export type Alerts = {
  settings: Settings;
  quotes: Quote[];
  seen: string[];
  items: Notice[];
};
export const emptyAlerts: Alerts = {
  settings: { cents: 0, newSince: 0, runsSince: 0, auto: false }, quotes: [], seen: [], items: [],
};
const KEY = "krellbot.markets.alerts.v1";
const HISTORY = 30;
const TRACKED = 500;
export const thresholds = [1, 2, 5, 10, 20, 50];

function stamp(value: number) { return Number.isSafeInteger(value) && value >= 0; }
function label(value: string) { return typeof value === "string" && value.length <= 512; }

// Match discovery's 12-place limit. Every price below 1 fits a safe integer.
function price(value: string) {
  return typeof value === "string" && /^0\.\d{1,12}$/.test(value) ? Number(value.slice(2).padEnd(12, "0")) : 0;
}

export function loadAlerts(): Alerts {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw || raw.length > 500_000) return emptyAlerts;
    const state: Alerts = JSON.parse(raw);
    const { settings, quotes, seen, items } = state;
    if (!(settings.cents === 0 || thresholds.includes(settings.cents)) ||
        !stamp(settings.newSince) || !stamp(settings.runsSince) || typeof settings.auto !== "boolean" ||
        !Array.isArray(quotes) || quotes.length > TRACKED || !quotes.every(q => label(q.id) && stamp(q.time) && price(q.ask)) ||
        !Array.isArray(seen) || seen.length > TRACKED || !seen.every(label) ||
        !Array.isArray(items) || items.length > HISTORY ||
        !items.every(item => label(item.id) && stamp(item.time) && label(item.text) && typeof item.read === "boolean")) {
      return emptyAlerts;
    }
    return state;
  } catch { return emptyAlerts; }
}

export function saveAlerts(state: Alerts) {
  try {
    if (state === emptyAlerts) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, JSON.stringify(state));
    return true;
  } catch { return false; }
}

// The seen list outlives the visible inbox so clearing history cannot
// duplicate a listing or a trigger on the next refresh.
function notify(state: Alerts, id: string, time: number, text: string): Alerts {
  if (state.seen.includes(id)) return state;
  const item = { id, time, text: text.slice(0, 512), read: false };
  return {
    ...state,
    seen: [id, ...state.seen].slice(0, TRACKED),
    items: [item, ...state.items].sort((a, b) => b.time - a.time).slice(0, HISTORY),
  };
}

export type Listing = Pick<Market, "provider" | "market_id"> & {
  title?: string; yes_ask?: string | null; open_time?: string | null; created_time?: string | null;
};

export function observeMarkets(state: Alerts, rows: Listing[], time: number): Alerts {
  const { cents, newSince } = state.settings;
  for (const row of rows) {
    const id = row.provider + ":" + row.market_id;
    const name = PROVIDERS[row.provider] + " · " + row.market_id;
    const opened = Date.parse(row.created_time ?? row.open_time ?? "");
    if (newSince && opened > newSince && opened <= time) {
      state = notify(state, "new:" + id, opened, name + " · New match · " + row.title);
    }
    const ask = row.yes_ask;
    if (!cents || !ask || !price(ask)) continue;
    const previous = state.quotes.find(q => q.id === id);
    if (previous && previous.time >= time) continue;
    // Small changes accumulate from the first observation or last notification.
    const moved = previous && Math.abs(price(previous.ask) - price(ask)) >= cents * 10_000_000_000;
    if (moved) {
      state = notify(state, "move:" + id + ":" + time, time,
        name + " · YES ask " + formatPrice(previous.ask) + " → " + formatPrice(ask));
    }
    const quote = { id, time, ask: previous && !moved ? previous.ask : ask };
    state = { ...state, quotes: [quote, ...state.quotes.filter(q => q.id !== id)].slice(0, TRACKED) };
  }
  return state;
}

export type RunSummary = {
  provider: Provider; market_id: string; run_id: string; last_check_ms: number;
  last_decision: {
    status: string; intent?: string; request_id?: string; order?: { coid?: string } | null;
  } | null;
};

export function observeRuns(state: Alerts, runs: RunSummary[]): Alerts {
  const { runsSince } = state.settings;
  if (!runsSince) return state;
  for (const run of runs) {
    const { run_id, last_check_ms, last_decision } = run;
    if (!last_decision || !stamp(last_check_ms) || last_check_ms <= runsSince) continue;
    const { status, intent } = last_decision;
    if (!["waiting", "filled", "partial", "settled", "cancelled"].includes(status)) continue;
    const description = status === "waiting" ? "awaiting fresh depth" : status === "partial" ? "partially filled" : status;
    // A later poll can return the same receipt. Prefer its durable order ID.
    // Legacy summaries without IDs can only distinguish status and intent.
    const receipt = last_decision.order?.coid || last_decision.request_id;
    const identity = receipt ? ["receipt", receipt] : ["summary", intent ?? ""];
    const event = ["settled", "waiting"].includes(status) ? status : JSON.stringify([status, ...identity]);
    state = notify(state, "run:" + run_id + ":" + event, last_check_ms,
      PROVIDERS[run.provider] + " · " + run.market_id + " · Paper run " + run_id + " · " +
      (intent ? intent.replaceAll("_", " ") + " " : "") + description);
  }
  return state;
}
