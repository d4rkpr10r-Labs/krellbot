/**
 * The context ring (M39.8, owner decision 6). Contract: KRELL-SIGNAL-20261010.
 *
 * The chat shows only a small ring in the composer footer: the last reported
 * request's input tokens over the model's context window, both exactly as
 * the engine's `usage` event carried them. It hides when the window is
 * unknown, when the last request was not reported, and after a reload or a
 * clear until a request reports again: it never shows a stale or estimated
 * number. The "Token budget reached" line stays in the chat.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { toContext } from "./client";
import { ContextRing, contextLabel } from "./ContextRing";
import { KrellConversationProvider } from "./KrellConversationProvider";
import { KrellView } from "./KrellView";

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

const here = dirname(fileURLToPath(import.meta.url));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const BUDGET_TEXT = "Token budget reached. Raise it in Settings → Agents & limits.";
const CONNECTION = {
  id: "c_aaaaaaaaaaaa",
  label: "OpenAI",
  host: "api.openai.com",
  model: "gpt-test",
  capability: "tools",
};

/** The person's own locale grouping, as the ring formats it. */
const n = (value: number): string => new Intl.NumberFormat().format(value);

function budget(overrides: Record<string, unknown> = {}) {
  return {
    conversation_used: 0,
    conversation_limit: 200000,
    month_used: 0,
    month_limit: 2000000,
    exhausted: false,
    reason: null,
    ...overrides,
  };
}

let nextId = 1;

function greeted() {
  const row = (role: string, payload: Record<string, unknown>) => {
    nextId += 1;
    return { id: nextId, role, payload, ts: 1_700_000_000 + nextId };
  };
  return [
    row("notice", { kind: "disclosure", text: "Sent to OpenAI.", connection: CONNECTION }),
    row("notice", { kind: "opening", text: "Hi, I'm Krell.", question: "Standard or advanced?", quick_replies: [] }),
  ];
}

function conversation(budgetBody: unknown = budget(), connection: unknown = CONNECTION) {
  return {
    schema_version: "1",
    ok: true,
    effect: "unchanged",
    messages: greeted(),
    profile: { mode: "standard", answers: {} },
    budget: budgetBody,
    connection,
    disclosure: "Sent to OpenAI.",
  };
}

function usage(fields: Record<string, unknown>) {
  return { type: "usage", reported: true, input_tokens: 18240, output_tokens: 312, context_window: 128000, ...fields };
}

function sseResponse(events: Array<Record<string, unknown>>): Response {
  const body = events
    .map((event, i) => `id: ${i + 1}\r\nevent: ${String(event.type)}\r\ndata: ${JSON.stringify(event)}\r\n\r\n`)
    .join("");
  return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

/** Each message gets the next scripted stream; the conversation read answers `read()`. */
function installEngine(streams: Array<Array<Record<string, unknown>>>, read: () => unknown = () => conversation()) {
  const queue = [...streams];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/v1/krell/messages") {
        const events = queue.shift() ?? [];
        return sseResponse([...events, { type: "done" }]);
      }
      if (path === "/api/v1/krell/conversation" && init?.method === "DELETE") {
        return jsonResponse({ schema_version: "1", ok: true, effect: "changed" });
      }
      if (path === "/api/v1/krell/start") return sseResponse([{ type: "done" }]);
      return jsonResponse(read());
    }),
  );
}

function renderTab() {
  return render(
    <KrellConversationProvider surface="tab">
      <KrellView />
    </KrellConversationProvider>,
  );
}

async function send(text: string): Promise<void> {
  fireEvent.change(await screen.findByTestId("krell-input"), { target: { value: text } });
  fireEvent.click(screen.getByTestId("krell-send"));
  await waitFor(() => expect(screen.queryByText("Krell is answering…")).toBeNull());
}

function ring(): HTMLElement | null {
  return screen.queryByTestId("krell-context-ring");
}

