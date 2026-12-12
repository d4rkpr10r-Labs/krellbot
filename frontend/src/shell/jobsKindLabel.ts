export type JobsKindLabel = {
  label: string;
  isKnown: boolean;
  isUnknown: boolean;
};

/**
 * One label per job kind the engine registers (`JOB_KIND_*` in
 * `src/krellbot/api/jobs.py`), named as the Research view names the same
 * work. `jobsKindLabel.everyKind.test.ts` fails when the engine gains a kind
 * that has no label here.
 */
export const KNOWN_JOBS_KINDS: Readonly<Record<string, string>> = {
  "research.backtest": "Research backtest",
  "research.batch": "Research batch",
  "research.sweep": "Research sweep",
  "research.walk_forward": "Research walk-forward",
  "research.portfolio": "Research shared-capital backtest",
  "data.fetch_history": "Fetch public candles",
  "export.reproducibility": "Export reproducibility",
};

const UNKNOWN_LABEL = "—";

function sentenceCase(value: string): string {
  if (value.length === 0) {
    return value;
  }
  return value.charAt(0).toUpperCase() + value.slice(1);
}

export function summarizeJobsKind(kind: string | null | undefined): JobsKindLabel {
  if (typeof kind !== "string" || kind.trim().length === 0) {
    return { label: UNKNOWN_LABEL, isKnown: false, isUnknown: true };
  }
  const known = KNOWN_JOBS_KINDS[kind];
  if (typeof known === "string") {
    return { label: known, isKnown: true, isUnknown: false };
  }
  return {
    label: sentenceCase(kind.replace(/\./g, " ")),
    isKnown: false,
    isUnknown: true,
  };
}
