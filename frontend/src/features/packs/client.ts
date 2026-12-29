import { getCsrf } from "../../session";
import { readResearchCoverage, type ResearchCoverage } from "../research/client";

export type PackBucket =
  | "purchased"
  | "download_pending"
  | "installed"
  | "configured"
  | "deployed";

export type PackRollbackRef = {
  pack_id: string;
  prior_revision_id: string;
};

export type PackRow = {
  bucket: PackBucket;
  pack_id: string;
  version: string | null;
  permissions: string[];
  rollback_ref: PackRollbackRef | null;
};

/** Closed outcome from ``POST /api/v1/activation/redeem`` (never echoes a key). */
export type ActivationRedeemStatus = "paid" | "grace" | "dead" | "unreachable";

export type ActivationRedeemResult = {
  schema_version: string;
  status: ActivationRedeemStatus;
  message: string;
  catalog_downloaded: boolean;
};

/** Closed outcome from ``POST /api/v1/checkout/start`` (fake processor in CI). */
export type CheckoutStatus = "paid" | "failed" | "unreachable" | "refused";

export type CheckoutResult = {
  schema_version: string;
  status: CheckoutStatus;
  message: string;
  sku: string;
  entitlements: string[];
  session_id: string | null;
};

/** Closed outcome from ``POST /api/v1/checkout/refund`` (fake processor in CI). */
export type RefundStatus = "refunded" | "failed" | "unreachable" | "refused";

export type RefundResult = {
  schema_version: string;
  status: RefundStatus;
  message: string;
  sku: string;
  entitlements: string[];
  refund_id: string | null;
};

export type CatalogueTier = "free" | "paid";

export type CataloguePack = {
  id: string;
  tier: CatalogueTier;
  label: string | null;
  description: string | null;
  version: string | null;
  permissions: string[];
};

export type CatalogueDocument = {
  schema_version: string;
  catalogue_version: string;
  updated: string | null;
  packs: CataloguePack[];
  /**
   * True when the engine could not use the latest answer and served the
   * list it saved the last time it did (`"stale": true`, nothing else).
   */
  stale?: boolean;
  updateRejected?: boolean;
  /**
   * When the engine last checked the saved list against the store, if it sent
   * a time that reads as a date. For display only.
   */
  verified_at?: string | null;
};

export type PackInstallResult = {
  ok: boolean;
  code?: string;
  message?: string;
  pack?: PackRow;
};

/** Closed community index row from ``GET /api/v1/community/index``. */
export type CommunityIndexPack = {
  id: string;
  url: string;
  author: string | null;
  label: string | null;
};

export type CommunityIndexDocument = {
  schema_version: string;
  index_url: string;
  packs: CommunityIndexPack[];
  /** Client-side fetch time (ISO); optional honesty metadata for M17.4. */
  fetched_at: string | null;
};

/** Closed installed community pack row from ``POST /api/v1/community/install``. */
export type CommunityInstalledPack = {
  id: string;
  version: string | null;
  label: string | null;
  author: string | null;
  origin: string | null;
};

export type CommunityInstallCode =
  | "foreign_url"
  | "pack_not_found"
  | "index_rejected"
  | "payload_refused"
  | "unreachable"
  | string;

export type CommunityInstallResult = {
  ok: boolean;
  code?: CommunityInstallCode;
  message?: string;
  pack?: CommunityInstalledPack;
  path?: string;
};

export class PackLibraryHttpError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "PackLibraryHttpError";
    this.status = status;
  }
}

/**
 * Library + redeem surface. No ``rollback`` method: there is no
 * ``POST /api/v1/packs/rollback`` until a prior-revision store exists.
 * Rows may still carry read-only ``rollback_ref`` metadata.
 */
export type PackLibraryClient = {
  listInstalled(): Promise<PackRow[]>;
  /** Redeem an activation key; on paid/grace the caller refreshes the library. */
  redeemActivation(key: string): Promise<ActivationRedeemResult>;
};

/**
 * A number exactly as the evidence record sends it: a JSON number (receipt
 * metrics, basis points) or a decimal string (risk metrics). Never NaN:
 * anything that is not a finite number or a string reads `null`.
 */
export type PackEvidenceNumber = number | string;

export type PackEvidenceCosts = {
  fee_model: string | null;
  fee_bps: PackEvidenceNumber | null;
  slippage_bps: PackEvidenceNumber | null;
  /** Historical runs only; paper fills carry no multiplier, so theirs is `null`. */
  slippage_mult: PackEvidenceNumber | null;
};

/** The receipt metrics the panel shows, simulated. `null` when the record lacks a finite value. */
export type PackEvidenceMetrics = {
  total_return_pct: number | null;
  max_drawdown_pct: number | null;
  trade_count: number | null;
  exposure_pct: number | null;
};

