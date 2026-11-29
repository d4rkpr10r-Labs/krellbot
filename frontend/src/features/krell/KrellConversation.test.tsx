/**
 * Krell conversation: messages, streaming, avatar runs and the connect
 * form on the Krell tab (M38.16). Contract: KRELL-SIGNAL-20261010.
 */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { KrellConversationProvider, useKrell } from "./KrellConversationProvider";
import { KrellSidePanel } from "./KrellSidePanel";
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

const DISCLOSURE =
  "Your conversation with Krell and the Krellbot data she reads are sent to Anthropic (api.anthropic.com). Nothing is sent to krellbot.dev.";

let nextId = 1;

function stored(role: string, payload: Record<string, unknown>) {
  nextId += 1;
  return { id: nextId, role, payload, ts: 1_700_000_000 + nextId };
}

function greeted() {
  return [
    stored("notice", {
      kind: "disclosure",
      text: DISCLOSURE,
      connection: { id: CONNECTION.id, label: "Anthropic", host: "api.anthropic.com", model: "claude-test" },
    }),
    stored("notice", {
      kind: "opening",
      text: "Hi, I'm Krell.",
      question: "Standard or advanced?",
      quick_replies: ["Standard", "Advanced"],
    }),
  ];
}

function conversation(
  messages: unknown[],
  connection: Record<string, unknown> | null = CONNECTION,
) {
  return {
    schema_version: "1",
    ok: true,
    effect: "unchanged",
    messages,
    profile: { mode: null, answers: {} },
    budget: {
      conversation_used: 0,
      conversation_limit: 200000,
      month_used: 0,
      month_limit: 2000000,
      exhausted: false,
      reason: null,
    },
    connection,
    disclosure: connection ? DISCLOSURE : null,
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
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Call = { method: string; path: string; body: unknown; headers: Headers };

function installFetch(handler: (call: Call) => Response | Promise<Response>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const call: Call = {
        method: init?.method ?? "GET",
        path: String(input),
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
        headers: new Headers(init?.headers),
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

function krellMessages(): HTMLElement[] {
  return screen.queryAllByTestId("krell-message-krell");
}

describe("Krell conversation", () => {
  it("shows the avatar once per run of Krell messages, not on every message", async () => {
    installFetch(() =>
      jsonResponse(
        conversation([
          ...greeted(),
          stored("user", { text: "What can you do?" }),
          stored("assistant", {
            text: "Let me look.",
            tool_calls: [{ id: "call_1", name: "list_strategies", arguments: {} }],
          }),
          stored("tool", {
            tool_call_id: "call_1",
            name: "list_strategies",
            result: { ok: true, effect: "unchanged", tool: "list_strategies", labels: ["paper"] },
          }),
          stored("assistant", { text: "You have two paper strategies.", tool_calls: [] }),
          stored("assistant", { text: "Want a closer look?", tool_calls: [] }),
          stored("user", { text: "Thanks" }),
          stored("assistant", { text: "Any time.", tool_calls: [] }),
        ]),
      ),
    );
    renderTab();
    await waitFor(() => expect(krellMessages()).toHaveLength(5));
    const krell = krellMessages();
    // Runs: [opening] / [Let me look., tool, two paper, closer look] / [Any time.]
    expect(screen.getAllByTestId("krell-avatar")).toHaveLength(3);
    const withAvatar = krell.map((m) => within(m).queryByTestId("krell-avatar") !== null);
    expect(withAvatar).toEqual([true, true, false, false, true]);
    for (const user of screen.getAllByTestId("krell-message-user")) {
      expect(within(user).queryByTestId("krell-avatar")).toBeNull();
    }
    const avatar = screen.getAllByTestId("krell-avatar")[0] as HTMLImageElement;
    expect(avatar.tagName).toBe("IMG");
    expect(avatar.getAttribute("src")).toContain("krell-pfp-160");
  });

  it("streams text deltas into one message", async () => {
    const encoder = new TextEncoder();
    let controller!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        controller = c;
      },
    });
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        return new Response(body, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      return jsonResponse(conversation(greeted()));
    });
    renderTab();
    const input = await screen.findByTestId("krell-input");
    fireEvent.change(input, { target: { value: "Hello Krell" } });
    fireEvent.click(screen.getByTestId("krell-send"));

    await waitFor(() =>
      expect(screen.getByTestId("krell-message-user").textContent).toContain("Hello Krell"),
    );
    const sent = calls.find((c) => c.path === "/api/v1/krell/messages");
    expect(sent?.method).toBe("POST");
    expect(sent?.body).toEqual({ text: "Hello Krell" });
    expect(sent?.headers.get("X-Krellbot-CSRF")).toBe("test-csrf");

    controller.enqueue(encoder.encode(frame({ type: "text_delta", text: "Hi " }, 1)));
    await waitFor(() => expect(krellMessages()).toHaveLength(2));
    expect(krellMessages()[1].textContent).toContain("Hi");

    controller.enqueue(encoder.encode(frame({ type: "text_delta", text: "there, " }, 2)));
    controller.enqueue(encoder.encode(frame({ type: "text_delta", text: "friend." }, 3)));
    await waitFor(() => expect(krellMessages()[1].textContent).toContain("Hi there, friend."));
    expect(krellMessages()).toHaveLength(2);
    expect(screen.getByTestId("krell-send")).toHaveProperty("disabled", true);

    controller.enqueue(
      encoder.encode(
        frame({ type: "message_done", text: "Hi there, friend." }, 4) + frame({ type: "done" }, 5),
      ),
    );
    controller.close();
    fireEvent.change(screen.getByTestId("krell-input"), { target: { value: "next" } });
    await waitFor(() => expect(screen.getByTestId("krell-send")).toHaveProperty("disabled", false));
    expect(krellMessages()).toHaveLength(2);
    expect(krellMessages()[1].textContent).toContain("Hi there, friend.");
  });

  it("renders tool and confirm events as neutral lines and never shows the confirm ticket", async () => {
    const TICKET = "tkt-NEVER-SHOWN-0123456789";
    const consoleSpies = (["log", "error", "warn", "info", "debug"] as const).map((method) =>
      vi.spyOn(console, method),
    );
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/confirm") {
        return sseResponse([
          { type: "notice", kind: "confirm_decision", decision: "decline", ticket_id: TICKET, tool: "pause_strategy" },
          { type: "message_done", text: "Okay, left it running." },
          { type: "done" },
        ]);
      }
      return jsonResponse(
        conversation([
          ...greeted(),
          stored("user", { text: "Pause it" }),
          stored("assistant", {
            text: "",
            tool_calls: [{ id: "call_9", name: "pause_strategy", arguments: { id: "s1" } }],
          }),
          stored("tool", {
            tool_call_id: "call_9",
            name: "pause_strategy",
            result: {
              ok: true,
              effect: "needs_confirm",
              tool: "pause_strategy",
              labels: ["paper"],
              confirm: { ticket_id: TICKET, tool: "pause_strategy", params: { id: "s1" } },
            },
          }),
        ]),
      );
    });

    function Decline() {
      const krell = useKrell();
      return (
        <button type="button" onClick={() => krell.confirm("call_9", "decline")}>
          probe-decline
        </button>
      );
    }

    render(
      <KrellConversationProvider surface="tab">
        <KrellView />
        <Decline />
      </KrellConversationProvider>,
    );
    await screen.findByTestId("krell-item-confirm");
    expect(screen.getByTestId("krell-item-tool").textContent).toContain("pause strategy");
    expect(screen.getByTestId("krell-item-confirm").textContent).toContain("pause_strategy");
    expect(document.body.textContent).not.toContain(TICKET);
    expect(document.body.innerHTML).not.toContain(TICKET);

    fireEvent.click(screen.getByRole("button", { name: "probe-decline" }));
    await screen.findByText("Okay, left it running.");
    const posted = calls.find((c) => c.path === "/api/v1/krell/confirm");
    expect(posted?.body).toEqual({ ticket_id: TICKET, decision: "decline" });
    expect(screen.getByTestId("krell-item-decision").textContent).toContain("Not now");
    expect(document.body.innerHTML).not.toContain(TICKET);
    for (const spy of consoleSpies) {
      for (const args of spy.mock.calls) {
        expect(JSON.stringify(args)).not.toContain(TICKET);
      }
    }
  });

  it("puts a refused message back in the composer and keeps the thread as stored", async () => {
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        return jsonResponse(
          {
            ok: false,
            effect: "refused",
            code: "krell_busy",
            detail: "Krell is already answering. Wait for that answer to finish.",
          },
          409,
        );
      }
      return jsonResponse(conversation(greeted()));
    });
    renderTab();
    const input = await screen.findByTestId("krell-input");
    fireEvent.change(input, { target: { value: "Hello Krell" } });
    fireEvent.click(screen.getByTestId("krell-send"));

    await screen.findByText("Krell is already answering. Wait for that answer to finish.");
    await waitFor(() => expect(screen.getByTestId("krell-input")).toHaveProperty("value", "Hello Krell"));
    expect(screen.queryByTestId("krell-message-user")).toBeNull();
    // The thread was read again to see what the engine kept.
    expect(calls.filter((c) => c.path === "/api/v1/krell/conversation")).toHaveLength(2);
    expect(screen.getByTestId("krell-send")).toHaveProperty("disabled", false);
  });

  it("puts a refused resend of the same text back in the composer", async () => {
    const history = [
      ...greeted(),
      stored("user", { text: "yes" }),
      stored("assistant", { text: "Okay.", tool_calls: [] }),
    ];
    installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        return jsonResponse({ ok: false, effect: "refused", code: "krell_busy", detail: "Krell is busy." }, 409);
      }
      return jsonResponse(conversation(history));
    });
    renderTab();
    await screen.findByText("Okay.");
    fireEvent.change(screen.getByTestId("krell-input"), { target: { value: "yes" } });
    fireEvent.click(screen.getByTestId("krell-send"));

    await screen.findByText("Krell is busy.");
    // The earlier, stored "yes" does not count as this one.
    await waitFor(() => expect(screen.getByTestId("krell-input")).toHaveProperty("value", "yes"));
    expect(screen.getAllByTestId("krell-message-user")).toHaveLength(1);
  });

  it("does not leave a stored message sending after a disclosure and then an error", async () => {
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        return sseResponse([
          { type: "notice", kind: "disclosure", text: "Now sent to OpenAI.", connection: CONNECTION },
          { type: "error", code: "provider_unavailable", message: "The provider could not be reached." },
          { type: "done" },
        ]);
      }
      return jsonResponse(conversation(greeted()));
    });
    renderTab();
    fireEvent.change(await screen.findByTestId("krell-input"), { target: { value: "Hello Krell" } });
    fireEvent.click(screen.getByTestId("krell-send"));

    await screen.findByText("The provider could not be reached.");
    await waitFor(() => expect(screen.queryByText("Krell is answering…")).toBeNull());
    const sent = screen.getByTestId("krell-message-user");
    expect(sent.getAttribute("aria-busy")).toBeNull();
    expect(sent.className).not.toContain("kbot-krell__msg--sending");
    expect(screen.getByTestId("krell-input")).toHaveProperty("value", "");
    // The first answer was the disclosure, so the thread was not re-read.
    expect(calls.filter((c) => c.path === "/api/v1/krell/conversation")).toHaveLength(1);
  });

  it("keeps a message the engine stored before a provider error", async () => {
    let sent = false;
    installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        sent = true;
        return sseResponse([
          { type: "error", code: "provider_unavailable", message: "The provider could not be reached." },
          { type: "done" },
        ]);
      }
      const history = sent
        ? [
            ...greeted(),
            stored("user", { text: "Hello Krell" }),
            stored("notice", {
              kind: "error",
              code: "provider_unavailable",
              message: "The provider could not be reached.",
            }),
          ]
        : greeted();
      return jsonResponse(conversation(history));
    });
    renderTab();
    const input = await screen.findByTestId("krell-input");
    fireEvent.change(input, { target: { value: "Hello Krell" } });
    fireEvent.click(screen.getByTestId("krell-send"));

    await waitFor(() => expect(screen.queryByText("Krell is answering…")).toBeNull());
    expect(screen.getAllByTestId("krell-item-error")).toHaveLength(1);
    expect(screen.getByTestId("krell-message-user").textContent).toContain("Hello Krell");
    expect(screen.getByTestId("krell-message-user").getAttribute("aria-busy")).toBeNull();
    expect(screen.getByTestId("krell-input")).toHaveProperty("value", "");
  });

  it("shows a new disclosure before the first message, as a reload does", async () => {
    installFetch((call) => {
      if (call.path === "/api/v1/krell/messages") {
        return sseResponse([
          { type: "notice", kind: "disclosure", text: "Now sent to OpenAI.", connection: CONNECTION },
          { type: "message_done", text: "Hi again." },
          { type: "done" },
        ]);
      }
      return jsonResponse(conversation(greeted()));
    });
    renderTab();
    fireEvent.change(await screen.findByTestId("krell-input"), { target: { value: "Hello Krell" } });
    fireEvent.click(screen.getByTestId("krell-send"));
    await screen.findByText("Hi again.");

    const order = Array.from(document.querySelectorAll<HTMLElement>("[data-testid^='krell-']"))
      .map((el) => el.dataset.testid)
      .filter((id) => id === "krell-item-notice" || id === "krell-message-user" || id === "krell-message-krell");
    expect(order.slice(-3)).toEqual(["krell-item-notice", "krell-message-user", "krell-message-krell"]);
    const notices = screen.getAllByTestId("krell-item-notice");
    expect(notices[notices.length - 1].textContent).toBe("Now sent to OpenAI.");
  });

  it("asks before clearing the conversation", async () => {
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/conversation" && call.method === "DELETE") {
        return jsonResponse({ ok: true, effect: "changed" });
      }
      if (call.path === "/api/v1/krell/start") {
        return sseResponse([
          { type: "opening", text: "Hi, I'm Krell.", question: "Standard or advanced?", quick_replies: [] },
          { type: "done" },
        ]);
      }
      return jsonResponse(conversation([...greeted(), stored("user", { text: "Old question" })]));
    });
    renderTab();
    await screen.findByText("Old question");

    fireEvent.click(screen.getByRole("button", { name: "Clear conversation" }));
    expect(screen.getByText("Clear the conversation and any open cards?")).toBeDefined();
    // Focus moves to the safe choice, and back to the button on Cancel.
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Clear conversation" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    expect(screen.getByText("Old question")).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: "Clear conversation" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, clear" }));
    expect(document.activeElement).toBe(screen.getByTestId("krell-input"));
    await waitFor(() => expect(screen.queryByText("Old question")).toBeNull());
    await screen.findByText("Hi, I'm Krell.");
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
    await waitFor(() => expect(screen.getByRole("button", { name: "Clear conversation" })).toHaveProperty("disabled", false));
  });
});

