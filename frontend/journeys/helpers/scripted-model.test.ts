// @vitest-environment node
/**
 * The scripted model journeys connect Krell to (M39.18): a loopback
 * OpenAI-compatible server that streams Chat Completions SSE from a script.
 * These tests speak to it over real loopback HTTP, as the engine does.
 */
import { afterEach, describe, expect, it } from "vitest";
import {
  PROBE_TOOL,
  SCRIPTED_MODEL_ID,
  explainMismatch,
  startScriptedModel,
  viewRequest,
  type ScriptStep,
  type ScriptedExpect,
  type ScriptedModelOptions,
  type ScriptedModelServer,
} from "../../e2e/journey-harness/scripted-model";

type Chunk = {
  id: string;
  object: string;
  model: string;
  choices: Array<{
    index: number;
    delta: {
      role?: string;
      content?: string | null;
      tool_calls?: Array<{ index: number; id?: string; type?: string; function?: { name?: string; arguments?: string } }>;
    };
    finish_reason: string | null;
  }>;
  usage?: { prompt_tokens: number; completion_tokens: number; total_tokens: number } | null;
};

const servers: ScriptedModelServer[] = [];

afterEach(async () => {
  await Promise.all(servers.splice(0).map((server) => server.close()));
});

async function start(script: ScriptStep[], options?: ScriptedModelOptions): Promise<ScriptedModelServer> {
  const server = await startScriptedModel(script, options);
  servers.push(server);
  return server;
}

type Message = Record<string, unknown>;

function chatBody(messages: Message[], extra: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    model: SCRIPTED_MODEL_ID,
    messages,
    max_tokens: 4096,
    stream: true,
    stream_options: { include_usage: true },
    tools: [tool("set_profile"), tool("validate_strategy")],
    ...extra,
  };
}

function tool(name: string): Record<string, unknown> {
  return { type: "function", function: { name, description: `${name} tool`, parameters: { type: "object", properties: {} } } };
}

const SYSTEM: Message = { role: "system", content: "You are Krell, Krellbot's guide." };

function user(text: string): Message {
  return { role: "user", content: text };
}

async function post(server: ScriptedModelServer, body: unknown, headers: Record<string, string> = {}): Promise<Response> {
  return fetch(`${server.baseUrl}/chat/completions`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "text/event-stream", ...headers },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
}

/** Every SSE event must be exactly one `data: ` line; returns the payloads in order. */
async function sseData(response: Response): Promise<string[]> {
  expect(response.status).toBe(200);
  expect(response.headers.get("content-type")).toMatch(/^text\/event-stream/);
  const text = await response.text();
  expect(text.endsWith("\n\n")).toBe(true);
  return text
    .slice(0, -2)
    .split("\n\n")
    .map((event) => {
      expect(event).toMatch(/^data: [^\n]+$/);
      return event.slice("data: ".length);
    });
}

async function chunks(response: Response): Promise<Chunk[]> {
  const data = await sseData(response);
  expect(data.at(-1)).toBe("[DONE]");
  return data.slice(0, -1).map((payload) => JSON.parse(payload) as Chunk);
}

