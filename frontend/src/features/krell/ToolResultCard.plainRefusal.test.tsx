/**
 * A refused Krell card speaks plainly (M46.K9). Contract: KRELL-SIGNAL-20261010.
 *
 * Under its head ("Refused: Couldn't arm on paper") a refused card shows one
 * plain sentence for why and the next step a person can take. The refusal
 * code and the engine's model-facing message (say "Load them with
 * load_candles first.") sit in a Details disclosure, closed at first. The
 * card is given the engine's result and only reads it.
 *
 * "Shown" here is what a sighted person sees: a closed Details shows its
 * summary and nothing else, and hidden elements show nothing. `textContent`
 * alone would count what Details keeps out of sight.
 *
 * Every refusal code the engine can hand a Krell card has its own sentence.
 * The codes are read from the engine's own files, so a new code without a
 * sentence fails here:
 *
 * - every `CODE_* = "…"` in `src/krellbot/agent/*.py` (the core, the agent
 *   limits, confirm tickets, the read, research and change tools, and
 *   Krell's own loop);
 * - every `CODE_*` in `application/paper.py` (paper arm, pause, resume and
 *   disarm answer through `PaperService`) and `application/user_policy.py`;
 * - the research codes `tools_research.py` passes through to a backtest
 *   (the keys of its `_REFUSAL_MESSAGES`);
 * - the `PredictionReadError` codes of the public market reads
 *   (`predictions/public_http.py`, `application/markets.py`) that the
 *   prediction market tools pass through.
 *
 * Codes those files declare that never reach a refused card are listed in
 * `NOT_ON_A_CARD`, each with the reason.
 *
 * A code the engine passes as a bare string literal (say
 * `_refused(tool, "some_code", …)`), and not through a `CODE_*` constant or
 * the two forms above, is not found here: such a code falls back to the
 * card's general sentence, and this test cannot fail for it.
 */
import { readdirSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { KrellToolResult } from "./client";
import { ToolResultCard, plainRefusal, plainRefusalCodes } from "./ToolResultCard";

afterEach(() => {
  cleanup();
  document.body.replaceChildren();
});

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "../../../..");
const AGENT = "src/krellbot/agent";

/** A file of the repository, with Windows line ends read as `\n` so a CRLF checkout scans the same. */
function repoFile(path: string): string {
  return readFileSync(resolve(REPO, path), "utf8").replace(/\r\n/g, "\n");
}

/** A raw engine id: two words joined by an underscore. */
const SNAKE = /[A-Za-z0-9]_[A-Za-z0-9]/;

// ---- the engine's codes ---------------------------------------------------------------

/** The files a `CODE_X = module.CODE_Y` alias can point into. */
const MODULES: Record<string, string> = {
  reservations: "src/krellbot/execution/reservations.py",
  research: "src/krellbot/application/research.py",
  holdout_locks: "src/krellbot/research/holdout_locks.py",
};

/**
 * Every module-level `CODE_X = "x"` in a Python file, by name, with or without a type
 * (`CODE_X: str = "x"`); `CODE_X = module.CODE_Y` resolves through `MODULES`.
 */
function codeConstants(path: string): Map<string, string> {
  const codes = new Map<string, string>();
  const name = String.raw`^(CODE_[A-Z0-9_]+)(?: *: *[A-Za-z_][\w.\[\]]*)? = `;
  for (const line of repoFile(path).split(/\r?\n/)) {
    if (!new RegExp(name).test(line)) continue;
    const literal = new RegExp(`${name}"([a-z0-9_]+)"$`).exec(line);
    if (literal) {
      codes.set(literal[1], literal[2]);
      continue;
    }
    const alias = new RegExp(`${name}([a-z_]+)\\.(CODE_[A-Z0-9_]+)$`).exec(line);
    if (!alias) throw new Error(`${path}: cannot read ${line}`);
    codes.set(alias[1], aliased(alias[2], alias[3], path));
  }
  return codes;
}

function aliased(module: string, name: string, from: string): string {
  const file = MODULES[module];
  if (!file) throw new Error(`${from}: ${module}.${name} is in a module this test does not read`);
  const value = codeConstants(file).get(name);
  if (!value) throw new Error(`${from}: ${module}.${name} is not in ${file}`);
  return value;
}

