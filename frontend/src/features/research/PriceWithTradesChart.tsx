import { envelopeIndices } from "./historyEnvelope";
import { useCallback, useMemo, useState, type JSX, type KeyboardEvent, type MouseEvent } from "react";
import type { FillLeg } from "./client";
import { axisDecimals, formatTick } from "../../components/format/decimalFormat";

/**
 * Price series + trade markers from a research result/trace
 * (KRELL-SIGNAL-20261010).
 *
 * Price comes from finite ``trace[].input.close`` values. Markers come
 * from ``trace[].target.reason`` entry/exit decisions (and optionally
 * ``receipt.trades`` rows that carry a linkable ``bar_ts``/``ts_ms`` and
 * side). Missing or wrong-shape data stays unavailable — never a
 * fabricated flat path or invented marker positions.
 *
 * A bar without a time of its own is drawn at its position, flagged
 * ``indexOnly``. Its position is never a timestamp: no receipt or fill
 * joins it, and it never stands for a dated bar with the same number.
 */

export type PricePoint = {
  barTs: number;
  close: number;
  index: number;
  indexOnly?: true;
};

export type TradeMarker = {
  barTs: number;
  close: number;
  side: "buy" | "sell";
  index: number;
  source: "trace.target" | "receipt.trades";
  indexOnly?: true;
};

/** One simulated fill leg, drawn at its recorded price on the bar it filled on. */
export type FillMarker = {
  barTs: number;
  /** The fill's price, for placement only; the leg keeps the exact text. */
  close: number;
  side: "buy" | "sell";
  index: number;
  source: "fills";
  leg: FillLeg;
  /** The leg's place among its bar's legs. */
  order: number;
};

function readFiniteNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) {
      return parsed;
    }
  }
  return null;
}

function readBarTs(bar: Record<string, unknown>): number | null {
  const direct = readFiniteNumber(bar.bar_ts);
  if (direct !== null) {
    return direct;
  }
  const input = bar.input;
  if (input && typeof input === "object" && !Array.isArray(input)) {
    const fromInput = readFiniteNumber((input as Record<string, unknown>).ts_ms);
    if (fromInput !== null) {
      return fromInput;
    }
  }
  return null;
}

function readClose(bar: Record<string, unknown>): number | null {
  const input = bar.input;
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    return null;
  }
  return readFiniteNumber((input as Record<string, unknown>).close);
}

function readTargetReason(bar: Record<string, unknown>): string | null {
  const target = bar.target;
  if (!target || typeof target !== "object" || Array.isArray(target)) {
    return null;
  }
  const reason = (target as Record<string, unknown>).reason;
  return typeof reason === "string" ? reason : null;
}

function sideFromReason(reason: string): "buy" | "sell" | null {
  if (reason === "entry") {
    return "buy";
  }
  if (reason === "exit") {
    return "sell";
  }
  return null;
}

function sideFromTrade(value: unknown): "buy" | "sell" | null {
  if (typeof value !== "string") {
    return null;
  }
  const normalized = value.trim().toLowerCase();
  if (normalized === "buy" || normalized === "entry") {
    return "buy";
  }
  if (normalized === "sell" || normalized === "exit") {
    return "sell";
  }
  return null;
}

/**
 * Read a finite close series from the decision trace. Empty, missing, or
 * non-finite closes yield null — never a fabricated zero series.
 */
export function readPriceSeries(
  trace: Array<Record<string, unknown>>,
): PricePoint[] | null {
  if (!Array.isArray(trace) || trace.length === 0) {
    return null;
  }
  const points: PricePoint[] = [];
  for (let index = 0; index < trace.length; index += 1) {
    const bar = trace[index];
    if (!bar || typeof bar !== "object" || Array.isArray(bar)) {
      return null;
    }
    const close = readClose(bar);
    if (close === null) {
      return null;
    }
    // Without a time the position is still an x coordinate, never a timestamp.
    const barTs = readBarTs(bar);
    points.push(barTs === null ? { barTs: index, close, index, indexOnly: true } : { barTs, close, index });
  }
  return points;
}

