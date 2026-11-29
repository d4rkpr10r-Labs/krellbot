/**
 * The paper-arm card shows the strategy's own risk (M39.26). Contract: KRELL-SIGNAL-20261010.
 *
 * With a `paper_arm` confirm request the engine sends `strategy_risk` beside
 * the ticket: the pack's most risk per trade and stop, and the daily loss
 * limit the arm will apply. The card names them in plain words from
 * `toolPhrases.ts`, values exactly as sent, next to the agent limits, and
 * its accessible description carries the same sentence. When the engine
 * could not read the risk (`null`), the card says so and still asks.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConfirmCard } from "./ConfirmCard";
import { KrellConversationProvider } from "./KrellConversationProvider";
import { KrellView } from "./KrellView";

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

const REVISION = "55776a10c6d7db858ebd6d898637a9094683ac7270b92b9232c72be0183b422f";
const RISK = { max_account_pct: "2", stop: { kind: "pct", value: "3" }, daily_loss_limit: "5" };
const RISK_SENTENCE = "Most risk per trade: 2% of the account. Stop: 3% below entry. Daily loss limit: 5% of starting cash.";
const UNREADABLE = "The strategy's risk couldn't be read.";

function armRequest(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    tool: "paper_arm",
    params: { revision_id: REVISION, venue: "kraken", paper_balance: "1000", daily_loss_limit_pct: "5" },
    estimate: { cost: "heavy", bars: null, packs: 1, seconds: null, result_tokens: null },
    limits: { max_paper_balance: "10000", max_risk_cap_pct: "100", require_daily_loss_limit: true, max_agent_arms: 3 },
    expires_at: Date.now() / 1000 + 600,
    pack_sha256: "a".repeat(64),
    ...overrides,
  };
}

function renderCard(request: Record<string, unknown>) {
  return render(<ConfirmCard request={request} onConfirm={vi.fn()} onDecline={vi.fn()} />);
}

function riskLines(card: HTMLElement): string[] {
  const list = within(card).getByRole("list", { name: "The strategy's own risk" });
  return within(list)
    .getAllByRole("listitem")
    .map((item) => item.textContent ?? "");
}

function follows(earlier: Element, later: Element): boolean {
  return Boolean(earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING);
}

describe("The paper-arm card shows the strategy's own risk", () => {
  it("names the most risk per trade, the stop and the daily loss limit in plain words, values exact", () => {
    renderCard(armRequest({ strategy_risk: RISK }));
    const card = screen.getByRole("group", { name: "Arm on paper?", description: RISK_SENTENCE });
    expect(riskLines(card)).toEqual([
      "Most risk per trade: 2% of the account.",
      "Stop: 3% below entry.",
      "Daily loss limit: 5% of starting cash.",
    ]);
  });

  it("sits next to the agent limits, leaving Details and the buttons where they were", () => {
    renderCard(armRequest({ strategy_risk: RISK }));
    const card = screen.getByRole("group", { name: "Arm on paper?" });
    const [params, limits] = Array.from(card.querySelectorAll("dl")).filter((dl) => !dl.closest("details"));
    expect(params.textContent).toContain("Strategy");
    expect(limits.textContent).toContain("Most risk per trade (%)");
    const risk = within(card).getByRole("list", { name: "The strategy's own risk" });
    const details = card.querySelector("details") as HTMLDetailsElement;
    const buttons = within(card).getAllByRole("button");
    expect(buttons.map((button) => button.textContent)).toEqual(["Confirm", "Not now"]);
    expect(follows(limits, risk)).toBe(true);
    expect(follows(risk, within(card).getByText("Estimate"))).toBe(true);
    expect(follows(risk, details)).toBe(true);
    expect(follows(details, buttons[0])).toBe(true);
    expect(details.open).toBe(false);
    // Details still shows only the raw params that will run.
    expect(details.textContent).not.toContain("strategy_risk");
    expect(details.textContent).not.toMatch(/Most risk per trade|Stop:/);
  });

  it("shows an ATR stop in its own terms and a daily loss limit that is off", () => {
    renderCard(
      armRequest({
        strategy_risk: { max_account_pct: "100", stop: { kind: "atr", mult: "2", len: "14" }, daily_loss_limit: null },
      }),
    );
    const card = screen.getByRole("group", {
      name: "Arm on paper?",
      description: "Most risk per trade: 100% of the account. Stop: 2× ATR below entry. Daily loss limit: off.",
    });
    expect(riskLines(card)).toEqual([
      "Most risk per trade: 100% of the account.",
      "Stop: 2× ATR below entry.",
      "Daily loss limit: off.",
    ]);
  });

  it("keeps each value exactly as the engine sent it", () => {
    renderCard(
      armRequest({ strategy_risk: { max_account_pct: "2.50", stop: { kind: "pct", value: "0.75" }, daily_loss_limit: "12.5" } }),
    );
    const card = screen.getByRole("group", { name: "Arm on paper?" });
    expect(riskLines(card)).toEqual([
      "Most risk per trade: 2.50% of the account.",
      "Stop: 0.75% below entry.",
      "Daily loss limit: 12.5% of starting cash.",
    ]);
  });

  it("says the risk couldn't be read when the engine sent null, and still asks", () => {
    renderCard(armRequest({ strategy_risk: null }));
    const card = screen.getByRole("group", { name: "Arm on paper?", description: UNREADABLE });
    expect(within(card).getByText(UNREADABLE)).toBeTruthy();
    expect(within(card).queryByRole("list", { name: "The strategy's own risk" })).toBeNull();
    const buttons = within(card).getAllByRole("button");
    expect(buttons.map((button) => [button.textContent, (button as HTMLButtonElement).disabled])).toEqual([
      ["Confirm", false],
      ["Not now", false],
    ]);
    expect(card.querySelector("details")).not.toBeNull();
  });

  it.each([
    ["a number instead of the engine's exact text", { ...RISK, max_account_pct: 2 }],
    ["a stop of a kind it does not know", { ...RISK, stop: { kind: "trailing", value: "3" } }],
    ["a stop with no value", { ...RISK, stop: { kind: "pct" } }],
    ["no daily loss limit field", { max_account_pct: "2", stop: { kind: "pct", value: "3" } }],
    ["text that is not a number", { ...RISK, max_account_pct: "all of it" }],
    ["a negative stop", { ...RISK, stop: { kind: "pct", value: "-3" } }],
    ["a negative daily loss limit", { ...RISK, daily_loss_limit: "-5" }],
  ])("never guesses from %s: it says the risk couldn't be read", (_case, risk) => {
    renderCard(armRequest({ strategy_risk: risk }));
    expect(screen.getByRole("group", { name: "Arm on paper?", description: UNREADABLE })).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/all of it|-3%|-5%/);
  });

  it("shows nothing new on a card the engine sent no strategy risk with", () => {
    renderCard(armRequest({ tool: "load_candles", params: { venue: "kraken", pair: "BTC/USD", timeframe: "4h", bars: 500 }, limits: {} }));
    const card = screen.getByRole("group", { name: "Load prices for BTC/USD from Kraken?" });
    expect(card.getAttribute("aria-describedby")).toBeNull();
    expect(card.textContent).not.toMatch(/strategy's own risk|couldn't be read/i);
  });
});

describe("The card gets the strategy's risk from the engine", () => {
  const CONNECTION = { id: "c_aaaaaaaaaaaa", label: "Anthropic", host: "api.anthropic.com", model: "m", capability: "tools" };
  let nextId = 1;
  const stored = (role: string, payload: Record<string, unknown>) => {
    nextId += 1;
    return { id: nextId, role, payload, ts: 1_700_000_000 + nextId };
  };
  const opened = () => [
    stored("notice", { kind: "disclosure", text: "Sent to Anthropic.", connection: CONNECTION }),
    stored("notice", { kind: "opening", text: "Hi, I'm Krell.", question: "Standard or advanced?", quick_replies: [] }),
  ];
  const needsConfirm = (strategyRisk: unknown) => ({
    ok: false,
    effect: "needs_confirm",
    code: "agent_confirm_required",
    message: "Krell needs a human to confirm this call.",
    tool: "paper_arm",
    labels: ["paper"],
    confirm: { ticket_id: "tkt-risk", ...armRequest() },
    strategy_risk: strategyRisk,
  });
  const conversation = (messages: unknown[]) =>
    new Response(
      JSON.stringify({
        schema_version: "1",
        ok: true,
        effect: "unchanged",
        messages,
        profile: { mode: "standard", answers: {} },
        budget: null,
        connection: CONNECTION,
        disclosure: "Sent to Anthropic.",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  const sse = (events: Array<Record<string, unknown>>) =>
    new Response(
      events.map((event, i) => `id: ${i + 1}\r\nevent: ${String(event.type)}\r\ndata: ${JSON.stringify(event)}\r\n\r\n\r\n`).join(""),
      { status: 200, headers: { "Content-Type": "text/event-stream" } },
    );
  const renderTab = () =>
    render(
      <KrellConversationProvider surface="tab">
        <KrellView />
      </KrellConversationProvider>,
    );

  it("after a reload, from the stored result", async () => {
    const messages = [
      ...opened(),
      stored("user", { text: "Arm it on paper." }),
      stored("assistant", { text: "", tool_calls: [{ id: "call_arm", name: "paper_arm", arguments: {} }] }),
      stored("tool", { tool_call_id: "call_arm", name: "paper_arm", result: needsConfirm(RISK) }),
    ];
    vi.stubGlobal("fetch", vi.fn(async () => conversation(messages)));
    renderTab();
    await screen.findByTestId("krell-item-confirm");
    expect(screen.getByRole("group", { name: "Arm on paper?", description: RISK_SENTENCE })).toBeTruthy();
  });

  it.each([
    ["the risk it read", RISK, RISK_SENTENCE],
    ["that it couldn't read it", null, UNREADABLE],
  ])("live, from the confirm request: %s", async (_case, risk, description) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input) === "/api/v1/krell/messages") {
          return sse([
            { type: "tool_start", id: "call_arm", name: "paper_arm", arguments: {} },
            { type: "tool_result", id: "call_arm", name: "paper_arm", result: needsConfirm(risk) },
            { type: "confirm_request", id: "call_arm", confirm: needsConfirm(risk).confirm, strategy_risk: risk },
            { type: "done" },
          ]);
        }
        return conversation(opened());
      }),
    );
    renderTab();
    await screen.findByText("Hi, I'm Krell.");
    fireEvent.change(screen.getByPlaceholderText("Ask Krell about Krellbot"), { target: { value: "Arm it on paper." } });
    fireEvent.click(screen.getByTestId("krell-send"));
    await screen.findByTestId("krell-item-confirm");
    expect(screen.getByRole("group", { name: "Arm on paper?", description })).toBeTruthy();
  });
});
