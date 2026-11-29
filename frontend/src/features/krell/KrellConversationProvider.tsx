/**
 * One shared Krell conversation for the Krell tab and the side panel
 * (M38.16).
 *
 * The provider sits at the shell root and reads nothing until a Krell
 * `surface` (the tab or the panel) is first shown, so the rest of
 * Krellbot makes no Krell requests. It loads the stored thread, asks
 * the engine for the disclosure and opening when they are missing, and
 * turns streamed events into display items.
 *
 * Confirm ticket ids never enter the display items: each one is kept in
 * a private map keyed by its tool call id, and `confirm(callId, …)` sends
 * it only in the confirm request body. Nothing here logs an event.
 *
 * M38.17: decisions (and an `agent_confirm_unknown` answer to a press)
 * carry their card's call id, so each confirm card can show what the engine
 * decided; the token budget and Krell's highlights are kept here too.
 *
 * M38.18: the stored mode is kept here as the engine reports it: from the
 * conversation read, a mode press whose stream ended with no error (after an
 * error, a re-read), or a `set_profile` result that ran. Krell's words alone
 * never change it.
 *
 * M38.23: an error item carries the provider's request id when the engine
 * kept one, live or from the stored notice, so it survives a reload. After a
 * ChatGPT usage limit, Krell stays paused until the person chooses Try again:
 * `resumedLimit` is the key of the usage-limit error they resumed from.
 *
 * M39.7: `suggestions` are the latest Krell message's suggested replies, as
 * the engine stored them on that message (`quick_replies`) or sent them live
 * after it (a `quick_replies` event), each with the action the engine gave it
 * (fill, or send for its own Keep going). Anything that follows her message,
 * other than its own tool calls, takes them away: the person's message, a
 * decision, an error, or a newer message of hers. Krell's own
 * `suggest_replies` call is not shown as a step; it changes nothing.
 *
 * M39.8: `context` is the context ring's numbers: the input tokens the
 * provider reported for the last request and the model's window, both as the
 * engine sent them, from the latest `usage` event or, on a read, the
 * conversation's `context`. An unreported request, or an unknown window,
 * clears it, and so does a clear. A read takes the engine's answer as it is:
 * the engine sends none unless the last request was reported on the active
 * model and it knows the window, so the ring is never stale.
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  type JSX,
  type ReactNode,
} from "react";
import {
  MODE_REPLIES,
  createKrellClient,
  toBudget,
  toContext,
  toMode,
  toSuggestions,
  type KrellBudget,
  type KrellClient,
  type KrellConnection,
  type KrellContext,
  type KrellDecision,
  type KrellEvent,
  type KrellEventHandler,
  type KrellMode,
  type KrellStoredMessage,
  type KrellSuggestion,
  type KrellToolResult,
} from "./client";
import { useKrellHighlight } from "./useKrellHighlight";

export type KrellItem =
  /** `sending`: shown at once, not yet answered by the engine. */
  | { key: string; kind: "user"; text: string; sending?: boolean }
  | { key: string; kind: "krell"; text: string; question?: string; streaming: boolean }
  | { key: string; kind: "notice"; text: string }
  /** `callId`: the confirm card whose press this error answered. `requestId`: the provider's, when kept. */
  | { key: string; kind: "error"; code: string; text: string; callId?: string; requestId?: string }
  /** `ended`: the stream that started the call has ended (with no result, it may or may not have run). */
  | {
      key: string;
      kind: "tool";
      callId: string;
      name: string;
      result: KrellToolResult | null;
      ended?: boolean;
      /** The market the call asked for (only its pair and timeframe), so a refusal can name it. */
      asked?: CallMarket;
    }
  | { key: string; kind: "confirm"; callId: string; tool: string; confirm: Record<string, unknown> }
  /** `callId`: the confirm card decided on ("" when it cannot be told). `ended`: its stream has ended. */
  | { key: string; kind: "decision"; callId: string; decision: KrellDecision; tool: string; ended?: boolean };

