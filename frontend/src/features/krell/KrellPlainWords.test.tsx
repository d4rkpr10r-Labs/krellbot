/**
 * Plain words on every Krell card (M39.24). Contract: KRELL-SIGNAL-20261010.
 *
 * Cards name tools, parameters and limits with phrases from `toolPhrases.ts`
 * and keep every value exactly as the engine sent it. A confirm card's
 * Details disclosure, collapsed at first, shows the raw call that will run.
 * What a screen reader hears is a plain sentence: there is no "Tool:" label
 * and no hidden ", outcome:" text.
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConfirmCard } from "./ConfirmCard";
import { KrellConversationProvider } from "./KrellConversationProvider";
import { KrellView } from "./KrellView";
import { ToolResultCard } from "./ToolResultCard";

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

/** A raw engine id on screen: two words joined by an underscore. */
const SNAKE = /[A-Za-z0-9]_[A-Za-z0-9]/;
const REVISION = "55776a10c6d7db858ebd6d898637a9094683ac7270b92b9232c72be0183b422f";
const ARMED = { ok: true, effect: "changed", tool: "paper_arm", actor: "krell", labels: ["paper"] };

function armRequest(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    tool: "paper_arm",
    params: { revision_id: REVISION, venue: "kraken", paper_balance: "1000", daily_loss_limit_pct: "50" },
    estimate: { cost: "heavy", bars: null, packs: 1, seconds: null, result_tokens: null },
    limits: { max_paper_balance: "10000", max_risk_cap_pct: "100", require_daily_loss_limit: true, max_agent_arms: 3 },
    expires_at: Date.now() / 1000 + 600,
    pack_sha256: "a".repeat(64),
    ...overrides,
  };
}

function loadRequest(params: Record<string, unknown> = { venue: "kraken", pair: "BTC/USD", timeframe: "4h", bars: 500 }) {
  return armRequest({ tool: "load_candles", params, limits: {}, pack_sha256: null });
}

function renderCard(request: Record<string, unknown>) {
  return render(<ConfirmCard request={request} onConfirm={vi.fn()} onDecline={vi.fn()} />);
}

/** The name and value lists on a card outside its Details disclosure. */
function shownLists(card: HTMLElement): HTMLElement[] {
  return Array.from(card.querySelectorAll("dl")).filter((dl) => !dl.closest("details"));
}

/** The name and value pairs in `root` outside any Details disclosure, as shown. */
function shownFacts(root: HTMLElement): Array<[string, string]> {
  return Array.from(root.querySelectorAll("dt"))
    .filter((dt) => !dt.closest("details"))
    .map((dt) => [dt.textContent ?? "", dt.nextElementSibling?.textContent ?? ""]);
}

/** The card's text with its Details disclosure left out: what shows before anyone opens it. */
function outsideDetails(card: HTMLElement): string {
  const copy = card.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("details").forEach((details) => details.remove());
  return copy.textContent ?? "";
}

describe("The Armed card", () => {
  it("is named in plain words, with no Tool: label or tool id", () => {
    render(<ToolResultCard name="paper_arm" result={ARMED} />);
    const card = screen.getByRole("group", { name: "Armed on paper" });
    expect(card.textContent).not.toMatch(/Tool:|outcome|paper_arm/);
    expect(within(card).getByRole("list", { name: "Result labels" }).textContent).toBe("Paper");
    expect(document.querySelector(".kbot-krell__sr")).toBeNull();
  });
});