/**
 * Trade markers from result/trace.
 *
 * Primary: ``trace[].target.reason`` of ``entry`` / ``exit`` at that
 * bar's close. Secondary: ``receipt.trades`` rows with a finite
 * ``bar_ts`` or ``ts_ms`` that matches a trace bar and a readable side.
 * Side-only trades without timestamps are ignored (no invented x).
 */
export function readTradeMarkers(
  receipt: Record<string, unknown>,
  trace: Array<Record<string, unknown>>,
  series: PricePoint[] | null = readPriceSeries(trace),
): TradeMarker[] {
  if (series === null) {
    return [];
  }
  const markers: TradeMarker[] = [];
  const seen = new Set<string>();

  for (let index = 0; index < trace.length; index += 1) {
    const bar = trace[index];
    if (!bar || typeof bar !== "object" || Array.isArray(bar)) {
      continue;
    }
    const reason = readTargetReason(bar);
    if (reason === null) {
      continue;
    }
    const side = sideFromReason(reason);
    if (side === null) {
      continue;
    }
    const point = series[index];
    const key = `${point.indexOnly ? "#" + point.index : point.barTs}:${side}:trace`;
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    markers.push({
      barTs: point.barTs,
      close: point.close,
      side,
      index: point.index,
      source: "trace.target",
      ...(point.indexOnly ? { indexOnly: true as const } : {}),
    });
  }

  const trades = receipt.trades;
  if (Array.isArray(trades) && trades.length) {
    const byTs = new Map<number, PricePoint>();
    for (const point of series) {
      if (!point.indexOnly) byTs.set(point.barTs, point);
    }
    for (const raw of trades) {
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        continue;
      }
      const trade = raw as Record<string, unknown>;
      const side = sideFromTrade(trade.side ?? trade.reason);
      const ts =
        readFiniteNumber(trade.bar_ts) ?? readFiniteNumber(trade.ts_ms);
      if (side === null || ts === null) {
        continue;
      }
      const point = byTs.get(ts);
      if (point === undefined) {
        continue;
      }
      const key = `${point.barTs}:${side}:receipt`;
      if (seen.has(key)) {
        continue;
      }
      seen.add(key);
      markers.push({
        barTs: point.barTs,
        close: point.close,
        side,
        index: point.index,
        source: "receipt.trades",
      });
    }
  }

  markers.sort((a, b) => a.index - b.index || a.barTs - b.barTs);
  return markers;
}

/** Where a run's simulated fill legs can be drawn, and how many cannot. */
export type FillPlacement = {
  markers: FillMarker[];
  /** Every leg the fills read returned. */
  total: number;
  /** Legs filed under a time that more than one trace row carries. */
  repeated: number;
  /** Legs whose time no trace row carries as a number. */
  unmatched: number;
  /** Legs without a finite positive price or a buy or sell side. */
  unreadable: number;
};

/**
 * Simulated fill legs from the run's fills, keyed by the ``bar_ts`` they
 * filled on. A leg is drawn only on the one trace row whose own numeric
 * ``bar_ts`` is that key. The fills side-car keeps one list per time, so
 * when rows repeat a time it cannot say which row a leg belongs to: those
 * legs are counted, never drawn. A row without a time never joins.
 */
export function placeFills(
  trace: Array<Record<string, unknown>>,
  byBar: Record<string, FillLeg[]>,
): FillPlacement {
  const rows = new Map<string, number[]>();
  trace.forEach((bar, index) => {
    const barTs = bar?.bar_ts;
    if (typeof barTs !== "number" || !Number.isFinite(barTs)) return;
    const key = String(barTs);
    const found = rows.get(key);
    if (found) found.push(index);
    else rows.set(key, [index]);
  });
  const placement: FillPlacement = { markers: [], total: 0, repeated: 0, unmatched: 0, unreadable: 0 };
  for (const [key, legs] of Object.entries(byBar)) {
    if (!Array.isArray(legs)) continue;
    placement.total += legs.length;
    const at = rows.get(key);
    if (at === undefined) {
      placement.unmatched += legs.length;
      continue;
    }
    if (at.length > 1) {
      placement.repeated += legs.length;
      continue;
    }
    const index = at[0];
    legs.forEach((leg, order) => {
      const price = readFiniteNumber(leg?.price);
      if (price === null || price <= 0 || (leg.side !== "buy" && leg.side !== "sell")) {
        placement.unreadable += 1;
        return;
      }
      placement.markers.push({ barTs: Number(key), close: price, side: leg.side, index, source: "fills", leg, order });
    });
  }
  placement.markers.sort((a, b) => a.index - b.index || a.order - b.order);
  return placement;
}

