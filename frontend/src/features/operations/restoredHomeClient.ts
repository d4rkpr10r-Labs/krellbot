import { getCsrf } from "../../session";

/**
 * A restored home's hold on live runs, venue by venue: the account Krellbot
 * reads, and each live run's restored records beside what the exchange
 * reports now. Confirming clears the hold on one venue, and only for the
 * comparison the person saw (`confirm_token`).
 *
 * Amounts stay the engine's decimal strings: they are shown, never
 * computed with.
 */
export type RestoredHomeBalance = { asset: string; amount: string };

/** One stop this run placed that rests at the exchange: what it still covers, and its price. */
export type RestoredHomeStop = { qty: string; stop_price: string | null };

export type RestoredHomeArm = {
  pack_id: string;
  pair: string;
  base: string;
  label: string;
  agrees: boolean;
  message: string;
  /**
   * What the restored records hold. `null` where it cannot be read.
   * `unknown_orders` counts this run's orders the exchange has not given an
   * outcome for; a buy the exchange says filled is not one of them.
   */
  restored: {
    position: string | null;
    stop_qty: string | null;
    unknown_orders: number | null;
  };
  /** What the exchange reports now. `null` where it was not read. */
  venue: {
    position: string | null;
    stops: RestoredHomeStop[] | null;
    other_orders: number | null;
  };
};

export type RestoredHomeAccount = {
  available: boolean;
  label: string;
  message: string;
  balances: RestoredHomeBalance[];
};

export type RestoredHomeVenue = {
  venue: string;
  label: string;
  message: string;
  record_readable: boolean;
  account: RestoredHomeAccount;
  arms: RestoredHomeArm[];
  can_confirm: boolean;
  confirm_token: string;
};

export type RestoredHomeView = { venues: RestoredHomeVenue[] };

export type RestoredHomeConfirmResult = {
  ok: boolean;
  code: string;
  message: string;
};

export type RestoredHomeClient = {
  getRestoredHome(): Promise<RestoredHomeView>;
  confirmRestoredHome(venue: string, token: string): Promise<RestoredHomeConfirmResult>;
};

const CONFIRM_REFUSED = "The confirmation was not accepted. Nothing changed.";

function asObject(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** A decimal string as the engine sent it, or `null`. */
function amount(value: unknown): string | null {
  return typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value) ? value : null;
}

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null;
}

function adaptStops(raw: unknown): RestoredHomeStop[] | null {
  if (!Array.isArray(raw)) {
    return null;
  }
  const stops: RestoredHomeStop[] = [];
  for (const item of raw) {
    const obj = asObject(item);
    const qty = amount(obj.qty);
    if (qty === null) {
      // A stop that cannot be read: the list is not shown as read.
      return null;
    }
    stops.push({ qty, stop_price: amount(obj.stop_price) });
  }
  return stops;
}

function adaptArm(raw: unknown): RestoredHomeArm | null {
  const obj = asObject(raw);
  const packId = text(obj.pack_id);
  const pair = text(obj.pair);
  if (packId === "" || pair === "") {
    return null;
  }
  const restored = asObject(obj.restored);
  const venue = asObject(obj.venue);
  return {
    pack_id: packId,
    pair,
    base: text(obj.base),
    label: text(obj.label),
    agrees: obj.agrees === true,
    message: text(obj.message),
    restored: {
      position: amount(restored.position),
      stop_qty: amount(restored.stop_qty),
      unknown_orders: count(restored.unknown_orders),
    },
    venue: {
      position: amount(venue.position),
      stops: adaptStops(venue.stops),
      other_orders: count(venue.other_orders),
    },
  };
}

function adaptBalances(raw: unknown): RestoredHomeBalance[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const balances: RestoredHomeBalance[] = [];
  for (const item of raw) {
    const obj = asObject(item);
    const asset = text(obj.asset);
    const value = amount(obj.amount);
    if (asset !== "" && value !== null) {
      balances.push({ asset, amount: value });
    }
  }
  return balances;
}

function adaptVenue(raw: unknown): RestoredHomeVenue | null {
  const obj = asObject(raw);
  const venue = text(obj.venue);
  if (venue === "") {
    return null;
  }
  const rawArms: unknown[] = Array.isArray(obj.arms) ? obj.arms : [];
  const arms = rawArms
    .map(adaptArm)
    .filter((arm): arm is RestoredHomeArm => arm !== null);
  const account = asObject(obj.account);
  const token = text(obj.confirm_token);
  const label = text(obj.label) || venue;
  return {
    venue,
    label,
    message: text(obj.message),
    record_readable: obj.record_readable === true,
    account: {
      available: account.available === true,
      label: text(account.label) || `${label} account`,
      message: text(account.message),
      balances: adaptBalances(account.balances),
    },
    arms,
    // Only what the person can see is confirmed: a run that cannot be
    // shown, or a missing token, leaves nothing to confirm.
    can_confirm:
      obj.can_confirm === true &&
      token !== "" &&
      Array.isArray(obj.arms) &&
      arms.length === rawArms.length,
    confirm_token: token,
  };
}

export function adaptRestoredHomeView(raw: unknown): RestoredHomeView {
  const obj = asObject(raw);
  const venues = Array.isArray(obj.venues) ? obj.venues : [];
  return {
    venues: venues
      .map(adaptVenue)
      .filter((venue): venue is RestoredHomeVenue => venue !== null),
  };
}

export function createRestoredHomeHttpClient(): RestoredHomeClient {
  return {
    async getRestoredHome(): Promise<RestoredHomeView> {
      const response = await fetch("/api/v1/operations/restored-home", {
        method: "GET",
        credentials: "include",
        headers: {
          "X-Krellbot-CSRF": getCsrf(),
        },
      });
      if (!response.ok) {
        throw new Error(`restored home read failed: ${response.status}`);
      }
      return adaptRestoredHomeView(await response.json());
    },
    async confirmRestoredHome(
      venue: string,
      token: string,
    ): Promise<RestoredHomeConfirmResult> {
      const response = await fetch("/api/v1/operations/restored-home/confirm", {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          "X-Krellbot-CSRF": getCsrf(),
        },
        body: JSON.stringify({ venue, token }),
      });
      let body: Record<string, unknown> = {};
      try {
        body = asObject(await response.json());
      } catch {
        body = {};
      }
      const ok = response.ok && body.ok === true;
      return {
        ok,
        code: text(body.code) || (ok ? "restore_confirmed" : "restore_confirm_refused"),
        message: text(body.message) || (ok ? "Confirmed." : CONFIRM_REFUSED),
      };
    },
  };
}