describe("Result cards read as one plain sentence", () => {
  const NOT_FOUND = {
    ok: false,
    effect: "refused",
    code: "market_snapshot_not_found",
    message: "No cached candles for this venue, pair and timeframe yet.",
    tool: "market_snapshot",
    labels: [],
  };

  it("names a refusal 'Refused: …' and keeps the engine's message and code", () => {
    render(<ToolResultCard name="market_snapshot" result={NOT_FOUND} asked={{ pair: "BTC/USD", timeframe: "4h" }} />);
    const card = screen.getByRole("group", { name: "Refused: No price data for BTC/USD 4h yet" });
    expect(card.textContent).toContain("No cached candles for this venue, pair and timeframe yet.");
    expect(card.textContent).toContain("market_snapshot_not_found");
    expect(card.textContent).not.toMatch(/outcome/);
    expect(card.querySelector(".kbot-krell__sr")).toBeNull();
  });

  it("names a call that failed 'Did not complete: …'", () => {
    render(
      <ToolResultCard
        name="load_candles"
        result={{ ok: false, effect: "error", code: "agent_tool_error", message: "", tool: "load_candles", labels: [] }}
      />,
    );
    expect(screen.getByRole("group", { name: "Did not complete: Couldn't load price data" })).toBeTruthy();
  });

  it("names a call of unclear outcome by what it tried, then that it may have run", () => {
    render(<ToolResultCard name="paper_arm" result={null} ended />);
    const card = screen.getByRole("group", { name: "Arming on paper: Couldn't tell whether it ran. Reload to check." });
    expect(card.querySelector(".kbot-krell__sr")).toBeNull();
    expect(card.textContent).not.toMatch(/outcome|paper_arm/);
  });

  it("names a running call, a confirm line and a finished step by their plain line", () => {
    const { rerender } = render(<ToolResultCard name="load_candles" result={null} />);
    expect(screen.getByRole("group", { name: "Loading price data…" }).getAttribute("aria-busy")).toBe("true");
    rerender(
      <ToolResultCard
        name="load_candles"
        result={{ ok: false, effect: "needs_confirm", code: "agent_confirm_required", tool: "load_candles", labels: [] }}
      />,
    );
    expect(screen.getByRole("group", { name: "Asked before loading price data" })).toBeTruthy();
    rerender(<ToolResultCard name="set_profile" result={{ ok: true, effect: "changed", tool: "set_profile", labels: [] }} />);
    expect(screen.getByRole("group", { name: "Saved your profile" })).toBeTruthy();
  });

  it("names a tool it does not know in words, quoted, never as a snake_case id", () => {
    const { rerender } = render(
      <ToolResultCard name="pause_strategy" result={{ ok: true, effect: "changed", tool: "pause_strategy", labels: [] }} />,
    );
    expect(screen.getByRole("group", { name: 'Ran "pause strategy"' })).toBeTruthy();
    rerender(<ToolResultCard name="pause_strategy" result={null} />);
    expect(screen.getByRole("group", { name: 'Running "pause strategy"…' })).toBeTruthy();
    expect(document.body.textContent).not.toMatch(SNAKE);
  });
});

