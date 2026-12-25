import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type JSX, type RefObject } from "react";
import { formatPercent } from "../../components/format/decimalFormat";
import type { TimedEquity as Series, TimedEquityMonth, TimedEquityRead } from "./client";
import { envelopeIndices } from "./historyEnvelope";
import type { VisibleRange } from "./PriceWithTradesChart";
import "./TimedEquity.signal.css";

/**
 * A finished backtest's per-bar equity (ADR 0808, ADR 0814;
 * KRELL-SIGNAL-20261010): the strategy against buy and hold, the drawdown
 * from the highest equity so far, and the UTC monthly returns.
 *
 * Read only on request: a long run's series is large and reads take turns.
 * An answer is drawn only for the job and result it was asked for, and
 * only when each row's time is the trace's time at the same position. The
 * lines follow the price chart's Start bar and End bar by trace position,
 * so all three show the same bars, and each drawdown keeps the high from
 * the first bar. Floats place pixels only: every figure read out is the
 * served decimal text.
 */

// The charts are drawn at the width they are shown, whatever it is, so one
// unit is one CSS pixel and axis text keeps the research charts' 12 px at any
// width. Before the width is known (first paint, or a test without layout)
// they use 640.
const FALLBACK_WIDTH = 640;
// Most gridlines an axis draws (round steps give three to six).
const MAX_TICKS = 8;
// Longest label written out in full; longer ones are written as 1.25e17.
const MAX_PLAIN_LABEL = 14;
const CHART_HEIGHT = 220;
const PAD_TOP = 12;
const PAD_RIGHT = 12;
// Axis text is --font-size-xs (12 px) in the mono face: about 7.2 px a
// character, counted generously so labels never touch.
const LABEL_CHAR_PX = 7.5;
const LABEL_GAP_PX = 10;
const TIME_LINE_PX = 14;
// "YYYY-MM-DD", the date line of a two-line time label.
const DATE_CHARS = 10;
// The monthly tint deepens up to a move this large, in percent.
const FULL_TINT_PCT = 10;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const LOAD_LABEL = "Show per-bar equity";
const LOADING_LABEL = "Reading per-bar equity…";
const WAIT_COPY =
  "Reading per-bar equity. A long run can take several seconds, and waits for any other per-bar read to finish first.";
const UNAVAILABLE_COPY =
  "This run kept no per-bar equity. Runs finished before Krellbot kept it, runs longer than 1,000,000 bars and " +
  "runs whose file could not be saved have none. To draw these charts, run this backtest again. The rest of " +
  "this result is unaffected.";
const UNREADABLE_COPY =
  "This run's per-bar equity is damaged or belongs to another run, so it is not drawn. To draw these charts, " +
  "run this backtest again. The rest of this result is unaffected.";
const MISMATCH_COPY =
  "The per-bar equity does not match the bars of this result, so it is not drawn. Open the result again, " +
  "or run this backtest again.";
const MISSING_COPY = "Krellbot no longer has this job, so it has no per-bar equity. Open another result from Jobs.";

type Prepared = {
  series: Series;
  /** Pixel positions only, never shown: the served text is. */
  strategy: Float64Array;
  held: Float64Array;
  /** NaN while the running high is at or below 0. */
  drawdown: Float64Array;
};

type Load =
  | { status: "idle" | "loading" | "unavailable" | "unreadable" | "mismatch" | "missing" }
  | { status: "ready"; data: Prepared }
  | { status: "failed"; message: string };

type TraceTimes = ReadonlyArray<{ bar_ts?: unknown }>;

export type TimedEquityProps = {
  jobId: string;
  trace: TraceTimes;
  read: (jobId: string, signal?: AbortSignal) => Promise<TimedEquityRead>;
  /** The price chart's bars, inclusive trace positions; `null` for every bar. */
  range: VisibleRange | null;
  /** Whether the price chart offers Start bar and End bar for this result. */
  canZoom: boolean;
};

/** Row `i` is trace position `i`: same count, same time at each position. */
function matchesTrace(series: Series, trace: TraceTimes): boolean {
  if (series.rows.length !== trace.length) {
    return false;
  }
  for (let index = 0; index < trace.length; index += 1) {
    if (series.rows[index][0] !== trace[index]?.bar_ts) {
      return false;
    }
  }
  return true;
}

function prepare(series: Series): Prepared {
  const count = series.rows.length;
  const strategy = new Float64Array(count);
  const held = new Float64Array(count);
  const drawdown = new Float64Array(count);
  for (let index = 0; index < count; index += 1) {
    const row = series.rows[index];
    strategy[index] = Number(row[1]);
    held[index] = Number(row[2]);
    drawdown[index] = row[3] === null ? Number.NaN : Number(row[3]);
  }
  return { series, strategy, held, drawdown };
}

