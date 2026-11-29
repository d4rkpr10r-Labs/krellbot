// @vitest-environment node
/**
 * The readers J9 (M39.19) uses on the history the engine sends the scripted
 * model: the `<tool_result>` parser, the call list with each call's answer,
 * the results a person's confirm brought back, and the context-window guard.
 */
import { describe, expect, it } from "vitest";
import { viewRequest, type ScriptStep } from "../../e2e/journey-harness/scripted-model";
import { confirmedResults, promptTokens, seenCalls, unwrapResults, withinContext } from "./krell-first-session-script";

type Message = Record<string, unknown>;

const wrap = (tool: string, result: unknown): string =>
  `<tool_result tool="${tool}">${JSON.stringify(result).replace(/&/g, "\\u0026").replace(/</g, "\\u003c").replace(/>/g, "\\u003e")}</tool_result>`;

function call(id: string, name: string, args: unknown): Message {
  return { id, type: "function", function: { name, arguments: typeof args === "string" ? args : JSON.stringify(args) } };
}

const view = (messages: Message[]) => viewRequest({ messages });

describe("unwrapResults", () => {
  it("parses every wrapped result in order, with its tool name", () => {
    const content = `note ${wrap("read", { ok: true, n: 1 })} between ${wrap("draft", { ok: false, code: "x" })}`;
    expect(unwrapResults(content)).toEqual([
      { tool: "read", result: { ok: true, n: 1 } },
      { tool: "draft", result: { ok: false, code: "x" } },
    ]);
  });

  it("reads the escaped angle brackets and ampersands back as the original text", () => {
    const [only] = unwrapResults(wrap("read", { message: "a <b> & c" }));
    expect(only.result).toEqual({ message: "a <b> & c" });
  });

  it("returns nothing when there is no wrapped result", () => {
    expect(unwrapResults("just words")).toEqual([]);
  });

  it("refuses a wrapped result that is not an object", () => {
    expect(() => unwrapResults(wrap("read", [1, 2]))).toThrow(/read tool result is not an object/);
  });
});

describe("seenCalls", () => {
  const history: Message[] = [
    { role: "system", content: "persona" },
    { role: "user", content: "first" },
    { role: "assistant", content: "", tool_calls: [call("a", "read", {}), call("b", "market_snapshot", { pair: "BTC/USD" })] },
    { role: "tool", tool_call_id: "a", content: wrap("read", { ok: true }) },
    { role: "tool", tool_call_id: "b", content: [{ type: "text", text: wrap("market_snapshot", { ok: false, effect: "refused" }) }] },
    { role: "user", content: "second" },
    { role: "assistant", content: "", tool_calls: [call("c", "draft", '{"pack":{"label":"x"}}'), call("d", "backtest", {})] },
    { role: "tool", tool_call_id: "c", content: wrap("draft", { ok: true }) },
  ];

  it("lists calls in order, each with its arguments, its turn and its answer", () => {
    const calls = seenCalls(view(history));
    expect(calls.map((c) => [c.turn, c.id, c.name])).toEqual([
      [0, "a", "read"],
      [0, "b", "market_snapshot"],
      [1, "c", "draft"],
      [1, "d", "backtest"],
    ]);
    expect(calls[1].args).toEqual({ pair: "BTC/USD" });
    expect(calls[2].args).toEqual({ pack: { label: "x" } });
    expect(calls[0].result).toEqual({ ok: true });
    expect(calls[1].result).toEqual({ ok: false, effect: "refused" });
  });

  it("leaves a call's result null until the engine has answered it", () => {
    const calls = seenCalls(view(history));
    expect(calls[2].result).toEqual({ ok: true });
    expect(calls[3].result).toBeNull();
  });

  it("does not count a tool message that answers no call", () => {
    const calls = seenCalls(view([{ role: "user", content: "hi" }, { role: "tool", tool_call_id: "ghost", content: wrap("read", { ok: true }) }]));
    expect(calls).toEqual([]);
  });

  it("counts a user note, such as a confirm note, as the start of a new turn", () => {
    const calls = seenCalls(
      view([
        { role: "user", content: "one" },
        { role: "assistant", content: "", tool_calls: [call("a", "read", {})] },
        { role: "tool", tool_call_id: "a", content: wrap("read", { ok: true }) },
        { role: "user", content: `The person pressed Confirm. ${wrap("paper_arm", { ok: true })}` },
        { role: "assistant", content: "", tool_calls: [call("b", "read", {})] },
      ]),
    );
    expect(calls.map((c) => c.turn)).toEqual([0, 1]);
  });
});

describe("confirmedResults", () => {
  it("returns the results a person's confirm brought back, from user messages only", () => {
    const results = confirmedResults(
      view([
        { role: "user", content: "hello" },
        { role: "tool", tool_call_id: "a", content: wrap("read", { ok: true }) },
        { role: "user", content: `pressed Confirm on the paper_arm card ${wrap("paper_arm", { ok: true, code: "armed" })}` },
      ]),
    );
    expect(results).toEqual([{ tool: "paper_arm", result: { ok: true, code: "armed" } }]);
  });

  it("returns an empty list when no user message carries a result", () => {
    expect(confirmedResults(view([{ role: "user", content: "hello" }]))).toEqual([]);
  });
});

describe("withinContext", () => {
  const steps: ScriptStep[] = [
    { name: "plain", reply: { text: "ok" } },
    { name: "checked", expect: { where: (v) => (v.lastUserText === "no" ? "the last user said no" : true) }, reply: { text: "ok" } },
  ];
  const small = view([{ role: "user", content: "hi" }]);
  const big = view([{ role: "user", content: "x".repeat(4_000) }]);

  it("lets a request through when it is inside the window", () => {
    const guarded = withinContext(steps, 1_000);
    expect(guarded[0].expect?.where?.(small)).toBe(true);
  });

  it("refuses a request over the window, naming the window and the size", () => {
    const guarded = withinContext(steps, 500);
    expect(promptTokens(big)).toBeGreaterThan(500);
    expect(guarded[0].expect?.where?.(big)).toMatch(/about \d+ tokens, over the model's 500-token context window/);
  });

  it("keeps the step's own check for a request inside the window", () => {
    const guarded = withinContext(steps, 1_000);
    expect(guarded[1].expect?.where?.(view([{ role: "user", content: "no" }]))).toBe("the last user said no");
    expect(guarded[1].expect?.where?.(small)).toBe(true);
  });

  it("keeps each step's name and reply", () => {
    expect(withinContext(steps, 1_000).map((s) => [s.name, s.reply])).toEqual(steps.map((s) => [s.name, s.reply]));
  });
});
