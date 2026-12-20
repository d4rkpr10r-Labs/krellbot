/**
 * Client for the loopback `/api/v1/ai/` routes (M38.12).
 *
 * The engine never returns a stored key. The key typed into the connect
 * wizard (M39.11) is sent only in request bodies: the draft model listing
 * (`POST /api/v1/ai/models`, used for that request only) and the add. This
 * module never logs it and never puts it in an error message or a refusal.
 */
import { getCsrf } from "../../session";

export type AiCapability = "tools" | "chat_only" | "failed" | "unprobed";
export type AiFormat = "openai_compatible" | "anthropic_messages";
export type AiSignin = "none" | "openrouter" | "chatgpt";

/** A saved ChatGPT account with no connection now: "Continue as" reuses its registration. */
export type AiChatgptAccount = { id: string; email: string | null };

export type AiProvider = {
  id: string;
  label: string;
  format: AiFormat;
  baseUrl: string | null;
  custom: boolean;
  credential: "required" | "optional";
  /** A browser sign-in the engine offers for this provider, besides a key. */
  signin: AiSignin;
  signinUnavailable?: string;
  /** ChatGPT sign-in only: saved accounts to continue as. */
  chatgptAccounts: AiChatgptAccount[];
};

/**
 * A ChatGPT sign-in's state (M38.23), from the engine's non-secret record:
 * never a token. `welcome` is true until "You're using your ChatGPT plan"
 * was shown once for this connection.
 */
export type AiChatgptState = {
  plan: "enabled" | "disabled";
  signedIn: boolean;
  welcome: boolean;
  account: string | null;
};

export type AiConnection = {
  id: string;
  preset: string;
  label: string;
  format: AiFormat;
  baseUrl: string;
  host: string;
  model: string;
  auth: string;
  capability: AiCapability;
  active: boolean;
  disclosure: string;
  /** Set only for a Sign in with ChatGPT connection. */
  chatgpt: AiChatgptState | null;
};

export type AiProbe = {
  error?: string;
  capability: AiCapability;
  message: string;
};

export type AiRefusal = { ok: false; code: string; message: string };
export type AiResult<T> = ({ ok: true } & T) | AiRefusal;

export type AiSigninState = "waiting" | "connected" | "failed" | "expired";

/** A sign-in's state. `failed` and `expired` carry the server's code and fixed message. */
export type AiSigninStatus = {
  state: AiSigninState;
  connectionId: string | null;
  /** ChatGPT only: whether the sign-in allowed ChatGPT plan use. */
  plan: "enabled" | "disabled" | null;
  code: string;
  message: string;
};

/** How OpenAI answered a ChatGPT sign-out or removal's revocation. */
export type AiRevocation = "confirmed" | "not_confirmed" | "none";

export type AiAddInput = {
  preset: string;
  model: string;
  credential?: string;
  baseUrl?: string;
};

/** One model a provider lists (M39.9). Display name and context window only when the provider gives them. */
export type AiModelInfo = {
  id: string;
  displayName: string | null;
  contextWindow: number | null;
};

/**
 * A provider's model list. `listed: false` means there is no list to show
 * (`reason` says why), so the person types a model ID instead.
 */
export type AiModelListing = {
  models: AiModelInfo[];
  listed: boolean;
  reason: string | null;
};

/** A model listing for a connection being set up: nothing is stored. */
export type AiModelDraft = {
  preset: string;
  apiKey?: string;
  baseUrl?: string;
};

/** The brain guide (M39.10): provider tiers and plain-words notes on model types. */
export type AiGuideTier = {
  id: string;
  label: string;
  reason: string;
  providers: string[];
};

export type AiGuideVariant = {
  id: string;
  label: string;
  patterns: string[];
  strengths: string;
  tradeoffs: string;
  speed: string;
  cost: string;
};

export type AiGuideCriterion = { id: string; label: string; text: string };

export type AiBrainGuide = {
  criteria: AiGuideCriterion[];
  tiers: AiGuideTier[];
  /** Preset id → its one line. */
  oneLiners: Record<string, string>;
  /** In the guide's order; the last one is the default class. */
  variants: AiGuideVariant[];
};

const JSON_HEADERS = { "Content-Type": "application/json" };
const GENERIC_MESSAGE = "Krellbot could not complete that request.";