function isoTime(ms: number): string {
  return new Date(ms).toISOString();
}

/** "2026-03-02 09:00": a bar time to the minute, in UTC. */
function utcMinute(ms: number): string {
  const iso = isoTime(ms);
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)}`;
}

function percentText(exact: string | null): string {
  return exact === null ? "none while equity has not been above 0" : `${exact}%`;
}

/** Signed two-place text rounded on its digits; the sign comes from the exact text. */
function signedPercent(exact: string): string {
  const negative = exact.startsWith("-");
  const size = negative ? exact.slice(1) : exact;
  const zero = /^0+(\.0+)?$/.test(size);
  return `${negative && !zero ? "-" : zero ? "" : "+"}${formatPercent(size) ?? size}`;
}

function plural(count: number, one: string): string {
  return `${count} ${one}${count === 1 ? "" : "s"}`;
}

export const TimedEquity = memo(function TimedEquity({
  jobId,
  trace,
  read,
  range,
  canZoom,
}: TimedEquityProps): JSX.Element {
  // A read belongs to the result it was asked for: another trace reads idle again.
  const [state, setState] = useState<{ trace: TraceTimes; load: Load } | null>(null);
  const load: Load = state?.trace === trace ? state.load : { status: "idle" };
  const pending = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const refocus = useRef(false);

  // Leaving the job or its result drops the read in flight and any late answer;
  // a dropped read offers the button again rather than waiting forever.
  useEffect(
    () => () => {
      if (pending.current !== null) {
        pending.current.abort();
        pending.current = null;
        setState((current) => (current?.load.status === "loading" ? null : current));
      }
    },
    [jobId, trace, read],
  );

  // The button goes once the read settles. If it still had focus then, focus
  // fell to the page with it, so it moves to the heading; a user who moved on
  // (to another control, or by clicking elsewhere) keeps their place.
  useEffect(() => {
    if (!refocus.current || load.status === "loading") {
      return;
    }
    refocus.current = false;
    const active = document.activeElement;
    if (active === null || active === document.body) {
      heading.current?.focus();
    }
  }, [load.status]);

  const requestSeries = async (): Promise<void> => {
    if (load.status === "loading") {
      return;
    }
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setState({ trace, load: { status: "loading" } });
    let next: Load;
    try {
      const answer = await read(jobId, controller.signal);
      if (answer.status !== "loaded") {
        next = { status: answer.status };
      } else if (answer.equity.job_id !== jobId || !matchesTrace(answer.equity, trace)) {
        next = { status: "mismatch" };
      } else {
        next = { status: "ready", data: prepare(answer.equity) };
      }
    } catch (error) {
      next = { status: "failed", message: error instanceof Error ? error.message : String(error) };
    }
    // A later request, another job or another result: this answer is not drawn.
    if (pending.current !== controller || controller.signal.aborted) {
      return;
    }
    pending.current = null;
    // Read before the button can go: is focus still on it?
    refocus.current = document.activeElement !== null && document.activeElement === button.current;
    setState({ trace, load: next });
  };

  const busy = load.status === "loading";
  const offer = load.status === "idle" || busy || load.status === "failed";
  const status =
    load.status === "loading"
      ? WAIT_COPY
      : load.status === "ready"
        ? `Per-bar equity of ${plural(load.data.series.rows.length, "bar")}.`
        : load.status === "unavailable"
          ? UNAVAILABLE_COPY
          : load.status === "unreadable"
            ? UNREADABLE_COPY
            : load.status === "mismatch"
              ? MISMATCH_COPY
              : load.status === "missing"
                ? MISSING_COPY
                : "";
  return (
    <section
      className="kbot-research__equity-curve kbot-timed-equity"
      data-testid="research-timed-equity"
      aria-labelledby="kbot-timed-equity-title"
    >
      <div className="kbot-research__equity-curve-head">
        <h2 className="kbot-research__equity-curve-title" id="kbot-timed-equity-title" ref={heading} tabIndex={-1}>
          Per-bar equity
        </h2>
        <p className="kbot-research__equity-curve-source">
          Backtest: simulated fills on historical bars, not market performance · times in UTC
        </p>
      </div>
      {load.status === "ready" ? (
        <>
          <TimedCharts data={load.data} range={range} canZoom={canZoom} />
          <MonthlyReturns months={load.data.series.months} />
          <details className="kbot-research__disclosure">
            <summary>Series identity</summary>
            <dl className="kbot-timed-equity__readout">
              <div>
                <dt>Run id</dt>
                <dd>{load.data.series.run_id}</dd>
              </div>
              <div>
                <dt>Receipt SHA-256</dt>
                <dd>{load.data.series.receipt_canonical_sha256}</dd>
              </div>
              <div>
                <dt>Series SHA-256</dt>
                <dd>{load.data.series.series_sha256}</dd>
              </div>
            </dl>
          </details>
        </>
      ) : null}
      {offer ? (
        <>
          <p className="kbot-timed-equity__note">
            The strategy&apos;s equity against buy and hold, its drawdown and its UTC monthly returns, bar by bar.
            Read on request: a long run can take several seconds.
          </p>
          <button
            type="button"
            ref={button}
            className="kbot-research__action"
            data-testid="research-timed-equity-load"
            aria-busy={busy}
            aria-disabled={busy}
            onClick={() => void requestSeries()}
          >
            {busy ? LOADING_LABEL : LOAD_LABEL}
          </button>
        </>
      ) : null}
      {load.status === "failed" ? (
        <p className="kbot-research__error" role="alert" data-testid="research-timed-equity-error">
          Reading per-bar equity failed ({load.message}). Use {LOAD_LABEL} to try again.
        </p>
      ) : null}
      {/* Mounted before its text changes, so each change is announced. */}
      <p className="kbot-timed-equity__note" role="status" data-testid="research-timed-equity-status">
        {status}
      </p>
    </section>
  );
});

/** The rendered width of `box` in whole pixels, followed as it changes; `null` until it has one. */
function useMeasuredWidth(box: RefObject<HTMLElement | null>): number | null {
  const [width, setWidth] = useState<number | null>(null);
  useLayoutEffect(() => {
    const node = box.current;
    if (node === null) {
      return undefined;
    }
    const update = (): void => {
      const next = Math.round(node.getBoundingClientRect().width);
      setWidth(next > 0 ? next : null);
    };
    update();
    if (typeof ResizeObserver === "undefined") {
      return undefined;
    }
    const observer = new ResizeObserver(update);
    observer.observe(node);
    return () => observer.disconnect();
  }, [box]);
  return width;
}

/** Ticks and their labels for a value axis, top to bottom. */
export type Scale = { min: number; max: number; ticks: number[]; labels: string[] };

/**
 * Where `value` sits between the scale's min (0) and max (1); a span past
 * the float limit is measured in halves rather than overflow.
 */
function share(value: number, scale: Scale): number {
  const span = scale.max - scale.min;
  return Number.isFinite(span)
    ? (value - scale.min) / span
    : (value / 2 - scale.min / 2) / (scale.max / 2 - scale.min / 2);
}

/** `whole` × 10^`exponent` written out in full: "11000", "0.25", "-0.0025". */
function plainText(whole: number, exponent: number): string {
  const sign = whole < 0 ? "-" : "";
  const digits = String(Math.abs(whole));
  if (exponent >= 0) {
    return whole === 0 ? "0" : `${sign}${digits}${"0".repeat(exponent)}`;
  }
  const places = -exponent;
  const padded = digits.padStart(places + 1, "0");
  return `${sign}${padded.slice(0, -places)}.${padded.slice(-places)}`;
}

/** `whole` × 10^`exponent` in scientific form: "1.25e60", "-5e-28", "0". */
function scientificText(whole: number, exponent: number): string {
  if (whole === 0) {
    return "0";
  }
  const digits = String(Math.abs(whole));
  const significant = digits.replace(/0+$/, "");
  const mantissa = significant.length > 1 ? `${significant[0]}.${significant.slice(1)}` : significant;
  return `${whole < 0 ? "-" : ""}${mantissa}e${digits.length - 1 + exponent}`;
}

/**
 * Two gridlines at `low` and `high`, labelled with the shortest text that
 * reads back as each, for numbers too close or too far apart for round
 * steps; none at all when there is nothing finite to place.
 */
function plainScale(low: number, high: number, suffix: string): Scale {
  if (!Number.isFinite(low) || !Number.isFinite(high) || !(high > low)) {
    return { min: 0, max: 1, ticks: [], labels: [] };
  }
  const text = (value: number): string => `${String(value).replace("e+", "e")}${suffix}`;
  return { min: low, max: high, ticks: [high, low], labels: [text(high), text(low)] };
}

/**
 * Three to six gridlines at round values (1, 2, 2.5 or 5 times a power of
 * ten apart) from a multiple at or below `low` to one at or above `high`,
 * so the axis runs from its bottom gridline to its top one and every label
 * is exactly its gridline's value, worked out on whole numbers. A run flat
 * to a billionth of its size is padded a millionth of its size each way,
 * at least 1. Whatever round steps cannot place falls back to
 * `plainScale`, so no input loops, overflows or draws NaN. Ticks run from
 * `high` to `low`.
 */
export function niceScale(low: number, high: number, suffix: string): Scale {
  if (!Number.isFinite(low) || !Number.isFinite(high) || low > high) {
    return plainScale(low, high, suffix);
  }
  const size = Math.max(Math.abs(low), Math.abs(high));
  const pad = high - low <= size * 1e-9 ? Math.max(1, size * 1e-6) : 0;
  const from = Math.max(low - pad, -Number.MAX_VALUE);
  const to = Math.min(high + pad, Number.MAX_VALUE);
  // A quarter of the span, halved first so a span near the float limit does not overflow.
  const raw = to / 4 - from / 4;
  const power = Math.floor(Math.log10(raw));
  // Less a hair, so a ratio that is exactly 2.5 in decimals stays 2.5 in floats.
  const fraction = raw / 10 ** power - 1e-9;
  // The step is `unit` × 10^`exponent`: 1, 2, 2.5 (25 a place lower), 5 or 10.
  const [unit, exponent] =
    fraction <= 1 ? [1, power] : fraction <= 2 ? [2, power] : fraction <= 2.5 ? [25, power - 1] : fraction <= 5 ? [5, power] : [1, power + 1];
  const step = unit * 10 ** exponent;
  if (!Number.isFinite(step) || !(step > 0)) {
    return plainScale(from, to, suffix);
  }
  // A bound that is a multiple to within float error stays one.
  const first = Math.floor(from / step + 1e-6);
  const last = Math.max(first + 1, Math.ceil(to / step - 1e-6));
  const count = last - first + 1;
  if (!Number.isSafeInteger(first * unit) || !Number.isSafeInteger(last * unit) || count > MAX_TICKS) {
    return plainScale(from, to, suffix);
  }
  const wholes = Array.from({ length: count }, (_, index) => (last - index) * unit);
  // Each gridline sits at the float nearest its label's exact value.
  const ticks = wholes.map((whole) => Number(`${whole}e${exponent}`));
  if (ticks.some((tick, index) => !Number.isFinite(tick) || (index > 0 && !(tick < ticks[index - 1])))) {
    return plainScale(from, to, suffix);
  }
  const plain = wholes.map((whole) => plainText(whole, exponent));
  const labels = plain.every((label) => label.length <= MAX_PLAIN_LABEL)
    ? plain
    : wholes.map((whole) => scientificText(whole, exponent));
  return {
    min: ticks[count - 1],
    max: ticks[0],
    ticks,
    labels: labels.map((label) => `${label}${suffix}`),
  };
}

/**
 * Where everything sits in both charts. They share the left margin, so a
 * bar has the same x in each and the inspector's cursor lines up.
 */
type Layout = {
  width: number;
  padLeft: number;
  plotWidth: number;
  plotHeight: number;
  padBottom: number;
  /** Date and time on two lines when one line each would meet in the middle. */
  stackedTimes: boolean;
  /** The last bar's time a row pair lower when even stacked ones would meet (a very narrow chart). */
  staggeredTimes: boolean;
  xAt: (index: number) => number;
};

function layout(width: number, labels: string[], start: number, end: number, timeLabel: string): Layout {
  const widest = labels.reduce((most, label) => Math.max(most, label.length), 0);
  const padLeft = Math.max(40, Math.ceil(widest * LABEL_CHAR_PX) + LABEL_GAP_PX);
  const plotWidth = Math.max(1, width - padLeft - PAD_RIGHT);
  const stackedTimes = 2 * timeLabel.length * LABEL_CHAR_PX + 2 * LABEL_GAP_PX > plotWidth;
  const staggeredTimes = stackedTimes && 2 * DATE_CHARS * LABEL_CHAR_PX + LABEL_GAP_PX > plotWidth;
  const padBottom = 12 + TIME_LINE_PX * (staggeredTimes ? 4 : stackedTimes ? 2 : 1);
  const count = end - start + 1;
  return {
    width,
    padLeft,
    plotWidth,
    plotHeight: CHART_HEIGHT - PAD_TOP - padBottom,
    padBottom,
    stackedTimes,
    staggeredTimes,
    xAt: (index) => padLeft + (count === 1 ? plotWidth / 2 : ((index - start) / (count - 1)) * plotWidth),
  };
}

/**
 * Points for `values[from..end]`: every bar, or the first, lowest, highest
 * and last of each pixel column. A value that is not a finite float is left
 * out, never drawn as NaN.
 */
function linePoints(values: Float64Array, from: number, end: number, at: Layout, yAt: (v: number) => number): string {
  return envelopeIndices(end - from + 1, Math.max(1, Math.floor(at.plotWidth)), (offset) => values[from + offset])
    .filter((offset) => Number.isFinite(values[from + offset]))
    .map((offset) => `${at.xAt(from + offset).toFixed(2)},${yAt(values[from + offset]).toFixed(2)}`)
    .join(" ");
}

function Grid({ scale, at, yAt }: { scale: Scale; at: Layout; yAt: (v: number) => number }): JSX.Element {
  return (
    <>
      <rect className="kbot-research__equity-curve-plot" x={at.padLeft} y={PAD_TOP} width={at.plotWidth} height={at.plotHeight} />
      {scale.ticks.map((tick, index) => (
        <g key={`tick-${index}`}>
          <line className="kbot-research__equity-curve-grid" x1={at.padLeft} y1={yAt(tick)} x2={at.padLeft + at.plotWidth} y2={yAt(tick)} />
          <text className="kbot-research__equity-curve-tick" x={at.padLeft - 6} y={yAt(tick) + 4} textAnchor="end">
            {scale.labels[index]}
          </text>
        </g>
      ))}
    </>
  );
}

function TimeLabel({ ms, x, anchor, at }: { ms: number; x: number; anchor: "start" | "end"; at: Layout }): JSX.Element {
  const lower = at.staggeredTimes && anchor === "end" ? 2 * TIME_LINE_PX : 0;
  const y = PAD_TOP + at.plotHeight + 4 + TIME_LINE_PX + lower;
  const text = utcMinute(ms);
  return (
    <text className="kbot-research__equity-curve-axis" x={x} y={y} textAnchor={anchor}>
      {at.stackedTimes ? (
        <>
          <tspan x={x}>{text.slice(0, DATE_CHARS)}</tspan>
          <tspan x={x} dy={TIME_LINE_PX}>
            {text.slice(11)}
          </tspan>
        </>
      ) : (
        text
      )}
    </text>
  );
}

function TimeAxis({ first, last, at }: { first: number; last: number; at: Layout }): JSX.Element {
  return (
    <>
      <TimeLabel ms={first} x={at.padLeft} anchor="start" at={at} />
      <TimeLabel ms={last} x={at.padLeft + at.plotWidth} anchor="end" at={at} />
    </>
  );
}

function TimedCharts({ data, range, canZoom }: { data: Prepared; range: VisibleRange | null; canZoom: boolean }): JSX.Element {
  const { rows } = data.series;
  const last = rows.length - 1;
  const start = Math.min(last, Math.max(0, range?.startIndex ?? 0));
  const end = Math.min(last, Math.max(start, range?.endIndex ?? last));
  const count = end - start + 1;
  const [cursor, setCursor] = useState<number | null>(null);
  const at = Math.min(end, Math.max(start, cursor ?? end));
  const box = useRef<HTMLDivElement>(null);
  const measured = useMeasuredWidth(box);
  const width = measured ?? FALLBACK_WIDTH;

  // Both lines on one scale.
  const valueScale = useMemo((): Scale => {
    // A mark too large for a float is left out of the drawing; the inspector still reads it.
    let low = Infinity;
    let high = -Infinity;
    for (let index = start; index <= end; index += 1) {
      for (const value of [data.strategy[index], data.held[index]]) {
        if (Number.isFinite(value)) {
          low = Math.min(low, value);
          high = Math.max(high, value);
        }
      }
    }
    return niceScale(low, high, "");
  }, [data, start, end]);

  // Loss from the highest equity since the first bar: the server worked it out over the whole run.
  const lossScale = useMemo(() => {
    let from = start;
    while (from <= end && Number.isNaN(data.drawdown[from])) from += 1;
    if (from > end) {
      return null;
    }
    let deepest = from;
    let top = 0;
    for (let index = from; index <= end; index += 1) {
      if (Number.isFinite(data.drawdown[index]) && data.drawdown[index] > top) {
        deepest = index;
        top = data.drawdown[index];
      }
    }
    // 0 at the top; with no loss in the window the axis still runs 0 to 1%.
    const down = niceScale(0, top > 0 ? top : 1, "%");
    const scale: Scale = { ...down, ticks: [...down.ticks].reverse(), labels: [...down.labels].reverse() };
    return { from, deepest, scale };
  }, [data, start, end]);

  const frame = useMemo(
    () =>
      layout(
        width,
        [...valueScale.labels, ...(lossScale?.scale.labels ?? [])],
        start,
        end,
        utcMinute(rows[start][0]),
      ),
    [width, valueScale, lossScale, start, end, rows],
  );

  // Moving the inspector redraws only its cursor.
  const values = useMemo(() => {
    const yAt = (value: number): number => PAD_TOP + (1 - share(value, valueScale)) * frame.plotHeight;
    return (
      <>
        <Grid scale={valueScale} at={frame} yAt={yAt} />
        <polyline
          className="kbot-timed-equity__benchmark"
          data-testid="research-timed-equity-benchmark"
          points={linePoints(data.held, start, end, frame, yAt)}
        />
        <polyline
          className="kbot-research__equity-curve-line"
          data-testid="research-timed-equity-strategy"
          fill="none"
          points={linePoints(data.strategy, start, end, frame, yAt)}
        />
        {count === 1 ? (
          <>
            {Number.isFinite(data.held[start]) ? (
              <circle className="kbot-timed-equity__dot kbot-timed-equity__dot--held" cx={frame.xAt(start)} cy={yAt(data.held[start])} r={3} />
            ) : null}
            {Number.isFinite(data.strategy[start]) ? (
              <circle className="kbot-timed-equity__dot kbot-timed-equity__dot--strategy" cx={frame.xAt(start)} cy={yAt(data.strategy[start])} r={5} />
            ) : null}
          </>
        ) : null}
        <TimeAxis first={rows[start][0]} last={rows[end][0]} at={frame} />
      </>
    );
  }, [data, rows, start, end, count, frame, valueScale]);

  const losses = useMemo(() => {
    if (lossScale === null) {
      return null;
    }
    const { from, scale } = lossScale;
    const yAt = (value: number): number => PAD_TOP + share(value, scale) * frame.plotHeight;
    return (
      <>
        <Grid scale={scale} at={frame} yAt={yAt} />
        <polyline
          className="kbot-timed-equity__drawdown"
          data-testid="research-timed-equity-drawdown"
          points={linePoints(data.drawdown, from, end, frame, yAt)}
        />
        {from === end && Number.isFinite(data.drawdown[from]) ? <circle className="kbot-timed-equity__dot kbot-timed-equity__dot--drawdown" cx={frame.xAt(from)} cy={yAt(data.drawdown[from])} r={4} /> : null}
        <TimeAxis first={rows[start][0]} last={rows[end][0]} at={frame} />
      </>
    );
  }, [data, rows, start, end, frame, lossScale]);

  const cursorLine = (
    <line
      className="kbot-timed-equity__cursor"
      data-testid="research-timed-equity-cursor"
      x1={frame.xAt(at)}
      x2={frame.xAt(at)}
      y1={PAD_TOP}
      y2={PAD_TOP + frame.plotHeight}
    />
  );
  const [time, equity, held, drawdown] = rows[at];
  const span = `${utcMinute(rows[start][0])} to ${utcMinute(rows[end][0])} UTC`;
  const column = count > frame.plotWidth * 4 ? " Each pixel column keeps its first, lowest, highest and last bar." : "";
  const deepest = lossScale === null ? null : rows[lossScale.deepest];
  const viewBox = `0 0 ${frame.width} ${CHART_HEIGHT}`;
  return (
    <>
      <p className="kbot-timed-equity__note" data-testid="research-timed-equity-window">
        Bars {start}–{end} · {span}.{" "}
        {canZoom ? "Start bar and End bar on Price and signals zoom these charts too." : "Every bar of the run."}
        {column}
      </p>
      <div className="kbot-timed-equity__charts" ref={box}>
        <h3 className="kbot-timed-equity__title">Strategy and buy and hold, in the pair&apos;s quote currency</h3>
        <ul className="kbot-timed-equity__legend">
          <li>
            <svg className="kbot-timed-equity__swatch" viewBox="0 0 28 10" aria-hidden="true">
              <line className="kbot-research__equity-curve-line" x1="0" x2="28" y1="5" y2="5" />
            </svg>
            Solid line: the strategy&apos;s equity
          </li>
          <li>
            <svg className="kbot-timed-equity__swatch" viewBox="0 0 28 10" aria-hidden="true">
              <line className="kbot-timed-equity__benchmark" x1="0" x2="28" y1="5" y2="5" />
            </svg>
            Dashed line: buy and hold, one buy at the second bar&apos;s open with this run&apos;s costs
          </li>
        </ul>
        <svg
          className="kbot-research__equity-curve-svg kbot-timed-equity__svg"
          data-testid="research-timed-equity-values"
          viewBox={viewBox}
          role="img"
          aria-label={
            `Strategy and buy and hold, ${plural(count, "bar")} from ${span}: strategy ${rows[start][1]} to ` +
            `${rows[end][1]}, buy and hold ${rows[start][2]} to ${rows[end][2]}`
          }
        >
          {values}
          {cursorLine}
        </svg>
        <h3 className="kbot-timed-equity__title">Drawdown from the highest equity so far</h3>
        <p className="kbot-timed-equity__note">
          How far equity is below its highest close since the first bar, in percent. That high includes bars before
          this window.
        </p>
        {losses === null || deepest === null ? (
          <p className="kbot-timed-equity__note" data-testid="research-timed-equity-no-drawdown">
            No drawdown in these bars: equity has not been above 0.
          </p>
        ) : (
          <svg
            className="kbot-research__equity-curve-svg kbot-timed-equity__svg"
            data-testid="research-timed-equity-losses"
            viewBox={viewBox}
            role="img"
            aria-label={`Drawdown, ${plural(count, "bar")} from ${span}: deepest ${deepest[3]}% at ${utcMinute(deepest[0])} UTC`}
          >
            {losses}
            {cursorLine}
          </svg>
        )}
      </div>
      <div className="kbot-research__price-controls">
        <label className="kbot-research__price-range">
          Inspect bar
          <input
            type="range"
            min={start}
            max={end}
            value={at}
            aria-valuetext={
              `Bar ${at}, ${utcMinute(time)} UTC: strategy ${equity}, buy and hold ${held}, ` +
              `drawdown ${percentText(drawdown)}`
            }
            onChange={(event) => setCursor(Number(event.currentTarget.value))}
          />
        </label>
        <span className="kbot-research__price-window">Bar {at}</span>
      </div>
      <dl className="kbot-timed-equity__readout" data-testid="research-timed-equity-readout">
        <div>
          <dt>Bar open (UTC)</dt>
          <dd>
            <time dateTime={isoTime(time)}>{isoTime(time)}</time>
          </dd>
        </div>
        <div>
          <dt>Strategy equity at the close</dt>
          <dd data-testid="research-timed-equity-readout-strategy">{equity}</dd>
        </div>
        <div>
          <dt>Buy and hold at the close</dt>
          <dd data-testid="research-timed-equity-readout-held">{held}</dd>
        </div>
        <div>
          <dt>Drawdown</dt>
          <dd data-testid="research-timed-equity-readout-drawdown">{percentText(drawdown)}</dd>
        </div>
      </dl>
    </>
  );
}

type MonthCell =
  | { kind: "served"; month: TimedEquityMonth }
  | { kind: "no-bars"; month: string }
  | { kind: "outside" };

/** Every month of every year the run touches, January to December. */
function monthGrid(months: TimedEquityMonth[]): Array<{ year: string; cells: MonthCell[] }> {
  const served = new Map(months.map((month) => [month.month, month]));
  const first = months[0].month;
  const last = months[months.length - 1].month;
  const years: Array<{ year: string; cells: MonthCell[] }> = [];
  for (let year = Number(first.slice(0, 4)); year <= Number(last.slice(0, 4)); year += 1) {
    const name = String(year).padStart(4, "0");
    const cells = MONTHS.map((_, index): MonthCell => {
      const key = `${name}-${String(index + 1).padStart(2, "0")}`;
      const month = served.get(key);
      if (month !== undefined) return { kind: "served", month };
      return key > first && key < last ? { kind: "no-bars", month: key } : { kind: "outside" };
    });
    years.push({ year: name, cells });
  }
  return years;
}

/** A month with no return and no gap started at or below 0 equity (ADR 0814). */
function startedAtOrBelowZero(month: TimedEquityMonth): boolean {
  return month.return_pct === null && !month.gap;
}

function monthWords(month: TimedEquityMonth): { value: string; flags: string[] } {
  const flags = [
    ...(month.partial ? ["Part of the month"] : []),
    ...(month.gap ? ["Missing or uneven bars"] : []),
    ...(startedAtOrBelowZero(month) ? ["Started at or below 0"] : []),
  ];
  return { value: month.return_pct === null ? "No return" : signedPercent(month.return_pct), flags };
}

/** A tint for pixels only: its strength follows the size of the move, up to FULL_TINT_PCT; none for zero. */
function tint(exact: string): string | undefined {
  if (Number(exact) === 0) {
    return undefined;
  }
  const size = Math.min(Math.abs(Number(exact)), FULL_TINT_PCT) / FULL_TINT_PCT;
  const colour = exact.startsWith("-") ? "var(--coral)" : "var(--seafoam)";
  return `color-mix(in srgb, ${colour} ${Math.round(8 + 32 * size)}%, transparent)`;
}

type Fade = "start" | "end" | "both" | undefined;

/**
 * Which edges of a sideways-scrolling box have more past them, followed as
 * it scrolls or changes size, so the box can fade there (the navigation
 * strip's cue, M41.3).
 */
function useEdgeFade(box: RefObject<HTMLElement | null>): [Fade, () => void] {
  const [fade, setFade] = useState<Fade>(undefined);
  const update = (): void => {
    const node = box.current;
    if (node === null) return;
    const room = node.scrollWidth - node.clientWidth;
    const before = room > 1 && node.scrollLeft > 1;
    const after = room > 1 && node.scrollLeft < room - 1;
    setFade(before && after ? "both" : before ? "start" : after ? "end" : undefined);
  };
  const latest = useRef(update);
  latest.current = update;
  useLayoutEffect(() => {
    const node = box.current;
    latest.current();
    if (node === null || typeof ResizeObserver === "undefined") {
      return undefined;
    }
    // Opening the table's disclosure gives the box its size.
    const observer = new ResizeObserver(() => latest.current());
    observer.observe(node);
    if (node.firstElementChild !== null) observer.observe(node.firstElementChild);
    return () => observer.disconnect();
  }, [box]);
  return [fade, update];
}

const MonthlyReturns = memo(function MonthlyReturns({ months }: { months: TimedEquityMonth[] }): JSX.Element {
  const years = useMemo(() => monthGrid(months), [months]);
  const scroller = useRef<HTMLDivElement>(null);
  const [fade, onScroll] = useEdgeFade(scroller);
  return (
    <section className="kbot-timed-equity__months-section" aria-labelledby="kbot-timed-equity-months-title">
      <h3 className="kbot-timed-equity__title" id="kbot-timed-equity-months-title">
        Monthly returns over the whole backtest, UTC
      </h3>
      <p className="kbot-timed-equity__note">
        A month runs from the equity at the close of the bar before its first bar (for the first month, from the
        first bar) to the close of its last bar. Zooming does not change these. No return is not zero: a month
        with missing, repeated or uneven bars has none, nor does a month whose equity starts at or below 0, and a
        month with no bars shows that.
      </p>
      <p className="kbot-timed-equity__note">
        Each tile prints its sign and its value rounded to two places; the table below has every digit. The tint
        only repeats the sign and deepens up to a {FULL_TINT_PCT}% move.
      </p>
      <div className="kbot-timed-equity__heatmap" data-testid="research-timed-equity-heatmap">
        {years.map(({ year, cells }) => (
          <div className="kbot-timed-equity__year" key={year}>
            <p className="kbot-timed-equity__year-label" id={`kbot-timed-equity-year-${year}`}>
              {year}
            </p>
            <div className="kbot-timed-equity__months" role="list" aria-labelledby={`kbot-timed-equity-year-${year}`}>
              {cells.map((cell, index) => {
                if (cell.kind === "outside") {
                  return <span className="kbot-timed-equity__month kbot-timed-equity__month--outside" key={index} aria-hidden="true" />;
                }
                if (cell.kind === "no-bars") {
                  return (
                    <div className="kbot-timed-equity__month kbot-timed-equity__month--empty" role="listitem" key={index}>
                      <span>{MONTHS[index]}</span>
                      <span className="kbot-timed-equity__month-value">No bars</span>
                    </div>
                  );
                }
                const { value, flags } = monthWords(cell.month);
                const exact = cell.month.return_pct;
                const colour = exact === null ? undefined : tint(exact);
                return (
                  <div
                    className={
                      "kbot-timed-equity__month" + (exact === null ? " kbot-timed-equity__month--none" : "")
                    }
                    role="listitem"
                    key={index}
                    data-month={cell.month.month}
                    title={exact === null ? undefined : `${exact}%`}
                    style={colour === undefined ? undefined : { backgroundColor: colour }}
                  >
                    <span>{MONTHS[index]}</span>
                    <span className="kbot-timed-equity__month-value">{value}</span>
                    {flags.length > 0 ? <span>{flags.join(" · ")}</span> : null}
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>
      <details className="kbot-research__disclosure">
        <summary>Monthly returns as a table, every digit</summary>
        <div className="kbot-timed-equity__table-frame">
          <div
            className="kbot-research__per-year-scroll kbot-timed-equity__table-scroll"
            ref={scroller}
            tabIndex={0}
            role="region"
            aria-label="Monthly returns table, scrolls sideways"
            data-fade={fade}
            data-testid="research-timed-equity-month-scroll"
            onScroll={onScroll}
          >
            <table className="kbot-research__per-year-table" data-testid="research-timed-equity-month-table">
              <thead>
                <tr>
                  <th scope="col">Month (UTC)</th>
                  <th scope="col">Strategy return (%)</th>
                  <th scope="col">Part of the month</th>
                  <th scope="col">Missing or uneven bars</th>
                </tr>
              </thead>
              <tbody>
                {years.flatMap(({ cells }) =>
                  cells.map((cell) => {
                    if (cell.kind === "outside") return null;
                    if (cell.kind === "no-bars") {
                      return (
                        <tr key={cell.month}>
                          <th scope="row">{cell.month}</th>
                          <td className="kbot-research__per-year-value--unavailable">no bars</td>
                          <td>—</td>
                          <td>—</td>
                        </tr>
                      );
                    }
                    const { month } = cell;
                    return (
                      <tr key={month.month} data-testid={`research-timed-equity-month-${month.month}`}>
                        <th scope="row">{month.month}</th>
                        <td className={month.return_pct === null ? "kbot-research__per-year-value--unavailable" : undefined}>
                          {month.return_pct ??
                            (startedAtOrBelowZero(month) ? "no return: started at or below 0" : "no return")}
                        </td>
                        <td>{month.partial ? "yes" : "no"}</td>
                        <td>{month.gap ? "yes" : "no"}</td>
                      </tr>
                    );
                  }),
                )}
              </tbody>
            </table>
          </div>
        </div>
      </details>
    </section>
  );
});