/** The research refusal codes a backtest passes through: the keys of `_REFUSAL_MESSAGES` in `tools_research.py`. */
function researchCodes(): string[] {
  const path = `${AGENT}/tools_research.py`;
  const source = repoFile(path);
  const start = source.indexOf("_REFUSAL_MESSAGES: dict[str, str] = {");
  if (start < 0) throw new Error(`${path} has no _REFUSAL_MESSAGES`);
  const body = source.slice(start, source.indexOf("\n}\n", start));
  return Array.from(body.matchAll(/^ {4}([a-z_]+)\.(CODE_[A-Z0-9_]+):/gm), (match) => aliased(match[1], match[2], path));
}

/** The codes of the public prediction market reads, which the prediction market tools pass through. */
function predictionCodes(): string[] {
  const files = ["src/krellbot/predictions/public_http.py", "src/krellbot/application/markets.py"];
  return files.flatMap((path) =>
    Array.from(repoFile(path).matchAll(/PredictionReadError\(\s*\d+,\s*"([a-z0-9_]+)"/g), (match) => match[1]),
  );
}

/** Every code the files above declare, refusal or not. */
function engineCodes(): Set<string> {
  const agentFiles = readdirSync(resolve(REPO, AGENT))
    .filter((name) => name.endsWith(".py"))
    .map((name) => `${AGENT}/${name}`);
  const files = [...agentFiles, "src/krellbot/application/paper.py", "src/krellbot/application/user_policy.py"];
  const codes = new Set<string>();
  for (const path of files) for (const code of codeConstants(path).values()) codes.add(code);
  for (const code of [...researchCodes(), ...predictionCodes()]) codes.add(code);
  return codes;
}

/** Codes the engine's files declare that never reach a refused Krell card, and why. */
const NOT_ON_A_CARD = new Map<string, string>([
  // krell_loop.py: the turn's own errors, shown as an error line, never as a tool result.
  ["krell_no_model", "a turn's error, not a tool result"],
  ["krell_budget_exhausted", "a turn's error, not a tool result"],
  ["krell_message_invalid", "a request error, not a tool result"],
  ["krell_mode_invalid", "a request error, not a tool result"],
  ["krell_decision_invalid", "a request error, not a tool result"],
  ["krell_body_invalid", "a request error, not a tool result"],
  ["krell_busy", "a request error, not a tool result"],
  ["krell_store_unavailable", "a turn's error, not a tool result"],
  ["krell_internal_error", "a turn's error; its tool-shaped form goes only to the model, never to a card"],
  ["provider_usage_limit", "a provider error, not a tool result"],
  // paper.py: answers that are no refusal, or that no agent tool can get.
  ["armed", "ok: a done step"],
  ["disarmed", "ok: a done step"],
  ["entries_paused", "ok: a done step"],
  ["entries_resumed", "ok: a done step"],
  ["already_paused", "ok (unchanged): a done step"],
  ["already_resumed", "ok (unchanged): a done step"],
  ["exported", "export only; no agent tool exports"],
  ["stop_raised", "raise stop only; no agent tool raises a stop"],
  ["invalid_stop", "raise stop only"],
  ["no_resting_stop", "raise stop only"],
  ["tick_running", "raise stop only"],
  ["stop_not_applied", "raise stop only"],
  ["stored_mode_not_paper", "tools_change.py reports it as agent_live_change_refused"],
  ["stored_mode_not_live", "only live.disarm checks for a live arm. Krell disarms paper runs through PaperService"],
  ["armed_again", "only the workstation's stop_live_run returns this conflict. Krell never calls it"],
  ["loss_limit_rollback_failed", "core.py settles it as agent_arm_unverified or agent_arm_cleanup_failed"],
  ["agent_arm_undone", "a journal receipt's code, never a result"],
  ["revision_applied", "ok: a done step; apply revision only, and no agent tool applies a revision"],
  ["running_revision_changed", "apply revision only"],
  ["different_strategy", "apply revision only"],
  ["revision_already_running", "apply revision only"],
  ["markets_changed", "apply revision only"],
  ["timeframe_changed", "apply revision only"],
  ["unresolved_order", "apply revision only"],
  [
    "obligations_unavailable",
    "apply revision only; run's close position and operator resolve and the Operations API also give it, and no agent tool reaches them",
  ],
  ["running_pack_unreadable", "apply revision only"],
  ["position_not_journaled", "apply revision only"],
  ["entry_not_journaled", "apply revision only"],
  ["journal_unreadable", "apply revision only"],
  ["paper_wallet_unreadable", "apply revision only"],
  // user_policy.py: the policy store's own answers to the workstation.
  ["ok", "the policy check's allow, never a refusal"],
  ["user_policy_updated", "a policy save, not an agent tool"],
  ["user_policy_bad_input", "a policy save or an unknown action, not an agent tool"],
  ["user_policy_changed", "a policy save, not an agent tool"],
  // markets.py: paper decisions only; the read tools never ask for it.
  ["prediction_offline", "prediction paper commands only, not the read tools"],
  [
    "invalid_provider",
    "markets._provider's guard: tools_read.py refuses any other provider first (mcp_invalid_request), and read_market checks PROVIDERS before _provider",
  ],
  // research.py: a backtest field agents never send.
  ["invalid_nodes", "the agent's ResearchRequest never sets nodes (tools_research.py), so research reads an empty list"],
]);

/** The codes a refused Krell card can be given. */
function cardCodes(): string[] {
  return [...engineCodes()].filter((code) => !NOT_ON_A_CARD.has(code)).sort();
}

// ---- what a person sees -----------------------------------------------------------------

/**
 * The text a sighted person sees in `root`: a closed Details shows only its
 * summary, and an element that is hidden or not displayed shows nothing.
 */
function shownText(root: Element): string {
  const parts: string[] = [];
  const walk = (node: Node): void => {
    if (node.nodeType === Node.TEXT_NODE) {
      parts.push(node.textContent ?? "");
      return;
    }
    if (!(node instanceof Element)) return;
    if (node instanceof HTMLElement && node.hidden) return;
    const style = getComputedStyle(node);
    if (style.display === "none" || style.visibility === "hidden") return;
    parts.push(" ");
    if (node instanceof HTMLDetailsElement && !node.open) {
      const summary = Array.from(node.children).find((child) => child.tagName === "SUMMARY");
      if (summary) walk(summary);
    } else {
      node.childNodes.forEach(walk);
    }
    parts.push(" ");
  };
  walk(root);
  return parts.join("").replace(/\s+/g, " ").trim();
}

function refused(code: string, message: string, overrides: Record<string, unknown> = {}): KrellToolResult {
  return { ok: false, effect: "refused", code, message, tool: "paper_arm", labels: ["paper"], ...overrides };
}

/** The engine's own words for a missing market (`tools_read.py`), exactly. */
const SNAPSHOT_MESSAGE = "No cached candles for this venue, pair and timeframe yet. Load them with load_candles first.";
const NOT_FOUND = refused("market_snapshot_not_found", SNAPSHOT_MESSAGE, { tool: "market_snapshot", labels: [] });

function card(): HTMLElement {
  const found = document.querySelector<HTMLElement>(".kbot-krell__card");
  if (!found) throw new Error("no card");
  return found;
}

// ---- tests ------------------------------------------------------------------------------

describe("The engine's refusal codes", () => {
  it("are read in full", () => {
    // If the engine's files change shape, the reads would find less; this keeps the checks below honest.
    expect(cardCodes()).toEqual(
      expect.arrayContaining([
        "market_snapshot_not_found",
        "load_candles_would_replace",
        "mcp_live_arm_refused",
        "agent_limit_venue",
        "agent_confirm_unknown",
        "agent_tool_cap_reached",
        "agent_live_change_refused",
        "user_policy_invalid",
        "already_armed",
        "over_reserved",
        "holdout_lock_changed",
        "gapped_data",
        "prediction_rate_limited",
        "prediction_fixture_missing",
      ]),
    );
  });

  it("leave out only codes the engine still declares", () => {
    const engine = engineCodes();
    for (const code of NOT_ON_A_CARD.keys()) expect(engine.has(code), `${code} is no longer in the engine`).toBe(true);
  });
});

describe("A refused card speaks plainly", () => {
  it("has a plain sentence and a next step for every refusal code the engine can send", () => {
    for (const code of cardCodes()) {
      const plain = plainRefusal(code);
      expect(plain, `${code} has no plain sentence in ToolResultCard.tsx`).toBeDefined();
      if (!plain) continue;
      for (const text of [plain.why, plain.next]) {
        expect(text, code).toMatch(/^[A-Z].*\.$/);
        expect(text, code).not.toMatch(SNAKE);
        expect(text, code).not.toContain(code);
      }
    }
  });

  it("makes no claim about the release, only about what Krell may do", () => {
    // Release-wide words belong to `frontend/src/release/` alone; these are the claims
    // `tests/test_release_copy_follows_the_live_flag.py` (RELEASE_CLAIMS) keeps out of every screen.
    const releaseClaims = [
      /(?<![\w-])paper[- ]only(?![\w-])/i,
      /\bthis release\b/i,
      /\blive trading unavailable\b/i,
      /\blive trading (?:is |stays )?(?:disabled|off)\b/i,
    ];
    const texts = cardCodes().flatMap((code) => {
      const plain = plainRefusal(code);
      return plain ? [plain.why, plain.next] : [];
    });
    for (const effect of ["refused", "error"]) {
      const { unmount } = render(<ToolResultCard name="paper_arm" result={refused("some_new_code", "", { effect })} />);
      texts.push(shownText(card()));
      unmount();
    }
    for (const text of texts) for (const claim of releaseClaims) expect(text).not.toMatch(claim);
  });

  it("calls a run paper only where the engine checked that it is on paper", () => {
    // These codes are decided without reading the stored mode: `already_armed` by venue and pair
    // (`config.find_armed`), `agent_change_not_allowed` by the agent limits before the tool's own
    // mode check, and `config_busy` by a lock every armed-record change takes. A live run there
    // cannot be stopped from Run. `kill_switch_engaged` names no mode: the kill switch refuses a
    // paper arm and, at the live gate (`live_gate.check_live_send`), a live arm too.
    expect(plainRefusal("already_armed")).toEqual({
      why: "A strategy is already armed on that venue and pair.",
      next: "If it's a paper run, stop it in Run first, or ask Krell for another pair.",
    });
    expect(plainRefusal("agent_change_not_allowed")).toEqual({
      why: "Your settings don't let Krell make this kind of change.",
      next: "If the strategy runs on paper, do it yourself in Run, or allow Krell under Changes agents may make to paper strategies in Settings → Agents & limits.",
    });
    expect(plainRefusal("config_busy")).toEqual({
      why: "Another change to your armed strategies was in progress.",
      next: "Wait a moment, then ask Krell to try again.",
    });
    expect(plainRefusal("kill_switch_engaged")).toEqual({
      why: "The kill switch is on, so nothing can be armed.",
      next: "Check the kill switch in Operations.",
    });
  });

  it("knows no code the engine does not send", () => {
    const codes = new Set(cardCodes());
    for (const code of plainRefusalCodes()) expect(codes.has(code), `${code} is not a refusal the engine sends`).toBe(true);
  });

  it("shows the sentence and next step, and never the code or the engine's words, for every code", () => {
    for (const code of cardCodes()) {
      const message = `Engine words for the model: call load_candles first (${code}).`;
      const { unmount } = render(<ToolResultCard name="paper_arm" result={refused(code, message)} />);
      const plain = plainRefusal(code);
      const shown = shownText(card());
      expect(shown, code).toContain(plain?.why);
      expect(shown, code).toContain(plain?.next);
      expect(shown, code).not.toContain(code);
      expect(shown, code).not.toContain("Engine words");
      expect(shown, code).not.toMatch(SNAKE);
      // Both are still on the card, in Details.
      const details = card().querySelector("details") as HTMLDetailsElement;
      expect(details.textContent, code).toContain(code);
      expect(details.textContent, code).toContain(message);
      unmount();
    }
  });

  it("reads a missing market plainly, with no tool name or code in sight", () => {
    render(<ToolResultCard name="market_snapshot" result={NOT_FOUND} asked={{ pair: "BTC/USD", timeframe: "4h" }} />);
    // The card is still named by its head alone.
    const group = screen.getByRole("group", { name: "Refused: No price data for BTC/USD 4h yet" });
    const shown = shownText(group);
    expect(shown).toContain(plainRefusal("market_snapshot_not_found")?.why);
    expect(shown).toContain(plainRefusal("market_snapshot_not_found")?.next);
    expect(shown).not.toContain("load_candles");
    expect(shown).not.toContain("market_snapshot_not_found");
    expect(shown).not.toContain(SNAPSHOT_MESSAGE);
    expect(shown).not.toMatch(SNAKE);
  });

  it("keeps the code and the engine's words in a Details disclosure, closed until opened", () => {
    render(<ToolResultCard name="market_snapshot" result={NOT_FOUND} />);
    const details = card().querySelector("details") as HTMLDetailsElement;
    expect(details).not.toBeNull();
    expect(details.open).toBe(false);
    const summary = within(details).getByText("Details");
    expect(summary.closest("summary")).not.toBeNull();
    expect(within(details).getByText("market_snapshot_not_found").tagName).toBe("CODE");
    expect(details.textContent).toContain(SNAPSHOT_MESSAGE);
    expect(shownText(card())).toContain("Details");

    fireEvent.click(summary);
    expect(details.open).toBe(true);
    const opened = shownText(card());
    expect(opened).toContain(SNAPSHOT_MESSAGE);
    expect(opened).toContain("market_snapshot_not_found");
  });

  it("gives a code it does not know a plain general sentence, with the code and words in Details", () => {
    render(<ToolResultCard name="paper_arm" result={refused("brand_new_refusal", "Some new engine words.")} />);
    expect(plainRefusal("brand_new_refusal")).toBeUndefined();
    const shown = shownText(card());
    expect(shown).toMatch(/^Refused : Couldn't arm on paper Paper [A-Z][^_]*\. [A-Z][^_]*\. ▸ Details$/);
    expect(shown).not.toContain("brand_new_refusal");
    expect(shown).not.toContain("Some new engine words.");
    const details = card().querySelector("details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("brand_new_refusal");
    expect(details.textContent).toContain("Some new engine words.");
  });

  it("reads a code it does not know as turned down when refused, and as not finished when it did not complete", () => {
    const general = (effect: string): string => {
      const { unmount } = render(<ToolResultCard name="paper_arm" result={refused("brand_new_refusal", "", { effect })} />);
      const shown = shownText(card());
      unmount();
      return shown;
    };
    expect(general("refused")).toBe(
      "Refused : Couldn't arm on paper Paper Krellbot turned this call down. Open Details to see what Krellbot sent. ▸ Details",
    );
    expect(general("error")).toBe(
      "Did not complete : Couldn't arm on paper Paper Krellbot couldn't finish this call. Open Details to see what Krellbot sent. ▸ Details",
    );
  });

  it("says something plain for a refusal with no code or words at all", () => {
    render(<ToolResultCard name="draft" result={{ ok: false, effect: "refused", tool: "draft", labels: [] }} />);
    const shown = shownText(card());
    expect(shown).toMatch(/^Refused : Couldn't save that draft [A-Z][^_]*\. [A-Z][^_]*\. ▸ Details$/);
  });

  it("reads a call that did not complete plainly too", () => {
    const failed = refused("agent_tool_error", "agent tool failed with an internal error (KeyError)", {
      effect: "error",
      tool: "load_candles",
      labels: [],
    });
    render(<ToolResultCard name="load_candles" result={failed} />);
    const group = screen.getByRole("group", { name: "Did not complete: Couldn't load price data" });
    const shown = shownText(group);
    expect(shown).toContain(plainRefusal("agent_tool_error")?.why);
    expect(shown).toContain(plainRefusal("agent_tool_error")?.next);
    expect(shown).not.toContain("KeyError");
    expect(shown).not.toContain("agent_tool_error");
  });

  it("only reads the result it is given", () => {
    const result = refused("agent_limit_balance", "agent paper arms need a paper balance of at most 1000", {
      result: { nested: ["kept"] },
    });
    const before = JSON.stringify(result);
    const frozen = (value: unknown): unknown => {
      if (typeof value === "object" && value !== null) Object.values(value).forEach(frozen);
      return Object.freeze(value);
    };
    frozen(result);
    render(<ToolResultCard name="paper_arm" result={result} />);
    expect(JSON.stringify(result)).toBe(before);
  });
});

describe("Cards that were not refused", () => {
  it("gain no Details and no added line", () => {
    const cases: Array<[string, KrellToolResult | null, boolean]> = [
      ["set_profile", { ok: true, effect: "changed", tool: "set_profile", labels: [] }, false],
      ["paper_arm", { ok: true, effect: "changed", tool: "paper_arm", labels: ["paper"] }, false],
      ["load_candles", { ok: false, effect: "needs_confirm", code: "agent_confirm_required", tool: "load_candles", labels: [] }, false],
      ["load_candles", null, false],
      ["paper_arm", null, true],
    ];
    for (const [name, result, ended] of cases) {
      const { container, unmount } = render(<ToolResultCard name={name} result={result} ended={ended} />);
      expect(container.querySelector("details"), name).toBeNull();
      expect(container.querySelector(".kbot-krell__card-detail"), name).toBeNull();
      unmount();
    }
  });
});
