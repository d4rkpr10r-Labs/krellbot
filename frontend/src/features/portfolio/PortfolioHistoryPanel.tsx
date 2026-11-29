import { useCallback, useEffect, useRef, useState, type JSX } from "react";
import "./PortfolioHistoryPanel.signal.css";
import { LEFT_IN_PLACE_LABEL, leftInPlaceSentence } from "../paper/leftInPlace";
import type {
  PortfolioClient,
  PortfolioDeployment,
  PortfolioEquityPoint,
  PortfolioHistory,
} from "./client";

/**
 * Cross-deployment portfolio history from
 * ``GET /api/v1/portfolio/history`` (KRELL-SIGNAL-20261010).
 *
 * Renders total equity as one named line per currency (USD and USDT are
 * never added together) and one card per deployment when evidence exists.
 * Empty or failed reads stay unavailable — never fabricated sample bots or
 * a flat zero equity path.
 */

export type PortfolioHistoryPanelProps = {
  client: PortfolioClient;
  /**
   * Bumped to force a fresh read (e.g. when the person selects Run again).
   * Mount is not a bump; a newer read always wins over an older one.
   */
  refreshKey?: number;
};

const REFRESH_LABEL = "Refresh";
const REFRESH_BUSY_LABEL = "Refreshing…";
const REFRESHED_TEXT = "Portfolio history refreshed.";

type LoadState =
  | { status: "idle" }
  | { status: "ready"; history: PortfolioHistory }
  | { status: "failed"; message: string };

const CHART_WIDTH = 640;
const CHART_HEIGHT = 200;
const PAD_TOP = 16;
const PAD_RIGHT = 12;
// The x axis is described in HTML under the chart, so the plot needs no room for SVG axis text.
const PAD_BOTTOM = 12;
const PAD_LEFT = 52;