const CHART_WIDTH = 640;
const CHART_HEIGHT = 200;
const PAD_TOP = 16;
const PAD_RIGHT = 12;
const PAD_BOTTOM = 28;
const PAD_LEFT = 52;

/** Inclusive, zero-based trace positions the chart draws. */
export type VisibleRange = { startIndex: number; endIndex: number };

/** The fill overlay: off, asked for and being read, drawn, or asked for but unavailable. */
export type FillOverlay = "off" | "reading" | "on" | "unavailable";

type ChartMarker = TradeMarker | FillMarker;

export type PriceWithTradesChartProps = {
  series: PricePoint[] | null;
  markers: TradeMarker[];
  /** The run's fills, placed. Leave out while the overlay is off. */
  fills?: FillPlacement;
  /** A controlled range; leave out to let the chart keep its own. */
  visibleRange?: VisibleRange | null;
  onVisibleRangeChange?: (range: VisibleRange | null) => void;
  /** Open the trace row at this position. Without it the markers only show. */
  onOpenBar?: (index: number) => void;
  fillOverlay?: FillOverlay;
  /** Show or hide the fill overlay. Without it the chart says how to ask for fills. */
  onToggleFills?: () => void;
  /** The selected trace row. Once another row is selected, the opened-bar status clears. */
  selectedIndex?: number;
};

const SOURCE_ORDER: Record<ChartMarker["source"], number> = { "trace.target": 0, "receipt.trades": 1, fills: 2 };

function markerKey(marker: ChartMarker): string {
  return `${marker.source}:${marker.index}:${marker.side}` + (marker.source === "fills" ? `:${marker.order}` : "");
}

const plural = (n: number, label: string) => n + " " + label + (n === 1 ? "" : "s");

/** What the fill overlay says: it follows the fills read, not the squares drawn. */
function fillStatus(overlay: FillOverlay, fills: FillPlacement | undefined): string {
  if (overlay === "reading") return "Reading fills…";
  if (overlay === "unavailable") return "Fill markers unavailable.";
  if (overlay !== "on" || fills === undefined) return "";
  if (fills.total === 0) return "No simulated fills in this run.";
  const missing = [
    fills.repeated ? `${fills.repeated} on a repeated bar time` : "",
    fills.unmatched ? `${fills.unmatched} with no matching numeric bar time` : "",
    fills.unreadable ? `${fills.unreadable} with an unreadable price or side` : "",
  ].filter(Boolean);
  // The whole run, whatever the zoom: how many legs have a square somewhere.
  return `${fills.markers.length} of ${plural(fills.total, "simulated fill")} can be drawn.` +
    (missing.length ? ` Cannot be drawn: ${missing.join(", ")}.` : "");
}

function titleFor(marker: ChartMarker): string {
  const isBuy = marker.side === "buy";
  if (marker.source === "fills") {
    const what = marker.leg.is_stop ? (isBuy ? "stop buy" : "stop sale") : marker.side + " fill";
    return `Simulated ${what} · ${marker.leg.qty} at ${marker.leg.price}`;
  }
  return marker.source === "trace.target"
    ? (isBuy ? "Entry signal" : "Exit signal")
    : (isBuy ? "Buy" : "Sell") + " receipt at bar close · fill price unknown";
}

/**
 * Price chart with trade markers for a research result.
 *
 * Start bar and End bar zoom to inclusive trace positions. With
 * ``onOpenBar`` a click opens a marker's own bar, and one Marker slider
 * with one button reaches every marker in view, however many share a
 * pixel, without a node or tab stop per marker.
 */