/** Risk metrics as exact decimal strings (M29.3); the screen rounds. */
export type PackEvidenceRisk = {
  sharpe: string | null;
  win_rate_pct: string | null;
};

/** Which reveal of a locked holdout an out-of-sample run was, in the record's words. */
export type PackEvidenceHoldoutReveal = {
  holdout_from_ms: number | null;
  holdout_to_ms: number | null;
  words: string | null;
};

export type PackEvidenceSampleBlock = {
  metrics: PackEvidenceMetrics;
  risk: PackEvidenceRisk | null;
  /** Out-of-sample blocks only. */
  holdout_reveal: PackEvidenceHoldoutReveal | null;
};

export type PackEvidenceSample = "in_sample" | "out_of_sample";

/** One simulated research run of the installed pack bytes. */
export type PackEvidenceHistoricalRun = {
  run_id: string;
  /**
   * The run's stored receipt digest. Two runs can share a run id (inputs
   * outside the run id, such as starting cash, differ) and still be
   * different results; this tells them apart.
   */
  receipt_canonical_sha256: string;
  engine_version: string | null;
  market: { venue: string | null; pair: string | null; tf: string | null };
  /** The first and last bar the run really scored. */
  scored_from_ms: number | null;
  scored_to_ms: number | null;
  costs: PackEvidenceCosts;
  /** `null` when the record carries no coverage manifest, or one that does not read. */
  coverage: ResearchCoverage | null;
  sample: PackEvidenceSample;
  in_sample: PackEvidenceSampleBlock | null;
  out_of_sample: PackEvidenceSampleBlock | null;
};

/** A recorded run that is a trial but never a result; `code` names why. */
export type PackEvidenceRefusal = { run_id: string | null; code: string };

export type PackEvidenceHistorical = {
  linked_jobs?: Array<{
    kind: string;
    job_id: string;
    state: string;
    runs: Array<{ run_id: string; matches_pack: boolean; state: string }>;
  }>;
  unverifiable_jobs?: number | null;
  label: string | null;
  runs: PackEvidenceHistoricalRun[];
  out_of_sample: "available" | "unavailable";
  out_of_sample_reason: string | null;
  refused: PackEvidenceRefusal[];
  trials: { runs_recorded: number | null; distinct_pack_sha256: number | null };
};

const PAPER_FIELDS = [
  "status", "checks", "base", "quote", "bought_qty", "sold_qty", "owned_qty",
  "average_buy", "average_sell", "mark_price", "mark_source",
  "fees", "fee_source", "realized_pnl", "unrealized_pnl", "net_pnl",
] as const;
type PaperFigures = Record<(typeof PAPER_FIELDS)[number], string | null>;

/** Tick counts with an independent ownership-ledger breakdown in v2. */
export type PackEvidencePaperRun = {
  ledger?: PaperFigures | null;
  venue: string | null;
  pair: string | null;
  tick_count: number | null;
  /** Journal tick stamps, in whole epoch seconds. */
  first_tick_ts: number | null;
  last_tick_ts: number | null;
  joined_fill_count: number | null;
  entry_fill_count: number | null;
  stop_fill_count: number | null;
  costs: PackEvidenceCosts;
};

export type PackEvidenceForwardPaper = {
  label: string | null;
  binding_note: string | null;
  /** `null` when the record's summary reads unavailable; `reason` then says why. */
  runs: PackEvidencePaperRun[] | null;
  reason: string | null;
};

export type PackEvidenceLive = { result_count: number; reason: string | null };

/** The verified catalogue's claim about these pack bytes, as the record states it. */
export type PackEvidencePublished = {
  pack_sha256: string;
  /** "matches", "refused", or the record's own not-verifiable reason. */
  pack_sha256_status: string | null;
  code: string | null;
  evidence_sha256: string | null;
  /** "published, not checked" whenever a digest is published: it is never recomputed here. */
  evidence_sha256_status: string | null;
};

/**
 * Evidence record v1 from ``GET /api/v1/packs/{pack_id}/evidence``
 * (M29.11), typed for the Packs row. Historical results are simulated
 * backtests, forward-paper results simulated paper fills, and live stays
 * apart. `results` is `null` when the record cannot bind the pack bytes;
 * `verification` then gives the reason.
 */
export type PackEvidenceRecord = {
  pack_id: string;
  pack_sha256: string | null;
  verification: string;
  published: PackEvidencePublished | null;
  results: {
    historical: PackEvidenceHistorical;
    forward_paper: PackEvidenceForwardPaper;
    live: PackEvidenceLive;
  } | null;
  methodology: { historical: string | null; forward_paper: string | null; live: string | null };
  known_failure_modes: string[];
  validation: { status: string; message: string | null };
};

/** Opened community pack from ``GET /api/v1/community/packs/{id}``. */
export type CommunityPackDocument = {
  schema_version: string;
  source: "community";
  path: string;
  pack: Record<string, unknown>;
};

