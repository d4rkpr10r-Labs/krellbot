/** Decision evidence belongs to the saved request, not the latest quote. */
export type PaperDecision = {
  status: string; reason?: string; decision_book_ms?: number;
  pack_revision?: string; request_id?: string; intent?: string;
  edge_per_contract?: string; forecast?: { minimum_edge?: string };
  order?: {
    book_observed_ms?: number; created_ms?: number; status?: string;
    filled?: string; intent?: string;
    provenance?: { pack_id?: string; pack_revision?: string; intent_id?: string };
  };
};

function stamp(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function decimal(value: unknown): value is string {
  return typeof value === "string" && /^\d{1,7}(\.\d{1,8})?$/.test(value);
}

export function FillExplanation({ run }: {
  run: { run_id: string; pack_revision?: string; last_decision: PaperDecision | null };
}) {
  const d = run.last_decision;
  if (d?.status !== "filled") return null;
  const receipt = d.order;
  const ref = receipt?.provenance;
  const edge = d.edge_per_contract;
  const minimum = d.forecast?.minimum_edge;
  if (!run.pack_revision || !/^[0-9a-f]{64}$/.test(run.pack_revision) ||
      d.pack_revision !== run.pack_revision || ref?.pack_revision !== d.pack_revision ||
      !d.request_id || ref.intent_id !== d.request_id || ref.pack_id !== run.run_id ||
      receipt?.status !== "filled" || receipt.intent !== d.intent ||
      (d.intent !== "buy_yes" && d.intent !== "buy_no") ||
      !stamp(d.decision_book_ms) || !stamp(receipt.created_ms) || !stamp(receipt.book_observed_ms) ||
      d.decision_book_ms > receipt.created_ms || receipt.created_ms >= receipt.book_observed_ms ||
      !decimal(receipt.filled) || Number(receipt.filled) <= 0 ||
      !decimal(minimum) || !decimal(edge) || Number(edge) <= 0 || Number(edge) > 1 ||
      Number(minimum) >= 1 || Number(edge) < Number(minimum)) {
    return <p>Fill explanation unknown. Check the saved decision and paper receipt.</p>;
  }
  return <p>The estimated advantage after fees was {edge} per contract against a minimum of {minimum}.
    A later book had enough depth to fill {receipt.filled} {d.intent === "buy_yes" ? "YES" : "NO"} contracts.
    The estimate does not predict settlement.</p>;
}