export type KrellStatus = "idle" | "loading" | "ready" | "failed";

export type KrellContextValue = {
  messages: KrellItem[];
  /** A Krell stream (or a clear) is running; one at a time. */
  pending: boolean;
  /** The active model when Krell can use it (`tools` or `chat_only`), else null. */
  connection: KrellConnection | null;
  /** Krell's token budget, once the engine has reported it. */
  budget: KrellBudget | null;
  /** The last reported request's input tokens and the model's window, for the context ring; else null. */
  context: KrellContext | null;
  /** The stored mode; null until one is chosen (the quick replies show until then). */
  mode: KrellMode | null;
  /** The latest Krell message's suggested replies; empty once anything follows it. */
  suggestions: KrellSuggestion[];
  status: KrellStatus;
  loadError: string | null;
  /** The composer's text, shared by the tab and the panel. */
  draft: string;
  setDraft(text: string): void;
  send(text: string): void;
  confirm(callId: string, decision: KrellDecision): void;
  setMode(mode: KrellMode): void;
  clear(): void;
  /** Read the conversation again, e.g. after a model was connected. */
  reload(): void;
  /** The usage-limit error the person resumed from with Try again; null until then. */
  resumedLimit: string | null;
  /** Try again after a ChatGPT usage limit: end the pause that error started. */
  resumeAfterLimit(key: string): void;
};

const CODE_NO_MODEL = "krell_no_model";
/** Krell's own tool for suggested replies (the engine's `TOOL_SUGGEST_REPLIES`): never shown as a step. */
const TOOL_SUGGEST_REPLIES = "suggest_replies";
const CODE_BUSY = "krell_busy";
const CODE_CONFIRM_UNKNOWN = "agent_confirm_unknown";
const MESSAGE_BUSY = "Krell is already answering. Wait for that answer to finish.";
const MESSAGE_CONFIRM_UNKNOWN = "That card is no longer active, so nothing was sent.";
const TICKET_KEYS = new Set(["ticket_id", "confirm_ticket"]);

