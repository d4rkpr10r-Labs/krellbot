/**
 * The connect wizard (M39.11). Contract: KRELL-SIGNAL-20261010.
 *
 * Four screens: Give Krell a brain, provider and key, the model from the
 * provider's own list, then the existing connection test and Finish. The
 * fake engine below keeps the connections and keychain entries the routes
 * would, so the tests can say what is left behind. Every tier label, reason,
 * one-liner and variant note here is fixture text the wizard can only have
 * read from the guide route.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BRAIN_COPY, ConnectWizard, LEFT_NOTICE, type ConnectWizardProps } from "./ConnectWizard";

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

const SECRET = "sk-wizard-SECRET-0123456789";
const SOURCE = "https://example.test/notes";

/** Engine order on purpose: the wizard must follow the guide's order, not this one. */
const PROVIDERS = [
  { id: "custom_openai", label: "Custom OpenAI-compatible endpoint", format: "openai_compatible", base_url: null, custom: true, signin: "none", credential: "optional" },
  { id: "openrouter", label: "OpenRouter", format: "openai_compatible", base_url: "https://openrouter.ai/api/v1", custom: false, signin: "openrouter", credential: "required" },
  { id: "deepseek", label: "DeepSeek", format: "openai_compatible", base_url: "https://api.deepseek.com/v1", custom: false, signin: "none", credential: "required" },
  { id: "openai", label: "OpenAI", format: "openai_compatible", base_url: "https://api.openai.com/v1", custom: false, signin: "chatgpt", credential: "required" },
  { id: "anthropic", label: "Anthropic", format: "anthropic_messages", base_url: "https://api.anthropic.com", custom: false, signin: "none", credential: "required" },
];

const GUIDE = {
  schema_version: 1,
  as_of: "2026-11-28",
  criteria: [
    { id: "tool_use", label: "Fixture criterion one", text: "Fixture criterion one text." },
    { id: "strict_formats", label: "Fixture criterion two", text: "Fixture criterion two text." },
    { id: "long_context", label: "Fixture criterion three", text: "Fixture criterion three text." },
  ],
  tiers: [
    { id: "best", label: "Fixture tier A", providers: ["anthropic", "openai"], reason: "Fixture reason A." },
    { id: "good", label: "Fixture tier B", providers: ["deepseek"], reason: "Fixture reason B." },
    { id: "depends", label: "Fixture tier C", providers: ["openrouter", "custom_openai"], reason: "Fixture reason C." },
  ],
  providers: {
    anthropic: { tier: "best", one_liner: "Fixture line for Anthropic.", source_url: SOURCE },
    openai: { tier: "best", one_liner: "Fixture line for OpenAI.", source_url: SOURCE },
    deepseek: { tier: "good", one_liner: "Fixture line for DeepSeek.", source_url: SOURCE },
    openrouter: { tier: "depends", one_liner: "Fixture line for OpenRouter.", source_url: SOURCE },
    custom_openai: { tier: "depends", one_liner: "Fixture line for custom.", source_url: SOURCE },
  },
  variants: [
    { id: "reasoning", label: "Fixture reasoning", patterns: ["o3", "thinking"], strengths: "Reasoning pros.", tradeoffs: "Reasoning cons.", speed: "slow", cost: "high", as_of: "2026-11-28", source_url: SOURCE },
    { id: "fast_small", label: "Fixture fast", patterns: ["haiku", "mini"], strengths: "Fast pros.", tradeoffs: "Fast cons.", speed: "fast", cost: "low", as_of: "2026-11-28", source_url: SOURCE },
    { id: "flagship", label: "Fixture flagship", patterns: ["opus"], strengths: "Flagship pros.", tradeoffs: "Flagship cons.", speed: "slow", cost: "high", as_of: "2026-11-28", source_url: SOURCE },
    { id: "balanced", label: "Fixture balanced", patterns: [], strengths: "Balanced pros.", tradeoffs: "Balanced cons.", speed: "medium", cost: "medium", as_of: "2026-11-28", source_url: SOURCE },
  ],
};

const MODELS = [
  { id: "claude-haiku-9", display_name: "Claude Haiku 9", context_window: 200000 },
  { id: "claude-opus-9", display_name: "Claude Opus 9", context_window: 200000 },
  { id: "claude-sonnet-9", display_name: "Claude Sonnet 9", context_window: null },
  { id: "mystery-model", display_name: null, context_window: null },
  { id: "o3-deep", display_name: null, context_window: null },
];

type Call = { method: string; path: string; body: unknown };
type Reply = { status?: number; json: unknown };
type Capability = "tools" | "chat_only" | "failed";

function ok(body: Record<string, unknown>): Reply {
  return { json: { schema_version: "1", ok: true, effect: "unchanged", ...body } };
}

function refused(status: number, code: string, detail: string): Reply {
  return { status, json: { schema_version: "1", ok: false, effect: "refused", code, detail } };
}

type Engine = {
  calls: Call[];
  /** Stored connections, by id, as the engine would keep them. */
  connections: Map<string, { capability: Capability; model: string }>;
  /** Keychain entries, by connection id. */
  keychain: Map<string, string>;
  active(): string | null;
  /** Make a connection active as Settings or another window would. */
  activateElsewhere(id: string): void;
  posts(path: string): Call[];
};

