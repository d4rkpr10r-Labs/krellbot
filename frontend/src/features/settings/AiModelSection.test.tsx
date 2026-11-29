/**
 * AI model settings: connect, check, activate and remove (M38.13).
 * Connecting walks the connect wizard (M39.11) from its provider screen.
 */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConnectWizard } from "../ai-connect/ConnectWizard";
import { AiModelSection } from "./AiModelSection";

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

const SECRET = "sk-ant-SECRET-1234567890";

const PROVIDERS = [
  {
    id: "anthropic",
    label: "Anthropic",
    format: "anthropic_messages",
    base_url: "https://api.anthropic.com",
    custom: false,
    signin: "none",
    lists_models: true,
    credential: "required",
  },
  {
    id: "openai",
    label: "OpenAI",
    format: "openai_compatible",
    base_url: "https://api.openai.com/v1",
    custom: false,
    signin: "chatgpt",
    lists_models: true,
    credential: "required",
  },
  {
    id: "custom_openai",
    label: "Custom OpenAI-compatible endpoint",
    format: "openai_compatible",
    base_url: null,
    custom: true,
    signin: "none",
    lists_models: true,
    credential: "optional",
  },
  {
    id: "custom_anthropic",
    label: "Custom Anthropic-compatible endpoint",
    format: "anthropic_messages",
    base_url: null,
    custom: true,
    signin: "none",
    lists_models: false,
    credential: "optional",
  },
];

type Conn = Record<string, unknown>;

function conn(over: Conn = {}): Conn {
  return {
    id: "c_aaaaaaaaaaaa",
    preset: "anthropic",
    label: "Anthropic",
    format: "anthropic_messages",
    base_url: "https://api.anthropic.com",
    host: "api.anthropic.com",
    model: "claude-test",
    auth: "key",
    capability: "tools",
    created_at: "2026-11-27T00:00:00Z",
    active: false,
    disclosure:
      "Your conversation with Krell and the Krellbot data she reads are sent to Anthropic (api.anthropic.com). Nothing is sent to krellbot.dev.",
    ...over,
  };
}

type Call = { method: string; path: string; body: unknown; headers: Headers };

