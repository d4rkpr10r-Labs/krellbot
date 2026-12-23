/**
 * Client for Krell's loopback routes under `/api/v1/krell/` (M38.15).
 *
 * The streaming routes are POSTs behind the engine's state-change gate
 * (session cookie, `X-Krellbot-CSRF`, loopback origin) and answer with
 * server-sent events; every stream ends with `done`. A refusal before the
 * stream starts (gate, bad body) arrives as JSON and is turned into one
 * `error` event plus `done`, so callers handle a single event shape.
 *
 * A confirm card's ticket id travels only in the confirm request body.
 * This module never logs an event or puts one in an error message.
 */
import { whenSessionReady } from "../../api/sessionReady";
import { getCsrf } from "../../session";

export type KrellMode = "standard" | "advanced";
export type KrellDecision = "confirm" | "decline";

/** The opening's quick replies (the engine's `QUICK_REPLIES`), keyed by the mode each sends. */
export const MODE_REPLIES: Readonly<Record<KrellMode, string>> = { standard: "Standard", advanced: "Advanced" };

/** The active model as the conversation route reports it (no secrets). */
export type KrellConnection = {
  id: string;
  label: string;
  host: string;
  model: string;
  capability: string;
  /** "chatgpt" when Krell's requests use the person's ChatGPT plan (M38.23). */
  plan?: "chatgpt" | null;
};

export type KrellToolResult = Record<string, unknown>;

/** Krell's token budget, as the conversation payload and `budget` events report it. */
export type KrellBudget = {
  conversation_used: number;
  conversation_limit: number;
  month_used: number;
  month_limit: number;
  exhausted: boolean;
};

export type KrellEvent =
  | { type: "notice"; kind: string; [field: string]: unknown }
  | { type: "opening"; text: string; question: string; quick_replies: string[] }
  | { type: "budget"; [field: string]: unknown }
  | { type: "text_delta"; text: string }
  | { type: "message_done"; text: string }
  /**
   * One provider call's usage (M39.8). `reported` false: the provider did not
   * report it, so the counts are null, never zero. `context_window`: the
   * model's window from the provider's model list, or null when unknown.
   */
  | {
      type: "usage";
      reported: boolean;
      input_tokens: number | null;
      output_tokens: number | null;
      context_window: number | null;
    }
  | { type: "tool_start"; id: string; name: string; arguments: unknown }
  | { type: "tool_result"; id: string; name: string; result: KrellToolResult }
  | { type: "highlight"; test_id: string }
  /** `strategy_risk`: a paper-arm card's display-only risk (M39.26), beside the ticket; `null` when unreadable. */
  | { type: "confirm_request"; id: string; confirm: Record<string, unknown>; strategy_risk?: unknown }
  /** The suggested replies of the Krell message just done (M39.7): model text the engine cleaned. */
  | { type: "quick_replies"; quick_replies: unknown }
  /** `provider`: a provider error's status, code, param and request id (M38.23); never its body. */
  | { type: "error"; code: string; message: string; provider?: Record<string, unknown> }
  | { type: "done" };

/** One stored conversation row: `role` is user, assistant, tool or notice. */
export type KrellStoredMessage = {
  id: number;
  role: string;
  payload: Record<string, unknown>;
};

export type KrellConversationBody = {
  messages: KrellStoredMessage[];
  connection: KrellConnection | null;
  budget: KrellBudget | null;
  /** The stored mode; null until the person (or Krell, with `set_profile`) chooses one. */
  mode: KrellMode | null;
  /** The context ring's numbers after a reload (M39.8): the engine's `context`, or null to hide the ring. */
  context: KrellContext | null;
};

export type KrellRefusal = { ok: false; code: string; message: string };
export type KrellResult<T> = ({ ok: true } & T) | KrellRefusal;

export type KrellEventHandler = (event: KrellEvent) => void;

export type KrellClient = {
  conversation(): Promise<KrellResult<KrellConversationBody>>;
  clear(): Promise<KrellResult<object>>;
  start(onEvent: KrellEventHandler): Promise<void>;
  send(text: string, onEvent: KrellEventHandler): Promise<void>;
  confirm(ticketId: string, decision: KrellDecision, onEvent: KrellEventHandler): Promise<void>;
  setMode(mode: KrellMode, onEvent: KrellEventHandler): Promise<void>;
};

const BASE = "/api/v1/krell";
const GENERIC_MESSAGE = "Krellbot could not complete that request.";
const NETWORK_MESSAGE = "Krellbot could not reach the local engine.";
const CUT_MESSAGE = "The local engine stopped answering before Krell finished.";