function readFinite(value: string): number | null {
  if (typeof value !== "string" || value.trim() === "") {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function formatCashTick(value: number): string {
  if (!Number.isFinite(value)) {
    return "—";
  }
  const abs = Math.abs(value);
  if (abs >= 1000) {
    return value.toFixed(0);
  }
  if (abs >= 1) {
    return value.toFixed(2);
  }
  return value.toFixed(4);
}

/**
 * An exact Decimal string from the API, rounded to the quote's cents for
 * display. Rounds half to even, like the engine's Decimal. The API keeps
 * every digit; only the screen rounds. Returns null when the text is not a
 * plain decimal.
 */
function formatQuoteCents(text: string): string | null {
  const match = /^([-+]?)(\d+)(?:\.(\d*))?$/.exec(text.trim());
  if (match === null) {
    return null;
  }
  const fraction = match[3] ?? "";
  let cents = BigInt(match[2] + fraction.padEnd(2, "0").slice(0, 2));
  const rest = fraction.slice(2).replace(/0+$/, "");
  if (rest !== "") {
    const half = "5".padEnd(rest.length, "0");
    if (rest > half || (rest === half && cents % 2n === 1n)) {
      cents += 1n;
    }
  }
  const digits = cents.toString().padStart(3, "0");
  const sign = match[1] === "-" && cents !== 0n ? "-" : "";
  return `${sign}${digits.slice(0, -2)}.${digits.slice(-2)}`;
}

function deploymentCountLabel(count: number): string {
  return count === 1 ? "1 deployment" : `${count} deployments`;
}

export function PortfolioHistoryPanel({
  client,
  refreshKey = 0,
}: PortfolioHistoryPanelProps): JSX.Element {
  const [state, setState] = useState<LoadState>({ status: "idle" });
  const [reading, setReading] = useState(true);
  // What the last Refresh press found, for the polite live region.
  const [announcement, setAnnouncement] = useState("");
  const epochRef = useRef(0);
  // A Refresh press waiting to be announced. A read that replaces the
  // press's read (Run selected again) carries the announcement on.
  const announcePendingRef = useRef(false);

  // One read of the history. The last read stays on screen meanwhile; a
  // late answer for a superseded read is dropped.
  const read = useCallback(
    (announce: boolean): void => {
      const epoch = ++epochRef.current;
      announcePendingRef.current = announcePendingRef.current || announce;
      setReading(true);
      setAnnouncement("");
      client
        .getHistory()
        .then((history) => {
          if (epoch !== epochRef.current) {
            return;
          }
          setState({ status: "ready", history });
          setReading(false);
          if (announcePendingRef.current) {
            announcePendingRef.current = false;
            setAnnouncement(REFRESHED_TEXT);
          }
        })
        .catch((reason: unknown) => {
          if (epoch !== epochRef.current) {
            return;
          }
          announcePendingRef.current = false;
          const message =
            reason instanceof Error && reason.message
              ? reason.message
              : "Portfolio history unavailable";
          setState({ status: "failed", message });
          setReading(false);
        });
    },
    [client],
  );

  useEffect(() => {
    read(false);
    return () => {
      epochRef.current += 1;
    };
  }, [read]);

  const lastRefreshKeyRef = useRef(refreshKey);
  useEffect(() => {
    if (refreshKey === lastRefreshKeyRef.current) {
      return;
    }
    lastRefreshKeyRef.current = refreshKey;
    read(false);
  }, [refreshKey, read]);

  const history = state.status === "ready" ? state.history : null;
  const deployments = history?.deployments ?? [];

  return (
    <section
      className="kbot-portfolio"
      data-testid="portfolio-history-panel"
      aria-label="Portfolio history"
    >
      <header className="kbot-portfolio__header">
        <div>
          <h2 className="kbot-portfolio__title">Portfolio history</h2>
          <p className="kbot-portfolio__source">
            journal + paper fills · cross-deployment equity
          </p>
        </div>
        <div className="kbot-portfolio__header-actions">
          {state.status === "ready" ? (
            <span
              className="kbot-portfolio__count"
              data-testid="portfolio-history-count"
            >
              {deploymentCountLabel(deployments.length)}
            </span>
          ) : null}
          <button
            type="button"
            className="kbot-portfolio__refresh"
            data-testid="portfolio-history-refresh"
            disabled={reading}
            aria-busy={reading || undefined}
            onClick={() => {
              read(true);
            }}
          >
            {reading ? REFRESH_BUSY_LABEL : REFRESH_LABEL}
          </button>
        </div>
        <p
          className="kbot-portfolio__live"
          role="status"
          data-testid="portfolio-history-refresh-status"
        >
          {announcement}
        </p>
      </header>

      {state.status === "idle" ? (
        <p
          className="kbot-portfolio__empty"
          data-testid="portfolio-history-loading"
        >
          Reading portfolio history…
        </p>
      ) : null}

      {state.status === "failed" ? (
        <p
          className="kbot-portfolio__empty"
          role="alert"
          data-testid="portfolio-history-unavailable"
        >
          Portfolio history unavailable: {state.message}
        </p>
      ) : null}

      {state.status === "ready" && history !== null ? (
        <>
          <EquityPanel
            currencies={equityCurrencies(history)}
            sharedWallet={sharesAWallet(deployments)}
          />
          <DeploymentsPanel deployments={deployments} />
        </>
      ) : null}
    </section>
  );
}

/**
 * One currency's total equity: its quote (null for an unnamed legacy series),
 * the exact last value, the points, and whether a new run's starting cash
 * stepped it up after it began.
 */
type CurrencyEquity = {
  quote: string | null;
  last: string | null;
  values: number[];
  newRuns: boolean;
};

function currencyEquity(
  quote: string | null,
  points: PortfolioEquityPoint[],
  newRuns: boolean,
): CurrencyEquity {
  const values = points
    .map((point) => readFinite(point.value))
    .filter((value): value is number => value !== null);
  return { quote, last: points.length > 0 ? points[points.length - 1].value : null, values, newRuns };
}

/**
 * The series to draw: one per currency from ``equity_by_quote``, never a
 * sum across currencies. A body with only ``equity`` (an older engine) draws
 * that one line, unnamed.
 */
function equityCurrencies(history: PortfolioHistory): CurrencyEquity[] {
  const byQuote = Object.entries(history.equity_by_quote ?? {});
  const newRuns = history.equity_new_runs_by_quote ?? {};
  if (byQuote.length > 0) {
    return byQuote.map(([quote, points]) =>
      currencyEquity(quote, points, (newRuns[quote] ?? []).length > 0),
    );
  }
  return history.equity.length > 0 ? [currencyEquity(null, history.equity, false)] : [];
}

/** Two runs on one venue share its paper wallet, so the total counts one starting cash for them. */
function sharesAWallet(deployments: PortfolioDeployment[]): boolean {
  const venues = deployments.filter((dep) => dep.mode === "paper").map((dep) => dep.venue);
  return new Set(venues).size < venues.length;
}

function EquityPanel({
  currencies,
  sharedWallet,
}: {
  currencies: CurrencyEquity[];
  sharedWallet: boolean;
}): JSX.Element {
  const drawable = currencies.some((currency) => currency.values.length > 0);
  return (
    <div
      className="kbot-portfolio__panel"
      data-testid="portfolio-equity-chart"
      aria-label="Portfolio equity"
    >
      <h3 className="kbot-portfolio__panel-title">Equity</h3>
      {!drawable ? (
        <p
          className="kbot-portfolio__empty"
          data-testid="portfolio-equity-unavailable"
        >
          unavailable — no fill evidence with known starting cash yet
        </p>
      ) : (
        <>
          {currencies.length > 1 ? (
            <p className="kbot-portfolio__note">Each currency keeps its own total.</p>
          ) : null}
          {sharedWallet ? (
            <p
              className="kbot-portfolio__note"
              data-testid="portfolio-equity-shared-wallet"
            >
              Runs on one venue share its paper wallet and count one starting cash.
            </p>
          ) : null}
          {currencies.map((currency) => (
            <CurrencyChart key={currency.quote ?? ""} currency={currency} />
          ))}
        </>
      )}
    </div>
  );
}

function CurrencyChart({ currency }: { currency: CurrencyEquity }): JSX.Element {
  const lastText =
    currency.last !== null ? (formatQuoteCents(currency.last) ?? currency.last) : null;
  return (
    <figure
      className="kbot-portfolio__equity"
      data-testid="portfolio-equity-currency"
      data-quote={currency.quote ?? undefined}
    >
      {currency.quote !== null ? (
        <figcaption className="kbot-portfolio__equity-caption">
          <span
            className="kbot-portfolio__equity-currency"
            data-testid="portfolio-equity-currency-name"
          >
            {currency.quote}
          </span>
          {lastText !== null ? (
            <span
              className="kbot-portfolio__equity-latest"
              data-testid="portfolio-equity-latest"
            >
              last {lastText}
            </span>
          ) : null}
        </figcaption>
      ) : null}
      {currency.values.length > 0 ? (
        <>
          <EquitySvg series={currency.values} quote={currency.quote} />
          {/* The axis in HTML, not SVG text, so it stays readable when the chart shrinks on a phone. */}
          <p
            className="kbot-portfolio__axis-note"
            data-testid="portfolio-equity-axis"
          >
            Starting cash, then each fill or new run.
          </p>
          {currency.newRuns ? (
            <p
              className="kbot-portfolio__note"
              data-testid="portfolio-equity-new-run"
            >
              A step up is a new run&apos;s starting cash, not a gain.
            </p>
          ) : null}
        </>
      ) : (
        <p
          className="kbot-portfolio__empty"
          data-testid="portfolio-equity-currency-empty"
        >
          No fills yet.
        </p>
      )}
    </figure>
  );
}

function EquitySvg({
  series,
  quote,
}: {
  series: number[];
  quote: string | null;
}): JSX.Element {
  const plotWidth = CHART_WIDTH - PAD_LEFT - PAD_RIGHT;
  const plotHeight = CHART_HEIGHT - PAD_TOP - PAD_BOTTOM;
  let min = Math.min(...series);
  let max = Math.max(...series);
  if (min === max) {
    min -= 1;
    max += 1;
  }
  const range = max - min;

  const points = series
    .map((value, index) => {
      const x =
        PAD_LEFT +
        (series.length === 1 ? plotWidth / 2 : (index / (series.length - 1)) * plotWidth);
      const y = PAD_TOP + plotHeight - ((value - min) / range) * plotHeight;
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(" ");

  const ticks = [min, (min + max) / 2, max];

  return (
    <svg
      className="kbot-portfolio__svg"
      viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
      role="img"
      aria-label={
        quote !== null
          ? `Portfolio equity in ${quote}, ${series.length} points`
          : `Portfolio equity, ${series.length} points`
      }
      data-testid="portfolio-equity-chart-svg"
    >
      <rect
        className="kbot-portfolio__plot"
        x={PAD_LEFT}
        y={PAD_TOP}
        width={plotWidth}
        height={plotHeight}
      />
      {ticks.map((tick) => {
        const y = PAD_TOP + plotHeight - ((tick - min) / range) * plotHeight;
        return (
          <g key={tick}>
            <line
              className="kbot-portfolio__grid"
              x1={PAD_LEFT}
              x2={PAD_LEFT + plotWidth}
              y1={y}
              y2={y}
            />
            <text
              className="kbot-portfolio__axis"
              x={PAD_LEFT - 6}
              y={y + 3}
              textAnchor="end"
            >
              {formatCashTick(tick)}
            </text>
          </g>
        );
      })}
      <polyline
        className="kbot-portfolio__line"
        points={points}
        data-testid="portfolio-equity-chart-line"
      />
    </svg>
  );
}

function DeploymentsPanel({
  deployments,
}: {
  deployments: PortfolioDeployment[];
}): JSX.Element {
  return (
    <div
      className="kbot-portfolio__panel"
      data-testid="portfolio-deployments"
      aria-label="Deployments"
    >
      <h3 className="kbot-portfolio__panel-title">Deployments</h3>
      {deployments.length === 0 ? (
        <p
          className="kbot-portfolio__empty"
          data-testid="portfolio-deployments-empty"
        >
          No journalled or armed deployments yet.
        </p>
      ) : (
        <div className="kbot-portfolio__cards">
          {deployments.map((dep) => (
            <DeploymentCard
              key={`${dep.venue}|${dep.pack_id}|${dep.pair}|${dep.first_ts_ms}`}
              deployment={dep}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function DeploymentCard({
  deployment,
}: {
  deployment: PortfolioDeployment;
}): JSX.Element {
  // A stopped run that left its position in the wallet is not "closed": say
  // what is still there. A running deployment manages its own position.
  const left =
    deployment.status === "active" ? null : (deployment.left_in_place ?? null);
  const statusTone =
    deployment.status === "active"
      ? "kbot-portfolio__status--active"
      : left !== null
        ? "kbot-portfolio__status--left"
        : "";
  const pnlText =
    deployment.last_pnl !== null && deployment.last_pnl !== ""
      ? (formatQuoteCents(deployment.last_pnl) ?? deployment.last_pnl)
      : null;

  return (
    <article
      className="kbot-portfolio__card"
      data-testid="portfolio-deployment-card"
      aria-label={`${deployment.pair} ${deployment.pack_id}`}
    >
      <span
        className={`kbot-portfolio__status ${statusTone}`}
        data-testid="portfolio-deployment-status"
      >
        {left !== null ? LEFT_IN_PLACE_LABEL : deployment.status}
      </span>
      <p className="kbot-portfolio__card-pair">{deployment.pair}</p>
      <p className="kbot-portfolio__card-meta">
        {deployment.venue} · {deployment.pack_id} · {deployment.fills_total}{" "}
        {deployment.fills_total === 1 ? "fill" : "fills"}
      </p>
      {pnlText !== null ? (
        <p
          className="kbot-portfolio__card-pnl"
          data-testid="portfolio-deployment-pnl"
        >
          last P&L {pnlText}
        </p>
      ) : (
        <p
          className="kbot-portfolio__card-pnl kbot-portfolio__card-pnl--absent"
          data-testid="portfolio-deployment-pnl-absent"
        >
          P&L unavailable
        </p>
      )}
      {left !== null ? (
        <p
          className="kbot-portfolio__card-left"
          data-testid="portfolio-deployment-left"
        >
          {leftInPlaceSentence(left)}
        </p>
      ) : null}
    </article>
  );
}
