import { useEffect, useRef, useState } from "react";
import { formatPercent, roundHalfEven } from "../../components/format/decimalFormat";
import { readJson } from "../markets/client";

type Study = {
  model: string;
  job_id: string;
  receipt_canonical_sha256: string;
  inputs_sha256: string;
  seed: number;
  trade_count: number | null;
  draws: number;
  monte_carlo: null | { observed_loss: string; p95_loss: string };
  bootstrap: null | { lower_pct: string; upper_pct: string };
  entry_rule: null | {
    events: number;
    hits: number;
    observations: number;
    up_bars: number;
    extreme: number;
    shifts: number;
    p: string;
  };
};
const count = (x: number) => Number.isSafeInteger(x) && x >= 0;
const decimal = (x: string) => typeof x === "string" && x.length <= 320 && /^-?\d+(?:\.\d+)?$/.test(x);

// Preserve the full decimal order, including intervals narrower than a
// JavaScript number can distinguish. The backend emits fixed-point text.
function units(value: string, places: number): bigint {
  const [whole, fraction = ""] = value.split(".");
  return BigInt(whole + fraction.padEnd(places, "0"));
}

function ordered(left: string, right: string): boolean {
  const places = Math.max(left.length, right.length);
  return units(left, places) <= units(right, places);
}

function matchesProbability(p: string, extreme: number, shifts: number): boolean {
  if (!decimal(p)) return false;
  const places = p.split(".")[1]?.length ?? 0;
  const scale = 10n ** BigInt(places);
  const value = units(p, places);
  if (value <= 0n || value > scale) return false;
  // Exhaustive and sampled shifts both include the observed alignment.
  // Accept a rounded ratio only when it supports the five displayed places.
  const difference = value * BigInt(shifts) - BigInt(extreme) * scale;
  if (difference === 0n) return true;
  const twice = 2n * (difference < 0n ? -difference : difference);
  return places >= 5 && (twice < BigInt(shifts) || (twice === BigInt(shifts) && value % 2n === 0n));
}

function matches(s: Study | null, job: string, seed: number) {
  if (!s) return false;
  const { monte_carlo: m, bootstrap: b, entry_rule: r } = s;
  return (
    s.model === "backtest_resampling_v1" &&
    s.job_id === job &&
    s.seed === seed &&
    s.draws === 1024 &&
    [s.receipt_canonical_sha256, s.inputs_sha256].every((x) => typeof x === "string" && /^[a-f0-9]{64}$/.test(x)) &&
    (s.trade_count === null || count(s.trade_count)) &&
    ((s.trade_count ?? 0) < 2
      ? m === null && b === null
      : m && b && [m.observed_loss, m.p95_loss, b.lower_pct, b.upper_pct].every(decimal) &&
        ordered("0", m.observed_loss) && ordered("0", m.p95_loss) && ordered(b.lower_pct, b.upper_pct)) &&
    (r === null ||
      (r &&
        [r.events, r.observations, r.hits, r.up_bars, r.extreme, r.shifts].every(count) &&
        r.events > 0 &&
        r.events < r.observations &&
        r.up_bars > 0 &&
        r.up_bars < r.observations &&
        r.hits <= Math.min(r.events, r.up_bars) &&
        r.events - r.hits <= r.observations - r.up_bars &&
        r.shifts === Math.min(r.observations, s.draws) &&
        r.extreme > 0 &&
        r.extreme <= r.shifts &&
        // Every shift has at least zero hits, so zero observed hits means every shift counts.
        (r.hits > 0 || r.extreme === r.shifts) &&
        matchesProbability(r.p, r.extreme, r.shifts)))
  );
}