function installFetch(handler: (call: Call) => unknown): Call[] {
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
      const out = handler(call) as { status?: number; json: unknown };
      return new Response(JSON.stringify(out.json), {
        status: out.status ?? 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return calls;
}

function ok(body: Record<string, unknown>): { json: unknown } {
  return { json: { schema_version: "1", ok: true, effect: "unchanged", ...body } };
}

/** The provider's model list for the wizard's model screen (M39.9's draft listing). */
const MODELS = ok({ models: [{ id: "claude-test" }, { id: "llama" }], listed: true });

/** Key on the provider screen, Next, the model from the list, Next: the wizard's test screen. */
async function fillAndSubmit(model = "claude-test", key = SECRET): Promise<void> {
  fireEvent.change(screen.getByLabelText(/api key/i), {
    target: { value: key },
  });
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  fireEvent.click(await screen.findByRole("radio", { name: model }));
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
}

async function finish(): Promise<void> {
  fireEvent.click(await screen.findByRole("button", { name: "Finish" }));
}

function chooseProvider(name: string): void {
  fireEvent.click(screen.getByRole("radio", { name }));
}

beforeEach(() => {
  vi.unstubAllGlobals();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("AiModelSection", () => {
  it("never renders a stored key and clears the key field after connect", async () => {
    const created = conn();
    const calls = installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      if (c.path === "/api/v1/ai/brain-guide") return { status: 404, json: { ok: false } };
      if (c.path === "/api/v1/ai/models") return MODELS;
      if (c.path === "/api/v1/ai/connections" && c.method === "GET") {
        return ok({ active: null, connections: [] });
      }
      if (c.path === "/api/v1/ai/connections" && c.method === "POST") {
        return ok({
          effect: "changed",
          connection: created,
          probe: { capability: "tools", models: [], message: "ok", error: null },
        });
      }
      if (c.path.endsWith("/activate")) {
        return ok({
          effect: "changed",
          active: created.id,
          connection: { ...created, active: true },
        });
      }
      throw new Error(`unexpected ${c.method} ${c.path}`);
    });

    render(<AiModelSection />);
    await screen.findByLabelText(/api key/i);
    const field = screen.getByLabelText(/api key/i) as HTMLInputElement;
    expect(field.type).toBe("password");
    expect(field.autocomplete).toBe("off");

    await fillAndSubmit();
    await finish();

    await waitFor(() => {
      expect(calls.some((c) => c.path.endsWith("/activate"))).toBe(true);
    });
    await waitFor(() => {
      expect((screen.getByLabelText(/api key/i) as HTMLInputElement).value).toBe(
        "",
      );
    });
    expect(document.body.innerHTML).not.toContain(SECRET);

    const post = calls.find(
      (c) => c.method === "POST" && c.path === "/api/v1/ai/connections",
    );
    expect(post?.headers.get("X-Krellbot-CSRF")).toBe("test-csrf");
    expect((post?.body as { credential: string }).credential).toBe(SECRET);
    // The key goes to the draft model listing and the add only; the activate call carries no body.
    expect(
      calls.filter((c) => JSON.stringify(c.body ?? "").includes(SECRET)).map((c) => `${c.method} ${c.path}`),
    ).toEqual(["POST /api/v1/ai/models", "POST /api/v1/ai/connections"]);
    const activate = calls.find((c) => c.path.endsWith("/activate"));
    expect(activate?.body).toBeUndefined();
  });

  it("clears the key field and hides the key when the server refuses", async () => {
    installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      if (c.method === "GET") return ok({ active: null, connections: [] });
      if (c.path === "/api/v1/ai/models") return MODELS;
      return {
        status: 400,
        json: {
          schema_version: "1",
          ok: false,
          effect: "refused",
          code: "ai_endpoint_refused",
          detail: "That endpoint is not allowed.",
        },
      };
    });
    render(<AiModelSection />);
    await screen.findByLabelText(/api key/i);
    await fillAndSubmit();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("That endpoint is not allowed.");
    expect(alert.textContent).toContain("ai_endpoint_refused");
    // Back to the key: its field is empty.
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect((screen.getByLabelText(/api key/i) as HTMLInputElement).value).toBe("");
    expect(document.body.innerHTML).not.toContain(SECRET);
  });

  it("shows chat-only status from the probe", async () => {
    const created = conn({ capability: "chat_only" });
    installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      if (c.path === "/api/v1/ai/models") return MODELS;
      if (c.path === "/api/v1/ai/connections" && c.method === "GET") {
        return ok({ active: null, connections: [] });
      }
      if (c.path === "/api/v1/ai/connections" && c.method === "POST") {
        return ok({
          connection: created,
          probe: {
            capability: "chat_only",
            models: [],
            message: "The model answered without calling the test tool.",
            error: null,
          },
        });
      }
      return ok({ connection: { ...created, active: true } });
    });
    render(<AiModelSection />);
    await screen.findByLabelText(/api key/i);
    await fillAndSubmit();
    const status = await screen.findAllByText(
      "Chat only: Krell can explain but not use tools",
    );
    expect(status.length).toBeGreaterThan(0);
  });

  it("shows the server message when the probe failed and does not activate", async () => {
    const created = conn({ capability: "failed" });
    const calls = installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      if (c.path === "/api/v1/ai/models") return MODELS;
      if (c.path === "/api/v1/ai/connections" && c.method === "GET") {
        return ok({ active: null, connections: [] });
      }
      return ok({
        connection: created,
        probe: {
          capability: "failed",
          models: [],
          message: "The provider rejected the key.",
          error: "provider_auth",
        },
      });
    });
    render(<AiModelSection />);
    await screen.findByLabelText(/api key/i);
    await fillAndSubmit();
    expect(
      (await screen.findAllByText("The provider rejected the key.")).length,
    ).toBeGreaterThan(0);
    expect(calls.some((c) => c.path.endsWith("/activate"))).toBe(false);
  });

  it("shows the egress disclosure naming the host before connecting", async () => {
    installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      return ok({ active: null, connections: [] });
    });
    render(<AiModelSection />);
    const disclosure = await screen.findByTestId("ai-egress-disclosure");
    expect(disclosure.textContent).toContain("api.anthropic.com");
    expect(disclosure.textContent).toContain("Nothing is sent to krellbot.dev");

    chooseProvider("OpenAI");
    expect(screen.getByTestId("ai-egress-disclosure").textContent).toContain(
      "api.openai.com",
    );
  });

  it("points Claude users to API keys or MCP, not subscriptions", async () => {
    installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      return ok({ active: null, connections: [] });
    });
    render(<AiModelSection />);
    const note = await screen.findByTestId("ai-claude-note");
    expect(note.textContent).toBe(
      "Use an Anthropic API key, or use Krellbot from Claude Desktop or Claude Code through MCP (Settings → Agents & limits).",
    );
    expect(note.textContent?.toLowerCase()).not.toContain("subscription");

    chooseProvider("OpenAI");
    expect(screen.queryByTestId("ai-claude-note")).toBeNull();
  });

  it("asks for a base URL with a loopback-only http hint for custom endpoints", async () => {
    const calls = installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      if (c.method === "GET") return ok({ active: null, connections: [] });
      if (c.path === "/api/v1/ai/models") return MODELS;
      return ok({
        connection: conn({ preset: "custom_openai", capability: "tools" }),
        probe: { capability: "tools", models: [], message: "", error: null },
      });
    });
    render(<AiModelSection />);
    await screen.findByLabelText(/provider/i);
    expect(screen.queryByLabelText(/base url/i)).toBeNull();
    chooseProvider("Custom OpenAI-compatible endpoint");
    expect(screen.getByTestId("ai-base-url-hint").textContent).toContain(
      "127.0.0.1",
    );
    fireEvent.change(screen.getByLabelText(/base url/i), {
      target: { value: "http://127.0.0.1:11434/v1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(await screen.findByRole("radio", { name: "llama" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/ai/connections")).toBe(true);
    });
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/v1/ai/connections");
    expect(post?.body).toEqual({
      preset: "custom_openai",
      model: "llama",
      base_url: "http://127.0.0.1:11434/v1",
    });
  });

  it("lists connections with Activate and Remove, and re-checks unprobed ones", async () => {
    const active = conn({ id: "c_aaaaaaaaaaaa", active: true });
    const other = conn({
      id: "c_bbbbbbbbbbbb",
      preset: "openai",
      label: "OpenAI",
      host: "api.openai.com",
      model: "gpt-test",
      capability: "unprobed",
    });
    let connections = [active, other];
    const calls = installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      if (c.path === "/api/v1/ai/connections" && c.method === "GET") {
        return ok({ active: "c_aaaaaaaaaaaa", connections });
      }
      if (c.path === "/api/v1/ai/connections/c_bbbbbbbbbbbb/probe") {
        connections = [active, { ...other, capability: "tools" }];
        return ok({
          connection: connections[1],
          probe: { capability: "tools", models: [], message: "ok", error: null },
        });
      }
      if (c.path === "/api/v1/ai/connections/c_bbbbbbbbbbbb/activate") {
        connections = [
          { ...active, active: false },
          { ...other, capability: "tools", active: true },
        ];
        return ok({ connection: connections[1] });
      }
      if (c.method === "DELETE") {
        connections = connections.filter((x) => x.id !== "c_aaaaaaaaaaaa");
        return ok({ effect: "changed", removed: "c_aaaaaaaaaaaa" });
      }
      throw new Error(`unexpected ${c.method} ${c.path}`);
    });

    render(<AiModelSection />);
    expect(await screen.findByText("Not known yet: re-check")).toBeTruthy();
    expect(screen.getAllByText("Active").length).toBe(1);
    expect(
      screen.getAllByText(/Nothing is sent to krellbot\.dev/).length,
    ).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: /re-check/i }));
    await screen.findAllByText("Ready for Krell");
    expect(calls.some((c) => c.path.endsWith("/c_bbbbbbbbbbbb/probe"))).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /^activate/i }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.path.endsWith("/c_bbbbbbbbbbbb/activate")),
      ).toBe(true);
    });

    const removes = await screen.findAllByRole("button", { name: /^remove/i });
    fireEvent.click(removes[0]);
    await waitFor(() => {
      const del = calls.find((c) => c.method === "DELETE");
      expect(del?.path).toBe("/api/v1/ai/connections/c_aaaaaaaaaaaa");
      expect(del?.headers.get("X-Krellbot-CSRF")).toBe("test-csrf");
    });
  });
});