export function PriceWithTradesChart({
  series,
  markers,
  fills,
  visibleRange,
  onVisibleRangeChange,
  onOpenBar,
  fillOverlay = "off",
  onToggleFills,
  selectedIndex,
}: PriceWithTradesChartProps): JSX.Element {
  // Without a controlled range the chart keeps its own, for this series only.
  const [own, setOwn] = useState<{ series: PricePoint[] | null; range: VisibleRange | null } | null>(null);
  const range = visibleRange !== undefined ? visibleRange : own?.series === series ? own.range : null;
  const last = Math.max(0, (series?.length ?? 0) - 1);
  const startIndex = Math.min(last, Math.max(0, range?.startIndex ?? 0));
  const endIndex = Math.min(last, Math.max(startIndex, range?.endIndex ?? last));
  const change = (next: VisibleRange | null): void => {
    if (visibleRange === undefined) setOwn({ series, range: next });
    onVisibleRangeChange?.(next);
  };
  const shown = useMemo(
    () => series && (startIndex === 0 && endIndex === last ? series : series.slice(startIndex, endIndex + 1)),
    [series, startIndex, endIndex, last],
  );
  const events = useMemo(() => {
    const inside = (marker: ChartMarker) => marker.index >= startIndex && marker.index <= endIndex;
    const rows: ChartMarker[] = markers.filter(inside);
    return (fills ? rows.concat(fills.markers.filter(inside)) : rows)
      .sort((a, b) => a.index - b.index || SOURCE_ORDER[a.source] - SOURCE_ORDER[b.source]);
  }, [markers, fills, startIndex, endIndex]);

  // The slider's marker is kept by identity, so a late fill read never
  // swaps it. While a zoom hides it, the marker nearest its bar stands in.
  const [picked, setPicked] = useState<{ series: PricePoint[] | null; key: string; index: number } | null>(null);
  const chosen = picked?.series === series ? picked : null;
  const position = useMemo(() => {
    if (events.length === 0) return -1;
    if (chosen === null) return 0;
    const exact = events.findIndex(marker => markerKey(marker) === chosen.key);
    if (exact >= 0) return exact;
    let best = 0;
    for (let i = 1; i < events.length; i += 1) {
      if (Math.abs(events[i].index - chosen.index) < Math.abs(events[best].index - chosen.index)) best = i;
    }
    return best;
  }, [events, chosen]);
  const current = position >= 0 ? events[position] : null;
  const pick = useCallback((marker: ChartMarker) => {
    setPicked({ series, key: markerKey(marker), index: marker.index });
  }, [series]);
  // Said politely once a marker opens its row; focus stays in the chart.
  // Each open adds a new node, so the same words are read again.
  const [opened, setOpened] = useState<
    { series: PricePoint[] | null; index: number; text: string; count: number } | null
  >(null);
  const open = useCallback((marker: ChartMarker) => {
    pick(marker);
    const text = `Bar ${marker.index} opened in the trace list: ${titleFor(marker)}.`;
    setOpened(prev => ({ series, index: marker.index, text, count: (prev?.count ?? 0) + 1 }));
    onOpenBar?.(marker.index);
  }, [pick, series, onOpenBar]);
  const announced = opened !== null && opened.series === series &&
    (selectedIndex === undefined || selectedIndex === opened.index) ? opened : null;
  const interactive = onOpenBar !== undefined;
  const drawnFills = fills !== undefined && fills.markers.length > 0;
  const zoomed = startIndex !== 0 || endIndex !== last;

  return (
    <section
      className="kbot-research__price-trades"
      data-testid="research-price-with-trades"
      aria-label="Price and signals"
    >
      <div className="kbot-research__price-trades-head">
        <h2 className="kbot-research__price-trades-title">Price and signals</h2>
        <p className="kbot-research__price-trades-source">
          Triangles show entry and exit signals. A signal can occur without a fill.
          {markers.some((marker) => marker.source === "receipt.trades")
            ? " Diamonds show receipt rows at the bar close. A hollow diamond surrounds a signal at the same time." +
              (drawnFills ? " Receipt rows carry no fill price." : " Fill prices are unknown here.")
            : null}
          {drawnFills
            ? " Squares show simulated fills at their recorded prices, with a point on top for a buy and underneath for a sell. An outlined square is a stop fill."
            : null}
        </p>
        <p className="kbot-research__price-trades-source">
          trace.input.close · markers from trace.target / receipt.trades
          {drawnFills ? " · squares from the run's simulated fills" : null}
          {shown && shown.length > (CHART_WIDTH - PAD_LEFT - PAD_RIGHT) * 4 &&
            " · first, high, low and last close per column"}
        </p>
      </div>
      {shown === null ? (
        <p
          className="kbot-research__price-trades-empty"
          data-testid="research-price-with-trades-unavailable"
        >
          unavailable
        </p>
      ) : (
        <>
          <div className="kbot-research__price-controls">
            <label className="kbot-research__price-range">
              Start bar
              <input
                type="range"
                min={0}
                max={last}
                value={startIndex}
                onChange={(event) => change({ startIndex: Math.min(Number(event.currentTarget.value), endIndex), endIndex })}
              />
            </label>
            <label className="kbot-research__price-range">
              End bar
              <input
                type="range"
                min={0}
                max={last}
                value={endIndex}
                onChange={(event) => change({ startIndex, endIndex: Math.max(Number(event.currentTarget.value), startIndex) })}
              />
            </label>
            <span className="kbot-research__price-window">Bars {startIndex}–{endIndex}</span>
            {/* Not disabled when there is nothing to reset, so focus stays on it. */}
            <button type="button" aria-disabled={!zoomed} onClick={() => { if (zoomed) change(null); }}>
              Reset zoom
            </button>
          </div>
          <PriceWithTradesSvg
            series={shown}
            markers={events}
            open={interactive ? open : undefined}
            current={interactive && chosen !== null ? current : null}
          />
          {interactive ? (
            <div className="kbot-research__price-controls">
              {current !== null ? (
                <>
                  <label className="kbot-research__price-range">
                    Marker
                    <input
                      type="range"
                      min={0}
                      max={events.length - 1}
                      value={position}
                      aria-valuetext={`${position + 1} of ${events.length}: ${titleFor(current)}, bar ${current.index}`}
                      onChange={(event) => pick(events[Number(event.currentTarget.value)] ?? current)}
                      onKeyDown={(event: KeyboardEvent<HTMLInputElement>) => {
                        if (event.key !== "Enter") return;
                        event.preventDefault();
                        open(current);
                      }}
                    />
                  </label>
                  <span className="kbot-research__price-window">{position + 1} of {events.length}</span>
                  <button type="button" onClick={() => open(current)}>
                    Open bar {current.index} · {titleFor(current)}
                  </button>
                </>
              ) : null}
              <span className="kbot-research__price-window" role="status" data-testid="research-price-opened">
                {announced ? <span key={announced.count}>{announced.text}</span> : null}
              </span>
            </div>
          ) : null}
          <div className="kbot-research__price-controls">
            {!interactive ? null : onToggleFills ? (
              <button type="button" onClick={onToggleFills}>
                {fillOverlay === "off" ? "Show fill markers" : "Hide fill markers"}
              </button>
            ) : (
              <p className="kbot-research__price-trades-source">
                To plot simulated fills, open a marker or select a trace row, then choose Show fill markers.
              </p>
            )}
            {/* Mounted before its text changes, so the change is announced. */}
            <span className="kbot-research__price-window" role="status" data-testid="research-price-fill-status">
              {fillStatus(fillOverlay, fills)}
            </span>
          </div>
        </>
      )}
    </section>
  );
}