const FLOW_ID = "0123456789abcdef0123456789abcdef";
const AUTHORIZE_URL = "https://openrouter.ai/auth?callback_url=http%3A%2F%2F127.0.0.1%3A51423%2Fcallback%2Ftok";

/**
 * A fake engine for the AI routes. Each add stores a connection (and its key
 * when one was sent); delete removes both, as the real route does.
 */
function installEngine(
  options: {
    capability?: Capability | (() => Capability);
    listing?: () => Reply;
    guide?: boolean;
    activeId?: string | null;
    holdAdd?: Promise<void>;
    activate?: () => Reply | null;
    /** Refuse deletes while this says so. */
    deleteFails?: () => boolean;
    /** Hold a sign-in start's answer until this settles. */
    holdSignin?: Promise<void>;
    /** The sign-in connects at once and stores this connection. */
    signinConnects?: string;
    /** Hold a probe's answer until this settles. */
    holdProbe?: Promise<void>;
  } = {},
): Engine {
  const calls: Call[] = [];
  const connections = new Map<string, { capability: Capability; model: string }>();
  const keychain = new Map<string, string>();
  let active: string | null = options.activeId ?? null;
  let next = 0;
  const view = (id: string) => ({
    id,
    preset: "anthropic",
    label: "Anthropic",
    format: "anthropic_messages",
    base_url: "https://api.anthropic.com",
    host: "api.anthropic.com",
    model: connections.get(id)?.model ?? "",
    auth: keychain.has(id) ? "key" : "none",
    capability: connections.get(id)?.capability ?? "unprobed",
    active: active === id,
    disclosure: "sent to Anthropic (api.anthropic.com)",
  });
  const handle = async (c: Call): Promise<Reply> => {
    if (c.path === "/api/v1/ai/providers") return ok({ providers: PROVIDERS });
    if (c.path === "/api/v1/ai/brain-guide") {
      return options.guide === false ? refused(404, "not_found", "not found") : ok({ guide: GUIDE });
    }
    if (c.path === "/api/v1/ai/models" && c.method === "POST") {
      return options.listing ? options.listing() : ok({ models: MODELS, listed: true });
    }
    if (c.path === "/api/v1/ai/connections" && c.method === "POST") {
      await options.holdAdd;
      next += 1;
      const id = `c_${String(next).repeat(12).slice(0, 12)}`;
      const body = c.body as { model: string; credential?: string };
      const cap = typeof options.capability === "function" ? options.capability() : options.capability ?? "tools";
      connections.set(id, { capability: cap, model: body.model });
      if (body.credential) keychain.set(id, body.credential);
      return ok({
        effect: "changed",
        connection: view(id),
        probe: { capability: cap, message: cap === "failed" ? "The model did not answer the check." : "", models: [], error: null },
      });
    }
    if (c.path === "/api/v1/ai/connections" && c.method === "GET") {
      return ok({ active, connections: [...connections.keys()].map(view) });
    }
    const match = /^\/api\/v1\/ai\/connections\/([^/]+)(?:\/(activate|probe))?$/.exec(c.path);
    if (match && connections.has(match[1])) {
      const id = match[1];
      if (c.method === "DELETE") {
        if (options.deleteFails?.()) {
          return refused(503, "ai_keychain_unavailable", "The OS keychain is not available, so the key was not stored or changed.");
        }
        connections.delete(id);
        keychain.delete(id);
        if (active === id) active = null;
        return ok({ effect: "changed", removed: id });
      }
      if (match[2] === "activate") {
        const forced = options.activate?.();
        if (forced) return forced;
        active = id;
        return ok({ effect: "changed", active: id, connection: view(id) });
      }
      if (match[2] === "probe") {
        await options.holdProbe;
        return ok({ effect: "changed", connection: view(id), probe: { capability: connections.get(id)!.capability, message: "probed" } });
      }
    }
    if (c.path === "/api/v1/ai/signin/openrouter") {
      await options.holdSignin;
      return ok({ effect: "changed", flow_id: FLOW_ID, authorize_url: AUTHORIZE_URL });
    }
    if (c.path === `/api/v1/ai/signin/${FLOW_ID}` && c.method === "DELETE") {
      return ok({ effect: "changed", cancelled: true, flow_id: FLOW_ID, state: "failed", code: "ai_signin_cancelled" });
    }
    if (c.path === `/api/v1/ai/signin/${FLOW_ID}` && options.signinConnects) {
      connections.set(options.signinConnects, { capability: "tools", model: "openrouter/auto" });
      return ok({ flow_id: FLOW_ID, state: "connected", connection_id: options.signinConnects });
    }
    if (c.path === `/api/v1/ai/signin/${FLOW_ID}`) return ok({ flow_id: FLOW_ID, state: "waiting" });
    return refused(404, "unexpected", `${c.method} ${c.path}`);
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const call: Call = {
        method: init?.method ?? "GET",
        path: String(input),
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
      };
      calls.push(call);
      const out = await handle(call);
      return new Response(JSON.stringify(out.json), {
        status: out.status ?? 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return {
    calls,
    connections,
    keychain,
    active: () => active,
    activateElsewhere: (id) => {
      active = id;
    },
    posts: (path) => calls.filter((c) => c.method === "POST" && c.path === path),
  };
}

function renderWizard(props: Partial<ConnectWizardProps> = {}) {
  const onConnected = vi.fn();
  const onAdded = vi.fn();
  const onSkip = vi.fn();
  const view = render(<ConnectWizard onConnected={onConnected} onAdded={onAdded} onSkip={onSkip} {...props} />);
  return { onConnected, onAdded, onSkip, view };
}

const title = (): HTMLElement => screen.getByTestId("ai-connect-title");
const next = (): HTMLButtonElement => screen.getByTestId("ai-connect-next") as HTMLButtonElement;

async function toProviderScreen(): Promise<void> {
  fireEvent.click(next());
  await screen.findByTestId("ai-connect-form");
  await screen.findByText("Fixture tier A");
}

async function toModelScreen(key = SECRET, providerName?: string): Promise<void> {
  await toProviderScreen();
  if (providerName) fireEvent.click(screen.getByRole("radio", { name: providerName }));
  fireEvent.change(screen.getByLabelText(/api key/i), { target: { value: key } });
  fireEvent.click(next());
  await waitFor(() => expect(screen.queryByTestId("ai-connect-models-loading")).toBeNull());
}

async function toTestScreen(modelName = "Claude Opus 9"): Promise<void> {
  await toModelScreen();
  fireEvent.click(await screen.findByRole("radio", { name: modelName }));
  fireEvent.click(next());
  await waitFor(() => expect(screen.queryByTestId("ai-connect-testing")).toBeNull());
}

beforeEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Screen 1: Give Krell a brain", () => {
  it("opens with the owner's words, the guide's criteria and Skip, and only reads from the engine", async () => {
    const engine = installEngine();
    const { onSkip } = renderWizard();
    expect(screen.getByTestId("ai-connect-progress").textContent).toBe("Step 1 of 4");
    expect(title().textContent).toBe("Give Krell a brain");
    expect(screen.getByText(BRAIN_COPY)).toBeTruthy();
    expect(BRAIN_COPY).toBe("Your AI is Krell's brain. It's optional, but it unlocks Krell and Krellbot's AI features.");
    expect(await screen.findByText("Fixture criterion two")).toBeTruthy();
    // Nothing takes focus on first show.
    expect(document.activeElement).toBe(document.body);

    fireEvent.click(screen.getByRole("button", { name: "Skip" }));
    expect(onSkip).toHaveBeenCalledTimes(1);
    expect(engine.calls.every((c) => c.method === "GET")).toBe(true);
    expect(engine.calls.map((c) => c.path)).toEqual(["/api/v1/ai/providers", "/api/v1/ai/brain-guide"]);
  });
});

describe("Screen 1 inside a page that has its own Skip and primary", () => {
  it("shows Skip only when it is given one, and can keep its Next out of the primary style", async () => {
    installEngine();
    render(<ConnectWizard onConnected={vi.fn()} quietStart />);
    expect(screen.queryByRole("button", { name: "Skip" })).toBeNull();
    expect(next().className).not.toContain("--primary");
    cleanup();
    renderWizard();
    expect(screen.getByRole("button", { name: "Skip" })).toBeTruthy();
    expect(next().className).toContain("kbot-ai-connect__btn--primary");
  });
});

describe("Screen 2: provider and key", () => {
  it("groups providers by the guide's tiers, in the guide's order, with its labels, reasons and one-liners", async () => {
    installEngine();
    renderWizard();
    await toProviderScreen();
    const tiers = ["best", "good", "depends"].map((id) => screen.getByTestId(`ai-connect-tier-${id}`));
    expect(tiers.map((t) => within(t).getAllByRole("radio").map((r) => r.getAttribute("value")))).toEqual([
      ["anthropic", "openai"],
      ["deepseek"],
      ["openrouter", "custom_openai"],
    ]);
    expect(within(tiers[0]).getByText("Fixture tier A")).toBeTruthy();
    expect(within(tiers[0]).getByText("Fixture reason A.")).toBeTruthy();
    expect(within(tiers[2]).getByText("Fixture reason C.")).toBeTruthy();
    const deepseek = screen.getByRole("radio", { name: "DeepSeek" });
    expect(deepseek.getAttribute("aria-describedby")).toBeTruthy();
    const described = (deepseek.getAttribute("aria-describedby") ?? "")
      .split(" ")
      .map((id) => document.getElementById(id)?.textContent)
      .join(" ");
    expect(described).toContain("Fixture line for DeepSeek.");
    expect(described).toContain("Fixture tier B");
    // The first provider of the first tier starts chosen.
    expect((screen.getByRole("radio", { name: "Anthropic" }) as HTMLInputElement).checked).toBe(true);
  });

  it("keeps the ChatGPT sign-in for OpenAI and the base URL for custom endpoints", async () => {
    installEngine();
    renderWizard();
    await toProviderScreen();
    expect(screen.queryByRole("button", { name: "Continue with ChatGPT" })).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "OpenAI" }));
    expect(screen.getByRole("button", { name: "Continue with ChatGPT" })).toBeTruthy();
    expect(screen.queryByLabelText(/base url/i)).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Custom OpenAI-compatible endpoint" }));
    expect(screen.getByLabelText(/base url/i)).toBeTruthy();
    expect(screen.getByLabelText("API key (optional)")).toBeTruthy();
    expect(screen.getByTestId("ai-base-url-hint").textContent).toContain("127.0.0.1");
  });

  it("asks for the key before listing models, and starts Settings here without a Back", async () => {
    const engine = installEngine();
    renderWizard({ startAt: 2 });
    await screen.findByText("Fixture tier A");
    expect(screen.getByTestId("ai-connect-progress").textContent).toBe("Step 2 of 4");
    expect(screen.queryByTestId("ai-connect-back")).toBeNull();
    fireEvent.click(next());
    expect(screen.getByRole("alert").textContent).toBe("Enter your API key.");
    expect(engine.posts("/api/v1/ai/models")).toHaveLength(0);
  });
});