describe("AiConnectForm contract", () => {
  const OTHER = "c_aaaaaaaaaaaa";
  const NEW = "c_cccccccccccc";

  function setup(opts: {
    capability: string;
    active: string | null;
    activateFails?: boolean;
  }) {
    const created = conn({ id: NEW, capability: opts.capability });
    let added = false;
    // Which connection the engine has active: activating NEW moves it.
    let active = opts.active;
    const calls = installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      if (c.path === "/api/v1/ai/brain-guide") return { status: 404, json: { ok: false } };
      if (c.path === "/api/v1/ai/models") return MODELS;
      if (c.path === "/api/v1/ai/connections" && c.method === "GET") {
        const rows: Conn[] = added ? [{ ...created, active: active === NEW }] : [];
        if (opts.active === OTHER) rows.unshift(conn({ id: OTHER, active: active === OTHER }));
        return ok({ active, connections: rows });
      }
      if (c.path.endsWith("/activate")) {
        if (opts.activateFails) {
          return {
            status: 500,
            json: {
              ok: false,
              effect: "refused",
              code: "ai_store_failed",
              detail: "Could not save the active model.",
            },
          };
        }
        active = NEW;
        return ok({ connection: { ...created, active: true } });
      }
      added = true;
      return ok({
        connection: created,
        probe: {
          capability: opts.capability,
          models: [],
          message: "probe message",
          error: null,
        },
      });
    });
    const onConnected = vi.fn();
    const onAdded = vi.fn();
    return { calls, onConnected, onAdded };
  }

  it("calls onAdded but not onConnected for a failed probe", async () => {
    const { onConnected, onAdded } = setup({ capability: "failed", active: null });
    render(<ConnectWizard startAt={2} onConnected={onConnected} onAdded={onAdded} />);
    await screen.findByLabelText(/api key/i);
    await fillAndSubmit();
    await waitFor(() => expect(onAdded).toHaveBeenCalledTimes(1));
    expect(onAdded.mock.calls[0][1].capability).toBe("failed");
    expect(onConnected).not.toHaveBeenCalled();
  });

  it("before Finish, neither activates nor calls onConnected while another connection is active", async () => {
    const { calls, onConnected, onAdded } = setup({
      capability: "tools",
      active: OTHER,
    });
    render(<ConnectWizard startAt={2} onConnected={onConnected} onAdded={onAdded} />);
    await screen.findByLabelText(/api key/i);
    await fillAndSubmit();
    await waitFor(() => expect(onAdded).toHaveBeenCalledTimes(1));
    expect(onConnected).not.toHaveBeenCalled();
    expect(calls.some((c) => c.path.endsWith("/activate"))).toBe(false);
    // The other connection is still the active one, so nothing reads as ready.
    expect(screen.queryByText("Ready for Krell")).toBeNull();
  });

  it("after Finish the new model is the active one, and the model that was active offers Activate", async () => {
    setup({ capability: "tools", active: OTHER });
    render(<AiModelSection />);
    fireEvent.click(
      await screen.findByRole("button", { name: /add another model/i }),
    );
    await screen.findByLabelText(/api key/i);
    await fillAndSubmit();
    await finish();
    const added = await screen.findByTestId(`ai-connection-${NEW}`);
    expect(within(added).getByTestId("ai-active-badge")).toBeTruthy();
    expect(within(added).queryByRole("button", { name: /^activate/i })).toBeNull();
    const other = screen.getByTestId(`ai-connection-${OTHER}`);
    expect(within(other).queryByTestId("ai-active-badge")).toBeNull();
    expect(within(other).getByRole("button", { name: /^activate/i })).toBeTruthy();
  });

  it("does not call onConnected and shows the error when activation fails", async () => {
    const { onConnected } = setup({
      capability: "tools",
      active: null,
      activateFails: true,
    });
    render(<ConnectWizard startAt={2} onConnected={onConnected} />);
    await screen.findByLabelText(/api key/i);
    await fillAndSubmit();
    await finish();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Could not save the active model.");
    expect(alert.textContent).toContain("ai_store_failed");
    expect(onConnected).not.toHaveBeenCalled();
  });

  it("calls onConnected once Finish activates the new connection", async () => {
    const { onConnected, onAdded } = setup({
      capability: "chat_only",
      active: null,
    });
    render(<ConnectWizard startAt={2} onConnected={onConnected} onAdded={onAdded} />);
    await screen.findByLabelText(/api key/i);
    await fillAndSubmit();
    await finish();
    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(onConnected.mock.calls[0][0]).toMatchObject({ id: NEW, active: true });
    expect(onAdded).toHaveBeenCalledTimes(1);
  });
});

