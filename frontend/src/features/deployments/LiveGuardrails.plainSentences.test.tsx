/**
 * Deploy's guardrails read as sentences, not `ok: false` and snake_case
 * codes (M41.16). The exact codes and engine messages stay in Details
 * (M41 owner decision 5).
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  LiveGuardrails,
  type LiveGuardrailsClient,
  type LiveGuardrailsView,
} from "./LiveGuardrails";
import { guardrailCodeSentence } from "./preflightCodeLabel";

afterEach(() => {
  cleanup();
});

const PAPER_ONLY_UNCHECKED: LiveGuardrailsView = {
  venue: "kraken",
  ok: false,
  code: "live_disabled_paper_only_release",
  message: "live guardrails blocking: live_disabled_paper_only_release",
  blocking_codes: ["live_disabled_paper_only_release"],
  rails: [
    {
      id: "paper_only_rail",
      active: true,
      blocking: true,
      code: "live_disabled_paper_only_release",
      message: "v0.9.7 is a paper-only release: live order send is disabled",
    },
    { id: "kill_switch", active: true, blocking: false, code: null, message: "kill switch clear" },
    { id: "grant_expiry", active: true, blocking: false, code: null, message: "live grant active" },
    {
      id: "stop_required",
      active: true,
      blocking: false,
      code: null,
      message: "live arm requires a pack stop (provide revision to check)",
      detail: { checked: false },
    },
  ],
};

const LIVE_ENABLED_RAILS = [
  {
    id: "paper_only_rail",
    active: false,
    blocking: false,
    code: null,
    message: "paper-only rail is not set for this release",
  },
  { id: "kill_switch", active: true, blocking: false, code: null, message: "kill switch clear" },
  { id: "grant_expiry", active: true, blocking: false, code: null, message: "live grant active" },
];

/** A live-enabled build with an active grant, checked against a revision. */
const LIVE_ENABLED_CHECKED: LiveGuardrailsView = {
  venue: "kraken",
  ok: true,
  code: "ok",
  message: "live guardrails clear",
  blocking_codes: [],
  rails: [
    ...LIVE_ENABLED_RAILS,
    {
      id: "stop_required",
      active: true,
      blocking: false,
      code: null,
      message: "pack stop present and positive",
      detail: { checked: true, stop_present: true, stop_ok: true },
    },
    {
      id: "max_account_pct",
      active: true,
      blocking: false,
      code: null,
      message: "max_account_pct=5",
      detail: { checked: true, max_account_pct: 5, max_account_pct_ok: true },
    },
  ],
};

/** The same build with no revision: nothing blocks, but two rails are unchecked. */
const LIVE_ENABLED_NO_REVISION: LiveGuardrailsView = {
  venue: "kraken",
  ok: true,
  code: "ok",
  message: "live guardrails clear",
  blocking_codes: [],
  rails: [
    ...LIVE_ENABLED_RAILS,
    {
      id: "stop_required",
      active: true,
      blocking: false,
      code: null,
      message: "live arm requires a pack stop (provide revision to check)",
      detail: { checked: false },
    },
    {
      id: "max_account_pct",
      active: true,
      blocking: false,
      code: null,
      message: "live arm requires max_account_pct > 0 (provide revision to check)",
      detail: { checked: false },
    },
  ],
};

function clientReturning(view: LiveGuardrailsView): LiveGuardrailsClient {
  return { getLiveGuardrails: vi.fn().mockResolvedValue(view) };
}

/** Text a person sees without opening Details. */
function visibleText(root: HTMLElement): string {
  const copy = root.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("details").forEach((details) => details.remove());
  return copy.textContent ?? "";
}