describe("Key handling", () => {
  it("sends the key only to the draft listing and the add, never shows or stores it, and clears the field", async () => {
    const engine = installEngine();
    const { onConnected } = renderWizard();
    await toModelScreen();
    expect(engine.posts("/api/v1/ai/models").map((c) => c.body)).toEqual([{ preset: "anthropic", api_key: SECRET }]);
    // Listing stores nothing.
    expect(engine.posts("/api/v1/ai/connections")).toHaveLength(0);
    expect(engine.connections.size).toBe(0);

    fireEvent.click(screen.getByTestId("ai-connect-back"));
    const field = screen.getByLabelText(/api key/i) as HTMLInputElement;
    expect(field.type).toBe("password");
    expect(field.autocomplete).toBe("off");
    expect(field.value).toBe("");
    expect(screen.getByTestId("ai-key-held")).toBeTruthy();
    fireEvent.click(next());
    await screen.findByRole("radio", { name: "Claude Opus 9" });
    fireEvent.click(screen.getByRole("radio", { name: "Claude Opus 9" }));
    fireEvent.click(next());
    await screen.findByTestId("ai-connect-finish");
    fireEvent.click(screen.getByTestId("ai-connect-finish"));
    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));

    const add = engine.posts("/api/v1/ai/connections");
    expect(add.map((c) => c.body)).toEqual([{ preset: "anthropic", model: "claude-opus-9", credential: SECRET }]);
    const sent = engine.calls.filter((c) => JSON.stringify(c.body ?? "").includes(SECRET)).map((c) => c.path);
    expect(sent).toEqual(["/api/v1/ai/models", "/api/v1/ai/models", "/api/v1/ai/connections"]);
    expect(document.body.innerHTML).not.toContain(SECRET);
    expect(JSON.stringify({ ...window.localStorage })).not.toContain(SECRET);
    expect(JSON.stringify({ ...window.sessionStorage })).not.toContain(SECRET);
  });

  it("drops the held key on the way back to the first screen", async () => {
    const engine = installEngine();
    renderWizard();
    await toModelScreen();
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    expect(title().textContent).toBe("Give Krell a brain");
    fireEvent.click(next());
    expect(screen.queryByTestId("ai-key-held")).toBeNull();
    fireEvent.click(next());
    expect(screen.getByRole("alert").textContent).toBe("Enter your API key.");
    expect(engine.posts("/api/v1/ai/models")).toHaveLength(1);
  });

  it("drops the held key when the base URL changes, so it never goes to another host", async () => {
    const engine = installEngine();
    renderWizard();
    await toProviderScreen();
    fireEvent.click(screen.getByRole("radio", { name: "Custom OpenAI-compatible endpoint" }));
    fireEvent.change(screen.getByLabelText(/base url/i), { target: { value: "https://one.example/v1" } });
    fireEvent.change(screen.getByLabelText("API key (optional)"), { target: { value: SECRET } });
    fireEvent.click(next());
    await waitFor(() => expect(engine.posts("/api/v1/ai/models")).toHaveLength(1));
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    expect(screen.getByTestId("ai-key-held")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/base url/i), { target: { value: "https://two.example/v1" } });
    expect(screen.queryByTestId("ai-key-held")).toBeNull();
    fireEvent.click(next());
    await waitFor(() => expect(engine.posts("/api/v1/ai/models")).toHaveLength(2));
    expect(engine.posts("/api/v1/ai/models").map((c) => c.body)).toEqual([
      { preset: "custom_openai", api_key: SECRET, base_url: "https://one.example/v1" },
      { preset: "custom_openai", base_url: "https://two.example/v1" },
    ]);
  });

  it("drops the held key when the provider changes", async () => {
    const engine = installEngine();
    renderWizard();
    await toModelScreen();
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    fireEvent.click(screen.getByRole("radio", { name: "DeepSeek" }));
    expect(screen.queryByTestId("ai-key-held")).toBeNull();
    fireEvent.click(next());
    expect(screen.getByRole("alert").textContent).toBe("Enter your API key.");
    expect(engine.posts("/api/v1/ai/models")).toHaveLength(1);
  });
});

