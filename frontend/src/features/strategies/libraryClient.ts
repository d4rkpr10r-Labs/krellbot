import { getCsrf } from "../../session";
import { savedRevisionRefusal, type DraftState } from "./client";

export type OwnedDraftSummary = {
  revision_id: string;
  strategy_id: string;
  parent_revision_id: string | null;
  state: DraftState;
  runnable: boolean;
  created_at: string;
  /** The canonical pack's identity fields. Empty when absent. */
  id: string;
  label: string;
  pair: string;
  timeframe: string;
  /** Who drafted the revision: "workstation", "krell" or "mcp:<client>". */
  origin?: string;
};

/** The bytes + read-only identity the Editor already takes as ``initial``. */
export type OwnedRevisionBytes = {
  revision_id: string;
  state: DraftState;
  bytes: string;
};

/**
 * One armed run of a strategy and the saved revision it runs, from
 * `GET /api/v1/strategies/running-revision`.
 */
export type RunningRevision = {
  venue: string;
  pair: string;
  /** "paper" or "live", as the armed record stores it. */
  mode: string;
  /** The saved revision whose exact bytes the run uses; `null` when it isn't one. */
  revision_id: string | null;
  /** Why `revision_id` is `null` ("not a saved revision"); `null` otherwise. */
  reason: string | null;
};

export type LibraryClient = {
  listOwned(): Promise<OwnedDraftSummary[]>;
  getJson(revisionId: string): Promise<OwnedRevisionBytes>;
  /**
   * The armed runs of the strategy whose pack id is `packId`, each with the
   * saved revision it runs. Reads only. A client without it offers no
   * comparison with what runs.
   */
  listRunning?(packId: string): Promise<RunningRevision[]>;
};

type RawOwnedSummary = {
  revision_id?: unknown;
  strategy_id?: unknown;
  parent_revision_id?: unknown;
  state?: unknown;
  runnable?: unknown;
  created_at?: unknown;
  id?: unknown;
  label?: unknown;
  pair?: unknown;
  timeframe?: unknown;
  origin?: unknown;
};

function asDraftState(raw: unknown): DraftState {
  return raw === "validated" ||
    raw === "deployed" ||
    raw === "archived" ||
    raw === "draft"
    ? raw
    : "draft";
}

function asString(raw: unknown): string {
  return typeof raw === "string" ? raw : "";
}

function adaptSummary(raw: RawOwnedSummary): OwnedDraftSummary {
  return {
    revision_id: asString(raw.revision_id),
    strategy_id: asString(raw.strategy_id),
    parent_revision_id:
      typeof raw.parent_revision_id === "string" ? raw.parent_revision_id : null,
    state: asDraftState(raw.state),
    runnable: raw.runnable === true,
    created_at: asString(raw.created_at),
    id: asString(raw.id),
    label: asString(raw.label),
    pair: asString(raw.pair),
    timeframe: asString(raw.timeframe),
    // Absent stays absent: the library reads a missing origin as "workstation".
    ...(typeof raw.origin === "string" && raw.origin !== ""
      ? { origin: raw.origin }
      : {}),
  };
}

async function getJson<T>(url: string, failure: string): Promise<T> {
  const response = await fetch(url, {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    throw (await savedRevisionRefusal(response)) ?? new Error(`${failure}: ${response.status}`);
  }
  return (await response.json()) as T;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function nonEmptyString(raw: unknown): string | null {
  return typeof raw === "string" && raw !== "" ? raw : null;
}

/**
 * The running revision of the record armed on `venue` and `pair`, or `null`
 * when nothing of strategy `packId` is armed there any more (disarmed, or
 * armed with another strategy, since the armed list was read).
 */
async function readRunningRevision(
  venue: string,
  pair: string,
  packId: string,
): Promise<RunningRevision | null> {
  const query = new URLSearchParams({ venue, pair }).toString();
  const response = await fetch(`/api/v1/strategies/running-revision?${query}`, {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (response.status === 404) {
    return null;
  }
  if (!response.ok) {
    throw new Error(`running revision read failed: ${response.status}`);
  }
  const body: unknown = await response.json();
  if (
    !isRecord(body) ||
    body.pack_id !== packId ||
    body.venue !== venue ||
    body.pair !== pair ||
    typeof body.mode !== "string"
  ) {
    return null;
  }
  return {
    venue,
    pair,
    mode: body.mode,
    revision_id: nonEmptyString(body.revision_id),
    reason: nonEmptyString(body.reason),
  };
}

export function createLibraryClient(): LibraryClient {
  return {
    async listOwned(): Promise<OwnedDraftSummary[]> {
      const body = await getJson<{ drafts?: unknown }>(
        "/api/v1/strategies/drafts",
        "library list failed",
      );
      if (!Array.isArray(body.drafts)) {
        return [];
      }
      return body.drafts.map((row) =>
        adaptSummary((row ?? {}) as RawOwnedSummary),
      );
    },
    async getJson(revisionId: string): Promise<OwnedRevisionBytes> {
      const body = await getJson<{
        revision_id?: unknown;
        state?: unknown;
        pack?: unknown;
      }>(
        `/api/v1/strategies/drafts/${encodeURIComponent(revisionId)}`,
        "library open failed",
      );
      const pack =
        body.pack && typeof body.pack === "object" && !Array.isArray(body.pack)
          ? (body.pack as Record<string, unknown>)
          : {};
      return {
        revision_id: asString(body.revision_id) || revisionId,
        state: asDraftState(body.state),
        bytes: JSON.stringify(pack),
      };
    },
    async listRunning(packId: string): Promise<RunningRevision[]> {
      // The armed list keeps its closed shape; the revision each record runs
      // has its own read.
      const armed = await getJson<{ records?: unknown }>("/api/v1/paper/armed", "armed list failed");
      const records = Array.isArray(armed.records) ? armed.records : [];
      const mine = records.filter(
        (record): record is { venue: string; pair: string } =>
          isRecord(record) &&
          record.pack_id === packId &&
          typeof record.venue === "string" &&
          typeof record.pair === "string",
      );
      const runs = await Promise.all(
        mine.map((record) => readRunningRevision(record.venue, record.pair, packId)),
      );
      return runs.filter((run): run is RunningRevision => run !== null);
    },
  };
}