/** Closed telemetry consent from ``GET/PUT /api/v1/telemetry`` (default off). */
export type TelemetryConsent = {
  schema_version: string;
  enabled: boolean;
  default_off: boolean;
  funnel_events: string[];
  disclosure: string;
};

/** First-class Packs destination client: library + catalogue + community. */
export type PacksClient = PackLibraryClient & {
  listCatalogue(): Promise<CatalogueDocument>;
  install(pack_id: string): Promise<PackInstallResult>;
  subscriptionAvailable?(): Promise<boolean>;
  startSubscription?(): Promise<{status: string; url: string; session_id: string}>;
  /** Legacy per-pack fake processor. */
  startCheckout(sku: string): Promise<CheckoutResult>;
  /** Request a refund; on success revokes the local SKU entitlement. */
  requestRefund(sku: string): Promise<RefundResult>;
  /** Browse the allow-listed community index (not the signed catalogue). */
  listCommunityIndex(): Promise<CommunityIndexDocument>;
  /** One-click install from the community index into ``packs/community/``. */
  installCommunity(pack_id: string): Promise<CommunityInstallResult>;
  /** Open an installed community pack for Strategies validate-before-arm. */
  openCommunityPack(pack_id: string): Promise<CommunityPackDocument>;
  /** Read opt-in funnel telemetry consent (default off). */
  getTelemetryConsent(): Promise<TelemetryConsent>;
  /** Persist explicit opt-in / opt-out for funnel + fill telemetry. */
  setTelemetryConsent(enabled: boolean): Promise<TelemetryConsent>;
  /**
   * Read one pack's evidence record (read-only). Optional so a client
   * without it simply shows no evidence on the Packs rows; the HTTP
   * client always has it.
   */
  getPackEvidence?(pack_id: string): Promise<PackEvidenceRecord>;
};

async function getJson(url: string): Promise<PackRow[]> {
  const response = await fetch(url, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new PackLibraryHttpError(response.status, `pack library failed: ${response.status}`);
  }
  const raw = (await response.json()) as unknown;
  if (!Array.isArray(raw)) {
    return [];
  }
  return raw
    .filter((entry): entry is Record<string, unknown> => typeof entry === "object" && entry !== null)
    .map(adaptRow);
}

function adaptRow(raw: Record<string, unknown>): PackRow {
  const bucket = typeof raw.bucket === "string" ? (raw.bucket as PackBucket) : "installed";
  const pack_id = typeof raw.pack_id === "string" ? raw.pack_id : "";
  const version = typeof raw.version === "string" ? raw.version : null;
  const permissions = Array.isArray(raw.permissions)
    ? raw.permissions.filter((p): p is string => typeof p === "string")
    : [];
  const rollback_raw = raw.rollback_ref;
  let rollback_ref: PackRollbackRef | null = null;
  if (
    rollback_raw &&
    typeof rollback_raw === "object" &&
    typeof (rollback_raw as Record<string, unknown>).prior_revision_id === "string" &&
    typeof (rollback_raw as Record<string, unknown>).pack_id === "string"
  ) {
    const r = rollback_raw as Record<string, unknown>;
    rollback_ref = {
      pack_id: r.pack_id as string,
      prior_revision_id: r.prior_revision_id as string,
    };
  }
  return { bucket, pack_id, version, permissions, rollback_ref };
}

function adaptCataloguePack(raw: Record<string, unknown>): CataloguePack | null {
  const id = typeof raw.id === "string" ? raw.id : "";
  const tier = raw.tier === "free" || raw.tier === "paid" ? raw.tier : null;
  if (!id || tier === null) {
    return null;
  }
  return {
    id,
    tier,
    label: typeof raw.label === "string" ? raw.label : null,
    description: typeof raw.description === "string" ? raw.description : null,
    version: typeof raw.version === "string" ? raw.version : null,
    permissions: Array.isArray(raw.permissions)
      ? raw.permissions.filter((p): p is string => typeof p === "string")
      : [],
  };
}

export class CatalogueRejectedError extends PackLibraryHttpError {}