describe("Live guardrails in plain sentences", () => {
  it("names each rail's state in words and shows no code outside Details", async () => {
    render(<LiveGuardrails client={clientReturning(PAPER_ONLY_UNCHECKED)} />);
    const result = await screen.findByTestId("live-guardrails-result");

    const text = visibleText(result);
    expect(text).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
    expect(text).not.toMatch(/ok: (true|false)/);

    const rail = (id: string) => screen.getByTestId(`live-guardrails-rail-${id}`);
    expect(rail("paper_only_rail").getAttribute("data-state")).toBe("blocking");
    expect(rail("paper_only_rail").textContent).toContain("Blocking");
    expect(rail("paper_only_rail").textContent).toContain("Live trading is off in this release.");
    expect(rail("kill_switch").textContent).toContain("The kill switch is off.");
    expect(rail("grant_expiry").textContent).toContain("A live grant is active.");
    // A rail the engine could not check never reads as clear.
    expect(rail("stop_required").getAttribute("data-state")).toBe("unchecked");
    expect(rail("stop_required").textContent).toContain("Not checked");
    expect(rail("stop_required").textContent).toContain("Enter a revision ID to check it.");
    expect(rail("stop_required").textContent).not.toContain("Clear");
  });

  it("keeps the exact codes and the engine's messages in Details", async () => {
    render(<LiveGuardrails client={clientReturning(PAPER_ONLY_UNCHECKED)} />);
    const details = await screen.findByTestId("live-guardrails-details");
    expect(details.tagName).toBe("DETAILS");
    expect(details.hasAttribute("open")).toBe(false);
    const text = details.textContent ?? "";
    expect(text).toContain("live_disabled_paper_only_release");
    expect(text).toContain("v0.9.7 is a paper-only release: live order send is disabled");
    expect(text).toContain("live arm requires a pack stop (provide revision to check)");
    expect(screen.getByTestId("live-guardrails-code-paper_only_rail").textContent).toBe(
      "live_disabled_paper_only_release",
    );
  });

  it("says Ready when every guardrail is clear and checked", async () => {
    render(<LiveGuardrails client={clientReturning(LIVE_ENABLED_CHECKED)} />);
    const verdict = await screen.findByTestId("live-guardrails-ok");
    expect(verdict.textContent).toBe("Ready: every guardrail is clear.");
    expect(verdict.getAttribute("data-ok")).toBe("true");
    expect(verdict.getAttribute("data-verdict")).toBe("ready");
    expect(screen.queryByTestId("live-guardrails-blocking")).toBeNull();
  });

  it("never says Ready while the strategy's rails are unchecked, even when nothing blocks", async () => {
    render(<LiveGuardrails client={clientReturning(LIVE_ENABLED_NO_REVISION)} />);
    const verdict = await screen.findByTestId("live-guardrails-ok");
    expect(verdict.textContent).toBe("Strategy not checked: enter a revision ID.");
    expect(verdict.getAttribute("data-verdict")).toBe("unchecked");
    expect(verdict.className).not.toContain("result-line--ok");
    const result = screen.getByTestId("live-guardrails-result");
    expect(visibleText(result)).not.toContain("Ready");
    for (const id of ["stop_required", "max_account_pct"]) {
      expect(screen.getByTestId(`live-guardrails-rail-${id}`).getAttribute("data-state")).toBe(
        "unchecked",
      );
    }
    // The engine's own result is kept, in Details.
    expect(verdict.getAttribute("data-ok")).toBe("true");
    const details = screen.getByTestId("live-guardrails-details");
    expect(details.textContent).toContain("live guardrails clear");
  });

  it("gives every engine guardrail code a sentence and falls back for a new one", () => {
    for (const code of [
      "live_disabled_paper_only_release",
      "live_not_authorized",
      "grant_expired",
      "kill_switch_engaged",
      "stop_required",
      "max_account_pct_required",
    ]) {
      const sentence = guardrailCodeSentence(code);
      expect(sentence, code).not.toMatch(/_/);
      expect(sentence[0], code).toBe(sentence[0].toUpperCase());
    }
    expect(guardrailCodeSentence("brand_new_rail")).toBe("Brand new rail");
  });
});