describe("The context ring's numbers", () => {
  it("reads 'N of W tokens in context (P%)' with the person's locale grouping", () => {
    expect(contextLabel({ inputTokens: 18240, contextWindow: 128000 })).toBe(
      `${n(18240)} of ${n(128000)} tokens in context (14%)`,
    );
  });

  it("never rounds up to a fuller context than it is, and says <1% for a sliver", () => {
    expect(contextLabel({ inputTokens: 127999, contextWindow: 128000 })).toBe(
      `${n(127999)} of ${n(128000)} tokens in context (99%)`,
    );
    expect(contextLabel({ inputTokens: 128000, contextWindow: 128000 })).toBe(
      `${n(128000)} of ${n(128000)} tokens in context (100%)`,
    );
    expect(contextLabel({ inputTokens: 12, contextWindow: 200000 })).toBe(
      `${n(12)} of ${n(200000)} tokens in context (<1%)`,
    );
    expect(contextLabel({ inputTokens: 0, contextWindow: 200000 })).toBe(
      `${n(0)} of ${n(200000)} tokens in context (0%)`,
    );
  });

  it("takes its numbers only from a reported usage event with a known window", () => {
    expect(toContext(usage({}))).toEqual({ inputTokens: 18240, contextWindow: 128000 });
    expect(toContext(usage({ reported: false, input_tokens: null, output_tokens: null, context_window: null }))).toBeNull();
    // A reported call with an unknown window hides the ring too: nothing is guessed.
    expect(toContext(usage({ context_window: null }))).toBeNull();
    expect(toContext(usage({ context_window: 0 }))).toBeNull();
    expect(toContext(usage({ context_window: 1.5 }))).toBeNull();
    expect(toContext(usage({ input_tokens: null }))).toBeNull();
    expect(toContext(usage({ input_tokens: -1 }))).toBeNull();
    expect(toContext(usage({ input_tokens: "18240" }))).toBeNull();
    expect(toContext(usage({ reported: "true" }))).toBeNull();
    expect(toContext({ type: "usage", input_tokens: 18240, context_window: 128000 })).toBeNull();
  });

  it("has an accessible name and a tooltip with the same numbers, and draws the share as its arc", () => {
    render(<ContextRing context={{ inputTokens: 32000, contextWindow: 128000 }} />);
    const text = `${n(32000)} of ${n(128000)} tokens in context (25%)`;
    const shown = screen.getByRole("img", { name: text });
    expect(shown.getAttribute("data-testid")).toBe("krell-context-ring");
    expect(screen.getByTestId("krell-context-tip").textContent).toBe(text);
    // Reachable by keyboard, so the tooltip is not mouse-only.
    expect(shown.tabIndex).toBe(0);
    const arc = shown.querySelector<SVGCircleElement>(".kbot-krell__context-arc");
    expect(arc).not.toBeNull();
    const [filled, total] = (arc?.getAttribute("stroke-dasharray") ?? "").split(" ").map(Number);
    expect(filled / total).toBeCloseTo(0.25, 5);
  });

  it("fills the arc no further than the whole ring", () => {
    render(<ContextRing context={{ inputTokens: 150000, contextWindow: 128000 }} />);
    const arc = screen.getByTestId("krell-context-ring").querySelector(".kbot-krell__context-arc");
    const [filled, total] = (arc?.getAttribute("stroke-dasharray") ?? "").split(" ").map(Number);
    expect(filled).toBeCloseTo(total, 5);
  });
});