function str(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** The provider's request id from an error's `provider` diagnostics, if it is a plain short string. */
function requestIdOf(provider: unknown): string | undefined {
  const id = isRecord(provider) ? provider.request_id : undefined;
  return typeof id === "string" && id.length > 0 && id.length <= 200 && /^[\x21-\x7e]+$/.test(id) ? id : undefined;
}

/** A copy without any `ticket_id` or `confirm_ticket` key, at any depth. */
function withoutTickets<T>(value: T): T {
  if (Array.isArray(value)) return value.map(withoutTickets) as T;
  if (isRecord(value)) {
    return Object.fromEntries(
      Object.entries(value)
        .filter(([key]) => !TICKET_KEYS.has(key))
        .map(([key, item]) => [key, withoutTickets(item)]),
    ) as T;
  }
  return value;
}

function usable(conn: KrellConnection | null): KrellConnection | null {
  return conn && (conn.capability === "tools" || conn.capability === "chat_only") ? conn : null;
}

function asDecision(value: unknown): KrellDecision {
  return value === "confirm" ? "confirm" : "decline";
}

function confirmOf(result: unknown): Record<string, unknown> | null {
  if (!isRecord(result) || result.effect !== "needs_confirm") return null;
  return isRecord(result.confirm) ? result.confirm : null;
}

/**
 * What a confirm card shows: the engine's confirm request without its
 * ticket, plus the display-only `strategy_risk` the engine sends beside it
 * for a paper arm (M39.26), from the stored result or the live event alike.
 */
function cardRequest(confirm: Record<string, unknown>, source: Record<string, unknown>): Record<string, unknown> {
  const request = withoutTickets(confirm);
  return "strategy_risk" in source ? { ...request, strategy_risk: withoutTickets(source.strategy_risk) } : request;
}

/** The pair and timeframe a call sent, as text; nothing else of its arguments is kept. */
export type CallMarket = { pair?: string; timeframe?: string };

function askedOf(args: unknown): CallMarket | undefined {
  if (!isRecord(args)) return undefined;
  const asked: CallMarket = {};
  if (typeof args.pair === "string" && args.pair) asked.pair = args.pair;
  if (typeof args.timeframe === "string" && args.timeframe) asked.timeframe = args.timeframe;
  return asked.pair || asked.timeframe ? asked : undefined;
}

function toolItems(key: string, callId: string, name: string, result: unknown, args?: unknown): KrellItem[] {
  const asked = askedOf(args);
  const items: KrellItem[] = [
    {
      key,
      kind: "tool",
      callId,
      name,
      result: isRecord(result) ? withoutTickets(result) : null,
      ...(asked ? { asked } : {}),
    },
  ];
  const confirm = confirmOf(result);
  if (confirm && isRecord(result)) {
    items.push({
      key: `${key}-confirm`,
      kind: "confirm",
      callId,
      tool: str(confirm.tool, name),
      confirm: cardRequest(confirm, result),
    });
  }
  return items;
}

/** The stored thread as display items (what a reload shows). */
function itemsFromHistory(messages: KrellStoredMessage[]): KrellItem[] {
  const items: KrellItem[] = [];
  // Not now is stored with its ticket but no call id: find its card by ticket here.
  const cardOf = new Map(Array.from(ticketsFromHistory(messages), ([callId, ticket]) => [ticket, callId]));
  const argsOf = new Map<string, unknown>();
  for (const message of messages) {
    const calls = message.role === "assistant" ? message.payload.tool_calls : undefined;
    for (const call of Array.isArray(calls) ? calls : []) {
      if (isRecord(call)) argsOf.set(str(call.id), call.arguments);
    }
  }
  for (const message of messages) {
    const p = message.payload;
    const key = `h${message.id}`;
    if (message.role === "user") {
      items.push({ key, kind: "user", text: str(p.text) });
    } else if (message.role === "assistant") {
      const text = str(p.text);
      if (text) items.push({ key, kind: "krell", text, streaming: false });
    } else if (message.role === "tool") {
      if (isSuggestionAnswer(p)) continue;
      items.push(...toolItems(key, str(p.tool_call_id), str(p.name), p.result, argsOf.get(str(p.tool_call_id))));
    } else if (message.role === "notice") {
      if (p.kind === "opening") {
        items.push({ key, kind: "krell", text: str(p.text), question: str(p.question), streaming: false });
      } else if (p.kind === "disclosure") {
        items.push({ key, kind: "notice", text: str(p.text) });
      } else if (p.kind === "error") {
        const requestId = requestIdOf(p.provider);
        items.push({ key, kind: "error", code: str(p.code), text: str(p.message), ...(requestId ? { requestId } : {}) });
      } else if (p.kind === "confirm_decision") {
        const tool = str(p.tool);
        const callId = str(p.call_id) || cardOf.get(str(p.ticket_id)) || "";
        items.push({ key, kind: "decision", callId, decision: asDecision(p.decision), tool, ended: true });
        if (isRecord(p.result)) items.push(...toolItems(`${key}-result`, callId, tool, p.result));
      }
    }
  }
  return items;
}

/**
 * The engine's own ok answer to a `suggest_replies` call: nothing ran, so it is no step. A call
 * the engine refused (say from a chat-only model) still shows, as it did live.
 */
function isSuggestionAnswer(payload: Record<string, unknown>): boolean {
  return payload.name === TOOL_SUGGEST_REPLIES && isRecord(payload.result) && payload.result.ok === true;
}

/**
 * The suggested replies a reload shows: those stored on Krell's latest message, when nothing but
 * that message's own tool answers follows it.
 */
function suggestionsFromHistory(messages: KrellStoredMessage[]): KrellSuggestion[] {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const message = messages[i];
    if (message.role === "tool") continue;
    return message.role === "assistant" ? toSuggestions(message.payload.quick_replies) : [];
  }
  return [];
}

