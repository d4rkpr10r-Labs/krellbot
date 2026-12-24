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

/** The counts in words; throws on a reply that breaks the capacity contract. */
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
  return `Last check: ${c.running} of ${c.workers} running, ${c.queued} of ${c.queue_limit} waiting.${c.exclusive ? " The running job runs alone." : ""}`;
}

/** How many research jobs may run and wait. Reads the counts only when asked. */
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
    <details className="kbot-research__disclosure" data-testid="research-workers">
      <summary>How many jobs can run at once</summary>
      <p className="kbot-research__panel-note">
        One research job runs at a time by default, and four more can wait. To run up to four ordinary
        backtests at once, set KRELLBOT_RESEARCH_WORKERS to 2, 3 or 4, then restart the workstation. Each
        worker adds four places in the queue.
      </p>
      <p className="kbot-research__panel-note">
        Backtests that run at once share one processor core. Each one takes longer, and the whole set ends
        later than on one worker. Use more workers to queue more jobs or to start a short backtest beside a
        long one.
      </p>
      <p className="kbot-research__panel-note">
        A run that sets or confirms a holdout, or pins a window, runs alone. So do batches, sweeps,
        walk-forwards, shared-capital backtests and candle fetches. Jobs start in the order you send them. A
        new job is refused while the queue is full.
      </p>
      <button type="button" className="kbot-research__action" onClick={() => void check()}>
        Check job capacity
      </button>
      <p className="kbot-research__status" role="status">
        {status}
      </p>
    </details>
  );
}