describe("scripted model server", () => {
  it("listens on an ephemeral loopback port and lists the scripted model", async () => {
    const server = await start([], { contextWindow: 64_000 });
    expect(server.baseUrl).toMatch(/^http:\/\/127\.0\.0\.1:\d+\/v1$/);
    expect(Number(new URL(server.baseUrl).port)).toBeGreaterThan(0);
    expect(server.modelId).toBe(SCRIPTED_MODEL_ID);

    const response = await fetch(`${server.baseUrl}/models`);
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({
      object: "list",
      data: [{ id: SCRIPTED_MODEL_ID, object: "model", created: expect.any(Number), owned_by: "krellbot-journeys", context_window: 64_000 }],
    });
    expect(server.requests()).toEqual([
      expect.objectContaining({ method: "GET", path: "/v1/models", kind: "models", error: null }),
    ]);
  });

  it("streams text deltas, then the finish reason, then a usage chunk, then [DONE]", async () => {
    const text = "Paper runs trade simulated funds only, so nothing real is at risk.";
    const server = await start([{ reply: { text, usage: { promptTokens: 1200, completionTokens: 17 } } }]);

    const got = await chunks(await post(server, chatBody([SYSTEM, user("What is a paper run?")])));

    for (const chunk of got) {
      expect(chunk.object).toBe("chat.completion.chunk");
      expect(chunk.model).toBe(SCRIPTED_MODEL_ID);
      expect(chunk.id).toBe(got[0].id);
    }
    const usageChunk = got.at(-1)!;
    expect(usageChunk.choices).toEqual([]);
    expect(usageChunk.usage).toEqual({ prompt_tokens: 1200, completion_tokens: 17, total_tokens: 1217 });
    const choiceChunks = got.slice(0, -1);
    // Until the final chunk, usage is present and null, as OpenAI sends it with include_usage.
    for (const chunk of choiceChunks) expect(chunk.usage).toBeNull();
    expect(choiceChunks[0].choices[0].delta.role).toBe("assistant");
    const pieces = choiceChunks.map((c) => c.choices[0].delta.content).filter((c): c is string => Boolean(c));
    expect(pieces.length).toBeGreaterThanOrEqual(2);
    expect(pieces.join("")).toBe(text);
    const last = choiceChunks.at(-1)!.choices[0];
    expect(last.finish_reason).toBe("stop");
    expect(choiceChunks.slice(0, -1).every((c) => c.choices[0].finish_reason === null)).toBe(true);
  });

  it("splits each tool call's arguments across at least two chunks that reassemble to the scripted JSON", async () => {
    const draft = { pair: "BTC/USD", timeframe: "1h", rules: { fast: 10, slow: 30 }, note: "turtle 🐢 mode" };
    const server = await start([
      {
        reply: {
          toolCalls: [
            { id: "call_draft", name: "draft_strategy", arguments: draft },
            { name: "validate_strategy", arguments: {} },
          ],
        },
      },
    ]);

    const got = await chunks(await post(server, chatBody([SYSTEM, user("Draft BTC")])));

    const fragments = got.flatMap((c) => c.choices.flatMap((choice) => choice.delta.tool_calls ?? []));
    const calls = new Map<number, { id: string; name: string; arguments: string; pieces: number }>();
    for (const frag of fragments) {
      const slot = calls.get(frag.index) ?? { id: "", name: "", arguments: "", pieces: 0 };
      if (frag.id) {
        expect(slot.id).toBe(""); // id and name come once, on the call's first fragment
        slot.id = frag.id;
        expect(frag.type).toBe("function");
      }
      if (frag.function?.name) slot.name += frag.function.name;
      if (frag.function?.arguments) {
        slot.arguments += frag.function.arguments;
        slot.pieces += 1;
      }
      calls.set(frag.index, slot);
    }
    expect([...calls.keys()]).toEqual([0, 1]);
    const first = calls.get(0)!;
    expect(first).toMatchObject({ id: "call_draft", name: "draft_strategy" });
    expect(first.pieces).toBeGreaterThanOrEqual(2);
    expect(JSON.parse(first.arguments)).toEqual(draft);
    const second = calls.get(1)!;
    expect(second.name).toBe("validate_strategy");
    expect(second.id).toMatch(/^call_\w+$/);
    expect(second.id).not.toBe(first.id);
    expect(second.pieces).toBeGreaterThanOrEqual(2);
    expect(JSON.parse(second.arguments)).toEqual({});

    const finish = got.flatMap((c) => c.choices.map((choice) => choice.finish_reason)).filter(Boolean);
    expect(finish).toEqual(["tool_calls"]);
    expect(got.at(-1)!.usage).toEqual({
      prompt_tokens: expect.any(Number),
      completion_tokens: expect.any(Number),
      total_tokens: expect.any(Number),
    });
    expect(got.at(-1)!.usage!.prompt_tokens).toBeGreaterThan(0);
  });

  it("sends no usage chunk when the request does not ask for usage, or when the step withholds it", async () => {
    const server = await start([{ reply: { text: "First answer" } }, { reply: { text: "Second answer", usage: null } }]);

    const unasked = await chunks(await post(server, chatBody([user("one")], { stream_options: undefined })));
    expect(unasked.every((c) => c.choices.length === 1 && c.usage === undefined)).toBe(true);

    const withheld = await chunks(await post(server, chatBody([user("two")])));
    expect(withheld.every((c) => c.choices.length === 1)).toBe(true);
    server.assertScriptDone();
  });

  it("answers steps in order, each only when the request matches its expect", async () => {
    const draftCall = { id: "call_1", type: "function", function: { name: "draft_strategy", arguments: '{"pair":"BTC/USD","timeframe":"1h"}' } };
    const server = await start([
      { name: "draft", expect: { lastUserIncludes: "BTC", toolsInclude: ["set_profile"] }, reply: { toolCalls: [{ id: "call_1", name: "draft_strategy", arguments: { pair: "BTC/USD", timeframe: "1h" } }] } },
      {
        name: "after the draft",
        expect: { toolResult: { name: "draft_strategy", arguments: { pair: "BTC/USD" }, includes: '"ok": true' } },
        reply: { text: "Drafted and valid." },
      },
      { name: "sum up", expect: { toolChoice: "none", systemIncludes: /tool budget/i }, reply: { text: "Here is where things stand." } },
    ]);

    const first = await chunks(await post(server, chatBody([SYSTEM, user("Draft a BTC strategy")])));
    expect(first.some((c) => c.choices[0]?.delta.tool_calls?.[0]?.function?.name === "draft_strategy")).toBe(true);

    const history = [
      SYSTEM,
      user("Draft a BTC strategy"),
      { role: "assistant", content: null, tool_calls: [draftCall] },
      { role: "tool", tool_call_id: "call_1", content: '<tool_result tool="draft_strategy">{"ok": true}</tool_result>' },
    ];
    const second = await chunks(await post(server, chatBody(history)));
    expect(second.map((c) => c.choices[0]?.delta.content ?? "").join("")).toBe("Drafted and valid.");

    const budgetSystem = { role: "system", content: "You are Krell.\n\nThe tool budget for this turn is used." };
    const third = await chunks(await post(server, chatBody([budgetSystem, ...history.slice(1)], { tool_choice: "none" })));
    expect(third.map((c) => c.choices[0]?.delta.content ?? "").join("")).toBe("Here is where things stand.");

    // Steps are numbered from 1, as in every message.
    expect(server.requests().map((r) => [r.kind, r.step, r.error])).toEqual([
      ["chat", 1, null],
      ["chat", 2, null],
      ["chat", 3, null],
    ]);
    server.assertScriptDone();
  });

  it("refuses a request that does not match the next step with an OpenAI-shaped error, records it and keeps the step", async () => {
    const server = await start([{ name: "draft", expect: { lastUserIncludes: "BTC" }, reply: { text: "On it." } }]);

    const refused = await post(server, chatBody([SYSTEM, user("Draft an ETH strategy")]));
    expect(refused.status).toBe(400);
    const body = (await refused.json()) as { error: { message: string; type: string; code: string; param: null } };
    expect(body.error).toEqual({
      message: expect.stringContaining('step 1 "draft": the last user message does not include "BTC"'),
      type: "invalid_request_error",
      code: "scripted_model_mismatch",
      param: null,
    });
    expect(server.requests()).toEqual([
      expect.objectContaining({ kind: "chat", step: null, error: expect.stringContaining("does not include \"BTC\"") }),
    ]);
    expect(server.requests()[0].body).toMatchObject({ messages: [SYSTEM, user("Draft an ETH strategy")] });

    // The step is still next, so the right request is answered.
    await chunks(await post(server, chatBody([SYSTEM, user("Draft a BTC strategy")])));
    expect(server.requests()[1]).toMatchObject({ step: 1, error: null });
    // A recorded refusal still fails the journey.
    expect(() => server.assertScriptDone()).toThrow(/request 1 .*does not include "BTC"/);
  });

  it("refuses a request once the script is used up, and a request that does not stream", async () => {
    const server = await start([{ reply: { text: "Only answer." } }]);
    await chunks(await post(server, chatBody([user("hi")])));

    const extra = await post(server, chatBody([user("hi again")]));
    expect(extra.status).toBe(400);
    expect(((await extra.json()) as { error: { message: string } }).error.message).toMatch(/no script step is left/);

    const batch = await post(server, chatBody([user("no stream")], { stream: false }));
    expect(batch.status).toBe(400);
    expect(((await batch.json()) as { error: { message: string } }).error.message).toMatch(/streams only/);

    const junk = await post(server, "{not json");
    expect(junk.status).toBe(400);

    const unknown = await fetch(`${server.baseUrl}/completions`, { method: "POST", body: "{}" });
    expect(unknown.status).toBe(404);
    expect(((await unknown.json()) as { error: { code: string } }).error.code).toBe("scripted_model_unknown_route");

    expect(server.requests().map((r) => r.error === null)).toEqual([true, false, false, false, false]);
    expect(() => server.assertScriptDone()).toThrow(/scripted model/);
  });

  it("records a reply the server could not write as a refusal, so assertScriptDone fails", async () => {
    const circular: Record<string, unknown> = {};
    circular.self = circular;
    const server = await start([{ reply: { toolCalls: [{ name: "draft_strategy", arguments: circular }] } }]);

    const response = await post(server, chatBody([user("Draft")]));
    expect(response.status).toBe(500);
    expect(server.requests()).toEqual([
      expect.objectContaining({ kind: "chat", error: expect.stringContaining("the scripted model failed") }),
    ]);
    expect(() => server.assertScriptDone()).toThrow(/request 1 .*the scripted model failed/);
  });

  it("assertScriptDone fails while steps remain, naming each one", async () => {
    const server = await start([
      { name: "greet", reply: { text: "Hi." } },
      { name: "draft", reply: { text: "Drafting." } },
      { reply: { text: "Done." } },
    ]);
    expect(() => server.assertScriptDone()).toThrow(/step 1 "greet".*\n.*step 2 "draft".*\n.*step 3 /);

    await chunks(await post(server, chatBody([user("hello")])));
    let message = "";
    try {
      server.assertScriptDone();
    } catch (error) {
      message = (error as Error).message;
    }
    expect(message).not.toContain('"greet"');
    expect(message).toContain('step 2 "draft" was never requested');
    expect(message).toContain("step 3 was never requested");
  });

  it("answers the connection probe itself without using a script step", async () => {
    const server = await start([{ reply: { text: "Scripted turn." } }]);
    const probe = {
      model: SCRIPTED_MODEL_ID,
      messages: [
        { role: "system", content: "This is an automatic connection check. Call the ping tool once. Do not write any text." },
        user("Call the ping tool now."),
      ],
      max_tokens: 512,
      stream: true,
      stream_options: { include_usage: true },
      tools: [tool(PROBE_TOOL)],
    };

    const got = await chunks(await post(server, probe));
    const args = got.flatMap((c) => c.choices.flatMap((choice) => choice.delta.tool_calls ?? []));
    expect(args[0]).toMatchObject({ index: 0, function: { name: PROBE_TOOL } });
    expect(JSON.parse(args.map((a) => a.function?.arguments ?? "").join(""))).toEqual({ reply: "ok" });
    expect(server.requests()).toEqual([expect.objectContaining({ kind: "probe", step: null, error: null })]);
    expect(() => server.assertScriptDone()).toThrow(/step 1 was never requested/);

    // The probe can be scripted instead, when a journey wants a chat-only or failing check.
    const scripted = await start([{ expect: { toolsInclude: [PROBE_TOOL] }, reply: { text: "I can only talk." } }], { probe: "script" });
    const chatOnly = await chunks(await post(scripted, probe));
    expect(chatOnly.map((c) => c.choices[0]?.delta.content ?? "").join("")).toBe("I can only talk.");
    expect(scripted.requests()).toEqual([expect.objectContaining({ kind: "chat", step: 1 })]);
    scripted.assertScriptDone();
  });

  it("records every request body and whether it carried a key, but never the key itself", async () => {
    const server = await start([{ reply: { text: "Answer." } }]);
    await fetch(`${server.baseUrl}/models`, { headers: { authorization: "Bearer sk-journey-sentinel" } });
    await chunks(await post(server, chatBody([user("keyless")])));

    const recorded = server.requests();
    expect(recorded.map((r) => r.authorization)).toEqual([true, false]);
    expect(recorded[1].body).toEqual(chatBody([user("keyless")]));
    expect(JSON.stringify(recorded)).not.toContain("sk-journey-sentinel");
    // requests() hands out copies: a journey cannot rewrite the record.
    (recorded[1].body as { model: string }).model = "edited";
    expect((server.requests()[1].body as { model: string }).model).toBe(SCRIPTED_MODEL_ID);
  });
});