/** The suggested replies after a live event: a new message, notice or error takes the old ones away. */
function suggestionsAfter(current: KrellSuggestion[], event: KrellEvent): KrellSuggestion[] {
  switch (event.type) {
    case "quick_replies":
      return toSuggestions(event.quick_replies, { live: true });
    case "message_done":
    case "notice":
    case "opening":
    case "error":
      return [];
    default:
      return current;
  }
}

/** Every confirm ticket a stored card carries, keyed by its tool call id. */
function ticketsFromHistory(messages: KrellStoredMessage[]): Map<string, string> {
  const tickets = new Map<string, string>();
  for (const message of messages) {
    if (message.role !== "tool") continue;
    const ticket = confirmOf(message.payload.result)?.ticket_id;
    if (typeof ticket === "string" && ticket) tickets.set(str(message.payload.tool_call_id), ticket);
  }
  return tickets;
}

function needsStart(messages: KrellStoredMessage[], connectionId: string): boolean {
  const notices = messages.filter((m) => m.role === "notice").map((m) => m.payload);
  const opened = notices.some((p) => p.kind === "opening");
  const disclosed = notices.some(
    (p) => p.kind === "disclosure" && isRecord(p.connection) && p.connection.id === connectionId,
  );
  return !opened || !disclosed;
}

/** Close a streaming Krell message; drop it if nothing arrived. */
function settle(items: KrellItem[], finalText?: string): KrellItem[] {
  const last = items[items.length - 1];
  if (last?.kind === "krell" && last.streaming) {
    const text = finalText || last.text;
    const rest = items.slice(0, -1);
    return text ? [...rest, { ...last, text, streaming: false }] : rest;
  }
  return items;
}

type UserItem = Extract<KrellItem, { kind: "user" }>;

function isSending(item: KrellItem | undefined): item is UserItem {
  return item?.kind === "user" && item.sending === true;
}

/** `callId`: set for the events of a press on that confirm card. */
function applyEvent(items: KrellItem[], event: KrellEvent, key: string, callId?: string): KrellItem[] {
  const last = items[items.length - 1];
  if (isSending(last) && event.type !== "error") {
    // Any answer but an error means the engine took the message. A new
    // disclosure comes just before the engine stores it, so show the
    // disclosure first, as a reload does.
    const taken: KrellItem = { ...last, sending: false };
    if (event.type === "notice" && event.kind === "disclosure") {
      return [...items.slice(0, -1), { key, kind: "notice", text: str(event.text) }, taken];
    }
    items = [...items.slice(0, -1), taken];
  }
  switch (event.type) {
    case "notice":
      if (event.kind === "disclosure") return [...items, { key, kind: "notice", text: str(event.text) }];
      if (event.kind === "confirm_decision") {
        return [
          ...items,
          { key, kind: "decision", callId: callId ?? "", decision: asDecision(event.decision), tool: str(event.tool) },
        ];
      }
      return items;
    case "opening":
      return [...items, { key, kind: "krell", text: event.text, question: event.question, streaming: false }];
    case "text_delta": {
      const last = items[items.length - 1];
      if (last?.kind === "krell" && last.streaming) {
        return [...items.slice(0, -1), { ...last, text: last.text + event.text }];
      }
      return [...items, { key, kind: "krell", text: event.text, streaming: true }];
    }
    case "message_done": {
      const last = items[items.length - 1];
      if (last?.kind === "krell" && last.streaming) return settle(items, event.text);
      return event.text ? [...items, { key, kind: "krell", text: event.text, streaming: false }] : items;
    }
    case "tool_start":
      return [...settle(items), ...toolItems(key, event.id, event.name, null, event.arguments)];
    case "tool_result": {
      let index = items.length - 1;
      while (index >= 0) {
        const item = items[index];
        if (item.kind === "tool" && item.callId === event.id && item.result === null) break;
        index -= 1;
      }
      const started = index < 0 ? undefined : items[index];
      const added = toolItems(key, event.id, event.name, event.result, started?.kind === "tool" ? started.asked : undefined);
      if (index < 0) return [...items, added[0]];
      return items.map((item, i) => (i === index ? { ...added[0], key: item.key } : item));
    }
    case "confirm_request":
      return [
        ...items,
        {
          key,
          kind: "confirm",
          callId: event.id,
          tool: str(event.confirm.tool),
          confirm: cardRequest(event.confirm, event),
        },
      ];
    case "error": {
      const requestId = requestIdOf(event.provider);
      return [
        ...settle(items),
        { key, kind: "error", code: event.code, text: event.message, callId, ...(requestId ? { requestId } : {}) },
      ];
    }
    case "done":
      return settle(items);
    default:
      // budget, usage, highlight: kept in the provider's state, not shown as items.
      return items;
  }
}

