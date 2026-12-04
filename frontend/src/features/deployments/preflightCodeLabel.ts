import { PAPER_ONLY_REFUSAL_SENTENCE } from "../../release/releaseCopy";

export type PreflightCode = string;

export type PreflightCodeLabel = {
  label: string;
  code: PreflightCode;
  isKnown: boolean;
  isUnknown: boolean;
};

const UNKNOWN_CODE = "(unknown code)";

// Canonical preflight codes the LivePreflight panel may surface; each maps
// to its Title-Cased user-facing label.
const KNOWN_LABELS: Record<string, string> = {
  ok: "Ok",
  mode_not_sandbox: "Mode not sandbox",
  account_mismatch: "Account mismatch",
  revision_id_missing: "Revision id missing",
  revision_mismatch: "Revision mismatch",
  stored_mode_not_sandbox: "Stored mode not sandbox",
  kill_switch_engaged: "Kill switch engaged",
  venue_unreachable: "Venue unreachable",
  rate_limited: "Rate limited",
  circuit_open: "Circuit open",
  preflight_blocked: "Preflight blocked",
  key_withdraw_capable: "Key withdraw capable",
  key_unknown_permission: "Key unknown permission",
  order_refused: "Order refused by the venue",
};

// Sentence-case fallback matching the canonical label style above
// ("Mode not sandbox", "Account mismatch", ...): underscores become spaces
// and only the first character of the whole value is capitalized.
function titleCase(value: string): string {
  const spaced = value.replace(/_/g, " ");
  return spaced.length === 0
    ? spaced
    : spaced[0].toUpperCase() + spaced.slice(1);
}

export function summarizePreflightCode(
  code: PreflightCode | null | undefined,
): PreflightCodeLabel {
  const value =
    typeof code === "string" && code.length > 0 ? code : UNKNOWN_CODE;
  const known = KNOWN_LABELS[value];
  const label = known !== undefined ? known : titleCase(value);
  return {
    label,
    code: value,
    isKnown: known !== undefined,
    isUnknown: known === undefined,
  };
}

// Guardrail refusal codes (src/krellbot/application/live_guardrails.py) as
// plain sentences, for people rather than logs (M41.16). The exact code
// stays one click away in the panel's Details.
const GUARDRAIL_SENTENCES: Record<string, string> = {
  // The engine sends this code only while the release is paper-only.
  live_disabled_paper_only_release: PAPER_ONLY_REFUSAL_SENTENCE,
  live_not_authorized: "No live grant is on file, so live trading isn't authorized yet",
  grant_expired: "The live grant has expired",
  kill_switch_engaged: "The kill switch is on",
  stop_required: "The strategy has no stop, and live trading needs one",
  max_account_pct_required:
    "The strategy sets no maximum share of the account, and live trading needs one",
};

/**
 * A guardrail code as a sentence without a final full stop. Unknown codes
 * fall back to the sentence-case label, so a new code never shows blank.
 */
export function guardrailCodeSentence(code: PreflightCode | null | undefined): string {
  if (typeof code === "string" && GUARDRAIL_SENTENCES[code] !== undefined) {
    return GUARDRAIL_SENTENCES[code];
  }
  return summarizePreflightCode(code).label;
}