// Keep sparse paths individually addressable. For a dense chart, batch by
// side, provenance and symbol within four plot units. A hollow diamond
// around a signal stays apart from solid receipt diamonds, and a stop
// fill's outlined square apart from solid fill squares. Each original
// symbol remains a closed subpath at its own point and has a corresponding
// bar timestamp.
function markerBatches(
  markers: ChartMarker[],
  xAt: (index: number) => number,
  shared: (marker: ChartMarker) => boolean,
): ChartMarker[][] {
  if (markers.length <= CHART_WIDTH) return markers.map(marker => [marker]);
  const groups = new Map<string, ChartMarker[]>();
  for (const marker of markers) {
    const key = `${Math.floor(xAt(marker.index) / 4)}:${marker.side}:${marker.source}:${shared(marker)}`;
    const batch = groups.get(key);
    if (batch) batch.push(marker);
    else groups.set(key, [marker]);
  }
  return Array.from(groups.values());
}

/** The batch member nearest the pointer, in chart units. */
function nearest(
  batch: ChartMarker[],
  event: MouseEvent<SVGPathElement>,
  xAt: (index: number) => number,
  yAt: (value: number) => number,
): ChartMarker {
  const matrix = batch.length > 1 ? event.currentTarget.getScreenCTM?.() : null;
  if (!matrix) return batch[0];
  const inverse = matrix.inverse();
  const x = inverse.a * event.clientX + inverse.c * event.clientY + inverse.e;
  const y = inverse.b * event.clientX + inverse.d * event.clientY + inverse.f;
  let best = batch[0];
  let distance = Infinity;
  for (const marker of batch) {
    const d = (xAt(marker.index) - x) ** 2 + (yAt(marker.close) - y) ** 2;
    if (d < distance) {
      best = marker;
      distance = d;
    }
  }
  return best;
}