describe("The context ring in the chat", () => {
  it("shows the last reported request's input over the model's window, in the composer footer", async () => {
    installEngine([
      [
        { type: "message_done", text: "First." },
        usage({ input_tokens: 9000 }),
        { type: "message_done", text: "Second." },
        usage({ input_tokens: 18240, output_tokens: 40 }),
      ],
    ]);
    renderTab();
    await screen.findByTestId("krell-input");
    expect(ring()).toBeNull();

    await send("Hi");
    const shown = await screen.findByTestId("krell-context-ring");
    expect(shown.getAttribute("aria-label")).toBe(`${n(18240)} of ${n(128000)} tokens in context (14%)`);
    // In the footer under the composer, beside the disclosure.
    const footer = shown.closest(".kbot-krell__composer-foot");
    expect(footer).not.toBeNull();
    expect(footer?.contains(screen.getByTestId("krell-disclosure"))).toBe(true);
    const form = screen.getByTestId("krell-input").closest("form");
    expect(form?.compareDocumentPosition(footer as Node)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    // The chat shows no usage rows.
    expect(screen.queryByTestId("krell-budget")).toBeNull();
    expect(screen.queryByText(/This conversation/)).toBeNull();
  });

  it("hides when the model's window is unknown", async () => {
    installEngine([[{ type: "message_done", text: "Hi." }, usage({ context_window: null })]]);
    renderTab();
    await send("Hi");
    await screen.findByText("Hi.");
    expect(ring()).toBeNull();
  });

  it("hides once a request the provider did not report follows, never showing the older number", async () => {
    installEngine([
      [{ type: "message_done", text: "Hi." }, usage({})],
      [
        { type: "message_done", text: "Again." },
        { type: "usage", reported: false, input_tokens: null, output_tokens: null, context_window: null },
      ],
      [{ type: "message_done", text: "Third." }, usage({ input_tokens: 20000 })],
    ]);
    renderTab();
    await send("Hi");
    expect(await screen.findByTestId("krell-context-ring")).toBeDefined();

    await send("Again");
    await screen.findByText("Again.");
    expect(ring()).toBeNull();

    await send("Third");
    expect((await screen.findByTestId("krell-context-ring")).getAttribute("aria-label")).toBe(
      `${n(20000)} of ${n(128000)} tokens in context (15%)`,
    );
  });

  it("starts hidden after a reload, until a request reports again", async () => {
    installEngine([[{ type: "message_done", text: "Hi." }, usage({})]]);
    const first = renderTab();
    await send("Hi");
    expect(await screen.findByTestId("krell-context-ring")).toBeDefined();
    first.unmount();

    renderTab();
    await screen.findByTestId("krell-input");
    expect(ring()).toBeNull();
  });

  it("goes away when the conversation is cleared", async () => {
    installEngine([[{ type: "message_done", text: "Hi." }, usage({})]]);
    renderTab();
    await send("Hi");
    expect(await screen.findByTestId("krell-context-ring")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Clear conversation" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, clear" }));
    await waitFor(() => expect(ring()).toBeNull());
  });

  it("goes away when the conversation now runs on another model", async () => {
    let connection: Record<string, unknown> = CONNECTION;
    installEngine(
      [[{ type: "message_done", text: "Hi." }, usage({})], [{ type: "error", code: "provider_unavailable", message: "Down." }]],
      () => conversation(budget(), connection),
    );
    renderTab();
    await send("Hi");
    expect(await screen.findByTestId("krell-context-ring")).toBeDefined();
    // A first-answer error makes the provider read the thread again, which now names another model.
    connection = { ...CONNECTION, model: "gpt-bigger" };
    await send("Again");
    await screen.findByText("Down.");
    await waitFor(() => expect(ring()).toBeNull());
  });

  it("keeps the 'Token budget reached' line in the chat, from the conversation read and from budget events", async () => {
    installEngine(
      [[{ type: "message_done", text: "Hi." }, { type: "budget", ...budget({ conversation_used: 1500 }) }]],
      () => conversation(budget({ month_used: 2000000, exhausted: true, reason: "month" })),
    );
    renderTab();
    expect(await screen.findByText(BUDGET_TEXT)).toBeDefined();
    expect(screen.getByTestId("krell-budget-reached").textContent).toBe(BUDGET_TEXT);
    await send("Hi");
    await screen.findByText("Hi.");
    expect(screen.queryByText(BUDGET_TEXT)).toBeNull();
  });
});

describe("The context ring's styles", () => {
  const css = readFileSync(join(here, "krell.css"), "utf8");

  function rule(selector: string): string {
    const start = css.indexOf(`${selector} {`);
    expect(start, `${selector} has a rule in krell.css`).toBeGreaterThanOrEqual(0);
    return css.slice(start, css.indexOf("}", start));
  }

  it("uses Signal tokens only: a line-coloured track, a seafoam arc and caution when nearly full", () => {
    expect(rule(".kbot-krell__context-track")).toContain("var(--line)");
    expect(rule(".kbot-krell__context-arc")).toContain("var(--seafoam)");
    expect(rule('.kbot-krell__context[data-level="high"] .kbot-krell__context-arc')).toContain(
      "var(--caution-text)",
    );
    const ringRules = css.slice(css.indexOf("/* Context ring"), css.indexOf("/* End context ring */"));
    expect(ringRules).not.toMatch(/#[0-9a-f]{3,8}\b/i);
  });
});