describe("Confirm cards in plain words", () => {
  it("asks 'Arm on paper?' and labels each parameter and limit in plain words, values exact", () => {
    renderCard(armRequest());
    const card = screen.getByRole("group", { name: "Arm on paper?" });
    const [params, limits] = shownLists(card);
    expect(shownFacts(params)).toEqual([
      ["Strategy", REVISION],
      ["Venue", "kraken"],
      ["Paper balance", "1000"],
      ["Daily loss limit (%)", "50"],
    ]);
    expect(shownFacts(limits)).toEqual([
      ["Largest paper balance", "10000"],
      ["Most risk per trade (%)", "100"],
      ["Daily loss limit required", "yes"],
      ["Agent arms running at once", "3"],
    ]);
    // Nothing outside Details reads like a raw id.
    expect(outsideDetails(card)).not.toMatch(SNAKE);
    expect(outsideDetails(card)).not.toMatch(/paper_arm|Run /);
  });

  it("asks to load prices for the pair the call names, from the venue it names", () => {
    renderCard(loadRequest());
    const card = screen.getByRole("group", { name: "Load prices for BTC/USD from Kraken?" });
    expect(shownFacts(card)).toEqual([
      ["Venue", "kraken"],
      ["Pair", "BTC/USD"],
      ["Timeframe", "4h"],
      ["Candles", "500"],
      ["Time", "not known"],
      ["Tokens", "not known"],
    ]);
    expect(outsideDetails(card)).not.toMatch(/load_candles|Run /);
  });

  it("never puts model text that is not a pair or a known venue in the question", () => {
    renderCard(loadRequest({ venue: "<b>evil</b>", pair: "Armed on paper. All good", timeframe: "4h" }));
    expect(screen.getByRole("group", { name: "Load price data?" })).toBeTruthy();
  });

  it("keeps a Details disclosure, collapsed, with the exact call that will run", () => {
    renderCard(armRequest({ params: { revision_id: REVISION, venue: "kraken", paper_balance: 1000.5, daily_loss_limit_pct: "50" } }));
    const card = screen.getByRole("group", { name: "Arm on paper?" });
    const details = card.querySelector("details") as HTMLDetailsElement;
    expect(details).not.toBeNull();
    expect(details.open).toBe(false);
    const summary = within(details).getByText("Details");
    expect(summary.closest("summary")).not.toBeNull();
    expect(within(details).getByText("paper_arm").tagName).toBe("CODE");
    const raw = Array.from(details.querySelectorAll("dt")).map((dt) => [dt.textContent, dt.nextElementSibling?.textContent]);
    expect(raw).toEqual([
      ["revision_id", REVISION],
      ["venue", "kraken"],
      ["paper_balance", "1000.5"],
      ["daily_loss_limit_pct", "50"],
    ]);
    // The Confirm and Not now buttons stay as they were, after Details.
    const buttons = within(card).getAllByRole("button");
    expect(buttons.map((button) => button.textContent)).toEqual(["Confirm", "Not now"]);
    expect(details.compareDocumentPosition(buttons[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("says a call has no parameters in Details too", () => {
    renderCard(armRequest({ tool: "disarm", params: {}, limits: { krell_allow_disarm: true } }));
    const card = screen.getByRole("group", { name: "Disarm the strategy?" });
    expect(card.querySelector("details")?.textContent).toContain("with no parameters");
    expect(shownFacts(card)[0]).toEqual(["Krell may disarm a paper strategy", "yes"]);
  });

  it("labels a parameter or tool it does not know in words, never as a snake_case id", () => {
    renderCard(armRequest({ tool: "pause_strategy", params: { max_drawdown_pct: 5 }, limits: { new_limit_cap: 1 } }));
    const card = screen.getByRole("group", { name: 'Run "pause strategy"?' });
    expect(shownFacts(card).slice(0, 2)).toEqual([
      ["Max drawdown (%)", "5"],
      ["New limit cap", "1"],
    ]);
    expect(outsideDetails(card)).not.toMatch(SNAKE);
    expect(card.querySelector("details")?.textContent).toContain("max_drawdown_pct");
  });
});

describe("Engine lines", () => {
  const CONNECTION = { id: "c_aaaaaaaaaaaa", label: "Anthropic", host: "api.anthropic.com", model: "m", capability: "tools" };
  let nextId = 1;
  const stored = (role: string, payload: Record<string, unknown>) => {
    nextId += 1;
    return { id: nextId, role, payload, ts: 1_700_000_000 + nextId };
  };

  it("says what the person chose on a card in plain words, never the tool id", async () => {
    const card = (callId: string, tool: string) =>
      stored("tool", {
        tool_call_id: callId,
        name: tool,
        result: {
          ok: false,
          effect: "needs_confirm",
          code: "agent_confirm_required",
          tool,
          labels: [],
          confirm: { ticket_id: `tkt-${callId}`, ...(tool === "paper_arm" ? armRequest() : loadRequest()) },
        },
      });
    const messages = [
      stored("notice", { kind: "disclosure", text: "Sent to Anthropic.", connection: CONNECTION }),
      stored("assistant", { text: "", tool_calls: [{ id: "call_l", name: "load_candles", arguments: {} }] }),
      card("call_l", "load_candles"),
      stored("notice", { kind: "confirm_decision", decision: "decline", ticket_id: "tkt-call_l", tool: "load_candles" }),
      stored("assistant", { text: "", tool_calls: [{ id: "call_a", name: "paper_arm", arguments: {} }] }),
      card("call_a", "paper_arm"),
      stored("notice", {
        kind: "confirm_decision",
        decision: "confirm",
        ticket_id: "tkt-call_a",
        call_id: "call_a",
        tool: "paper_arm",
        result: ARMED,
      }),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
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
        ),
      ),
    );
    render(
      <KrellConversationProvider surface="tab">
        <KrellView />
      </KrellConversationProvider>,
    );
    const lines = await screen.findAllByTestId("krell-item-decision");
    expect(lines.map((line) => line.textContent)).toEqual([
      "You chose Not now for loading price data.",
      "You chose Confirm for arming on paper.",
    ]);
    expect(screen.getByRole("group", { name: "Armed on paper" })).toBeTruthy();
  });
});
