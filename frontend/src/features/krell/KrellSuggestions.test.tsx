/**
 * Krell's suggested replies (M39.7). Contract: KRELL-SIGNAL-20261010.
 *
 * Krell may offer up to three short replies. The engine stores them on her
 * message (`quick_replies`, each `{text, action}`) and sends them live as a
 * `quick_replies` event after it. The workstation shows only the latest
 * Krell message's replies. Hers always fill: lighter "Suggested:" plain-text
 * chips, whose press adds the reply to the composer (after the draft and one
 * space) and sends nothing. They hide while a confirm card can still be
 * pressed. Only the engine's Keep going sends, as a button. They go once the
 * person sends anything. The composer's "Ask Krell about Krellbot"
 * placeholder shows only before the person's first message.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { KrellConversationProvider } from "./KrellConversationProvider";
import { KrellView } from "./KrellView";

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const CONNECTION = {
  id: "c_aaaaaaaaaaaa",
  label: "Anthropic",
  host: "api.anthropic.com",
  model: "claude-test",
  capability: "tools",
};
const OPENING = "Hi, I'm Krell.";
const PLACEHOLDER = "Ask Krell about Krellbot";
const TICKET = "tkt_suggestions_test";
const SUGGEST_OK = {
  schema_version: "1",
  ok: true,
  effect: "unchanged",
  tool: "suggest_replies",
  actor: "krell",
  labels: [],
};

let nextId = 1;

function stored(role: string, payload: Record<string, unknown>) {
  nextId += 1;
  return { id: nextId, role, payload, ts: 1_700_000_000 + nextId };
}

/** The disclosure and the opening, before the person has said anything. */
function opened() {
  return [
    stored("notice", {
      kind: "disclosure",
      text: "Your conversation with Krell is sent to Anthropic (api.anthropic.com).",
      connection: { id: CONNECTION.id, label: "Anthropic", host: "api.anthropic.com", model: "claude-test" },
    }),
    stored("notice", { kind: "opening", text: OPENING, question: "Standard or advanced?", quick_replies: [] }),
  ];
}

/** Krell's replies as the engine stores and sends them: each fills the composer. */
function fills(...replies: string[]) {
  return replies.map((text) => ({ text, action: "fill" }));
}

/** Krell's answer with suggested replies, as the engine stores it: the call, then its ok answer. */
function suggestingAnswer(text: string, replies: unknown[]) {
  const callId = `call_s${nextId}`;
  return [
    stored("assistant", {
      text,
      tool_calls: [{ id: callId, name: "suggest_replies", arguments: { replies } }],
      quick_replies: replies,
    }),
    stored("tool", { tool_call_id: callId, name: "suggest_replies", result: SUGGEST_OK }),
  ];
}

function confirmRequest(expiresAt: number): Record<string, unknown> {
  return {
    tool: "paper_arm",
    params: { venue: "kraken", pair: "SUI/USD", paper_balance: "500" },
    estimate: { cost: "heavy", bars: null, packs: 1, seconds: 120, result_tokens: 6000 },
    limits: { max_paper_balance: "1000", require_daily_loss_limit: true },
    expires_at: expiresAt,
    pack_sha256: "a".repeat(64),
  };
}

function inFuture(): number {
  return Math.floor(Date.now() / 1000) + 600;
}

function cardResult(expiresAt = inFuture()) {
  return {
    ok: false,
    effect: "needs_confirm",
    code: "agent_confirm_required",
    message: "This call needs the person's confirm.",
    tool: "paper_arm",
    labels: ["paper"],
    confirm: { ticket_id: TICKET, ...confirmRequest(expiresAt) },
  };
}

/** A turn that ended on a confirm card, stored with replies beside it (as no engine stores them now). */
function cardTurn(expiresAt = inFuture()) {
  return [
    stored("user", { text: "Arm it on paper." }),
    stored("assistant", {
      text: "Check the card.",
      tool_calls: [
        { id: "call_arm", name: "paper_arm", arguments: { venue: "kraken" } },
        { id: "call_sg", name: "suggest_replies", arguments: { replies: ["Confirm", "Not now"] } },
      ],
      quick_replies: fills("Confirm", "Not now"),
    }),
    stored("tool", { tool_call_id: "call_arm", name: "paper_arm", result: cardResult(expiresAt) }),
    stored("tool", { tool_call_id: "call_sg", name: "suggest_replies", result: SUGGEST_OK }),
  ];
}

