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

  it("says Ready when every guardrail is clear", async () => {
    render(
      <LiveGuardrails
        client={clientReturning({ ok: true, code: "ok", blocking_codes: [], rails: [] })}
      />,
    );
    const verdict = await screen.findByTestId("live-guardrails-ok");
    expect(verdict.textContent).toBe("Ready: every guardrail is clear.");
    expect(verdict.getAttribute("data-ok")).toBe("true");
    expect(screen.queryByTestId("live-guardrails-blocking")).toBeNull();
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
