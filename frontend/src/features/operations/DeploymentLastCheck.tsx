/**
 * A paper deployment's last check: what shows the run is working (M41.17).
 *
 * Read from paper health for the row's own venue and pair: `last_check` is
 * the latest tick of the current arm, as the engine recorded it. It reads
 * again every 30 seconds, as Run's paper health does. A run with no check
 * yet, and a read that failed, are said as such: no time is made up. Run,
 * one click away, says what the check did.
 */
import { useEffect, useState, type JSX } from "react";
import { plainTimeFromSeconds } from "../../components/format/timeFormat";
import type { PaperClient } from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";

/** Reads paper health (`GET /api/v1/paper/health`); the shell's paper client has it. */
export type PaperHealthReader = Pick<PaperClient, "getHealth">;

const READ_INTERVAL_MS = 30_000;
const SEE_RUN = "See Run for what it did";
const NO_CHECK_YET = "No check has run yet.";
const READ_FAILED = "Krellbot could not read this run's last check.";

type LastCheckRead = { key: string; health: PaperHealth | null };

export type DeploymentLastCheckProps = {
  reader: PaperHealthReader | undefined;
  venue: string;
  pair: string;
  onOpenRun?: () => void;
  testId: string;
};

export function DeploymentLastCheck({
  reader,
  venue,
  pair,
  onOpenRun,
  testId,
}: DeploymentLastCheckProps): JSX.Element | null {
  const key = `${venue}\u0000${pair}`;
  // null health: the read failed.
  const [read, setRead] = useState<LastCheckRead | null>(null);
  const canRead = typeof reader?.getHealth === "function";

  useEffect(() => {
    if (!reader?.getHealth) return;
    let active = true;
    let latest = 0;
    const load = (): void => {
      const request = ++latest;
      reader.getHealth!({ venue, pair }).then(
        (health) => {
          if (active && request === latest) setRead({ key, health });
        },
        () => {
          if (active && request === latest) setRead({ key, health: null });
        },
      );
    };
    load();
    const interval = window.setInterval(load, READ_INTERVAL_MS);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [reader, venue, pair, key]);

  if (!canRead || read === null || read.key !== key) return null;
  const { health } = read;
  if (health === null) {
    return (
      <p className="kbot-ops__last-check" data-testid={testId}>
        {READ_FAILED}
      </p>
    );
  }
  if (health.armed !== true) return null;
  const shown = plainTimeFromSeconds(health.last_check);
  if (shown.iso === null) {
    return (
      <p className="kbot-ops__last-check" data-testid={testId}>
        {NO_CHECK_YET}
      </p>
    );
  }
  return (
    <p className="kbot-ops__last-check" data-testid={testId}>
      Last check{" "}
      <time dateTime={shown.iso} title={shown.iso}>
        {shown.text}
      </time>
      .{" "}
      {onOpenRun ? (
        <>
          <button type="button" className="kbot-ops__deploy-link" onClick={onOpenRun}>
            {SEE_RUN}
          </button>
          .
        </>
      ) : (
        `${SEE_RUN}.`
      )}
    </p>
  );
}