function conversation(messages: unknown[], mode: string | null = "standard") {
  return {
    schema_version: "1",
    ok: true,
    effect: "unchanged",
    messages,
    profile: { mode, answers: {} },
    budget: null,
    connection: CONNECTION,
    disclosure: "Your conversation with Krell is sent to Anthropic (api.anthropic.com).",
  };
}

function frame(event: Record<string, unknown>, id: number): string {
  return `id: ${id}\r\nevent: ${String(event.type)}\r\ndata: ${JSON.stringify(event)}\r\n\r\n\r\n`;
}

function sseResponse(events: Array<Record<string, unknown>>): Response {
  return new Response(events.map((event, i) => frame(event, i + 1)).join(""), {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

type Call = { method: string; path: string; body: unknown };

function installFetch(handler: (call: Call) => Response | Promise<Response>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const call: Call = {
        method: init?.method ?? "GET",
        path: String(input),
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
      };
      calls.push(call);
      return handler(call);
    }),
  );
  return calls;
}

function renderTab() {
  return render(
    <KrellConversationProvider surface="tab">
      <KrellView />
    </KrellConversationProvider>,
  );
}

function chips(): HTMLElement | null {
  return screen.queryByRole("group", { name: "Suggested replies" });
}

function chipLabels(): string[] {
  const group = chips();
  return group ? within(group).getAllByRole("button").map((button) => button.textContent ?? "") : [];
}

function chip(name: string): HTMLButtonElement {
  return within(chips() as HTMLElement).getByRole("button", { name }) as HTMLButtonElement;
}

function input(): HTMLTextAreaElement {
  return screen.getByTestId("krell-input") as HTMLTextAreaElement;
}

function type(text: string): void {
  fireEvent.change(input(), { target: { value: text } });
}

function posts(calls: Call[]): Array<[string, unknown]> {
  return calls.filter((c) => c.method === "POST").map((c) => [c.path, c.body]);
}