function str(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asCapability(value: unknown): AiCapability {
  return value === "tools" || value === "chat_only" || value === "failed"
    ? value
    : "unprobed";
}

function asFormat(value: unknown): AiFormat {
  return value === "anthropic_messages" ? value : "openai_compatible";
}

function asSignin(value: unknown): AiSignin {
  return value === "openrouter" || value === "chatgpt" ? value : "none";
}

function asSigninState(value: unknown): AiSigninState {
  return value === "waiting" || value === "connected" || value === "expired"
    ? value
    : "failed";
}

function toChatgpt(raw: unknown): AiChatgptState | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  return {
    plan: r.plan === "enabled" ? "enabled" : "disabled",
    signedIn: r.signed_in === true,
    welcome: r.welcome === true,
    account: typeof r.account === "string" ? r.account : null,
  };
}

function toAccounts(raw: unknown): AiChatgptAccount[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item) => (item ?? {}) as Record<string, unknown>)
    .filter((r) => typeof r.id === "string" && /^[0-9a-f]{16}$/.test(r.id))
    .map((r) => ({ id: String(r.id), email: typeof r.email === "string" ? r.email : null }));
}

function asPlan(value: unknown): "enabled" | "disabled" | null {
  return value === "enabled" || value === "disabled" ? value : null;
}

function asRevocation(value: unknown): AiRevocation {
  return value === "confirmed" || value === "not_confirmed" ? value : "none";
}

function toConnection(raw: unknown): AiConnection {
  const r = (raw ?? {}) as Record<string, unknown>;
  return {
    id: str(r.id),
    preset: str(r.preset),
    label: str(r.label),
    format: asFormat(r.format),
    baseUrl: str(r.base_url),
    host: str(r.host),
    model: str(r.model),
    auth: str(r.auth),
    capability: asCapability(r.capability),
    active: r.active === true,
    disclosure: str(r.disclosure),
    chatgpt: toChatgpt(r.chatgpt),
  };
}

function toProbe(raw: unknown): AiProbe {
  const r = (raw ?? {}) as Record<string, unknown>;
  return {
    capability: asCapability(r.capability),
    message: str(r.message),
    ...(typeof r.error === "string" ? { error: r.error } : {}),
  };
}

/** Parsed body, or a refusal built only from the server's code and detail. */
async function parse(response: Response): Promise<Record<string, unknown>> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  const record = (body && typeof body === "object" ? body : {}) as Record<
    string,
    unknown
  >;
  if (!response.ok || record.ok === false) {
    return {
      ok: false,
      code: str(record.code, `http_${response.status}`),
      message: str(record.detail, GENERIC_MESSAGE),
    };
  }
  return record;
}

function refusal(parsed: Record<string, unknown>): AiRefusal {
  return {
    ok: false,
    code: str(parsed.code, "unknown"),
    message: str(parsed.message, GENERIC_MESSAGE),
  };
}

function networkFailure(): AiRefusal {
  return {
    ok: false,
    code: "network_error",
    message: "Krellbot could not reach the local engine.",
  };
}

async function getJson(url: string): Promise<Record<string, unknown>> {
  const response = await fetch(url, { credentials: "include" });
  return parse(response);
}

