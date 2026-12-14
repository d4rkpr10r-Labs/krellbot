import { useEffect, useRef, useState } from "react";
import { readJson } from "../markets/client";

type Capacity = {
  schema_version: string;
  workers: number;
  queue_limit: number;
  running: number;
  queued: number;
  exclusive: boolean;
};

function capacityText(c: Capacity): string {
  if (
    c.schema_version !== "1" ||
    typeof c.exclusive !== "boolean" ||
    ![c.workers, c.running, c.queued, c.queue_limit].every(Number.isSafeInteger) ||
    c.workers < 1 ||
    c.workers > 4 ||
    c.queue_limit !== c.workers * 4 ||
    c.running < 0 ||
    c.running > c.workers ||
    c.queued < 0 ||
    c.queued > c.queue_limit ||
    (c.exclusive && c.running !== 1)
  )
    throw new Error("Invalid worker counts");
  return `Last check showed ${c.running} of ${c.workers} running and ${c.queued} of ${c.queue_limit} queued.${c.exclusive ? " An exclusive job occupies the pool." : ""}`;
}

export function WorkerCapacity() {
  const [status, setStatus] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  async function check() {
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    setStatus("Checking job capacity…");
    try {
      const c = await readJson<Capacity>("/api/v1/research/capacity", request.signal);
      if (!request.signal.aborted) setStatus(capacityText(c));
    } catch {
      if (!request.signal.aborted) setStatus("Job capacity unknown. Check your workstation connection.");
    }
  }
  return (
    <details>
      <summary>Research workers</summary>
      <p>
        Set KRELLBOT_RESEARCH_WORKERS to 2, 3 or 4 before starting the workstation to overlap ordinary
        backtests. The default is 1. Jobs with pins, holdout changes or confirmations, multi-run jobs and data
        downloads use the pool exclusively. Jobs wait in submission order.
      </p>
      <button type="button" onClick={() => void check()}>
        Check job capacity
      </button>
      <p role="status">{status}</p>
    </details>
  );
}
