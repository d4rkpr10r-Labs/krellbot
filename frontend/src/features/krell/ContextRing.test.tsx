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

function conversation(budgetBody: unknown = budget(), connection: unknown = CONNECTION, context: unknown = null) {
  return {
    schema_version: "1",
    ok: true,
    effect: "unchanged",
    messages: greeted(),
    profile: { mode: "standard", answers: {} },
    budget: budgetBody,
    connection,
    disclosure: "Sent to OpenAI.",
    context,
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

function tip(): HTMLElement | null {
  return screen.queryByTestId("krell-context-tip");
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

  it("is a button named with the numbers, its tip reads the same, and its arc draws the share", () => {
    render(<ContextRing context={{ inputTokens: 32000, contextWindow: 128000 }} />);
    const text = `${n(32000)} of ${n(128000)} tokens in context (25%)`;
    const shown = screen.getByRole("button", { name: text });
    expect(shown.getAttribute("data-testid")).toBe("krell-context-ring");
    expect(shown.getAttribute("type")).toBe("button");
    expect(tip()).toBeNull();
    fireEvent.click(shown);
    expect(tip()?.textContent).toBe(text);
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

describe("The context ring's tip", () => {
  const CONTEXT = { inputTokens: 18240, contextWindow: 128000 };
  const TEXT = `${n(18240)} of ${n(128000)} tokens in context (14%)`;

  function renderRing() {
    render(
      <div>
        <ContextRing context={CONTEXT} />
        <button type="button">Elsewhere</button>
      </div>,
    );
    const button = screen.getByRole("button", { name: TEXT });
    return { button, wrapper: button.parentElement as HTMLElement };
  }

  it("opens on a tap, as on a phone, and a second tap closes it", () => {
    const { button, wrapper } = renderRing();
    // A tap: a touch pointer (no hover), then the press.
    fireEvent.pointerEnter(wrapper, { pointerType: "touch" });
    expect(tip()).toBeNull();
    fireEvent.click(button);
    expect(tip()?.textContent).toBe(TEXT);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(button);
    expect(tip()).toBeNull();
    expect(button.getAttribute("aria-expanded")).toBe("false");
  });

  it("opens from the keyboard and closes on Escape", () => {
    const { button } = renderRing();
    button.focus();
    fireEvent.click(button); // Enter or Space on a button
    expect(tip()).not.toBeNull();
    fireEvent.keyDown(button, { key: "Escape" });
    expect(tip()).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  it("closes on Escape even when focus is elsewhere, and when hover opened it", () => {
    const { wrapper } = renderRing();
    fireEvent.pointerEnter(wrapper, { pointerType: "mouse" });
    expect(tip()).not.toBeNull();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(tip()).toBeNull();
    // It stays closed while the pointer stays, and hover opens it again once the pointer has left.
    fireEvent.pointerLeave(wrapper, { pointerType: "mouse" });
    fireEvent.pointerEnter(wrapper, { pointerType: "mouse" });
    expect(tip()).not.toBeNull();
  });

  it("closes when focus leaves the ring", () => {
    const { button } = renderRing();
    button.focus();
    fireEvent.click(button);
    expect(tip()).not.toBeNull();
    fireEvent.blur(button);
    screen.getByRole("button", { name: "Elsewhere" }).focus();
    expect(tip()).toBeNull();
  });

  it("closes a tapped-open tip on a press outside the ring, as Safari never blurs the button", () => {
    const { button } = renderRing();
    // Safari: a tap opens it without focusing the button, so no blur will come.
    fireEvent.click(button);
    expect(document.activeElement).not.toBe(button);
    expect(tip()).not.toBeNull();
    // A press on the ring or on its tip leaves it open.
    fireEvent.pointerDown(button, { pointerType: "touch" });
    expect(tip()).not.toBeNull();
    fireEvent.pointerDown(tip() as HTMLElement, { pointerType: "touch" });
    expect(tip()).not.toBeNull();
    // A press anywhere else closes it.
    fireEvent.pointerDown(screen.getByRole("button", { name: "Elsewhere" }), { pointerType: "touch" });
    expect(tip()).toBeNull();
    fireEvent.pointerDown(document.body, { pointerType: "touch" });
    expect(tip()).toBeNull();
  });

  it("listens for outside presses only while the tip is pinned open, and stops on close and unmount", () => {
    const added = vi.spyOn(document, "addEventListener");
    const removed = vi.spyOn(document, "removeEventListener");
    const pointerdowns = (spy: typeof added) => spy.mock.calls.filter(([type]) => type === "pointerdown").length;
    const view = render(<ContextRing context={CONTEXT} />);
    const button = screen.getByRole("button", { name: TEXT });
    expect(pointerdowns(added)).toBe(0);

    fireEvent.click(button);
    expect(pointerdowns(added)).toBe(1);
    fireEvent.click(button); // unpinned
    expect(pointerdowns(removed)).toBe(1);

    fireEvent.click(button);
    expect(pointerdowns(added)).toBe(2);
    view.unmount();
    expect(pointerdowns(removed)).toBe(2);
  });

  it("opens on mouse hover and stays open while the pointer moves onto the tip itself", () => {
    const { wrapper } = renderRing();
    fireEvent.pointerEnter(wrapper, { pointerType: "mouse" });
    const shown = tip();
    expect(shown?.textContent).toBe(TEXT);
    // The tip is inside the hovered area, so moving onto it is no pointer leave.
    expect(wrapper.contains(shown)).toBe(true);
    fireEvent.pointerLeave(wrapper, { pointerType: "mouse" });
    expect(tip()).toBeNull();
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

  it("fills from the conversation read after a reload, with the engine's numbers", async () => {
    installEngine([], () => conversation(budget(), CONNECTION, { input_tokens: 18240, context_window: 128000 }));
    renderTab();
    const shown = await screen.findByTestId("krell-context-ring");
    expect(shown.getAttribute("aria-label")).toBe(`${n(18240)} of ${n(128000)} tokens in context (14%)`);
  });

  it("stays hidden after a reload when the engine sends no context, and never keeps an older number", async () => {
    let reloaded: unknown = { input_tokens: 18240, context_window: 128000 };
    installEngine([[{ type: "error", code: "provider_unavailable", message: "Down." }]], () =>
      conversation(budget(), CONNECTION, reloaded),
    );
    renderTab();
    expect(await screen.findByTestId("krell-context-ring")).toBeDefined();
    // A first-answer error makes the provider read the thread again; the engine now sends no context.
    reloaded = null;
    await send("Hi");
    await screen.findByText("Down.");
    await waitFor(() => expect(ring()).toBeNull());

    cleanup();
    for (const bad of [null, { input_tokens: 18240 }, { input_tokens: 18240, context_window: 0 }, { input_tokens: -1, context_window: 9 }]) {
      reloaded = bad;
      const view = renderTab();
      await screen.findByTestId("krell-input");
      expect(ring()).toBeNull();
      view.unmount();
    }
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

  it("follows the engine's read over a live number: another model's read sends no context, so it goes", async () => {
    let connection: Record<string, unknown> = CONNECTION;
    installEngine(
      [[{ type: "message_done", text: "Hi." }, usage({})], [{ type: "error", code: "provider_unavailable", message: "Down." }]],
      () => conversation(budget(), connection, null),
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

  it("lets the tip take the pointer, bridges the gap to the ring, and gives the button a touch-size target", () => {
    const ringRules = css.slice(css.indexOf("/* Context ring"), css.indexOf("/* End context ring */"));
    expect(ringRules).not.toContain("pointer-events: none");
    expect(ringRules).not.toContain(":hover");
    expect(rule(".kbot-krell__context-tip::after")).toContain('content: ""');
    expect(rule(".kbot-krell__context-button")).toContain("width: 34px");
    const phone = ringRules.slice(ringRules.indexOf("@media (max-width: 640px)"));
    expect(phone).toContain("width: 44px");
    expect(phone).toContain("height: 44px");
  });
});
