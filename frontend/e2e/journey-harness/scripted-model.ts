/**
 * A scripted stand-in model for journeys (M39.18).
 *
 * A loopback OpenAI-compatible server (Node's `http` only) that Krell is
 * connected to through the real connect form, as a custom endpoint on
 * `http://127.0.0.1:<port>/v1`. It never reaches a real provider.
 *
 * - `GET /v1/models` lists the one scripted model id.
 * - `POST /v1/chat/completions` with `stream: true` answers in OpenAI Chat
 *   Completions SSE: text in `choices[0].delta.content`, tool calls in
 *   `delta.tool_calls` (id and name on the first fragment, arguments split
 *   across at least two), a `finish_reason`, and a final usage chunk when
 *   `stream_options.include_usage` is set. The engine's probe streams too,
 *   so there is no non-streaming reply.
 *
 * A script is an ordered list of steps, one per model request. Each step
 * has an optional `expect` and a `reply`. A request is answered by the next
 * unused step only when it matches that step's `expect`. Anything else (a
 * mismatch, a request after the script is used up, a non-streaming
 * request, an unknown route) gets an OpenAI-shaped error and is recorded,
 * and `assertScriptDone()` then fails, so the journey fails loudly.
 *
 * The connection probe (one offered tool, `ping`) is answered with a ping
 * call outside the script by default, so a script holds only Krell's turns;
 * `probe: "script"` sends it through the script instead.
 *
 * Every request is recorded with its parsed body. Whether a request carried
 * an `Authorization` header is recorded; its value never is.
 */
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

export const SCRIPTED_MODEL_ID = "krell-scripted";
/** The engine's connection probe offers exactly this one tool (src/krellbot/ai/probe.py). */
export const PROBE_TOOL = "ping";

const DEFAULT_CONTEXT_WINDOW = 128_000;
const MAX_BODY_BYTES = 16 * 1024 * 1024;
// A fixed `created` keeps replies identical from run to run.
const CREATED = 1_700_000_000;
const WORDS_PER_TEXT_CHUNK = 3;
const CHARS_PER_ARGUMENT_CHUNK = 24;

export type Matchable = string | RegExp;

export type ScriptedToolCall = {
  /** Defaults to `call_<request>_<n>`. */
  id?: string;
  name: string;
  /** An object is sent as its JSON; a string is sent as is (for malformed arguments). Defaults to `{}`. */
  arguments?: Record<string, unknown> | string;
};

export type ScriptedUsage = { promptTokens: number; completionTokens: number };

export type ScriptedReply = {
  /** A string is streamed a few words per chunk; an array is streamed one element per chunk. */
  text?: string | string[];
  toolCalls?: ScriptedToolCall[];
  /**
   * Reported in the final usage chunk when the request asks for usage.
   * Leave it out for an estimate (about four characters a token); `null`
   * sends no usage chunk, as a provider that does not report usage.
   */
  usage?: ScriptedUsage | null;
  /** Defaults to `tool_calls` when there are tool calls, else `stop`. */
  finishReason?: string;
};

/** One Chat Completions message as the engine sends it. */
export type WireMessage = {
  role?: unknown;
  content?: unknown;
  tool_call_id?: unknown;
  tool_calls?: unknown;
};

/** A chat request as a step's `expect` sees it. */
export type ChatRequestView = {
  body: Record<string, unknown>;
  messages: WireMessage[];
  /** Every system message's text, joined by blank lines. */
  system: string;
  lastUserText: string | null;
  /** The names of the offered function tools, in order. */
  toolNames: string[];
  /** `auto` when the request sets none. */
  toolChoice: string;
};

export type ScriptedExpect = {
  lastUserIncludes?: Matchable;
  systemIncludes?: Matchable;
  /** Each of these tools is offered. */
  toolsInclude?: string[];
  /** None of these tools is offered. */
  toolsExclude?: string[];
  toolChoice?: "auto" | "none";
  /**
   * The history holds a result for a call to this tool. `arguments` must be
   * a subset of that call's arguments; `includes` must be in the result.
   */
  toolResult?: { name: string; arguments?: Record<string, unknown>; includes?: Matchable };
  /** Anything else: return `true` to match, or a reason the request does not. */
  where?: (request: ChatRequestView) => boolean | string;
};

