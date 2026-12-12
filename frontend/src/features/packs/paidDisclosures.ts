/**
 * Paid disclosures copy (M21.5) — Packs + Settings.
 * Mirrors docs/paid-disclosures.md. Contract: KRELL-SIGNAL-20261010.
 */

import { REFERRAL_PACKS_DISCLOSURE } from "../referral/copy";

export const PAID_DISCLOSURES_DOC_URL =
  "https://github.com/d4rkpr10r-Labs/krellbot/blob/main/docs/paid-disclosures.md";

export const PAID_DISCLOSURES_REFUNDS_URL =
  "https://github.com/d4rkpr10r-Labs/krellbot/blob/main/docs/refunds.md";

export const PAID_DISCLOSURES_TELEMETRY_URL =
  "https://github.com/d4rkpr10r-Labs/krellbot/blob/main/docs/telemetry.md";

/**
 * The one price the app shows (M46 decision D2): one subscription to the
 * Krellbot packs catalogue, at the price the owner sets. krellbot.dev and
 * docs/getting-started.md say the same; change them together.
 */
export const SUBSCRIPTION_PRICE = "$39 a month";

/** What a buyer pays, and what stays free. */
export const PAID_DISCLOSURES_PRICE = `Price: the Krellbot packs subscription is ${SUBSCRIPTION_PRICE}. Krellbot itself, free starters and community packs stay free.`;

/** Packs / Settings summary: packs are tools, not personalized advice. */
export const PAID_DISCLOSURES_NOT_ADVICE =
  "Packs are tools — not personalized advice. Fixture and backtest results stay labeled. Does not promise gains.";

/**
 * Where to ask for a refund, and what it covers (path in docs/refunds.md).
 * The refund form removes only a pack entitlement that Checkout recorded; a
 * subscription licence records none, so the line says the subscription is
 * not refunded there. Refund-window terms are the owner's (M21.6) and are not
 * set, so the line names no window.
 */
export const PAID_DISCLOSURES_REFUND_WINDOW =
  "Refunds: request a refund for a pack bought with Checkout in Settings → Trust & billing. On success the local entitlement is revoked. A pack refund does not refund or cancel the subscription. See docs/refunds.md.";

/** Telemetry stays opt-in; default off. */
export const PAID_DISCLOSURES_TELEMETRY_OPT_IN =
  "Telemetry is opt-in (default off). Nothing leaves the machine until the operator enables it; payloads never include keys, secrets, or strategy source.";

/** Fee share / referral line when that earn path is shown. */
export const PAID_DISCLOSURES_FEE_SHARE_REFERRAL = REFERRAL_PACKS_DISCLOSURE;

export const PAID_DISCLOSURES_TITLE = "Paid disclosures";

export const PAID_DISCLOSURES_LEDE =
  "What Krellbot packs cost, and what stays true when you pay: fee share / referral when shown, packs are not advice, refunds for packs bought with Checkout, and opt-in telemetry.";

/** Phrases the M21.5 accept command must find in docs/ + frontend/src. */
export const PAID_DISCLOSURES_ACCEPT_PHRASES = [
  "not personalized advice",
  "refund",
  "opt-in",
  "fee share",
  "referral",
] as const;

export function paidDisclosuresCopyIsComplete(text: string): boolean {
  const lowered = text.toLowerCase();
  for (const phrase of PAID_DISCLOSURES_ACCEPT_PHRASES) {
    if (!lowered.includes(phrase.toLowerCase())) {
      return false;
    }
  }
  if (/guaranteed\s+returns?/i.test(text) || /guaranteed\s+profit/i.test(text)) {
    return false;
  }
  return true;
}