function Results({ study: s }: { study: Study }) {
  const { monte_carlo: m, bootstrap: b, entry_rule: r } = s;
  return (
    <div>
      <p>
        Seed {s.seed} · {s.trade_count ?? "Unknown"} completed trades · {s.draws} draws per trade study
      </p>
      {m && b ? (
        <>
          <p title={m.observed_loss + " / " + m.p95_loss}>
            Monte Carlo drawdown in quote currency. The worst decline in closed profits was{" "}
            {roundHalfEven(m.observed_loss, 4)}. Reordering trades gave a 95th percentile of{" "}
            {roundHalfEven(m.p95_loss, 4)}.
          </p>
          <p title={b.lower_pct + " to " + b.upper_pct}>
            Bootstrap 95% interval for mean net return per completed trade, {formatPercent(b.lower_pct)} to{" "}
            {formatPercent(b.upper_pct)}.
          </p>
          {(s.trade_count ?? 0) < 30 && <p>Small sample. A few trades can dominate these estimates.</p>}
        </>
      ) : s.trade_count === null ? (
        <p>Monte Carlo and bootstrap unknown. Completed-trade records are unavailable for this run.</p>
      ) : (
        <p>Monte Carlo and bootstrap unknown. At least two completed trades are required.</p>
      )}
      {r ? (
        <>
          <p>
            After {r.hits} of {r.events} entry targets, the next observed bar closed above its open. Across
            all eligible observations, {r.up_bars} of {r.observations} did so.
          </p>
          <p title={r.p}>
            Rule significance, one-sided p = {roundHalfEven(r.p, 5)}. At least as many hits occurred in{" "}
            {r.extreme} of {r.shifts} shifts including the original.
          </p>
        </>
      ) : (
        <p>Rule significance unknown. The sample needs varying targets and outcomes.</p>
      )}
      <p>
        Trade shuffling holds amounts fixed. Bootstrap draws assume independent trades. Circular shifts assume
        stable signal and price patterns, and ignore trading costs. Repeated strategy searches can make
        results look stronger. These diagnostics cannot confirm a strategy.
      </p>
      <p style={{ overflowWrap: "anywhere" }}>
        Receipt SHA-256 <code>{s.receipt_canonical_sha256}</code>
        <br />
        Study inputs SHA-256 <code>{s.inputs_sha256}</code>
      </p>
    </div>
  );
}

export function SeededStudy({ jobId }: { jobId: string }) {
  const [seed, setSeed] = useState("42");
  const [result, setResult] = useState<Study | null>(null);
  const [state, setState] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const valid = /^[0-9]{1,10}$/.test(seed) && Number(seed) < 2 ** 32;
  async function run() {
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    setState("Sampling…");
    setResult(null);
    try {
      const data = await readJson<Study | null>(
        "/api/v1/jobs/" + encodeURIComponent(jobId) + "/statistics/" + seed,
        request.signal,
      );
      if (request.signal.aborted) return;
      if (!matches(data, jobId, Number(seed))) {
        setState("Study unavailable. The response contradicts itself or does not match this run and seed.");
        return;
      }
      setState("");
      setResult(data);
    } catch {
      if (!request.signal.aborted)
        setState(
          "Study unavailable. Check your connection. If this run is from an earlier version or its saved files " +
            "changed, start a new development backtest.",
        );
    }
  }
  return (
    <details className="kbot-research__panel">
      <summary>Seeded backtest study</summary>
      <p>
        Explore trade order, uncertainty and entry timing on this stored simulation. Reuse the seed to repeat
        the draws. Large trade lists can take time.
      </p>
      <label className="kbot-research__field">
        Study seed{" "}
        <input
          className="kbot-research__input"
          value={seed}
          inputMode="numeric"
          onChange={(e) => {
            pending.current?.abort();
            setResult(null);
            setState("");
            setSeed(e.target.value);
          }}
        />
      </label>
      {!valid && <p>Choose an integer from 0 through 4294967295.</p>}
      <button className="kbot-research__action" type="button" disabled={!valid || state === "Sampling…"} onClick={() => void run()}>
        Run study
      </button>
      <div role="status">{state}</div>
      {result?.job_id === jobId && <Results study={result} />}
    </details>
  );
}