async function send(
  method: "POST" | "PATCH" | "DELETE",
  url: string,
  body?: unknown,
): Promise<Record<string, unknown>> {
  const response = await fetch(url, {
    method,
    credentials: "include",
    headers: { ...JSON_HEADERS, "X-Krellbot-CSRF": getCsrf() },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  return parse(response);
}

export async function listProviders(): Promise<
  AiResult<{ providers: AiProvider[] }>
> {
  try {
    const parsed = await getJson("/api/v1/ai/providers");
    if (parsed.ok === false) return refusal(parsed);
    const rows = Array.isArray(parsed.providers) ? parsed.providers : [];
    return {
      ok: true,
      providers: rows.map((raw) => {
        const r = raw as Record<string, unknown>;
        return {
          id: str(r.id),
          label: str(r.label),
          format: asFormat(r.format),
          baseUrl: typeof r.base_url === "string" ? r.base_url : null,
          custom: r.custom === true,
          credential: r.credential === "optional" ? "optional" : "required",
          signin: asSignin(r.signin),
          ...(typeof r.signin_unavailable === "string" ? { signinUnavailable: r.signin_unavailable } : {}),
          chatgptAccounts: toAccounts(r.chatgpt_accounts),
        };
      }),
    };
  } catch {
    return networkFailure();
  }
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

function records(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value)
    ? value.filter((v): v is Record<string, unknown> => v !== null && typeof v === "object")
    : [];
}

function toGuide(raw: unknown): AiBrainGuide | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const tiers = records(r.tiers)
    .map((t) => ({ id: str(t.id), label: str(t.label), reason: str(t.reason), providers: strings(t.providers) }))
    .filter((t) => t.id && t.label);
  const variants = records(r.variants)
    .map((v) => ({
      id: str(v.id),
      label: str(v.label),
      patterns: strings(v.patterns),
      strengths: str(v.strengths),
      tradeoffs: str(v.tradeoffs),
      speed: str(v.speed),
      cost: str(v.cost),
    }))
    .filter((v) => v.id && v.label);
  if (tiers.length === 0 || variants.length === 0) return null;
  const oneLiners: Record<string, string> = {};
  const providers = r.providers && typeof r.providers === "object" ? (r.providers as Record<string, unknown>) : {};
  for (const [id, entry] of Object.entries(providers)) {
    const line = entry && typeof entry === "object" ? str((entry as Record<string, unknown>).one_liner) : "";
    if (line) oneLiners[id] = line;
  }
  const criteria = records(r.criteria)
    .map((c) => ({ id: str(c.id), label: str(c.label), text: str(c.text) }))
    .filter((c) => c.id && c.label);
  return { criteria, tiers, oneLiners, variants };
}

/** The brain guide the engine ships (`GET /api/v1/ai/brain-guide`). */
export async function getBrainGuide(): Promise<AiResult<{ guide: AiBrainGuide }>> {
  try {
    const parsed = await getJson("/api/v1/ai/brain-guide");
    if (parsed.ok === false) return refusal(parsed);
    const guide = toGuide(parsed.guide);
    return guide ? { ok: true, guide } : { ok: false, code: "ai_guide_unreadable", message: GENERIC_MESSAGE };
  } catch {
    return networkFailure();
  }
}

function toModel(raw: Record<string, unknown>): AiModelInfo | null {
  const id = str(raw.id).trim();
  if (!id) return null;
  const name = typeof raw.display_name === "string" && raw.display_name.trim() ? raw.display_name.trim() : null;
  const context =
    typeof raw.context_window === "number" && Number.isInteger(raw.context_window) && raw.context_window > 0
      ? raw.context_window
      : null;
  return { id, displayName: name, contextWindow: context };
}

/**
 * List a provider's models for a connection being set up (M39.9's draft form):
 * the key, if any, is used by the engine for this one request and never stored.
 */
export async function listDraftModels(draft: AiModelDraft): Promise<AiResult<AiModelListing>> {
  const body: Record<string, string> = { preset: draft.preset };
  if (draft.apiKey) body.api_key = draft.apiKey;
  if (draft.baseUrl) body.base_url = draft.baseUrl;
  try {
    const parsed = await send("POST", "/api/v1/ai/models", body);
    if (parsed.ok === false) return refusal(parsed);
    const seen = new Set<string>();
    const models: AiModelInfo[] = [];
    for (const row of records(parsed.models)) {
      const model = toModel(row);
      if (model && !seen.has(model.id)) {
        seen.add(model.id);
        models.push(model);
      }
    }
    const listed = parsed.listed === true;
    return { ok: true, models, listed, reason: listed ? null : str(parsed.reason, "no_model_list") };
  } catch {
    return networkFailure();
  }
}

export async function listConnections(): Promise<
  AiResult<{ connections: AiConnection[]; active: string | null }>
> {
  try {
    const parsed = await getJson("/api/v1/ai/connections");
    if (parsed.ok === false) return refusal(parsed);
    const rows = Array.isArray(parsed.connections) ? parsed.connections : [];
    return {
      ok: true,
      connections: rows.map(toConnection),
      active: typeof parsed.active === "string" ? parsed.active : null,
    };
  } catch {
    return networkFailure();
  }
}

/** Adds and probes. Does not activate. */
export async function addConnection(
  input: AiAddInput,
): Promise<AiResult<{ connection: AiConnection; probe: AiProbe }>> {
  const body: Record<string, string> = {
    preset: input.preset,
    model: input.model,
  };
  if (input.credential) body.credential = input.credential;
  if (input.baseUrl) body.base_url = input.baseUrl;
  try {
    const parsed = await send("POST", "/api/v1/ai/connections", body);
    if (parsed.ok === false) return refusal(parsed);
    return {
      ok: true,
      connection: toConnection(parsed.connection),
      probe: toProbe(parsed.probe),
    };
  } catch {
    return networkFailure();
  }
}

/**
 * Changes a connection's model and tests it (M42.2). Only the model id is
 * sent, and the key or sign-in never comes back. The engine tests the new
 * model with the stored credential, as every test does: a ChatGPT sign-in
 * near expiry is renewed first, and one that has ended is refused with
 * `ai_chatgpt_signin_required`, the new model kept `unprobed`. The new
 * model is kept even when the test fails: `connection.capability` is then
 * `failed`, so a caller can try the next model.
 */
export async function changeConnectionModel(
  id: string,
  model: string,
): Promise<AiResult<{ connection: AiConnection; probe: AiProbe }>> {
  try {
    const parsed = await send(
      "PATCH",
      `/api/v1/ai/connections/${encodeURIComponent(id)}`,
      { model },
    );
    if (parsed.ok === false) return refusal(parsed);
    return {
      ok: true,
      connection: toConnection(parsed.connection),
      probe: toProbe(parsed.probe),
    };
  } catch {
    return networkFailure();
  }
}

/**
 * Removes a connection. A ChatGPT sign-in is revoked at OpenAI first;
 * `detail` explains a revocation OpenAI did not confirm.
 */
export async function removeConnection(
  id: string,
): Promise<AiResult<{ revocation: AiRevocation; detail: string }>> {
  try {
    const parsed = await send(
      "DELETE",
      `/api/v1/ai/connections/${encodeURIComponent(id)}`,
    );
    if (parsed.ok === false) return refusal(parsed);
    return {
      ok: true,
      revocation: asRevocation(parsed.revocation),
      detail: str(parsed.detail),
    };
  } catch {
    return networkFailure();
  }
}

/**
 * Best effort, while the page goes away: the same delete route, sent with
 * `keepalive` so the request can outlive the page. Nothing waits for an answer.
 */
export function removeConnectionOnLeave(id: string): void {
  deleteOnLeave(`/api/v1/ai/connections/${encodeURIComponent(id)}`);
}

/** Best effort, while the page goes away: cancel a sign-in still waiting (the cancel route, `keepalive`). */
export function cancelSigninOnLeave(flowId: string): void {
  deleteOnLeave(`/api/v1/ai/signin/${encodeURIComponent(flowId)}`);
}

function deleteOnLeave(url: string): void {
  try {
    void fetch(url, {
      method: "DELETE",
      credentials: "include",
      keepalive: true,
      headers: { ...JSON_HEADERS, "X-Krellbot-CSRF": getCsrf() },
    }).catch(() => undefined);
  } catch {
    // The page is going away; there is nothing left to tell.
  }
}

/** Sign a ChatGPT connection out: the engine revokes it at OpenAI and clears its tokens. */
export async function signOutConnection(
  id: string,
): Promise<AiResult<{ revocation: AiRevocation; detail: string }>> {
  try {
    const parsed = await send(
      "POST",
      `/api/v1/ai/connections/${encodeURIComponent(id)}/signout`,
    );
    if (parsed.ok === false) return refusal(parsed);
    return {
      ok: true,
      revocation: asRevocation(parsed.revocation),
      detail: str(parsed.detail),
    };
  } catch {
    return networkFailure();
  }
}

/** Record in the engine that this connection's ChatGPT plan welcome was shown. */
export async function markChatgptWelcome(id: string): Promise<AiResult<unknown>> {
  try {
    const parsed = await send(
      "POST",
      `/api/v1/ai/connections/${encodeURIComponent(id)}/welcome`,
    );
    return parsed.ok === false ? refusal(parsed) : { ok: true };
  } catch {
    return networkFailure();
  }
}

export async function activateConnection(
  id: string,
): Promise<AiResult<{ connection: AiConnection }>> {
  try {
    const parsed = await send(
      "POST",
      `/api/v1/ai/connections/${encodeURIComponent(id)}/activate`,
    );
    if (parsed.ok === false) return refusal(parsed);
    return { ok: true, connection: toConnection(parsed.connection) };
  } catch {
    return networkFailure();
  }
}

export async function probeConnection(
  id: string,
): Promise<AiResult<{ connection: AiConnection; probe: AiProbe }>> {
  try {
    const parsed = await send(
      "POST",
      `/api/v1/ai/connections/${encodeURIComponent(id)}/probe`,
    );
    if (parsed.ok === false) return refusal(parsed);
    return {
      ok: true,
      connection: toConnection(parsed.connection),
      probe: toProbe(parsed.probe),
    };
  } catch {
    return networkFailure();
  }
}

/**
 * Start Sign in with OpenRouter. The engine opens a one-shot listener on
 * 127.0.0.1 and returns the OpenRouter page to open; the key it receives
 * goes straight to the keychain and never reaches the browser.
 */
export async function startOpenRouterSignin(
  model: string,
): Promise<AiResult<{ flowId: string; authorizeUrl: string }>> {
  try {
    const parsed = await send("POST", "/api/v1/ai/signin/openrouter", { model });
    if (parsed.ok === false) return refusal(parsed);
    return {
      ok: true,
      flowId: str(parsed.flow_id),
      authorizeUrl: str(parsed.authorize_url),
    };
  } catch {
    return networkFailure();
  }
}

/**
 * Start Continue with ChatGPT (M38.23): a new sign-in with `model`, or a
 * sign-in again for an existing ChatGPT connection. The engine returns its
 * own loopback launch address, which redirects to OpenAI; every token goes
 * straight to the keychain and never reaches the browser.
 */
export async function startChatgptSignin(
  input: { model: string; account?: string; retry?: boolean } | { connectionId: string },
): Promise<AiResult<{ flowId: string; authorizeUrl: string }>> {
  let body: Record<string, unknown>;
  if ("connectionId" in input) {
    body = { connection_id: input.connectionId };
  } else {
    body = { model: input.model };
    if (input.account) body.account = input.account;
    // Try again after OpenAI refused a first registration's code: reuse that registration.
    if (input.retry) body.retry = true;
  }
  try {
    const parsed = await send("POST", "/api/v1/ai/signin/chatgpt", body);
    if (parsed.ok === false) return refusal(parsed);
    return {
      ok: true,
      flowId: str(parsed.flow_id),
      authorizeUrl: str(parsed.authorize_url),
    };
  } catch {
    return networkFailure();
  }
}

export async function getSigninStatus(
  flowId: string,
): Promise<AiResult<{ status: AiSigninStatus }>> {
  try {
    const parsed = await getJson(
      `/api/v1/ai/signin/${encodeURIComponent(flowId)}`,
    );
    if (parsed.ok === false) return refusal(parsed);
    return { ok: true, status: toSigninStatus(parsed) };
  } catch {
    return networkFailure();
  }
}

/**
 * Cancel a sign-in still waiting for OpenRouter, so it can never add a
 * connection later. One whose callback already arrived is left to finish:
 * `cancelled` is false and `status` says where it is.
 */
export async function cancelSignin(
  flowId: string,
): Promise<AiResult<{ cancelled: boolean; status: AiSigninStatus }>> {
  try {
    const parsed = await send(
      "DELETE",
      `/api/v1/ai/signin/${encodeURIComponent(flowId)}`,
    );
    if (parsed.ok === false) return refusal(parsed);
    return {
      ok: true,
      cancelled: parsed.cancelled === true,
      status: toSigninStatus(parsed),
    };
  } catch {
    return networkFailure();
  }
}

function toSigninStatus(parsed: Record<string, unknown>): AiSigninStatus {
  return {
    state: asSigninState(parsed.state),
    connectionId:
      typeof parsed.connection_id === "string" ? parsed.connection_id : null,
    plan: asPlan(parsed.plan),
    code: str(parsed.code),
    message: str(parsed.detail, GENERIC_MESSAGE),
  };
}

export type FreeChoice = { id: string; providers: string[] };

/** Only the engine's free-model catalog supplies eligible candidates. */
export async function listFreeChoices(): Promise<AiResult<{ models: FreeChoice[] }>> {
  try {
    const parsed = await getJson("/api/v1/ai/openrouter/free-models");
    if (parsed.ok === false) return refusal(parsed);
    const models = records(parsed.models).slice(0, 3).map((row) => ({
      id: str(row.id),
      providers: strings(row.providers).filter((name) => name.trim()),
    }));
    return { ok: true, models };
  } catch {
    return networkFailure();
  }
}