describe("Screen 3: the model", () => {
  it("puts Recommended for Krell first, flagship then balanced, each with the guide's strengths, trade-offs, speed and cost", async () => {
    installEngine();
    renderWizard();
    await toModelScreen();
    expect(title().textContent).toBe("Choose a model");
    const recommended = screen.getByTestId("ai-connect-recommended");
    const other = screen.getByTestId("ai-connect-other");
    expect(within(recommended).getByText("Recommended for Krell")).toBeTruthy();
    const order = (el: HTMLElement): string[] => within(el).getAllByRole("radio").map((r) => r.getAttribute("value") ?? "");
    expect(order(recommended)).toEqual(["claude-opus-9", "claude-sonnet-9", "mystery-model"]);
    expect(order(other)).toEqual(["o3-deep", "claude-haiku-9"]);
    expect(
      recommended.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    const flagship = screen.getByTestId("ai-connect-variant-flagship");
    expect(flagship.textContent).toContain("Fixture flagship");
    expect(flagship.textContent).toContain("Flagship pros.");
    expect(flagship.textContent).toContain("Flagship cons.");
    expect(flagship.textContent).toContain("Speed: slow");
    expect(flagship.textContent).toContain("Cost: high");
    expect(flagship.textContent).toContain("200,000 tokens of context");

    // Each model's description is its class's notes.
    const opus = screen.getByRole("radio", { name: "Claude Opus 9" });
    const notes = document.getElementById(opus.getAttribute("aria-describedby") ?? "");
    expect(notes?.textContent).toContain("Flagship pros.");
    expect(notes?.textContent).toContain("Flagship cons.");
  });

  it("puts a model the guide cannot classify in Balanced with Balanced's notes, inventing none", async () => {
    installEngine();
    renderWizard();
    await toModelScreen();
    const balanced = screen.getByTestId("ai-connect-variant-balanced");
    expect(within(balanced).getByRole("radio", { name: "mystery-model" })).toBeTruthy();
    expect(balanced.textContent).toContain("Balanced pros.");
    expect(balanced.textContent).not.toContain("Flagship");
  });

  it("filters the list as the person searches", async () => {
    installEngine();
    renderWizard();
    await toModelScreen();
    fireEvent.change(screen.getByLabelText("Search models"), { target: { value: "SONNET" } });
    expect(screen.getAllByRole("radio").map((r) => r.getAttribute("value"))).toEqual(["claude-sonnet-9"]);
    fireEvent.change(screen.getByLabelText("Search models"), { target: { value: "nothing-like-this" } });
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
    expect(screen.getByRole("status").textContent).toContain("No models match");
  });

  it("offers Enter a model ID only when the provider has no list, with the reason in plain words", async () => {
    installEngine();
    renderWizard();
    await toModelScreen();
    expect(screen.queryByLabelText("Model ID")).toBeNull();
    cleanup();

    const engine = installEngine({ listing: () => ok({ models: [], listed: false, reason: "no_model_list" }) });
    renderWizard();
    await toProviderScreen();
    fireEvent.click(screen.getByRole("radio", { name: "Custom OpenAI-compatible endpoint" }));
    fireEvent.change(screen.getByLabelText(/base url/i), { target: { value: "http://127.0.0.1:11434/v1" } });
    fireEvent.click(next());
    const field = await screen.findByLabelText("Model ID");
    // A keyless custom endpoint is listed with its base URL and no key.
    expect(engine.posts("/api/v1/ai/models").map((c) => c.body)).toEqual([
      { preset: "custom_openai", base_url: "http://127.0.0.1:11434/v1" },
    ]);
    expect(screen.getByTestId("ai-connect-model-reason").textContent).toBe(
      "This endpoint doesn't list its models, so enter the model ID it uses.",
    );
    expect(screen.queryByTestId("ai-connect-models")).toBeNull();
    expect(next().disabled).toBe(true);
    fireEvent.change(field, { target: { value: "llama-local" } });
    expect(next().disabled).toBe(false);
  });

  it("when the key may not list models, says so without calling the key rejected, and offers Try again and a model ID", async () => {
    let attempts = 0;
    installEngine({
      listing: () => {
        attempts += 1;
        return attempts === 1
          ? refused(502, "provider_auth_failed", "The provider rejected the credential.")
          : ok({ models: MODELS, listed: true });
      },
    });
    renderWizard();
    await toModelScreen();
    const alert = screen.getByRole("alert").textContent ?? "";
    expect(alert).toBe("The provider didn't share its model list with this key. (provider_auth_failed)");
    expect(alert).not.toMatch(/reject/i);
    expect(screen.getByTestId("ai-connect-model-reason").textContent).toBe(
      "Krellbot couldn't get the model list. Enter the model ID; the next screen tests it.",
    );
    fireEvent.change(screen.getByLabelText("Model ID"), { target: { value: "claude-typed" } });
    expect(next().disabled).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("radio", { name: "Claude Opus 9" })).toBeTruthy();
    expect(screen.queryByLabelText("Model ID")).toBeNull();
  });

  it.each([
    ["the provider is down", () => refused(502, "provider_unavailable", "The provider could not be reached.")],
    ["the list has no chat models", () => ok({ models: [], listed: true })],
  ])("when %s, the model ID can still be typed and tested", async (_label, listing) => {
    const engine = installEngine({ listing });
    renderWizard();
    await toModelScreen();
    expect(screen.getByTestId("ai-connect-model-reason").textContent).toBe(
      "Krellbot couldn't get the model list. Enter the model ID; the next screen tests it.",
    );
    fireEvent.change(screen.getByLabelText("Model ID"), { target: { value: "claude-typed" } });
    fireEvent.click(next());
    await screen.findByTestId("ai-connect-finish");
    expect(engine.posts("/api/v1/ai/connections").map((c) => (c.body as { model: string }).model)).toEqual(["claude-typed"]);
  });
});