describe("script step matching", () => {
  const history = [
    SYSTEM,
    user("Load BTC candles"),
    {
      role: "assistant",
      content: null,
      tool_calls: [{ id: "c1", type: "function", function: { name: "load_candles", arguments: '{"pair":"BTC/USD","days":30}' } }],
    },
    { role: "tool", tool_call_id: "c1", content: '<tool_result tool="load_candles">{"ok": true, "rows": 720}</tool_result>' },
    user("Now backtest it"),
  ];
  const view = viewRequest(chatBody(history));

  const cases: Array<[string, ScriptedExpect, string | null]> = [
    ["no expect", {}, null],
    ["last user text", { lastUserIncludes: "backtest" }, null],
    ["last user text, regex", { lastUserIncludes: /^Now/ }, null],
    ["last user text, missing", { lastUserIncludes: "Load" }, 'the last user message does not include "Load"'],
    ["system prompt", { systemIncludes: "Krell" }, null],
    ["system prompt, missing", { systemIncludes: /advanced mode/ }, "the system prompt does not include /advanced mode/"],
    ["offered tools", { toolsInclude: ["set_profile", "validate_strategy"] }, null],
    ["offered tools, missing", { toolsInclude: ["arm_paper"] }, 'the request does not offer the tool "arm_paper"'],
    ["tools left out", { toolsExclude: ["arm_live"] }, null],
    ["tools left out, offered", { toolsExclude: ["set_profile"] }, 'the request offers the tool "set_profile"'],
    ["tool choice auto", { toolChoice: "auto" }, null],
    ["tool choice none, missing", { toolChoice: "none" }, 'tool_choice is "auto", not "none"'],
    ["tool result", { toolResult: { name: "load_candles" } }, null],
    ["tool result arguments", { toolResult: { name: "load_candles", arguments: { pair: "BTC/USD" } } }, null],
    [
      "tool result arguments, different",
      { toolResult: { name: "load_candles", arguments: { pair: "ETH/USD" } } },
      'no load_candles result whose call had arguments {"pair":"ETH/USD"}',
    ],
    ["tool result content", { toolResult: { name: "load_candles", includes: '"rows": 720' } }, null],
    [
      "tool result content, different",
      { toolResult: { name: "load_candles", includes: "error" } },
      'no load_candles result whose content includes "error"',
    ],
    ["tool result, absent", { toolResult: { name: "run_backtest" } }, "the history has no result for the tool run_backtest"],
    ["where", { where: (r) => r.messages.length === 5 || "five messages" }, null],
    ["where, refused", { where: (r) => (r.toolNames.length > 5 ? true : "too few tools") }, "too few tools"],
    ["where, false", { where: () => false }, "the where check returned false"],
    [
      "where, throws",
      {
        where: () => {
          throw new Error("no such message");
        },
      },
      "the where check threw: no such message",
    ],
  ];

  it.each(cases)("%s", (_label, expectation, reason) => {
    expect(explainMismatch(expectation, view)).toBe(reason);
  });

  it("reads the request the way a step sees it", () => {
    expect(view).toMatchObject({
      system: "You are Krell, Krellbot's guide.",
      lastUserText: "Now backtest it",
      toolNames: ["set_profile", "validate_strategy"],
      toolChoice: "auto",
    });
    expect(viewRequest({ messages: [{ role: "user", content: [{ type: "text", text: "a" }, { type: "text", text: "b" }] }] }).lastUserText).toBe("ab");
  });
});