type State = {
  status: KrellStatus;
  loadError: string | null;
  connection: KrellConnection | null;
  budget: KrellBudget | null;
  context: KrellContext | null;
  mode: KrellMode | null;
  /** The latest highlight event; `nonce` tells a repeat of the same test id apart. */
  highlight: { testId: string; nonce: number } | null;
  messages: KrellItem[];
  suggestions: KrellSuggestion[];
  pending: boolean;
  draft: string;
  resumedLimit: string | null;
};

/** What a conversation read sets. */
type Thread = {
  messages: KrellItem[];
  suggestions: KrellSuggestion[];
  connection: KrellConnection | null;
  budget: KrellBudget | null;
  mode: KrellMode | null;
  context: KrellContext | null;
};

type Action =
  | { type: "loading" }
  | ({ type: "loaded" } & Thread)
  | { type: "load_failed"; message: string }
  | { type: "pending"; value: boolean }
  | { type: "add"; item: KrellItem }
  | { type: "event"; event: KrellEvent; key: string; callId?: string }
  | { type: "cleared" }
  | { type: "draft"; value: string; ifEmpty?: boolean }
  /** The stored thread, read again after a turn whose first answer was an error. */
  | ({ type: "resync" } & Thread)
  /** Drop the unanswered message (the thread could not be read to check it). */
  | { type: "unsend" }
  /** The mode the engine stored: a mode press's stream ended cleanly, or a re-read said so. */
  | { type: "mode"; mode: KrellMode | null }
  /** Try again after a ChatGPT usage limit. */
  | { type: "resume_after_limit"; key: string };

const INITIAL: State = {
  status: "idle",
  loadError: null,
  connection: null,
  budget: null,
  context: null,
  mode: null,
  highlight: null,
  messages: [],
  suggestions: [],
  pending: false,
  draft: "",
  resumedLimit: null,
};

/**
 * A stream has ended: no result can still arrive for its calls or its
 * Confirm, so cards stop saying they are running.
 */
function endStream(items: KrellItem[]): KrellItem[] {
  const open = (item: KrellItem): boolean =>
    (item.kind === "tool" && item.result === null && !item.ended) || (item.kind === "decision" && !item.ended);
  return items.some(open) ? items.map((item) => (open(item) ? { ...item, ended: true } : item)) : items;
}

/** The mode a `set_profile` result stored, when the call ran and names one. */
function storedMode(event: KrellEvent): KrellMode | null {
  if (event.type !== "tool_result" || event.name !== "set_profile" || event.result.ok !== true) return null;
  const profile = event.result.profile;
  return isRecord(profile) ? toMode(profile.mode) : null;
}

/**
 * What an event changes besides the display items: the budget, the context
 * ring, the highlight, the mode and the suggestions.
 */
function sideState(
  state: State,
  event: KrellEvent,
): Partial<Pick<State, "budget" | "context" | "highlight" | "mode" | "suggestions">> {
  const suggestions = suggestionsAfter(state.suggestions, event);
  if (event.type === "budget") return { suggestions, budget: toBudget(event) ?? state.budget };
  // Every request's usage replaces the ring's numbers: an unreported one, or an unknown window, hides it.
  if (event.type === "usage") return { suggestions, context: toContext(event) };
  if (event.type === "highlight" && typeof event.test_id === "string") {
    return { suggestions, highlight: { testId: event.test_id, nonce: (state.highlight?.nonce ?? 0) + 1 } };
  }
  const mode = storedMode(event);
  return mode ? { suggestions, mode } : { suggestions };
}