async function getCatalogue(url: string): Promise<CatalogueDocument> {
  const response = await fetch(url, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    if (response.status === 502) {
      const body: unknown = await response.json().catch(() => null);
      if (body && typeof body === "object" && "detail" in body && body.detail === "catalogue signature rejected") {
        throw new CatalogueRejectedError(502, "Catalogue signature rejected");
      }
    }
    throw new PackLibraryHttpError(response.status, `catalogue failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  const packsRaw = Array.isArray(raw.packs) ? raw.packs : [];
  const packs = packsRaw
    .filter((entry): entry is Record<string, unknown> => typeof entry === "object" && entry !== null)
    .map(adaptCataloguePack)
    .filter((entry): entry is CataloguePack => entry !== null);
  return {
    schema_version: typeof raw.schema_version === "string" ? raw.schema_version : "1",
    catalogue_version: typeof raw.catalogue_version === "string" ? raw.catalogue_version : "0",
    updated: typeof raw.updated === "string" ? raw.updated : null,
    packs,
    stale: raw.stale === true,
    ...(raw.stale === true && response.headers?.get("X-Krellbot-Catalogue-Update") === "rejected"
      ? { updateRejected: true }
      : {}),
    verified_at:
      typeof raw.verified_at === "string" && !Number.isNaN(Date.parse(raw.verified_at))
        ? raw.verified_at
        : null,
  };
}

const REDEEM_STATUSES = new Set<ActivationRedeemStatus>([
  "paid",
  "grace",
  "dead",
  "unreachable",
]);

function adaptRedeemResult(raw: unknown): ActivationRedeemResult {
  const body = (raw ?? {}) as Record<string, unknown>;
  const statusRaw = typeof body.status === "string" ? body.status : "dead";
  const status: ActivationRedeemStatus = REDEEM_STATUSES.has(
    statusRaw as ActivationRedeemStatus,
  )
    ? (statusRaw as ActivationRedeemStatus)
    : "dead";
  return {
    schema_version:
      typeof body.schema_version === "string" ? body.schema_version : "1",
    status,
    message:
      typeof body.message === "string" ? body.message : "license not accepted",
    catalog_downloaded: body.catalog_downloaded === true,
  };
}

async function postRedeemActivation(key: string): Promise<ActivationRedeemResult> {
  const response = await fetch("/api/v1/activation/redeem", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({ key }),
  });
  if (!response.ok) {
    throw new PackLibraryHttpError(
      response.status,
      `activation redeem failed: ${response.status}`,
    );
  }
  return adaptRedeemResult(await response.json());
}

const CHECKOUT_STATUSES = new Set<CheckoutStatus>([
  "paid",
  "failed",
  "unreachable",
  "refused",
]);

function adaptCheckoutResult(raw: unknown): CheckoutResult {
  const body = (raw ?? {}) as Record<string, unknown>;
  const statusRaw = typeof body.status === "string" ? body.status : "unreachable";
  const status: CheckoutStatus = CHECKOUT_STATUSES.has(statusRaw as CheckoutStatus)
    ? (statusRaw as CheckoutStatus)
    : "unreachable";
  const entitlementsRaw = Array.isArray(body.entitlements) ? body.entitlements : [];
  const entitlements = entitlementsRaw.filter((item): item is string => typeof item === "string");
  return {
    schema_version:
      typeof body.schema_version === "string" ? body.schema_version : "1",
    status,
    message:
      typeof body.message === "string" ? body.message : "checkout unreachable",
    sku: typeof body.sku === "string" ? body.sku : "",
    entitlements,
    session_id: typeof body.session_id === "string" ? body.session_id : null,
  };
}

async function postStartCheckout(sku: string): Promise<CheckoutResult> {
  const response = await fetch("/api/v1/checkout/start", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({ sku }),
  });
  if (!response.ok) {
    throw new PackLibraryHttpError(
      response.status,
      `checkout start failed: ${response.status}`,
    );
  }
  return adaptCheckoutResult(await response.json());
}

const REFUND_STATUSES = new Set<RefundStatus>([
  "refunded",
  "failed",
  "unreachable",
  "refused",
]);

function adaptRefundResult(raw: unknown): RefundResult {
  const body = (raw ?? {}) as Record<string, unknown>;
  const statusRaw = typeof body.status === "string" ? body.status : "unreachable";
  const status: RefundStatus = REFUND_STATUSES.has(statusRaw as RefundStatus)
    ? (statusRaw as RefundStatus)
    : "unreachable";
  const entitlementsRaw = Array.isArray(body.entitlements) ? body.entitlements : [];
  const entitlements = entitlementsRaw.filter((item): item is string => typeof item === "string");
  return {
    schema_version:
      typeof body.schema_version === "string" ? body.schema_version : "1",
    status,
    message:
      typeof body.message === "string" ? body.message : "refund unreachable",
    sku: typeof body.sku === "string" ? body.sku : "",
    entitlements,
    refund_id: typeof body.refund_id === "string" ? body.refund_id : null,
  };
}

async function postRequestRefund(sku: string): Promise<RefundResult> {
  const response = await fetch("/api/v1/checkout/refund", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({ sku }),
  });
  if (!response.ok) {
    throw new PackLibraryHttpError(
      response.status,
      `checkout refund failed: ${response.status}`,
    );
  }
  return adaptRefundResult(await response.json());
}

function adaptCommunityIndexPack(raw: Record<string, unknown>): CommunityIndexPack | null {
  const id = typeof raw.id === "string" ? raw.id : "";
  const url = typeof raw.url === "string" ? raw.url : "";
  if (!id || !url) {
    return null;
  }
  return {
    id,
    url,
    author: typeof raw.author === "string" ? raw.author : null,
    label: typeof raw.label === "string" ? raw.label : null,
  };
}

async function getCommunityIndex(url: string): Promise<CommunityIndexDocument> {
  const response = await fetch(url, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new PackLibraryHttpError(
      response.status,
      `community index failed: ${response.status}`,
    );
  }
  const raw = (await response.json()) as Record<string, unknown>;
  const packsRaw = Array.isArray(raw.packs) ? raw.packs : [];
  const packs = packsRaw
    .filter((entry): entry is Record<string, unknown> => typeof entry === "object" && entry !== null)
    .map(adaptCommunityIndexPack)
    .filter((entry): entry is CommunityIndexPack => entry !== null);
  return {
    schema_version: typeof raw.schema_version === "string" ? raw.schema_version : "1",
    index_url: typeof raw.index_url === "string" ? raw.index_url : "",
    packs,
    fetched_at: new Date().toISOString(),
  };
}

function adaptCommunityInstalledPack(
  raw: Record<string, unknown>,
): CommunityInstalledPack | null {
  const id = typeof raw.id === "string" ? raw.id : "";
  if (!id) {
    return null;
  }
  return {
    id,
    version: typeof raw.version === "string" ? raw.version : null,
    label: typeof raw.label === "string" ? raw.label : null,
    author: typeof raw.author === "string" ? raw.author : null,
    origin: typeof raw.origin === "string" ? raw.origin : null,
  };
}

async function postCommunityInstall(pack_id: string): Promise<CommunityInstallResult> {
  const response = await fetch("/api/v1/community/install", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({ pack_id }),
  });
  let raw: Record<string, unknown> = {};
  try {
    raw = (await response.json()) as Record<string, unknown>;
  } catch {
    raw = {};
  }
  const code = typeof raw.code === "string" ? raw.code : undefined;
  const message =
    typeof raw.message === "string"
      ? raw.message
      : typeof raw.detail === "string"
        ? raw.detail
        : undefined;
  if (!response.ok || raw.ok !== true) {
    return {
      ok: false,
      ...(code !== undefined ? { code } : { code: `http_${response.status}` }),
      ...(message !== undefined
        ? { message }
        : { message: `community install failed: ${response.status}` }),
    };
  }
  const packRaw = raw.pack;
  const pack =
    packRaw && typeof packRaw === "object"
      ? adaptCommunityInstalledPack(packRaw as Record<string, unknown>)
      : undefined;
  const path = typeof raw.path === "string" ? raw.path : undefined;
  return {
    ok: true,
    ...(code !== undefined ? { code } : {}),
    ...(message !== undefined ? { message } : {}),
    ...(pack !== undefined && pack !== null ? { pack } : {}),
    ...(path !== undefined ? { path } : {}),
  };
}

async function postInstall(pack_id: string): Promise<PackInstallResult> {
  const response = await fetch("/api/v1/packs/install", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command: "packs.install",
      pack_id,
    }),
  });
  let raw: Record<string, unknown> = {};
  try {
    raw = (await response.json()) as Record<string, unknown>;
  } catch {
    raw = {};
  }
  const code = typeof raw.code === "string" ? raw.code : undefined;
  const message =
    typeof raw.message === "string"
      ? raw.message
      : typeof raw.detail === "string"
        ? raw.detail
        : undefined;
  if (!response.ok) {
    return {
      ok: false,
      ...(code !== undefined ? { code } : { code: `http_${response.status}` }),
      ...(message !== undefined
        ? { message }
        : { message: `install failed: ${response.status}` }),
    };
  }
  const packRaw = raw.pack;
  const pack =
    packRaw && typeof packRaw === "object"
      ? adaptRow(packRaw as Record<string, unknown>)
      : undefined;
  return {
    ok: raw.ok === true,
    ...(code !== undefined ? { code } : {}),
    ...(message !== undefined ? { message } : {}),
    ...(pack !== undefined ? { pack } : {}),
  };
}

async function getCommunityPack(packId: string): Promise<CommunityPackDocument> {
  const response = await fetch(
    `/api/v1/community/packs/${encodeURIComponent(packId)}`,
    {
      method: "GET",
      credentials: "include",
      headers: {
        "X-Krellbot-CSRF": getCsrf(),
      },
    },
  );
  if (!response.ok) {
    throw new PackLibraryHttpError(
      response.status,
      `community pack open failed: ${response.status}`,
    );
  }
  const raw = (await response.json()) as Record<string, unknown>;
  const pack =
    raw.pack && typeof raw.pack === "object"
      ? (raw.pack as Record<string, unknown>)
      : {};
  return {
    schema_version: typeof raw.schema_version === "string" ? raw.schema_version : "1",
    source: "community",
    path: typeof raw.path === "string" ? raw.path : "",
    pack,
  };
}

function adaptTelemetryConsent(raw: unknown): TelemetryConsent {
  const body = (raw ?? {}) as Record<string, unknown>;
  const eventsRaw = Array.isArray(body.funnel_events) ? body.funnel_events : [];
  return {
    schema_version:
      typeof body.schema_version === "string" ? body.schema_version : "1",
    enabled: body.enabled === true,
    default_off: body.default_off !== false,
    funnel_events: eventsRaw.filter((item): item is string => typeof item === "string"),
    disclosure:
      typeof body.disclosure === "string"
        ? body.disclosure
        : "Telemetry is opt-in and off by default.",
  };
}

async function fetchTelemetryConsent(): Promise<TelemetryConsent> {
  const response = await fetch("/api/v1/telemetry", {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new PackLibraryHttpError(
      response.status,
      `telemetry consent failed: ${response.status}`,
    );
  }
  return adaptTelemetryConsent(await response.json());
}

async function updateTelemetryConsent(enabled: boolean): Promise<TelemetryConsent> {
  const response = await fetch("/api/v1/telemetry", {
    method: "PUT",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({ enabled }),
  });
  if (!response.ok) {
    throw new PackLibraryHttpError(
      response.status,
      `telemetry consent update failed: ${response.status}`,
    );
  }
  return adaptTelemetryConsent(await response.json());
}

/** A 200 body that is not an evidence record. The screen reads it as unavailable, never as data. */
export class PackEvidenceUnreadableError extends Error {
  constructor() {
    super("pack evidence unreadable");
    this.name = "PackEvidenceUnreadableError";
  }
}

const EVIDENCE_SAMPLES = new Set<string>(["in_sample", "out_of_sample"]);

function evidenceObject(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** An object the record must hold; anything else makes the whole record unreadable. */
function requireObject(value: unknown): Record<string, unknown> {
  const out = evidenceObject(value);
  if (out === null) {
    throw new PackEvidenceUnreadableError();
  }
  return out;
}

function requireArray(value: unknown): unknown[] {
  if (!Array.isArray(value)) {
    throw new PackEvidenceUnreadableError();
  }
  return value;
}

function evidenceText(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

function evidenceFinite(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** A whole, non-negative count; anything else reads `null`, never a made-up zero. */
function evidenceCount(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function evidenceNumber(value: unknown): PackEvidenceNumber | null {
  return evidenceFinite(value) ?? evidenceText(value);
}

function adaptEvidenceCosts(raw: unknown): PackEvidenceCosts {
  const costs = evidenceObject(raw) ?? {};
  return {
    fee_model: evidenceText(costs.fee_model),
    fee_bps: evidenceNumber(costs.fee_bps),
    slippage_bps: evidenceNumber(costs.slippage_bps),
    slippage_mult: evidenceNumber(costs.slippage_mult),
  };
}

function adaptEvidenceBlock(raw: unknown): PackEvidenceSampleBlock | null {
  const block = evidenceObject(raw);
  if (block === null) {
    return null;
  }
  const metrics = evidenceObject(block.metrics) ?? {};
  const risk = evidenceObject(block.risk);
  const reveal = evidenceObject(block.holdout_reveal);
  return {
    metrics: {
      total_return_pct: evidenceFinite(metrics.total_return_pct),
      max_drawdown_pct: evidenceFinite(metrics.max_drawdown_pct),
      trade_count: evidenceCount(metrics.trade_count),
      exposure_pct: evidenceFinite(metrics.exposure_pct),
    },
    risk:
      risk === null
        ? null
        : { sharpe: evidenceText(risk.sharpe), win_rate_pct: evidenceText(risk.win_rate_pct) },
    holdout_reveal:
      reveal === null
        ? null
        : {
            holdout_from_ms: evidenceFinite(reveal.holdout_from_ms),
            holdout_to_ms: evidenceFinite(reveal.holdout_to_ms),
            words: evidenceText(reveal.words),
          },
  };
}

function adaptHistoricalRun(raw: unknown): PackEvidenceHistoricalRun {
  const run = requireObject(raw);
  const runId = evidenceText(run.run_id);
  const receipt = evidenceText(run.receipt_canonical_sha256);
  // Kinds never merge: a run filed under historical must say it is historical.
  if (
    run.kind !== "historical" ||
    runId === null ||
    receipt === null ||
    !EVIDENCE_SAMPLES.has(String(run.sample))
  ) {
    throw new PackEvidenceUnreadableError();
  }
  const market = evidenceObject(run.market) ?? {};
  const window = evidenceObject(run.window) ?? {};
  return {
    run_id: runId,
    receipt_canonical_sha256: receipt,
    engine_version: evidenceText(run.engine_version),
    market: {
      venue: evidenceText(market.venue),
      pair: evidenceText(market.pair),
      tf: evidenceText(market.tf),
    },
    scored_from_ms: evidenceFinite(window.scored_from_ms),
    scored_to_ms: evidenceFinite(window.scored_to_ms),
    costs: adaptEvidenceCosts(run.costs),
    coverage: run.coverage === null ? null : readResearchCoverage({ coverage: run.coverage }),
    sample: run.sample as PackEvidenceSample,
    in_sample: adaptEvidenceBlock(run.in_sample),
    out_of_sample: adaptEvidenceBlock(run.out_of_sample),
  };
}

function adaptEvidenceHistorical(raw: unknown): PackEvidenceHistorical {
  const section = requireObject(raw);
  if (section.kind !== "historical") {
    throw new PackEvidenceUnreadableError();
  }
  const trials = evidenceObject(section.trials) ?? {};
  return {
    label: evidenceText(section.label),
    runs: requireArray(section.runs).map(adaptHistoricalRun),
    ...(section.linked_jobs === undefined ? {} : {
      unverifiable_jobs: evidenceCount(section.unverifiable_jobs),
      linked_jobs: requireArray(section.linked_jobs).map((rawJob) => {
        const job = requireObject(rawJob);
        const { kind, job_id, state } = job;
        if (typeof kind !== "string" || typeof job_id !== "string" || typeof state !== "string") {
          throw new PackEvidenceUnreadableError();
        }
        const runs = requireArray(job.runs).map((rawRun) => {
          const { run_id, matches_pack, state } = requireObject(rawRun);
          if (typeof run_id !== "string" || typeof matches_pack !== "boolean" || typeof state !== "string") {
            throw new PackEvidenceUnreadableError();
          }
          return { run_id, matches_pack, state };
        });
        return { kind, job_id, state, runs };
      }),
    }),
    out_of_sample: section.out_of_sample === "available" ? "available" : "unavailable",
    out_of_sample_reason: evidenceText(section.out_of_sample_reason),
    refused: requireArray(section.refused).map((entry) => {
      const refusal = requireObject(entry);
      const code = evidenceText(refusal.code);
      if (code === null) {
        throw new PackEvidenceUnreadableError();
      }
      return { run_id: evidenceText(refusal.run_id), code };
    }),
    trials: {
      runs_recorded: evidenceCount(trials.runs_recorded),
      distinct_pack_sha256: evidenceCount(trials.distinct_pack_sha256),
    },
  };
}

function adaptLedger(raw: unknown): PaperFigures | null {
  const ledger = evidenceObject(raw);
  if (ledger === null) return null;
  const result = {} as PaperFigures;
  for (const field of PAPER_FIELDS) result[field] = evidenceText(ledger[field]);
  return result;
}

function adaptPaperRun(raw: unknown): PackEvidencePaperRun {
  const run = requireObject(raw);
  if (run.kind !== "forward_paper") {
    throw new PackEvidenceUnreadableError();
  }
  return {
    venue: evidenceText(run.venue),
    pair: evidenceText(run.pair),
    ...(run.ledger === undefined ? {} : { ledger: adaptLedger(run.ledger) }),
    tick_count: evidenceCount(run.tick_count),
    first_tick_ts: evidenceFinite(run.first_tick_ts),
    last_tick_ts: evidenceFinite(run.last_tick_ts),
    joined_fill_count: evidenceCount(run.joined_fill_count),
    entry_fill_count: evidenceCount(run.entry_fill_count),
    stop_fill_count: evidenceCount(run.stop_fill_count),
    costs: adaptEvidenceCosts(run.costs),
  };
}

function adaptEvidenceForwardPaper(raw: unknown): PackEvidenceForwardPaper {
  const section = requireObject(raw);
  if (section.kind !== "forward_paper") {
    throw new PackEvidenceUnreadableError();
  }
  const summary = evidenceObject(section.summary);
  return {
    label: evidenceText(section.label),
    binding_note: evidenceText(evidenceObject(section.binding)?.note),
    runs: summary === null ? null : requireArray(summary.runs).map(adaptPaperRun),
    reason: evidenceText(section.reason),
  };
}

function adaptEvidenceLive(raw: unknown): PackEvidenceLive {
  const section = requireObject(raw);
  if (section.kind !== "live") {
    throw new PackEvidenceUnreadableError();
  }
  return { result_count: requireArray(section.results).length, reason: evidenceText(section.reason) };
}

function adaptEvidencePublished(raw: unknown): PackEvidencePublished | null {
  const published = evidenceObject(raw);
  const claimed = published === null ? null : evidenceText(published.pack_sha256);
  if (published === null || claimed === null) {
    return null;
  }
  return {
    pack_sha256: claimed,
    pack_sha256_status: evidenceText(published.pack_sha256_status),
    code: evidenceText(published.code),
    evidence_sha256: evidenceText(published.evidence_sha256),
    evidence_sha256_status: evidenceText(published.evidence_sha256_status),
  };
}

/**
 * Type an evidence record body. Values the record lacks read `null` (the
 * screen says "unavailable"); a body whose structure is not an evidence
 * record, or that files a result under another kind, throws
 * `PackEvidenceUnreadableError` rather than showing part of it.
 */
export function readPackEvidence(raw: unknown): PackEvidenceRecord {
  const record = requireObject(raw);
  const packId = evidenceText(record.pack_id);
  const verification = evidenceText(record.verification);
  const validation = requireObject(record.validation);
  const status = evidenceText(validation.status);
  if (packId === null || verification === null || status === null) {
    throw new PackEvidenceUnreadableError();
  }
  let results: PackEvidenceRecord["results"] = null;
  if (record.results !== null) {
    const sections = requireObject(record.results);
    results = {
      historical: adaptEvidenceHistorical(sections.historical),
      forward_paper: adaptEvidenceForwardPaper(sections.forward_paper),
      live: adaptEvidenceLive(sections.live),
    };
  } else if (verification === "bound") {
    // A record bound to the pack bytes always carries its results.
    throw new PackEvidenceUnreadableError();
  }
  const methodology = evidenceObject(record.methodology) ?? {};
  return {
    pack_id: packId,
    pack_sha256: evidenceText(record.pack_sha256),
    verification,
    published: adaptEvidencePublished(record.published),
    results,
    methodology: {
      historical: evidenceText(methodology.historical),
      forward_paper: evidenceText(methodology.forward_paper),
      live: evidenceText(methodology.live),
    },
    known_failure_modes: Array.isArray(record.known_failure_modes)
      ? record.known_failure_modes.filter((line): line is string => evidenceText(line) !== null)
      : [],
    validation: { status, message: evidenceText(validation.message) },
  };
}

/**
 * ``GET /api/v1/packs/{pack_id}/evidence``: the pack's evidence record,
 * read-only. A refusal (400 invalid id, 404 unknown pack, 500 unreadable)
 * throws `PackLibraryHttpError` with its status and nothing of its body; a
 * body that is not a record throws `PackEvidenceUnreadableError`.
 */
export async function fetchPackEvidence(packId: string): Promise<PackEvidenceRecord> {
  const response = await fetch(`/api/v1/packs/${encodeURIComponent(packId)}/evidence`, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-Evidence": "2",
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new PackLibraryHttpError(response.status, `pack evidence failed: ${response.status}`);
  }
  let raw: unknown;
  try {
    raw = await response.json();
  } catch {
    throw new PackEvidenceUnreadableError();
  }
  return readPackEvidence(raw);
}

export function createHttpClient(): PacksClient {
  return {
    listInstalled(): Promise<PackRow[]> {
      return getJson("/api/v1/packs");
    },
    redeemActivation(key: string): Promise<ActivationRedeemResult> {
      return postRedeemActivation(key);
    },
    listCatalogue(): Promise<CatalogueDocument> {
      return getCatalogue("/api/v1/catalogue");
    },
    install(pack_id: string): Promise<PackInstallResult> {
      return postInstall(pack_id);
    },
    async subscriptionAvailable() {
      const response = await fetch("/api/v1/checkout/availability", {
        credentials: "include",
      });
      return response.ok && (await response.json()).subscription === true;
    },
    async startSubscription() {
      const response = await fetch("/api/v1/checkout/start", {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          "X-Krellbot-CSRF": getCsrf(),
        },
        body: JSON.stringify({ subscription: true }),
      });
      if (!response.ok) throw new PackLibraryHttpError(response.status, "Checkout unavailable");
      return response.json();
    },
    startCheckout(sku: string): Promise<CheckoutResult> {
      return postStartCheckout(sku);
    },
    requestRefund(sku: string): Promise<RefundResult> {
      return postRequestRefund(sku);
    },
    listCommunityIndex(): Promise<CommunityIndexDocument> {
      return getCommunityIndex("/api/v1/community/index");
    },
    installCommunity(pack_id: string): Promise<CommunityInstallResult> {
      return postCommunityInstall(pack_id);
    },
    openCommunityPack(pack_id: string): Promise<CommunityPackDocument> {
      return getCommunityPack(pack_id);
    },
    getTelemetryConsent(): Promise<TelemetryConsent> {
      return fetchTelemetryConsent();
    },
    setTelemetryConsent(enabled: boolean): Promise<TelemetryConsent> {
      return updateTelemetryConsent(enabled);
    },
    getPackEvidence(pack_id: string): Promise<PackEvidenceRecord> {
      return fetchPackEvidence(pack_id);
    },
  };
}

/**
 * Same client under the name the WorkstationShell imports; kept separate
 * so existing `createHttpClient` callers are untouched.
 */
export function createPacksHttpClient(): PacksClient {
  return createHttpClient();
}