describe("AiModelSection while the wizard has a connection unfinished", () => {
  const OLD1 = "c_111111111111";
  const OLD2 = "c_222222222222";
  const NEW = "c_333333333333";

  it("keeps the wizard's connection out of the list, and Cancel keeps one that became active some other way", async () => {
    const stored = new Map<string, boolean>([[OLD1, true], [OLD2, false]]);
    let active: string | null = OLD1;
    const calls = installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      if (c.path === "/api/v1/ai/brain-guide") return { status: 404, json: { ok: false } };
      if (c.path === "/api/v1/ai/models") return MODELS;
      if (c.path === "/api/v1/ai/connections" && c.method === "GET") {
        return ok({ active, connections: [...stored.keys()].map((id) => conn({ id, active: id === active })) });
      }
      if (c.path === "/api/v1/ai/connections" && c.method === "POST") {
        stored.set(NEW, false);
        return ok({
          effect: "changed",
          connection: conn({ id: NEW }),
          probe: { capability: "tools", models: [], message: "", error: null },
        });
      }
      const match = /^\/api\/v1\/ai\/connections\/(c_\w+)(\/activate)?$/.exec(c.path);
      if (match && match[2]) {
        active = match[1]!;
        return ok({ effect: "changed", connection: conn({ id: match[1], active: true }) });
      }
      if (match && c.method === "DELETE") {
        stored.delete(match[1]!);
        if (active === match[1]) active = null;
        return ok({ effect: "changed", removed: match[1] });
      }
      throw new Error(`unexpected ${c.method} ${c.path}`);
    });
    render(<AiModelSection />);
    fireEvent.click(await screen.findByRole("button", { name: /add another model/i }));
    fireEvent.change(await screen.findByLabelText(/api key/i), { target: { value: SECRET } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(await screen.findByRole("radio", { name: "claude-test" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByRole("button", { name: "Finish" });

    // A row action refreshes the list; the wizard's unfinished connection stays out of it.
    fireEvent.click(within(screen.getByTestId(`ai-connection-${OLD2}`)).getByRole("button", { name: "Activate" }));
    await waitFor(() => expect(active).toBe(OLD2));
    await waitFor(() => expect(within(screen.getByTestId(`ai-connection-${OLD2}`)).getByTestId("ai-active-badge")).toBeTruthy());
    expect(screen.queryByTestId(`ai-connection-${NEW}`)).toBeNull();

    // It becomes the active one some other way (another window); Cancel then keeps it.
    active = NEW;
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    const row = await screen.findByTestId(`ai-connection-${NEW}`);
    expect(within(row).getByTestId("ai-active-badge")).toBeTruthy();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    expect(active).toBe(NEW);
    expect(stored.has(NEW)).toBe(true);
  });
});

describe("AiModelSection empty list", () => {
  it("shows the form again after cancelling and removing every connection", async () => {
    let connections = [conn({ active: true })];
    installFetch((c) => {
      if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
      if (c.method === "DELETE") {
        connections = [];
        return ok({ effect: "changed", removed: "c_aaaaaaaaaaaa" });
      }
      return ok({ active: connections[0]?.id ?? null, connections });
    });
    render(<AiModelSection />);
    await screen.findByRole("button", { name: /^remove/i });
    fireEvent.click(screen.getByRole("button", { name: /add another model/i }));
    fireEvent.click(await screen.findByRole("button", { name: /cancel/i }));
    expect(screen.getByRole("button", { name: /add another model/i })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^remove/i }));
    expect(await screen.findByLabelText(/api key/i)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /add another model/i })).toBeNull();
  });
});