/** The connect wizard on the Krell tab, to its test screen: Next, the key, Next, the model, Next. */
async function connectThroughWizard(): Promise<void> {
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  fireEvent.change(await screen.findByLabelText(/api key/i), { target: { value: "sk-test-key" } });
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  fireEvent.click(await screen.findByRole("radio", { name: "claude-test" }));
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
}

describe("Krell tab", () => {
  it("shows the connect wizard with no model, then the conversation once Finish makes the new model active", async () => {
    let connected = false;
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/conversation") {
        return jsonResponse(conversation([], connected ? CONNECTION : null));
      }
      if (call.path === "/api/v1/ai/providers") {
        return jsonResponse({
          ok: true,
          providers: [
            {
              id: "anthropic",
              label: "Anthropic",
              format: "anthropic_messages",
              base_url: "https://api.anthropic.com",
              custom: false,
              credential: "required",
            },
          ],
        });
      }
      if (call.path === "/api/v1/ai/models") {
        return jsonResponse({ ok: true, models: [{ id: "claude-test" }], listed: true });
      }
      if (call.path === "/api/v1/ai/connections" && call.method === "POST") {
        return jsonResponse({
          ok: true,
          connection: { ...CONNECTION, preset: "anthropic", active: false },
          probe: { capability: "tools", message: "" },
        });
      }
      if (call.path === "/api/v1/ai/connections") {
        return jsonResponse({ ok: true, connections: [], active: null });
      }
      if (call.path.endsWith("/activate")) {
        connected = true;
        return jsonResponse({ ok: true, connection: { ...CONNECTION, active: true } });
      }
      if (call.path === "/api/v1/krell/start") {
        return sseResponse([
          { type: "notice", kind: "disclosure", text: DISCLOSURE, connection: CONNECTION },
          { type: "opening", text: "Hi, I'm Krell.", question: "Standard or advanced?", quick_replies: ["Standard", "Advanced"] },
          { type: "done" },
        ]);
      }
      return jsonResponse({ ok: false, code: "unexpected", detail: call.path }, 404);
    });

    renderTab();
    await screen.findByTestId("ai-connect-wizard");
    expect(screen.queryByTestId("krell-input")).toBeNull();
    expect(calls.some((c) => c.path === "/api/v1/krell/start")).toBe(false);

    await connectThroughWizard();
    fireEvent.click(await screen.findByRole("button", { name: "Finish" }));

    await screen.findByTestId("krell-input");
    expect(screen.queryByTestId("ai-connect-wizard")).toBeNull();
    await screen.findByText("Hi, I'm Krell.");
    expect(screen.getByText(DISCLOSURE)).toBeDefined();
    expect(calls.filter((c) => c.path === "/api/v1/krell/start")).toHaveLength(1);
  });

  it("reads the conversation again when the tab is shown after a model was connected elsewhere", async () => {
    let connected = false;
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/conversation") {
        return jsonResponse(conversation(connected ? greeted() : [], connected ? CONNECTION : null));
      }
      if (call.path === "/api/v1/ai/providers") {
        return jsonResponse({ ok: true, providers: [{ id: "openai", label: "OpenAI", credential: "required" }] });
      }
      return jsonResponse({ ok: false, code: "unexpected", detail: call.path }, 404);
    });
    const { rerender } = renderTab();
    await screen.findByTestId("ai-connect-wizard");
    expect(screen.queryByTestId("krell-input")).toBeNull();

    // The person leaves the tab and activates a model in Settings.
    rerender(<KrellConversationProvider surface={null}>{null}</KrellConversationProvider>);
    connected = true;
    rerender(
      <KrellConversationProvider surface="tab">
        <KrellView />
      </KrellConversationProvider>,
    );

    await screen.findByTestId("krell-input");
    expect(screen.getByText("Hi, I'm Krell.")).toBeDefined();
    expect(calls.filter((c) => c.path === "/api/v1/krell/conversation")).toHaveLength(2);
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("reads the conversation again when the open panel moves to the tab after a model was connected elsewhere", async () => {
    let connected = false;
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/conversation") {
        return jsonResponse(conversation(connected ? greeted() : [], connected ? CONNECTION : null));
      }
      return jsonResponse({ ok: false, code: "unexpected", detail: call.path }, 404);
    });
    const { rerender } = render(
      <KrellConversationProvider surface="panel">
        <KrellSidePanel onClose={() => {}} onOpenTab={() => {}} />
      </KrellConversationProvider>,
    );
    await screen.findByText("Connect an AI model in the Krell tab to start talking to Krell.");

    // A model is activated in Settings while the panel stays open; then "Open in Krell tab".
    connected = true;
    rerender(
      <KrellConversationProvider surface="tab">
        <KrellView />
      </KrellConversationProvider>,
    );

    await screen.findByTestId("krell-input");
    expect(screen.queryByTestId("ai-connect-wizard")).toBeNull();
    expect(screen.getByText("Hi, I'm Krell.")).toBeDefined();
    expect(calls.filter((c) => c.path === "/api/v1/krell/conversation")).toHaveLength(2);
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("stays on the wizard while another model is active, and opens the conversation once Finish makes the new one active", async () => {
    let added = false;
    const calls = installFetch((call) => {
      if (call.path === "/api/v1/krell/conversation") {
        return jsonResponse(conversation(added ? greeted() : [], added ? CONNECTION : null));
      }
      if (call.path === "/api/v1/ai/providers") {
        return jsonResponse({
          ok: true,
          providers: [
            {
              id: "anthropic",
              label: "Anthropic",
              format: "anthropic_messages",
              base_url: "https://api.anthropic.com",
              custom: false,
              credential: "required",
            },
          ],
        });
      }
      if (call.path === "/api/v1/ai/models") {
        return jsonResponse({ ok: true, models: [{ id: "claude-test" }], listed: true });
      }
      if (call.path === "/api/v1/ai/connections" && call.method === "POST") {
        added = true;
        return jsonResponse({
          ok: true,
          connection: { ...CONNECTION, id: "c_bbbbbbbbbbbb", preset: "anthropic", active: false },
          probe: { capability: "tools", message: "" },
        });
      }
      if (call.path === "/api/v1/ai/connections") {
        // Another connection, activated in Settings, is active until Finish.
        return jsonResponse({ ok: true, connections: [], active: CONNECTION.id });
      }
      if (call.path === "/api/v1/ai/connections/c_bbbbbbbbbbbb/activate") {
        return jsonResponse({ ok: true, connection: { ...CONNECTION, id: "c_bbbbbbbbbbbb", active: true } });
      }
      return jsonResponse({ ok: false, code: "unexpected", detail: call.path }, 404);
    });
    renderTab();
    await screen.findByTestId("ai-connect-wizard");
    await connectThroughWizard();
    // The check passed, but the other model is still the active one: the tab stays on the wizard.
    await screen.findByRole("button", { name: "Finish" });
    expect(screen.queryByText("Ready for Krell")).toBeNull();
    expect(calls.filter((c) => c.path === "/api/v1/krell/conversation")).toHaveLength(1);
    // Finish makes the new model the active one (M39.11), and the tab opens the conversation.
    fireEvent.click(screen.getByRole("button", { name: "Finish" }));

    await screen.findByTestId("krell-input");
    expect(screen.queryByTestId("ai-connect-wizard")).toBeNull();
    expect(calls.filter((c) => c.path.endsWith("/activate")).map((c) => c.path)).toEqual([
      "/api/v1/ai/connections/c_bbbbbbbbbbbb/activate",
    ]);
    expect(calls.filter((c) => c.path === "/api/v1/krell/conversation")).toHaveLength(2);
  });
});