function reduce(state: State, action: Action): State {
  switch (action.type) {
    case "loading":
      // A re-read keeps what is shown (say the connect form and its check
      // result) until the new read lands.
      return state.status === "ready" ? state : { ...state, status: "loading", loadError: null };
    case "loaded":
      return {
        ...state,
        status: "ready",
        messages: action.messages,
        suggestions: action.suggestions,
        connection: usable(action.connection),
        budget: action.budget ?? state.budget,
        context: action.context,
        mode: action.mode,
      };
    case "load_failed":
      return { ...state, status: "failed", loadError: action.message };
    case "pending":
      return { ...state, pending: action.value, messages: action.value ? state.messages : endStream(state.messages) };
    case "add":
      // The person's message (or a local error) now follows Krell's, so her suggestions go.
      return { ...state, messages: [...state.messages, action.item], suggestions: [] };
    case "event": {
      const messages = applyEvent(state.messages, action.event, action.key, action.callId);
      const noModel = action.event.type === "error" && action.event.code === CODE_NO_MODEL;
      return { ...state, ...sideState(state, action.event), messages, connection: noModel ? null : state.connection };
    }
    case "cleared":
      // Clearing forgets the profile too, so the mode question is open again. A new thread has no context yet.
      return { ...state, messages: [], suggestions: [], mode: null, context: null };
    case "draft":
      return { ...state, draft: action.ifEmpty && state.draft ? state.draft : action.value };
    case "resync":
      return {
        ...state,
        messages: action.messages,
        suggestions: action.suggestions,
        connection: usable(action.connection),
        budget: action.budget ?? state.budget,
        context: action.context,
        mode: action.mode,
      };
    case "unsend":
      return { ...state, messages: state.messages.filter((item) => !isSending(item)) };
    case "mode":
      return { ...state, mode: action.mode };
    case "resume_after_limit":
      return { ...state, resumedLimit: action.key };
  }
}

const KrellContext = createContext<KrellContextValue | null>(null);

/** Where the conversation is shown right now, if anywhere. */
export type KrellSurface = "tab" | "panel" | null;

export type KrellConversationProviderProps = {
  /** The first surface shown loads the thread; each newly shown surface may re-read it. */
  surface: KrellSurface;
  children: ReactNode;
  client?: KrellClient;
};