export type ScriptStep = {
  /** Named in failure messages. */
  name?: string;
  expect?: ScriptedExpect;
  reply: ScriptedReply;
};

export type RecordedRequest = {
  method: string;
  path: string;
  kind: "models" | "probe" | "chat" | "unknown";
  /** Whether the request carried an Authorization header. The value is never kept. */
  authorization: boolean;
  /** The parsed JSON body; the raw text when it is not JSON; null when there is none. */
  body: unknown;
  /** The script step (numbered from 1) that answered it, or null. */
  step: number | null;
  /** Why it was refused, or null when it was answered. */
  error: string | null;
};

export type ScriptedModelOptions = {
  modelId?: string;
  /** Listed as the model's `context_window`. */
  contextWindow?: number;
  /** `answer` (default): reply to the probe with a ping call outside the script. */
  probe?: "answer" | "script";
};

export type ScriptedModelServer = {
  /** `http://127.0.0.1:<port>/v1`: the base URL to enter in the connect form. */
  baseUrl: string;
  modelId: string;
  /** Every request so far, oldest first (copies). */
  requests(): RecordedRequest[];
  /** Throws unless every step was answered and no request was refused. */
  assertScriptDone(): void;
  close(): Promise<void>;
};

// ---- reading a request ------------------------------------------------------

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function contentText(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content.map((part) => (isRecord(part) && typeof part.text === "string" ? part.text : "")).join("");
  }
  return "";
}

export function viewRequest(body: Record<string, unknown>): ChatRequestView {
  const messages = Array.isArray(body.messages) ? body.messages.filter(isRecord) : [];
  const system = messages
    .filter((m) => m.role === "system")
    .map((m) => contentText(m.content))
    .join("\n\n");
  const lastUser = [...messages].reverse().find((m) => m.role === "user");
  const toolNames = (Array.isArray(body.tools) ? body.tools : []).flatMap((t) =>
    isRecord(t) && isRecord(t.function) && typeof t.function.name === "string" ? [t.function.name] : [],
  );
  const toolChoice = typeof body.tool_choice === "string" ? body.tool_choice : "auto";
  return { body, messages, system, lastUserText: lastUser ? contentText(lastUser.content) : null, toolNames, toolChoice };
}

// ---- matching a step --------------------------------------------------------

function describe(m: Matchable): string {
  return typeof m === "string" ? JSON.stringify(m) : String(m);
}

function matches(text: string, m: Matchable): boolean {
  return typeof m === "string" ? text.includes(m) : new RegExp(m.source, m.flags.replace(/[gy]/g, "")).test(text);
}

/** `expected` is contained in `actual`: objects by key, arrays element by element, the rest by value. */
function subset(expected: unknown, actual: unknown): boolean {
  if (Array.isArray(expected)) {
    return Array.isArray(actual) && expected.length === actual.length && expected.every((e, i) => subset(e, actual[i]));
  }
  if (isRecord(expected)) {
    return isRecord(actual) && Object.entries(expected).every(([key, value]) => subset(value, actual[key]));
  }
  return Object.is(expected, actual);
}