function str(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function dispatchFrame(frame: string, onEvent: KrellEventHandler): void {
  const data = frame
    .split(/\r?\n/)
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(5).replace(/^ /, ""))
    .join("\n");
  if (!data) return;
  let payload: unknown;
  try {
    payload = JSON.parse(data);
  } catch {
    return; // A malformed frame is skipped, never echoed.
  }
  if (isRecord(payload) && typeof payload.type === "string") {
    onEvent(payload as KrellEvent);
  }
}

const FRAME_END = /\r?\n\r?\n/;

/** Read a `text/event-stream` body frame by frame, calling `onEvent` per event. */
export async function readSse(response: Response, onEvent: KrellEventHandler): Promise<void> {
  if (!response.body) {
    for (const frame of (await response.text()).split(FRAME_END)) dispatchFrame(frame, onEvent);
    return;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
    let match = FRAME_END.exec(buffer);
    while (match) {
      dispatchFrame(buffer.slice(0, match.index), onEvent);
      buffer = buffer.slice(match.index + match[0].length);
      match = FRAME_END.exec(buffer);
    }
    if (done) break;
  }
  dispatchFrame(buffer, onEvent);
}

/** A refusal built only from the server's code and detail. */
async function refusalOf(response: Response): Promise<KrellRefusal> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  const record = isRecord(body) ? body : {};
  return {
    ok: false,
    code: str(record.code, `http_${response.status}`),
    message: str(record.detail, GENERIC_MESSAGE),
  };
}

function csrfHeaders(): Record<string, string> {
  return { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() };
}

async function stream(path: string, body: unknown, onEvent: KrellEventHandler): Promise<void> {
  let finished = false;
  const emit: KrellEventHandler = (event) => {
    if (finished) return;
    if (event.type === "done") finished = true;
    onEvent(event);
  };
  const fail = (code: string, message: string): void => {
    emit({ type: "error", code, message });
    emit({ type: "done" });
  };
  let response: Response;
  try {
    response = await fetch(`${BASE}/${path}`, {
      method: "POST",
      credentials: "include",
      headers: { ...csrfHeaders(), Accept: "text/event-stream" },
      body: JSON.stringify(body),
    });
  } catch {
    fail("network_error", NETWORK_MESSAGE);
    return;
  }
  const type = response.headers.get("Content-Type") ?? "";
  if (!response.ok || !type.startsWith("text/event-stream")) {
    const refusal = await refusalOf(response);
    fail(refusal.code, refusal.message);
    return;
  }
  try {
    await readSse(response, emit);
  } catch {
    // The connection dropped mid-stream; fall through to the cut notice.
  }
  if (!finished) fail("stream_interrupted", CUT_MESSAGE);
}

function toConnection(raw: unknown): KrellConnection | null {
  if (!isRecord(raw)) return null;
  return {
    id: str(raw.id),
    label: str(raw.label),
    host: str(raw.host),
    model: str(raw.model),
    capability: str(raw.capability),
    plan: raw.plan === "chatgpt" ? "chatgpt" : null,
  };
}

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

/** The budget from a conversation payload or a `budget` event; null unless every count is there. */
export function toBudget(raw: unknown): KrellBudget | null {
  if (!isRecord(raw)) return null;
  const conversationUsed = count(raw.conversation_used);
  const conversationLimit = count(raw.conversation_limit);
  const monthUsed = count(raw.month_used);
  const monthLimit = count(raw.month_limit);
  if (conversationUsed === null || conversationLimit === null || monthUsed === null || monthLimit === null) {
    return null;
  }
  return {
    conversation_used: conversationUsed,
    conversation_limit: conversationLimit,
    month_used: monthUsed,
    month_limit: monthLimit,
    exhausted: raw.exhausted === true,
  };
}

/** How full the model's context was on the last reported request: its input tokens and the model's window. */
export type KrellContext = { inputTokens: number; contextWindow: number };

