export type AlertCode = string;

export type AlertCodeLabel = {
  label: string;
  code: string;
  isKnown: boolean;
  isUnknown: boolean;
};

const EMPTY_CODE_LABEL = "—";

const KNOWN_ALERT_CODE_LABELS: Record<AlertCode, string> = {
  kill_switch_engaged: "Kill switch engaged",
  needs_reconcile: "Needs reconcile",
  live_refused: "Live refused",
  store_refused: "Store refused",
  intent_refused: "Intent refused",
  metadata_refusal: "Metadata refusal",
  live_disabled: "Live disabled",
  entries_paused: "Entries paused",
  entries_resumed: "Entries resumed",
  kill_switch_released: "Kill switch released",
  acknowledged: "Acknowledged",
  // A restored home holds its live runs (M46): why, in the person's words.
  restore_unmatched: "Restored home: the exchange does not match the restored records",
  // The exchange says a buy the restored records have not settled filled, no stop rests on its market, and
  // the hold places none for it. The buy's record may not name its run, so the label does not either.
  restore_unprotected:
    "Restored home: the exchange says a buy in the restored records filled, no stop rests on this market, " +
    "and nothing from Krellbot protects what was bought. See Restored home in Operations.",
  restore_unconfirmed: "Restored home: waiting for you to confirm the account and records",
  restore_unreadable: "Restored home: the restore record cannot be read",
  restored_home_unconfirmed: "Restored home: waiting for you to confirm the account and records",
};

function sentenceCase(value: string): string {
  const spaced = value.replace(/_/g, " ");
  return spaced.length === 0 ? spaced : spaced[0].toUpperCase() + spaced.slice(1);
}

export function summarizeAlertCode(
  code: string | null | undefined,
  kind?: string,
): AlertCodeLabel {
  if (code === null || code === undefined || code === "") {
    return {
      label: EMPTY_CODE_LABEL,
      code: "",
      isKnown: false,
      isUnknown: true,
    };
  }
  if (kind === "license_cache_broken") {
    return {
      label: `Krellbot cannot read ${code}. New entries for paid packs are on hold. Exits and stop repairs can continue.`,
      code,
      isKnown: true,
      isUnknown: false,
    };
  }
  if (kind === "pack_file_skipped" || kind === "run_record_unreadable") {
    // These messages contain identifiers a person needs to find exactly.
    return { label: code, code, isKnown: true, isUnknown: false };
  }
  const known = KNOWN_ALERT_CODE_LABELS[code];
  if (known !== undefined) {
    return { label: known, code, isKnown: true, isUnknown: false };
  }
  return { label: sentenceCase(code), code, isKnown: false, isUnknown: true };
}