function parseArguments(text: unknown): unknown {
  if (isRecord(text)) return text;
  if (typeof text !== "string") return undefined;
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

function toolResultMismatch(want: NonNullable<ScriptedExpect["toolResult"]>, view: ChatRequestView): string | null {
  const calls = new Map<string, { name: unknown; arguments: unknown }>();
  for (const m of view.messages) {
    if (m.role !== "assistant" || !Array.isArray(m.tool_calls)) continue;
    for (const call of m.tool_calls) {
      if (isRecord(call) && typeof call.id === "string" && isRecord(call.function)) {
        calls.set(call.id, { name: call.function.name, arguments: call.function.arguments });
      }
    }
  }
  const results = view.messages.flatMap((m) => {
    const call = m.role === "tool" && typeof m.tool_call_id === "string" ? calls.get(m.tool_call_id) : undefined;
    return call && call.name === want.name ? [{ arguments: parseArguments(call.arguments), content: contentText(m.content) }] : [];
  });
  if (results.length === 0) return `the history has no result for the tool ${want.name}`;
  const found = results.some(
    (r) =>
      (want.arguments === undefined || subset(want.arguments, r.arguments)) &&
      (want.includes === undefined || matches(r.content, want.includes)),
  );
  if (found) return null;
  const terms = [
    want.arguments === undefined ? null : `whose call had arguments ${JSON.stringify(want.arguments)}`,
    want.includes === undefined ? null : `whose content includes ${describe(want.includes)}`,
  ].filter(Boolean);
  return `no ${want.name} result ${terms.join(" and ")}`;
}

/** Why `view` does not meet `expect`, or null when it does (or there is no `expect`). */
export function explainMismatch(expect: ScriptedExpect | undefined, view: ChatRequestView): string | null {
  if (!expect) return null;
  if (expect.lastUserIncludes !== undefined && !matches(view.lastUserText ?? "", expect.lastUserIncludes)) {
    return `the last user message does not include ${describe(expect.lastUserIncludes)}`;
  }
  if (expect.systemIncludes !== undefined && !matches(view.system, expect.systemIncludes)) {
    return `the system prompt does not include ${describe(expect.systemIncludes)}`;
  }
  for (const name of expect.toolsInclude ?? []) {
    if (!view.toolNames.includes(name)) return `the request does not offer the tool ${JSON.stringify(name)}`;
  }
  for (const name of expect.toolsExclude ?? []) {
    if (view.toolNames.includes(name)) return `the request offers the tool ${JSON.stringify(name)}`;
  }
  if (expect.toolChoice !== undefined && view.toolChoice !== expect.toolChoice) {
    return `tool_choice is ${JSON.stringify(view.toolChoice)}, not ${JSON.stringify(expect.toolChoice)}`;
  }
  if (expect.toolResult !== undefined) {
    const reason = toolResultMismatch(expect.toolResult, view);
    if (reason) return reason;
  }
  if (expect.where !== undefined) {
    let verdict: boolean | string;
    try {
      verdict = expect.where(view);
    } catch (error) {
      return `the where check threw: ${error instanceof Error ? error.message : String(error)}`;
    }
    if (verdict !== true) return typeof verdict === "string" ? verdict : "the where check returned false";
  }
  return null;
}

// ---- writing a reply --------------------------------------------------------

/** Split by code point, never inside a surrogate pair, into `count` near-equal pieces. */
function splitEvenly(text: string, count: number): string[] {
  const points = Array.from(text);
  const size = Math.max(1, Math.ceil(points.length / count));
  const pieces: string[] = [];
  for (let i = 0; i < points.length; i += size) pieces.push(points.slice(i, i + size).join(""));
  return pieces;
}

function textPieces(text: string | string[] | undefined): string[] {
  if (text === undefined) return [];
  if (Array.isArray(text)) return text.filter((piece) => piece.length > 0);
  // Cut where whitespace meets a word, so the pieces join back to the exact text.
  const words = text.split(/(?<=\s)(?=\S)/u).filter((w) => w.length > 0);
  const pieces: string[] = [];
  for (let i = 0; i < words.length; i += WORDS_PER_TEXT_CHUNK) pieces.push(words.slice(i, i + WORDS_PER_TEXT_CHUNK).join(""));
  return pieces;
}

function argumentPieces(json: string): string[] {
  const length = Array.from(json).length;
  return splitEvenly(json, Math.max(2, Math.ceil(length / CHARS_PER_ARGUMENT_CHUNK)));
}

function estimateTokens(text: string): number {
  return Math.max(1, Math.ceil(text.length / 4));
}

type Wire = { id: string; name: string; arguments: string };

function replyChunks(reply: ScriptedReply, body: Record<string, unknown>, requestNumber: number, modelId: string): string[] {
  const model = typeof body.model === "string" ? body.model : modelId;
  const includeUsage = isRecord(body.stream_options) && body.stream_options.include_usage === true;
  const id = `chatcmpl-scripted-${requestNumber}`;
  const out: string[] = [];
  const chunk = (choices: unknown[], usage?: unknown) => {
    const payload: Record<string, unknown> = { id, object: "chat.completion.chunk", created: CREATED, model, choices };
    if (includeUsage) payload.usage = usage ?? null;
    out.push(JSON.stringify(payload));
  };
  const delta = (d: Record<string, unknown>, finish: string | null = null) => chunk([{ index: 0, delta: d, finish_reason: finish }]);

  const pieces = textPieces(reply.text);
  const calls: Wire[] = (reply.toolCalls ?? []).map((call, n) => ({
    id: call.id ?? `call_${requestNumber}_${n + 1}`,
    name: call.name,
    arguments: typeof call.arguments === "string" ? call.arguments : JSON.stringify(call.arguments ?? {}),
  }));

  delta({ role: "assistant", content: "" });
  for (const piece of pieces) delta({ content: piece });
  calls.forEach((call, index) => {
    delta({ tool_calls: [{ index, id: call.id, type: "function", function: { name: call.name, arguments: "" } }] });
    for (const piece of argumentPieces(call.arguments)) delta({ tool_calls: [{ index, function: { arguments: piece } }] });
  });
  delta({}, reply.finishReason ?? (calls.length ? "tool_calls" : "stop"));

  if (includeUsage && reply.usage !== null) {
    const produced = pieces.join("") + calls.map((c) => c.name + c.arguments).join("");
    const prompt = reply.usage?.promptTokens ?? estimateTokens(JSON.stringify(body.messages ?? []));
    const completion = reply.usage?.completionTokens ?? estimateTokens(produced);
    chunk([], { prompt_tokens: prompt, completion_tokens: completion, total_tokens: prompt + completion });
  }
  out.push("[DONE]");
  return out;
}

function sendSse(res: ServerResponse, payloads: string[]): void {
  res.writeHead(200, { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-cache" });
  for (const payload of payloads) res.write(`data: ${payload}\n\n`);
  res.end();
}

function sendJson(res: ServerResponse, status: number, body: unknown): void {
  const text = JSON.stringify(body);
  res.writeHead(status, { "content-type": "application/json", "content-length": Buffer.byteLength(text) });
  res.end(text);
}

function sendError(res: ServerResponse, status: number, code: string, message: string): void {
  sendJson(res, status, { error: { message, type: "invalid_request_error", param: null, code } });
}

function pathOf(url: string | undefined): string {
  try {
    return new URL(url ?? "/", "http://127.0.0.1").pathname;
  } catch {
    return url ?? "/";
  }
}

function readBody(req: IncomingMessage): Promise<string> {
  return new Promise((resolve, reject) => {
    const parts: Buffer[] = [];
    let size = 0;
    req.on("data", (part: Buffer) => {
      size += part.length;
      if (size > MAX_BODY_BYTES) {
        reject(new Error("request body too large"));
        req.destroy();
        return;
      }
      parts.push(part);
    });
    req.on("end", () => resolve(Buffer.concat(parts).toString("utf8")));
    req.on("error", reject);
  });
}

// ---- the server -------------------------------------------------------------

export async function startScriptedModel(script: ScriptStep[], options: ScriptedModelOptions = {}): Promise<ScriptedModelServer> {
  const modelId = options.modelId ?? SCRIPTED_MODEL_ID;
  const contextWindow = options.contextWindow ?? DEFAULT_CONTEXT_WINDOW;
  const probeMode = options.probe ?? "answer";
  const steps = [...script];
  const log: RecordedRequest[] = [];
  let next = 0;

  const stepLabel = (index: number) => `step ${index + 1}${steps[index].name ? ` ${JSON.stringify(steps[index].name)}` : ""}`;

  function chat(res: ServerResponse, record: RecordedRequest, number: number, text: string): void {
    const refuse = (reason: string) => {
      record.error = reason;
      sendError(res, 400, "scripted_model_mismatch", `scripted model: request ${number}: ${reason}`);
    };
    let body: unknown;
    try {
      body = JSON.parse(text);
    } catch {
      record.body = text;
      refuse("the body is not JSON");
      return;
    }
    record.body = body;
    if (!isRecord(body)) {
      refuse("the body is not a JSON object");
      return;
    }
    if (body.stream !== true) {
      refuse("the scripted model streams only, and this request did not ask for stream: true");
      return;
    }
    const view = viewRequest(body);
    if (probeMode === "answer" && view.toolNames.length === 1 && view.toolNames[0] === PROBE_TOOL) {
      record.kind = "probe";
      sendSse(res, replyChunks({ toolCalls: [{ name: PROBE_TOOL, arguments: { reply: "ok" } }] }, body, number, modelId));
      return;
    }
    if (next >= steps.length) {
      refuse(`no script step is left (all ${steps.length} were answered)`);
      return;
    }
    const reason = explainMismatch(steps[next].expect, view);
    if (reason !== null) {
      refuse(`${stepLabel(next)}: ${reason}`);
      return;
    }
    record.step = next + 1;
    const reply = steps[next].reply;
    next += 1;
    sendSse(res, replyChunks(reply, body, number, modelId));
  }

  async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const record: RecordedRequest = {
      method: req.method ?? "GET",
      path: pathOf(req.url),
      kind: "unknown",
      authorization: req.headers.authorization !== undefined,
      body: null,
      step: null,
      error: null,
    };
    const number = log.push(record);
    try {
      await route(req, res, record, number);
    } catch (error) {
      // A reply the server could not write is a refusal too, so assertScriptDone sees it.
      record.error = `the scripted model failed: ${error instanceof Error ? error.message : String(error)}`;
      if (!res.headersSent) sendError(res, 500, "scripted_model_failed", `scripted model: request ${number}: ${record.error}`);
      else res.end();
    }
  }

  async function route(req: IncomingMessage, res: ServerResponse, record: RecordedRequest, number: number): Promise<void> {
    const { method, path } = record;
    let text: string;
    try {
      text = await readBody(req);
    } catch (error) {
      record.error = (error as Error).message;
      sendError(res, 413, "scripted_model_body_too_large", `scripted model: request ${number}: ${record.error}`);
      return;
    }
    if (method === "GET" && path === "/v1/models") {
      record.kind = "models";
      sendJson(res, 200, {
        object: "list",
        data: [{ id: modelId, object: "model", created: CREATED, owned_by: "krellbot-journeys", context_window: contextWindow }],
      });
      return;
    }
    if (method === "POST" && path === "/v1/chat/completions") {
      record.kind = "chat";
      chat(res, record, number, text);
      return;
    }
    if (text) record.body = text;
    record.error = `no route for ${method} ${path}`;
    sendError(res, 404, "scripted_model_unknown_route", `scripted model: request ${number}: ${record.error}`);
  }

  const server = createServer((req, res) => void handle(req, res));
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen({ host: "127.0.0.1", port: 0 }, () => {
      server.off("error", reject);
      resolve();
    });
  });
  const { port } = server.address() as AddressInfo;
  let closed: Promise<void> | null = null;

  return {
    baseUrl: `http://127.0.0.1:${port}/v1`,
    modelId,
    requests: () => structuredClone(log),
    assertScriptDone() {
      const problems = [
        ...log.flatMap((r, i) => (r.error === null ? [] : [`request ${i + 1} (${r.method} ${r.path}) was refused: ${r.error}`])),
        ...steps.slice(next).map((_step, offset) => `${stepLabel(next + offset)} was never requested`),
      ];
      if (problems.length) throw new Error(`scripted model: the script did not finish cleanly\n  - ${problems.join("\n  - ")}`);
    },
    close() {
      closed ??= new Promise<void>((resolve, reject) => {
        server.close((error) => (error ? reject(error) : resolve()));
        server.closeAllConnections();
      });
      return closed;
    },
  };
}