function wholeCount(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

/**
 * The context ring's numbers from a `usage` event: null unless the provider
 * reported the call and the engine knows the model's window. Nothing is
 * estimated, so an unreported call, or an unknown window, hides the ring.
 */
export function toContext(raw: unknown): KrellContext | null {
  if (!isRecord(raw) || raw.reported !== true) return null;
  return reloadedContext(raw);
}

/**
 * The context ring's numbers from the conversation read's `context`
 * (`{input_tokens, context_window}`, or null): the engine sends it only for a
 * last request the provider reported, on the active model, with a known window.
 */
export function reloadedContext(raw: unknown): KrellContext | null {
  if (!isRecord(raw)) return null;
  const inputTokens = wholeCount(raw.input_tokens);
  const contextWindow = wholeCount(raw.context_window);
  if (inputTokens === null || contextWindow === null || contextWindow === 0) return null;
  return { inputTokens, contextWindow };
}

/** At most this many suggested replies show (the engine's `MAX_SUGGESTED_REPLIES`). */
export const MAX_SUGGESTED_REPLIES = 3;
/** The longest suggested reply shown (the engine's `MAX_SUGGESTED_REPLY_CHARS`). */
export const MAX_SUGGESTED_REPLY_CHARS = 60;

/** The engine's Keep going reply (its `KEEP_GOING`), offered after Krell's summary at the tool budget. */
export const KEEP_GOING = "Keep going";

/**
 * What pressing a suggested reply does, as the engine stored it: `fill` puts
 * it in the composer (every reply Krell wrote), `send` sends it as a message
 * (only the engine's own Keep going).
 */
export type KrellSuggestionAction = "fill" | "send";
export type KrellSuggestion = { text: string; action: KrellSuggestionAction };

/**
 * Suggested replies from a `quick_replies` event (`live`) or a stored Krell
 * message: each `{text, action}`. The engine has cleaned them; this keeps
 * only short, distinct, non-empty text, at most three, so nothing else can
 * reach a chip.
 *
 * A plain string fills. The one exception is live: the engine's Keep going
 * event keeps M39.3's shape, a lone plain "Keep going", and sends. Stored,
 * the engine's Keep going is `{text, action: "send"}`, so a stored plain
 * string (only ever written before actions were stored, by Krell too) always
 * fills.
 */
export function toSuggestions(raw: unknown, { live = false }: { live?: boolean } = {}): KrellSuggestion[] {
  if (!Array.isArray(raw)) return [];
  if (live && raw.length === 1 && raw[0] === KEEP_GOING) return [{ text: KEEP_GOING, action: "send" }];
  const kept: KrellSuggestion[] = [];
  for (const value of raw) {
    const entry: Record<string, unknown> | null =
      typeof value === "string" ? { text: value } : isRecord(value) ? value : null;
    if (!entry || typeof entry.text !== "string") continue;
    const text = entry.text.trim();
    // Characters as the engine counts them (code points), so an emoji is one.
    if (!text || [...text].length > MAX_SUGGESTED_REPLY_CHARS || kept.some((s) => s.text === text)) continue;
    kept.push({ text, action: entry.action === "send" ? "send" : "fill" });
    if (kept.length === MAX_SUGGESTED_REPLIES) break;
  }
  return kept;
}

/** A mode the engine sent: standard or advanced, else null. */
export function toMode(value: unknown): KrellMode | null {
  return value === "standard" || value === "advanced" ? value : null;
}

function toStored(raw: unknown): KrellStoredMessage | null {
  if (!isRecord(raw) || typeof raw.role !== "string" || !isRecord(raw.payload)) return null;
  return { id: typeof raw.id === "number" ? raw.id : 0, role: raw.role, payload: raw.payload };
}

export function createKrellClient(): KrellClient {
  return {
    async conversation() {
      const controller = new AbortController();
      let deadline: ReturnType<typeof setTimeout> | undefined;
      try {
        // A deep link mounts Krell before the page's session is up: the first read waits for it.
        await whenSessionReady();
        // Bound the loopback read, including its body, separately from session startup.
        // A stalled read must release the loading state so the person can retry.
        deadline = setTimeout(() => controller.abort(), 10_000);
        const response = await fetch(`${BASE}/conversation`, {
          credentials: "include",
          signal: controller.signal,
        });
        if (!response.ok) return await refusalOf(response);
        const body: unknown = await response.json();
        const record = isRecord(body) ? body : {};
        if (record.ok === false) return await refusalOf(response);
        const rows = Array.isArray(record.messages) ? record.messages : [];
        return {
          ok: true,
          messages: rows.map(toStored).filter((m): m is KrellStoredMessage => m !== null),
          connection: toConnection(record.connection),
          budget: toBudget(record.budget),
          mode: toMode(isRecord(record.profile) ? record.profile.mode : null),
          context: reloadedContext(record.context),
        };
      } catch {
        return { ok: false, code: "network_error", message: NETWORK_MESSAGE };
      } finally {
        clearTimeout(deadline);
      }
    },
    async clear() {
      try {
        const response = await fetch(`${BASE}/conversation`, {
          method: "DELETE",
          credentials: "include",
          headers: csrfHeaders(),
        });
        return response.ok ? { ok: true } : refusalOf(response);
      } catch {
        return { ok: false, code: "network_error", message: NETWORK_MESSAGE };
      }
    },
    start: (onEvent) => stream("start", {}, onEvent),
    send: (text, onEvent) => stream("messages", { text }, onEvent),
    confirm: (ticketId, decision, onEvent) =>
      stream("confirm", { ticket_id: ticketId, decision }, onEvent),
    setMode: (mode, onEvent) => stream("profile", { mode }, onEvent),
  };
}