describe("Krell's suggested replies", () => {
  it("shows the latest message's replies as lighter plain-text chips, with no step for the call", async () => {
    const tricky = "<b>Show me</b> & <img src=x onerror=alert(1)>";
    installFetch(() =>
      jsonResponse(
        conversation([
          ...opened(),
          stored("user", { text: "What next?" }),
          ...suggestingAnswer("A few ideas.", fills(tricky, "Run a backtest")),
        ]),
      ),
    );
    renderTab();
    await screen.findByText("A few ideas.");

    await waitFor(() => expect(chips()).not.toBeNull());
    const group = chips() as HTMLElement;
    expect(chipLabels()).toEqual([tricky, "Run a backtest"]);
    // Plain text: the reply's markup is shown as characters, never parsed.
    expect(group.querySelector("b, img")).toBeNull();
    // Lighter chips after a "Suggested:" label, never the engine's buttons, so they cannot pass for a control.
    expect(within(group).getByText("Suggested:")).toBeDefined();
    for (const button of within(group).getAllByRole("button")) {
      expect(button.className).toContain("kbot-krell__chip");
      expect(button.className).not.toContain("kbot-krell__btn");
      expect(button.className).not.toContain("kbot-krell__go");
    }
    expect(screen.queryByRole("group", { name: "Carry on" })).toBeNull();
    // suggest_replies changes nothing, so the log shows no step for it.
    expect(screen.queryByRole("button", { name: /\bsteps?\b/ })).toBeNull();
    expect(screen.queryByText(/suggest_replies/)).toBeNull();
  });

  it("fills an empty composer on a press and sends nothing until the person does", async () => {
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        return sseResponse([{ type: "message_done", text: "Here is how." }, { type: "done" }]);
      }
      return jsonResponse(
        conversation([...opened(), stored("user", { text: "Hi" }), ...suggestingAnswer("Hello!", fills("Show me fees"))]),
      );
    });
    renderTab();
    await screen.findByText("Hello!");

    fireEvent.click(chip("Show me fees"));

    expect(input().value).toBe("Show me fees");
    expect(document.activeElement).toBe(input());
    expect(posts(calls)).toEqual([]);
    // The chips stay until something is sent.
    expect(chipLabels()).toEqual(["Show me fees"]);

    fireEvent.click(screen.getByTestId("krell-send"));

    await screen.findByText("Here is how.");
    expect(posts(calls)).toEqual([["/api/v1/krell/messages", { text: "Show me fees" }]]);
  });

  it("adds the reply after what the person typed, with one space, and never overwrites it", async () => {
    const calls = installFetch(() =>
      jsonResponse(
        conversation([
          ...opened(),
          stored("user", { text: "Hi" }),
          ...suggestingAnswer("Hello!", fills("show me fees", "and the stop")),
        ]),
      ),
    );
    renderTab();
    await screen.findByText("Hello!");
    type("Before you go,  ");

    fireEvent.click(chip("show me fees"));
    expect(input().value).toBe("Before you go, show me fees");
    expect(input().selectionStart).toBe(input().value.length);

    fireEvent.click(chip("and the stop"));
    expect(input().value).toBe("Before you go, show me fees and the stop");
    expect(posts(calls)).toEqual([]);
  });

  it("treats her Keep going like any of her replies: it fills, and only the engine's sends", async () => {
    const calls = installFetch(() =>
      jsonResponse(
        conversation([...opened(), stored("user", { text: "Hi" }), ...suggestingAnswer("More?", fills("Keep going"))]),
      ),
    );
    renderTab();
    await screen.findByText("More?");

    expect(screen.queryByRole("group", { name: "Carry on" })).toBeNull();
    fireEvent.click(chip("Keep going"));
    expect(input().value).toBe("Keep going");
    expect(posts(calls)).toEqual([]);
  });

  it("reads replies stored as plain text, from before actions were stored, as replies that fill", async () => {
    installFetch(() =>
      jsonResponse(
        conversation([
          ...opened(),
          stored("user", { text: "Hi" }),
          ...suggestingAnswer("Hello!", ["Older idea", "Another"]),
        ]),
      ),
    );
    renderTab();
    await screen.findByText("Hello!");
    expect(chipLabels()).toEqual(["Older idea", "Another"]);
    expect(screen.queryByRole("group", { name: "Carry on" })).toBeNull();
  });

  it("shows only the latest Krell message's replies, live and after a reload", async () => {
    let turn = 0;
    installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        turn += 1;
        if (turn === 1) {
          return sseResponse([
            { type: "text_delta", text: "Try these." },
            { type: "message_done", text: "Try these." },
            { type: "quick_replies", quick_replies: fills("Newer idea", "Another") },
            { type: "done" },
          ]);
        }
        return sseResponse([{ type: "message_done", text: "No ideas this time." }, { type: "done" }]);
      }
      return jsonResponse(
        conversation([...opened(), stored("user", { text: "Hi" }), ...suggestingAnswer("Hello!", fills("Older idea"))]),
      );
    });
    renderTab();
    await screen.findByText("Hello!");
    expect(chipLabels()).toEqual(["Older idea"]);

    type("Ideas?");
    fireEvent.click(screen.getByTestId("krell-send"));
    await screen.findByText("Try these.");
    await waitFor(() => expect(chipLabels()).toEqual(["Newer idea", "Another"]));

    // A later message with no replies of its own leaves none on screen: older ones never come back.
    type("More?");
    fireEvent.click(screen.getByTestId("krell-send"));
    await screen.findByText("No ideas this time.");
    await waitFor(() => expect(screen.queryByText("Krell is answering…")).toBeNull());
    expect(chips()).toBeNull();
  });

  it("shows no replies after a reload when Krell's latest message has none", async () => {
    installFetch(() =>
      jsonResponse(
        conversation([
          ...opened(),
          stored("user", { text: "Hi" }),
          ...suggestingAnswer("Hello!", fills("Older idea")),
          stored("user", { text: "Thanks" }),
          stored("assistant", { text: "Any time.", tool_calls: [] }),
        ]),
      ),
    );
    renderTab();
    await screen.findByText("Any time.");
    expect(chips()).toBeNull();
  });

  it("shows no replies after a reload when the person spoke last", async () => {
    installFetch(() =>
      jsonResponse(
        conversation([
          ...opened(),
          stored("user", { text: "Hi" }),
          ...suggestingAnswer("Hello!", fills("Older idea")),
          stored("user", { text: "Still there?" }),
        ]),
      ),
    );
    renderTab();
    await screen.findByText("Still there?");
    expect(chips()).toBeNull();
  });

  it("hides the chips as soon as the person sends anything", async () => {
    let answer: (response: Response) => void = () => {};
    installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        return new Promise<Response>((resolve) => {
          answer = resolve;
        });
      }
      return jsonResponse(
        conversation([...opened(), stored("user", { text: "Hi" }), ...suggestingAnswer("Hello!", fills("Show me fees"))]),
      );
    });
    renderTab();
    await screen.findByText("Hello!");
    expect(chipLabels()).toEqual(["Show me fees"]);

    type("Something else");
    fireEvent.click(screen.getByTestId("krell-send"));

    await waitFor(() => expect(chips()).toBeNull());
    expect(screen.getByText("Krell is answering…")).toBeDefined();

    await act(async () => {
      answer(sseResponse([{ type: "message_done", text: "Sure." }, { type: "done" }]));
    });
    await screen.findByText("Sure.");
    await waitFor(() => expect(screen.queryByText("Krell is answering…")).toBeNull());
    expect(chips()).toBeNull();
  });

  it("hides her replies while a confirm card can be pressed, after a reload", async () => {
    installFetch(() => jsonResponse(conversation([...opened(), ...cardTurn()])));
    renderTab();
    await screen.findByText("Check the card.");
    await screen.findByTestId("krell-item-confirm");

    // Her "Confirm" and "Not now" could pass for the card's own buttons, so they are not shown.
    expect(chips()).toBeNull();
    expect(screen.queryByText("Suggested:")).toBeNull();
  });

  it("hides her replies while a confirm card can be pressed, live", async () => {
    installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        return sseResponse([
          { type: "tool_start", id: "call_arm", name: "paper_arm", arguments: { venue: "kraken" } },
          { type: "tool_result", id: "call_arm", name: "paper_arm", result: cardResult() },
          { type: "confirm_request", id: "call_arm", confirm: cardResult().confirm },
          { type: "message_done", text: "Check the card." },
          { type: "quick_replies", quick_replies: fills("Confirm", "Not now") },
          { type: "done" },
        ]);
      }
      return jsonResponse(conversation(opened()));
    });
    renderTab();
    await screen.findByText(OPENING);
    type("Arm it on paper.");
    fireEvent.click(screen.getByTestId("krell-send"));

    await screen.findByTestId("krell-item-confirm");
    await waitFor(() => expect(screen.queryByText("Krell is answering…")).toBeNull());
    expect(chips()).toBeNull();
  });

  it("shows her replies again once no card can be pressed: decided or expired", async () => {
    const decided = [
      ...cardTurn(),
      stored("notice", { kind: "confirm_decision", decision: "decline", ticket_id: TICKET, tool: "paper_arm" }),
      stored("assistant", { text: "Okay, nothing ran.", tool_calls: [] }),
      stored("user", { text: "What now?" }),
      ...suggestingAnswer("Some ideas.", fills("Run a backtest")),
    ];
    installFetch(() => jsonResponse(conversation([...opened(), ...decided])));
    const view = renderTab();
    await screen.findByText("Some ideas.");
    expect(chipLabels()).toEqual(["Run a backtest"]);
    view.unmount();

    const expired = [...cardTurn(Math.floor(Date.now() / 1000) - 60)];
    installFetch(() => jsonResponse(conversation([...opened(), ...expired])));
    renderTab();
    await screen.findByText("Check the card.");
    await waitFor(() => expect(chipLabels()).toEqual(["Confirm", "Not now"]));
  });

  it("shows the placeholder only before the person's first message", async () => {
    installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        return sseResponse([{ type: "message_done", text: "Welcome aboard." }, { type: "done" }]);
      }
      return jsonResponse(conversation(opened(), null));
    });
    renderTab();
    await screen.findByText(OPENING);
    expect(input().placeholder).toBe(PLACEHOLDER);

    type("Hello Krell");
    fireEvent.click(screen.getByTestId("krell-send"));

    // Gone as soon as the person has spoken, and still gone once Krell replies.
    await waitFor(() => expect(input().placeholder).toBe(""));
    await screen.findByText("Welcome aboard.");
    expect(input().placeholder).toBe("");
  });

  it("keeps the placeholder empty after a reload of a conversation the person has spoken in", async () => {
    installFetch(() =>
      jsonResponse(conversation([...opened(), stored("user", { text: "Hi" }), ...suggestingAnswer("Hello!", [])])),
    );
    renderTab();
    await screen.findByText("Hello!");
    expect(input().placeholder).toBe("");
  });
});