function PriceWithTradesSvg({
  series,
  markers,
  open,
  current,
}: {
  series: PricePoint[];
  markers: ChartMarker[];
  open?: (marker: ChartMarker) => void;
  current: ChartMarker | null;
}): JSX.Element {
  const plotWidth = CHART_WIDTH - PAD_LEFT - PAD_RIGHT;
  const plotHeight = CHART_HEIGHT - PAD_TOP - PAD_BOTTOM;
  // The plot spans the closes in view and any fill price drawn. Loops, not
  // spread arguments: a long history with fills passes the engine's limit.
  let rawMin = Infinity;
  let rawMax = -Infinity;
  for (const point of series) {
    if (point.close < rawMin) rawMin = point.close;
    if (point.close > rawMax) rawMax = point.close;
  }
  for (const marker of markers) {
    if (marker.source !== "fills") continue;
    if (marker.close < rawMin) rawMin = marker.close;
    if (marker.close > rawMax) rawMax = marker.close;
  }
  let min = rawMin;
  let max = rawMax;
  if (min === max) {
    min -= 1;
    max += 1;
  }
  const range = max - min;
  const first = series[0].index;

  const xAt = (index: number): number =>
    PAD_LEFT +
    (series.length === 1
      ? plotWidth / 2
      : ((index - first) / (series.length - 1)) * plotWidth);
  const yAt = (value: number): number =>
    PAD_TOP + ((max - value) / range) * plotHeight;

  // Moving the Marker slider redraws only its ring, never every path.
  const drawing = useMemo(() => {
    const points = envelopeIndices(series.length, plotWidth, index => series[index].close)
      .map(index => `${xAt(series[index].index).toFixed(2)},${yAt(series[index].close).toFixed(2)}`)
      .join(" ");
    const yTicks = [max, (max + min) / 2, min];
    // Labelled to the precision the step between ticks needs, no more (M39.41),
    // over every price drawn: the closes and any fill. axisDecimals reads only
    // whether those prices are all equal and, if so, that one price, so the
    // lowest and highest stand for them all.
    const tickPlaces = axisDecimals(rawMin === rawMax ? [rawMin] : [rawMin, rawMax], yTicks);
    const signalBars = new Set(markers.filter(m => m.source === "trace.target" && !m.indexOnly).map(m => m.barTs));
    const isShared = (m: ChartMarker) => m.source === "fills"
      ? m.leg.is_stop
      : m.source !== "trace.target" && !m.indexOnly && signalBars.has(m.barTs);
    const dense = markers.length > CHART_WIDTH;
    return (
      <>
        <rect
          className="kbot-research__price-trades-plot"
          x={PAD_LEFT}
          y={PAD_TOP}
          width={plotWidth}
          height={plotHeight}
        />
        {yTicks.map((tick, index) => {
          const y = yAt(tick);
          return (
            <g key={`ytick-${index}`}>
              <line
                className="kbot-research__price-trades-grid"
                x1={PAD_LEFT}
                y1={y}
                x2={PAD_LEFT + plotWidth}
                y2={y}
              />
              <text
                className="kbot-research__price-trades-tick"
                x={PAD_LEFT - 8}
                y={y + 3}
                textAnchor="end"
              >
                {formatTick(tick, tickPlaces)}
              </text>
            </g>
          );
        })}
        <polyline
          className="kbot-research__price-trades-line"
          data-testid="research-price-with-trades-line"
          fill="none"
          points={points}
        />
        {markerBatches(markers, xAt, isShared).map((batch) => {
          const marker = batch[0];
          const isBuy = marker.side === "buy";
          const signal = marker.source === "trace.target";
          const fill = marker.source === "fills";
          const title = fill && batch.length > 1
            ? `${batch.length} simulated fills · choose one with the Marker slider`
            : titleFor(marker);
          // A hollow diamond surrounds the signal at their shared close.
          const shared = isShared(marker);
          const path = batch.map((point) => {
            const x = xAt(point.index);
            const y = yAt(point.close);
            // Squares centred on a simulated fill's recorded price, with a
            // point on top for a buy and underneath for a sell. Relative
            // edges keep that outline in a dense batch.
            if (fill) {
              return isBuy
                ? `M ${(x - 4).toFixed(2)} ${(y + 4).toFixed(2)} v-8 l4 -5 4 5 v8Z`
                : `M ${(x - 4).toFixed(2)} ${(y - 4).toFixed(2)} v8 l4 5 4 -5 v-8Z`;
            }
            // Triangles: buy points up, sell points down — at the signal close.
            // Relative edges preserve the triangle at its original tip.
            return shared
              ? `M ${x} ${y - 11} l 10 11 -10 11 -10 -11 Z`
              : !signal
              ? `M ${x} ${y - 6} l 5 6 -5 6 -5 -6 Z`
              : isBuy
              ? `M ${x.toFixed(2)} ${(y - 6).toFixed(2)} l5 10h-10Z`
              : `M ${x.toFixed(2)} ${(y + 6).toFixed(2)} l5 -10h-10Z`;
          }).join(" ");
          return (
            <path
              key={markerKey(marker)}
              className={
                isBuy
                  ? "kbot-research__price-trades-marker kbot-research__price-trades-marker--buy"
                  : "kbot-research__price-trades-marker kbot-research__price-trades-marker--sell"
              }
              data-testid={marker.source === "fills"
                ? "research-price-fill-" + (marker.leg.is_stop ? "stop" : marker.side)
                : `research-price-trade-marker-${marker.side}`}
              data-dense={dense ? "true" : undefined}
              shapeRendering={dense ? "crispEdges" : "auto"}
              data-side={marker.side}
              data-bar-ts={batch.map(point => point.barTs).join(" ")}
              data-shared={shared ? "true" : undefined}
              data-opens={open ? "true" : undefined}
              onClick={open ? (event) => open(nearest(batch, event, xAt, yAt)) : undefined}
              d={path}
            >
              <title>{title}</title>
            </path>
          );
        })}
        <text
          className="kbot-research__price-trades-axis"
          x={PAD_LEFT + plotWidth / 2}
          y={CHART_HEIGHT - 6}
          textAnchor="middle"
        >
          bar index
        </text>
      </>
    );
    // xAt and yAt follow from these inputs.
  }, [series, markers, open, rawMin, rawMax, min, max, range, plotWidth, plotHeight]);

  const entries = markers.filter((marker) => marker.source === "trace.target" && marker.side === "buy").length;
  const exits = markers.filter((marker) => marker.source === "trace.target" && marker.side === "sell").length;
  const fills = markers.filter((marker) => marker.source === "fills").length;
  const receipts = markers.length - entries - exits - fills;
  const description = [
    "Price and signals", plural(series.length, "bar"), plural(entries, "entry signal"),
    plural(exits, "exit signal"), plural(receipts, "receipt marker"),
    ...(fills ? [plural(fills, "simulated fill")] : []),
  ].join(", ");

  return (
    <svg
      className="kbot-research__price-trades-svg"
      data-testid="research-price-with-trades-svg"
      viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
      role="img"
      aria-label={description}
    >
      {drawing}
      {/* A light ring on a dark halo shows on the line and clears a hollow diamond. */}
      {current ? (
        <>
          <circle
            className="kbot-research__price-trades-current-halo"
            data-testid="research-price-current-halo"
            cx={xAt(current.index)}
            cy={yAt(current.close)}
            r={15}
          />
          <circle
            className="kbot-research__price-trades-current"
            data-testid="research-price-current-marker"
            cx={xAt(current.index)}
            cy={yAt(current.close)}
            r={15}
          />
        </>
      ) : null}
    </svg>
  );
}