export function KrellConversationProvider({
  surface,
  children,
  client,
}: KrellConversationProviderProps): JSX.Element {
  const api = useMemo(() => client ?? createKrellClient(), [client]);
  const [state, dispatch] = useReducer(reduce, INITIAL);
  const tickets = useRef(new Map<string, string>());
  const busy = useRef(false);
  const loading = useRef(false);
  const requested = useRef(false);
  const shown = useRef<KrellSurface>(null);
  const messagesRef = useRef<KrellItem[]>(state.messages);
  useEffect(() => {
    messagesRef.current = state.messages;
  }, [state.messages]);
  const keys = useRef(0);
  const nextKey = useCallback((): string => {
    keys.current += 1;
    return `k${keys.current}`;
  }, []);

  useKrellHighlight(state.highlight?.testId ?? null, state.highlight?.nonce);

  /** `callId`: the confirm card a press stream answers. */
  const onEvent = useCallback(
    (event: KrellEvent, callId?: string): void => {
      if (event.type === "confirm_request") {
        const ticket = event.confirm.ticket_id;
        if (typeof ticket === "string" && ticket) tickets.current.set(event.id, ticket);
      }
      dispatch({ type: "event", event, key: nextKey(), callId });
    },
    [nextKey],
  );

  /** Run one Krell stream; refused locally while another runs. */
  const run = useCallback(
    async (open: (handler: typeof onEvent) => Promise<void>, before?: () => void): Promise<void> => {
      if (busy.current) {
        dispatch({ type: "add", item: { key: nextKey(), kind: "error", code: CODE_BUSY, text: MESSAGE_BUSY } });
        return;
      }
      busy.current = true;
      before?.();
      dispatch({ type: "pending", value: true });
      try {
        await open(onEvent);
      } finally {
        busy.current = false;
        dispatch({ type: "pending", value: false });
      }
    },
    [nextKey, onEvent],
  );

  /** One read at a time; a second request while one runs is the same read. */
  const load = useCallback(async (): Promise<void> => {
    if (loading.current) return;
    loading.current = true;
    try {
      dispatch({ type: "loading" });
      const result = await api.conversation();
      if (!result.ok) {
        dispatch({ type: "load_failed", message: `${result.message} (${result.code})` });
        return;
      }
      tickets.current = ticketsFromHistory(result.messages);
      dispatch({
        type: "loaded",
        messages: itemsFromHistory(result.messages),
        suggestions: suggestionsFromHistory(result.messages),
        connection: result.connection,
        budget: result.budget,
        mode: result.mode,
        context: result.context,
      });
      const conn = usable(result.connection);
      if (conn && needsStart(result.messages, conn.id)) await run((h) => api.start(h));
    } finally {
      loading.current = false;
    }
  }, [api, run]);

  // The first surface shown reads the thread. Each newly shown surface (the
  // panel, then the tab; or either one again) reads it again when no usable
  // model was found or the read failed: a model may have been connected
  // meanwhile, e.g. in Settings.
  useEffect(() => {
    const appeared = surface !== null && surface !== shown.current;
    shown.current = surface;
    if (!appeared) return;
    const stale = (state.status === "ready" && state.connection === null) || state.status === "failed";
    if (!requested.current || (stale && !busy.current)) {
      requested.current = true;
      void load();
    }
  }, [surface, load, state.status, state.connection]);

  /**
   * After a turn whose first answer was an error. The engine may have refused
   * before storing the message (busy, invalid, no model, a session refusal)
   * or stored it and then failed (a provider error), so show the stored
   * thread as it is. The message was stored when the thread now holds more
   * of the person's messages than were shown before the send
   * (`sentBefore`); otherwise its text goes back in the composer.
   */
  const afterFirstError = useCallback(
    async (
      text: string,
      error: { code: string; message: string },
      sentBefore: number,
      restoreDraft: boolean,
    ): Promise<void> => {
      const result = await api.conversation();
      let stored = false;
      if (result.ok) {
        tickets.current = ticketsFromHistory(result.messages);
        const history = result.messages;
        const last = history[history.length - 1];
        const errorStored =
          last?.role === "notice" && last.payload.kind === "error" && last.payload.code === error.code;
        stored = history.filter((m) => m.role === "user").length > sentBefore;
        const items = itemsFromHistory(history);
        dispatch({
          type: "resync",
          messages: errorStored
            ? items
            : [...items, { key: nextKey(), kind: "error", code: error.code, text: error.message }],
          // The error shown last, stored or not, follows Krell's latest message: no suggestions.
          suggestions: [],
          connection: result.connection,
          budget: result.budget,
          mode: result.mode,
          context: result.context,
        });
      } else {
        dispatch({ type: "unsend" });
      }
      if (!stored && restoreDraft) dispatch({ type: "draft", value: text, ifEmpty: true });
    },
    [api, nextKey],
  );

  /** A turn that starts with the person's own message, shown at once as sending. */
  const userTurn = useCallback(
    (text: string, open: (handler: KrellEventHandler) => Promise<void>, fromComposer: boolean): void => {
      // The person's messages on screen match their stored ones (a refused
      // message is removed again), so this counts what was stored before.
      const sentBefore = messagesRef.current.filter((item) => item.kind === "user" && !item.sending).length;
      void run(
        async (handler) => {
          const seen: { first: KrellEvent | null } = { first: null };
          await open((event) => {
            seen.first ??= event;
            handler(event);
          });
          const first = seen.first;
          if (first?.type === "error") await afterFirstError(text, first, sentBefore, fromComposer);
        },
        () => {
          dispatch({ type: "add", item: { key: nextKey(), kind: "user", text, sending: true } });
          if (fromComposer) dispatch({ type: "draft", value: "" });
        },
      );
    },
    [afterFirstError, nextKey, run],
  );

  const send = useCallback(
    (text: string): void => {
      const trimmed = text.trim();
      if (trimmed) userTurn(trimmed, (h) => api.send(trimmed, h), true);
    },
    [api, userTurn],
  );

  const setDraft = useCallback((text: string): void => {
    dispatch({ type: "draft", value: text });
  }, []);

  const confirm = useCallback(
    (callId: string, decision: KrellDecision): void => {
      const ticket = tickets.current.get(callId);
      if (!ticket) {
        dispatch({
          type: "add",
          item: { key: nextKey(), kind: "error", code: CODE_CONFIRM_UNKNOWN, text: MESSAGE_CONFIRM_UNKNOWN, callId },
        });
        return;
      }
      void run((h) => api.confirm(ticket, decision, (event) => h(event, callId)));
    },
    [api, nextKey, run],
  );

  /**
   * A mode quick reply: `POST /api/v1/krell/profile`, then a turn in that mode.
   * The mode is taken as stored only when the stream ends with no error. After
   * an error, the stored conversation says whether it was: a first-answer error
   * re-reads the whole thread (`afterFirstError`), and a later one re-reads the
   * mode alone, so the error already shown stays on screen.
   */
  const setMode = useCallback(
    (mode: KrellMode): void => {
      userTurn(
        MODE_REPLIES[mode],
        async (h) => {
          const seen = { first: null as KrellEvent | null, error: false };
          await api.setMode(mode, (event) => {
            seen.first ??= event;
            if (event.type === "error") seen.error = true;
            h(event);
          });
          if (!seen.error) {
            dispatch({ type: "mode", mode });
          } else if (seen.first?.type !== "error") {
            const result = await api.conversation();
            if (result.ok) dispatch({ type: "mode", mode: result.mode });
          }
        },
        false,
      );
    },
    [api, userTurn],
  );

  const clear = useCallback((): void => {
    void (async () => {
      let cleared = false;
      await run(async (handler) => {
        const result = await api.clear();
        if (!result.ok) {
          handler({ type: "error", code: result.code, message: result.message });
          return;
        }
        tickets.current.clear();
        dispatch({ type: "cleared" });
        cleared = true;
      });
      // A fresh thread: the engine shows the disclosure and opening again.
      if (cleared && state.connection) await run((h) => api.start(h));
    })();
  }, [api, run, state.connection]);

  const reload = useCallback((): void => {
    requested.current = true;
    void load();
  }, [load]);

  const resumeAfterLimit = useCallback((key: string): void => {
    dispatch({ type: "resume_after_limit", key });
  }, []);

  const value = useMemo<KrellContextValue>(
    () => ({
      messages: state.messages,
      pending: state.pending,
      connection: state.connection,
      budget: state.budget,
      context: state.context,
      mode: state.mode,
      suggestions: state.suggestions,
      status: state.status,
      loadError: state.loadError,
      draft: state.draft,
      setDraft,
      send,
      confirm,
      setMode,
      clear,
      reload,
      resumedLimit: state.resumedLimit,
      resumeAfterLimit,
    }),
    [state, setDraft, send, confirm, setMode, clear, reload, resumeAfterLimit],
  );

  return <KrellContext.Provider value={value}>{children}</KrellContext.Provider>;
}

export function useKrell(): KrellContextValue {
  const value = useContext(KrellContext);
  if (!value) throw new Error("useKrell needs a KrellConversationProvider");
  return value;
}