describe("Screen 4: test, then finish", () => {
  it("tests through the add route, says the result plainly, and Finish activates and hands back", async () => {
    const engine = installEngine();
    const { onConnected, onAdded } = renderWizard();
    await toTestScreen();
    expect(title().textContent).toBe("Test the connection");
    expect(screen.getByTestId("ai-capability-tools").textContent).toBe("It works. Krell can use this model and its tools.");
    // Not ready until it is the active connection.
    expect(screen.queryByText("Ready for Krell")).toBeNull();
    expect(onAdded).toHaveBeenCalledTimes(1);
    expect(onConnected).not.toHaveBeenCalled();
    expect(engine.calls.some((c) => c.path.endsWith("/activate"))).toBe(false);

    fireEvent.click(screen.getByTestId("ai-connect-finish"));
    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(onConnected.mock.calls[0][0]).toMatchObject({ active: true, model: "claude-opus-9" });
    expect(engine.active()).toBe([...engine.connections.keys()][0]);
    expect(screen.getByTestId("ai-capability-tools").textContent).toBe("Ready for Krell");
  });

  it("Finish makes the new connection active even when another one was", async () => {
    const engine = installEngine({ activeId: "c_otherotherot" });
    const { onConnected } = renderWizard();
    await toTestScreen();
    expect(screen.queryByText("Ready for Krell")).toBeNull();
    fireEvent.click(screen.getByTestId("ai-connect-finish"));
    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(engine.active()).toBe([...engine.connections.keys()][0]);
  });

  it("shows no Ready for Krell and does not hand back when activation fails", async () => {
    installEngine({ activate: () => refused(500, "ai_store_failed", "Could not save the active model.") });
    const { onConnected } = renderWizard();
    await toTestScreen();
    fireEvent.click(screen.getByTestId("ai-connect-finish"));
    expect((await screen.findByRole("alert")).textContent).toBe("Could not save the active model. (ai_store_failed)");
    expect(onConnected).not.toHaveBeenCalled();
    expect(screen.queryByText("Ready for Krell")).toBeNull();
  });

  it("after a failed check, Back leaves no connection and no key, and a retry adds only one", async () => {
    let capability: Capability = "failed";
    const engine = installEngine({ capability: () => capability });
    const { onConnected } = renderWizard();
    await toTestScreen();
    expect(screen.getByTestId("ai-capability-failed").textContent).toBe("The model did not answer the check.");
    expect(screen.queryByTestId("ai-connect-finish")).toBeNull();
    expect(engine.connections.size).toBe(1);
    expect(engine.keychain.size).toBe(1);

    fireEvent.click(screen.getByTestId("ai-connect-back"));
    await waitFor(() => expect(engine.connections.size).toBe(0));
    expect(engine.keychain.size).toBe(0);
    expect(title().textContent).toBe("Choose a model");

    // Retry with the same choices: still at most one connection.
    fireEvent.click(next());
    await screen.findByTestId("ai-capability-failed");
    expect(engine.connections.size).toBe(1);
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    await waitFor(() => expect(engine.connections.size).toBe(0));

    capability = "tools";
    fireEvent.click(screen.getByRole("radio", { name: "Claude Sonnet 9" }));
    fireEvent.click(next());
    fireEvent.click(await screen.findByTestId("ai-connect-finish"));
    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(engine.connections.size).toBe(1);
    expect(engine.keychain.size).toBe(1);
    expect(engine.posts("/api/v1/ai/connections")).toHaveLength(3);
  });

  it("removes an unfinished connection when the wizard is cancelled or goes away, but keeps a finished one", async () => {
    const engine = installEngine();
    const { view } = renderWizard({ onCancel: vi.fn() });
    await toTestScreen();
    expect(engine.connections.size).toBe(1);
    fireEvent.click(screen.getByTestId("ai-connect-cancel"));
    await waitFor(() => expect(engine.connections.size).toBe(0));
    view.unmount();

    const second = renderWizard();
    await toTestScreen();
    expect(engine.connections.size).toBe(1);
    second.view.unmount();
    await waitFor(() => expect(engine.connections.size).toBe(0));
    expect(engine.keychain.size).toBe(0);

    const third = renderWizard();
    await toTestScreen();
    fireEvent.click(screen.getByTestId("ai-connect-finish"));
    await waitFor(() => expect(third.onConnected).toHaveBeenCalledTimes(1));
    third.view.unmount();
    await act(async () => undefined);
    expect(engine.connections.size).toBe(1);
    expect(engine.calls.filter((c) => c.method === "DELETE")).toHaveLength(2);
  });

  it("keeps, as finished, a connection that became the active one some other way, instead of deleting it on Cancel", async () => {
    const engine = installEngine();
    const onCancel = vi.fn();
    const { onConnected } = renderWizard({ onCancel });
    await toTestScreen();
    const id = [...engine.connections.keys()][0]!;
    engine.activateElsewhere(id);
    fireEvent.click(screen.getByTestId("ai-connect-cancel"));
    expect(onCancel).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(onConnected.mock.calls[0][0]).toMatchObject({ id, active: true });
    expect(engine.calls.some((c) => c.method === "DELETE")).toBe(false);
    expect(engine.connections.has(id)).toBe(true);
    expect(engine.keychain.has(id)).toBe(true);
  });

  it("shows a removal that failed on Back, and removes the connection before the next try", async () => {
    let failing = true;
    const engine = installEngine({ deleteFails: () => failing, capability: "failed" });
    renderWizard();
    await toTestScreen();
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    const error = await screen.findByTestId("ai-connect-remove-error");
    expect(title().textContent).toBe("Choose a model");
    expect(error.textContent).toContain("ai_keychain_unavailable");
    expect(engine.connections.size).toBe(1);

    failing = false;
    fireEvent.click(next());
    await screen.findByTestId("ai-capability-failed");
    expect(screen.queryByTestId("ai-connect-remove-error")).toBeNull();
    expect(engine.connections.size).toBe(1);
    expect(engine.posts("/api/v1/ai/connections")).toHaveLength(2);
  });

  it("sends the delete with keepalive and the CSRF header when the page goes away with a connection unfinished", async () => {
    const engine = installEngine();
    renderWizard();
    await toTestScreen();
    const id = [...engine.connections.keys()][0]!;
    const fetchMock = vi.mocked(fetch);
    window.dispatchEvent(new Event("pagehide"));
    await waitFor(() => expect(engine.connections.size).toBe(0));
    const sent = fetchMock.mock.calls.find(
      ([url, init]) => String(url) === `/api/v1/ai/connections/${id}` && init?.method === "DELETE",
    );
    expect(sent?.[1]?.keepalive).toBe(true);
    expect(new Headers(sent?.[1]?.headers).get("X-Krellbot-CSRF")).toBe("test-csrf");
    // Nothing is left for a later leave to delete again.
    cleanup();
    await act(async () => undefined);
    expect(engine.calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
  });

  it("finishes with a connection found active when the page becomes visible again", async () => {
    const engine = installEngine();
    const { onConnected } = renderWizard();
    await toTestScreen();
    const id = [...engine.connections.keys()][0]!;
    engine.activateElsewhere(id);
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    try {
      document.dispatchEvent(new Event("visibilitychange"));
      await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    } finally {
      visibility.mockRestore();
    }
    expect(onConnected.mock.calls[0][0]).toMatchObject({ id, active: true });
    expect(screen.getByTestId("ai-capability-tools").textContent).toBe("Ready for Krell");
    cleanup();
    await act(async () => undefined);
    expect(engine.calls.some((c) => c.method === "DELETE")).toBe(false);
    expect(engine.connections.has(id)).toBe(true);
  });

  it("after a back/forward cache restore, goes back to the model screen to test again", async () => {
    const engine = installEngine();
    const { onConnected } = renderWizard();
    await toTestScreen();
    window.dispatchEvent(new Event("pagehide"));
    await waitFor(() => expect(engine.connections.size).toBe(0));
    const restored = new Event("pageshow");
    Object.defineProperty(restored, "persisted", { value: true });
    act(() => {
      window.dispatchEvent(restored);
    });
    expect(title().textContent).toBe("Choose a model");
    expect(screen.getByTestId("ai-connect-left-notice").textContent).toBe(LEFT_NOTICE);
    expect(LEFT_NOTICE).toBe("The test connection was removed when you left. Test again.");
    fireEvent.click(next());
    fireEvent.click(await screen.findByTestId("ai-connect-finish"));
    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(engine.connections.size).toBe(1);
    expect(engine.active()).toBe([...engine.connections.keys()][0]);
  });

  it("cancels a sign-in still waiting when the page goes away", async () => {
    installEngine();
    vi.stubGlobal("open", vi.fn(() => null));
    renderWizard();
    await toProviderScreen();
    fireEvent.click(screen.getByRole("radio", { name: "OpenRouter" }));
    fireEvent.click(screen.getByRole("button", { name: "Sign in with OpenRouter" }));
    fireEvent.change(screen.getByLabelText("Model ID"), { target: { value: "openrouter/auto" } });
    fireEvent.click(next());
    await screen.findByTestId("ai-signin-waiting");
    window.dispatchEvent(new Event("pagehide"));
    const sent = vi
      .mocked(fetch)
      .mock.calls.find(([url, init]) => String(url) === `/api/v1/ai/signin/${FLOW_ID}` && init?.method === "DELETE");
    expect(sent?.[1]?.keepalive).toBe(true);
    expect(new Headers(sent?.[1]?.headers).get("X-Krellbot-CSRF")).toBe("test-csrf");
  });

  it("Back while a sign-in is starting opens nothing and cancels it on the engine", async () => {
    let release = (): void => {};
    const holdSignin = new Promise<void>((resolve) => {
      release = resolve;
    });
    const engine = installEngine({ holdSignin });
    const openSpy = vi.fn(() => null);
    vi.stubGlobal("open", openSpy);
    renderWizard();
    await toProviderScreen();
    fireEvent.click(screen.getByRole("radio", { name: "OpenRouter" }));
    fireEvent.click(screen.getByRole("button", { name: "Sign in with OpenRouter" }));
    fireEvent.change(screen.getByLabelText("Model ID"), { target: { value: "openrouter/auto" } });
    fireEvent.click(next());
    await waitFor(() => expect(engine.posts("/api/v1/ai/signin/openrouter")).toHaveLength(1));
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    release();
    await waitFor(() =>
      expect(engine.calls.some((c) => c.method === "DELETE" && c.path === `/api/v1/ai/signin/${FLOW_ID}`)).toBe(true),
    );
    expect(openSpy).not.toHaveBeenCalled();
    expect(screen.queryByTestId("ai-signin-waiting")).toBeNull();
    expect(title().textContent).toBe("Choose a model");
  });

  it("removes a connection whose add answers after the person went back", async () => {
    let release = (): void => {};
    const holdAdd = new Promise<void>((resolve) => {
      release = resolve;
    });
    const engine = installEngine({ holdAdd });
    const { onAdded } = renderWizard();
    await toModelScreen();
    fireEvent.click(screen.getByRole("radio", { name: "Claude Opus 9" }));
    fireEvent.click(next());
    expect(screen.getByTestId("ai-connect-testing")).toBeTruthy();
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    expect(title().textContent).toBe("Choose a model");
    release();
    await waitFor(() => expect(engine.calls.some((c) => c.method === "DELETE")).toBe(true));
    expect(engine.connections.size).toBe(0);
    expect(onAdded).not.toHaveBeenCalled();
  });
});

describe("Telling the page around it", () => {
  it("reports each screen through onStep, on first show and on every move", async () => {
    installEngine();
    const onStep = vi.fn();
    renderWizard({ onStep });
    expect(onStep.mock.calls.map((c) => c[0])).toEqual([1]);
    await toProviderScreen();
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    expect(onStep.mock.calls.map((c) => c[0])).toEqual([1, 2, 1]);
  });

  it("names a sign-in's connection through onStored before its check answers", async () => {
    vi.useFakeTimers();
    try {
      let releaseProbe = (): void => {};
      const holdProbe = new Promise<void>((resolve) => {
        releaseProbe = resolve;
      });
      const id = "c_signin000000";
      installEngine({ signinConnects: id, holdProbe });
      vi.stubGlobal("open", vi.fn(() => null));
      const onStored = vi.fn();
      const { onAdded } = renderWizard({ onStored, startAt: 2 });
      const settle = async (ms: number): Promise<void> => {
        await act(async () => {
          await vi.advanceTimersByTimeAsync(ms);
        });
      };
      await settle(0);
      fireEvent.click(screen.getByRole("radio", { name: "OpenRouter" }));
      fireEvent.click(screen.getByRole("button", { name: "Sign in with OpenRouter" }));
      fireEvent.change(screen.getByLabelText("Model ID"), { target: { value: "openrouter/auto" } });
      fireEvent.click(next());
      await settle(0);
      await settle(2000);
      // Connected, its check still running: the id is already out.
      expect(onStored.mock.calls).toEqual([[id]]);
      expect(onAdded).not.toHaveBeenCalled();
      releaseProbe();
      await settle(0);
      expect(onAdded).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("Moving between screens", () => {
  it("puts focus on the step title on Next and Back, never on first show", async () => {
    installEngine();
    renderWizard();
    expect(document.activeElement).not.toBe(title());
    await toProviderScreen();
    expect(document.activeElement).toBe(title());
    expect(title().textContent).toBe("Choose your AI");
    fireEvent.click(screen.getByTestId("ai-connect-back"));
    expect(document.activeElement).toBe(title());
    expect(title().textContent).toBe("Give Krell a brain");
  });
});

describe("Without the guide", () => {
  it("still lists the providers and the models, without tiers or notes", async () => {
    installEngine({ guide: false });
    renderWizard();
    fireEvent.click(next());
    await screen.findByTestId("ai-connect-form");
    expect(screen.queryByTestId("ai-connect-criteria")).toBeNull();
    expect(screen.getAllByRole("radio").map((r) => r.getAttribute("value"))).toEqual(PROVIDERS.map((p) => p.id));
    fireEvent.click(screen.getByRole("radio", { name: "Anthropic" }));
    fireEvent.change(screen.getByLabelText(/api key/i), { target: { value: SECRET } });
    fireEvent.click(next());
    await screen.findByRole("radio", { name: "Claude Opus 9" });
    expect(screen.queryByTestId("ai-connect-recommended")).toBeNull();
    expect(screen.queryByText(/pros\./)).toBeNull();
  });
});
