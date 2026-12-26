import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type JSX,
  type ReactNode,
} from "react";
import {
  QUALIFIED_LIVE_VENUES,
  type QualifiedLiveVenue,
} from "../../markets/qualifiedLiveVenues";
import { useReleaseCopy } from "../../release/ReleasePolicyProvider";
import { getCsrf } from "../../session";
import { summarizePreflightCode } from "./preflightCodeLabel";
import "./LivePreflight.signal.css";

export type LivePreflightPermissions = {
  can_trade?: boolean;
  can_withdraw?: boolean;
};

export type LivePreflightResult = {
  schema_version?: string;
  code?: string;
  ok?: boolean;
  order_checked?: boolean;
  message?: string;
  effect?: string;
  account_id?: string;
  revision_id?: string;
  stored_mode?: string;
  balances?: Record<string, string | number> | null;
  permissions?: LivePreflightPermissions | null;
};

type PreflightMode = "sandbox" | "live";
type PreflightVenue = QualifiedLiveVenue;

function isPreflightVenue(value: string): value is PreflightVenue {
  return (QUALIFIED_LIVE_VENUES as readonly string[]).includes(value);
}

type VenueLiveStatus = {
  id: string;
  name: string;
  /** Display pair; the pair a pack names for this venue stays in a title. */
  market: string;
  packPair: string;
  qualified: boolean;
};

/**
 * Every venue Krellbot trades, with its live status in plain words. Only
 * QUALIFIED_LIVE_VENUES may say "qualified"; every other venue is paper
 * only, and its row says so (M14.7, M23.4). A test pins these rows to the
 * pack format's venue list (`VENUES`), so a new venue can't be left out.
 */
const VENUE_ROWS: ReadonlyArray<Omit<VenueLiveStatus, "qualified">> = [
  { id: "kraken", name: "Kraken", market: "BTC/USD", packPair: "XXBTZUSD" },
  { id: "coinbase", name: "Coinbase", market: "BTC/USD", packPair: "BTC-USD" },
  { id: "binance", name: "Binance", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "gate", name: "Gate", market: "BTC/USDT", packPair: "BTC-USDT" },
  { id: "pionex", name: "Pionex", market: "BTC/USDT", packPair: "BTC-USDT" },
  { id: "okx", name: "OKX", market: "BTC/USDT", packPair: "BTC-USDT" },
  { id: "bybit", name: "Bybit", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "kucoin", name: "KuCoin", market: "BTC/USDT", packPair: "BTC-USDT" },
  { id: "ourbit", name: "Ourbit", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "toobit", name: "Toobit", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "xt", name: "XT", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "mexc", name: "MEXC", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "deepcoin", name: "Deepcoin", market: "BTC/USDT", packPair: "BTC-USDT" },
  { id: "lbank", name: "LBank", market: "BTC/USDT", packPair: "BTC-USDT" },
  { id: "bitget", name: "Bitget", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "htx", name: "HTX", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "btcc", name: "BTCC", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "cryptocom", name: "Crypto.com", market: "BTC/USDT", packPair: "BTC-USDT" },
  { id: "binanceus", name: "Binance.US", market: "BTC/USD", packPair: "BTCUSD" },
  { id: "phemex", name: "Phemex", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "bingx", name: "BingX", market: "BTC/USDT", packPair: "BTC-USDT" },
  { id: "coinex", name: "CoinEx", market: "BTC/USDT", packPair: "BTCUSDT" },
  { id: "bitmart", name: "BitMart", market: "BTC/USDT", packPair: "BTC-USDT" },
  { id: "weex", name: "WEEX", market: "BTC/USDT", packPair: "BTCUSDT" },
];

const VENUE_LIVE_STATUS: ReadonlyArray<VenueLiveStatus> = VENUE_ROWS.map((row) => ({
  ...row,
  qualified: isPreflightVenue(row.id),
}));

/** One preflight request: the form's fields, and the engine's last answer or error. */
type LivePreflightRequest = {
  venue: PreflightVenue;
  revisionId: string;
  mode: PreflightMode;
  result: LivePreflightResult | null;
  errorMessage: string | null;
  pending: boolean;
  handleVenueChange: (event: ChangeEvent<HTMLSelectElement>) => void;
  handleRevisionChange: (event: ChangeEvent<HTMLInputElement>) => void;
  handleModeChange: (event: ChangeEvent<HTMLSelectElement>) => void;
  handleSubmit: (event: FormEvent<HTMLFormElement>) => Promise<void>;
};

const LivePreflightContext = createContext<LivePreflightRequest | null>(null);

function useLivePreflightRequest(): LivePreflightRequest {
  const [venue, setVenue] = useState<PreflightVenue>("kraken");
  const [revisionId, setRevisionId] = useState("");
  const [mode, setMode] = useState<PreflightMode>("sandbox");
  const [result, setResult] = useState<LivePreflightResult | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const intent = useRef(0);
  useEffect(() => () => { intent.current += 1; }, []);

  const invalidate = (): void => {
    intent.current += 1;
    setResult(null);
    setErrorMessage(null);
    setPending(false);
  };

  const handleVenueChange = (event: ChangeEvent<HTMLSelectElement>): void => {
    invalidate();
    const next = event.target.value;
    if (isPreflightVenue(next)) {
      setVenue(next);
    }
  };

  const handleRevisionChange = (event: ChangeEvent<HTMLInputElement>): void => {
    invalidate();
    setRevisionId(event.target.value);
  };

  const handleModeChange = (event: ChangeEvent<HTMLSelectElement>): void => {
    invalidate();
    setMode(event.target.value === "live" ? "live" : "sandbox");
  };

  // Preflight is a dry-run: the response always carries the verdict
  // (ok or a refusal code) with HTTP 200, so the refusal code and
  // message are rendered in the result panel, not as an error.
  const handleSubmit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    const submittedIntent = ++intent.current;
    setPending(true);
    setResult(null);
    setErrorMessage(null);
    try {
      const response = await fetch("/api/v1/commands", {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          "X-Krellbot-CSRF": getCsrf(),
        },
        body: JSON.stringify({
          schema_version: "1",
          command: "live.preflight",
          payload: {
            venue,
            account_id: venue,
            revision_id: revisionId,
            mode,
          },
        }),
      });
      if (intent.current !== submittedIntent) return;
      if (!response.ok) {
        throw new Error(`live.preflight failed: ${response.status}`);
      }
      const verdict = (await response.json()) as LivePreflightResult;
      if (intent.current === submittedIntent) setResult(verdict);
    } catch {
      if (intent.current === submittedIntent) setErrorMessage("Preflight request failed");
    } finally {
      if (intent.current === submittedIntent) setPending(false);
    }
  };

  return {
    venue,
    revisionId,
    mode,
    result,
    errorMessage,
    pending,
    handleVenueChange,
    handleRevisionChange,
    handleModeChange,
    handleSubmit,
  };
}

/**
 * Holds Deploy's preflight request (M46.A3), so the request form can sit in
 * the page's live section while the Live preflight panel keeps what
 * preflight is, which venues can trade live, and the engine's answer or
 * error in view. Mounted with the page, so leaving Deploy drops the request
 * as before.
 */
export function LivePreflightProvider({ children }: { children: ReactNode }): JSX.Element {
  const request = useLivePreflightRequest();
  return (
    <LivePreflightContext.Provider value={request}>{children}</LivePreflightContext.Provider>
  );
}

function useSharedLivePreflightRequest(): LivePreflightRequest {
  const request = useContext(LivePreflightContext);
  if (request === null) {
    throw new Error("The live preflight form needs a LivePreflightProvider above it.");
  }
  return request;
}

function PreflightRequestForm({ request }: { request: LivePreflightRequest }): JSX.Element {
  return (
    <form
      className="kbot-feature__live-preflight-root__form"
      data-testid="live-preflight-form"
      aria-busy={request.pending}
      onSubmit={(event) => {
        void request.handleSubmit(event);
      }}
    >
      <label
        className="kbot-feature__live-preflight-root__field"
        htmlFor="live-preflight-venue-select"
      >
        Venue
        <select
          id="live-preflight-venue-select"
          className="kbot-feature__live-preflight-root__input"
          data-testid="live-preflight-account"
          value={request.venue}
          onChange={request.handleVenueChange}
        >
          {QUALIFIED_LIVE_VENUES.map((id) => (
            <option key={id} value={id}>
              {id}
            </option>
          ))}
        </select>
      </label>
      <label
        className="kbot-feature__live-preflight-root__field"
        htmlFor="live-preflight-revision-input"
      >
        Revision ID
        <input
          id="live-preflight-revision-input"
          className="kbot-feature__live-preflight-root__input"
          data-testid="live-preflight-revision"
          value={request.revisionId}
          onChange={request.handleRevisionChange}
        />
      </label>
      <label
        className="kbot-feature__live-preflight-root__field"
        htmlFor="live-preflight-mode-select"
      >
        Mode
        <select
          id="live-preflight-mode-select"
          className="kbot-feature__live-preflight-root__input"
          data-testid="live-preflight-mode"
          value={request.mode}
          onChange={request.handleModeChange}
        >
          <option value="sandbox">sandbox</option>
          <option value="live">live</option>
        </select>
      </label>
      <button
        type="submit"
        className="kbot-feature__live-preflight-root__action"
        data-testid="live-preflight-submit"
        disabled={request.pending}
      >
        {request.pending ? "Checking…" : "Run preflight"}
      </button>
    </form>
  );
}

/**
 * The preflight request form alone, for Deploy's live section (M46.A3). It
 * sends the same dry run; its answer and error show in the Live preflight
 * panel, outside the section.
 */
export function LivePreflightForm(): JSX.Element {
  const request = useSharedLivePreflightRequest();
  return (
    <div className="kbot-feature__live-preflight-root">
      <PreflightRequestForm request={request} />
      {/* In the collapsed layout the answer may be several screens above the form. */}
      {request.result !== null || request.errorMessage !== null ? (
        <button
          type="button"
          className="kbot-feature__live-preflight-root__jump"
          onClick={() => document.getElementById("live-preflight-answer")?.focus()}
        >
          {request.errorMessage ? "View preflight error" : "View preflight result"}
        </button>
      ) : null}
    </div>
  );
}

export type LivePreflightProps = {
  /**
   * Draws the request form in this panel, as Deploy does once the engine says
   * the release allows live trading. With `false` the form sits in the page's
   * live section (`LivePreflightForm`), and this panel keeps what preflight
   * is, the venue table and the engine's answer or error.
   */
  formInPanel?: boolean;
};

export function LivePreflight({ formInPanel = true }: LivePreflightProps): JSX.Element {
  const shared = useContext(LivePreflightContext);
  if (shared === null) {
    return (
      <LivePreflightProvider>
        <LivePreflightPanel formInPanel={formInPanel} />
      </LivePreflightProvider>
    );
  }
  return <LivePreflightPanel formInPanel={formInPanel} />;
}

/** A local filter only. No change here modifies the preflight form or its result. */
function VenueDirectory(): JSX.Element {
  const releaseText = useReleaseCopy();
  const [query, setQuery] = useState("");
  const term = query.trim().toLowerCase();
  const matches = VENUE_LIVE_STATUS.filter(({ name, id, market, packPair }) =>
    [name, id, market, packPair].some((value) => value.toLowerCase().includes(term)),
  );
  return (
    <div className="kbot-feature__live-preflight-root__directory">
      <div className="kbot-feature__live-preflight-root__toolbar">
        <label>
          Crypto venues
          <input
            type="search"
            aria-label="Filter crypto venues by name or pair"
            placeholder="Filter by name or pair"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <span role="status">
          {matches.length > 0
            ? `${matches.length} of ${VENUE_LIVE_STATUS.length} venues`
            : "No matching venues. Try another name or pair."}
        </span>
      </div>
      <div
        className="kbot-feature__live-preflight-root__venue-scroll"
        role="region"
        aria-label="Venue status list"
        tabIndex={0}
      >
        <table
          className="kbot-feature__live-preflight-root__venues"
          aria-label="Where live trading is possible"
          data-testid="live-preflight-paper-only-venues"
        >
          <thead>
            <tr>
              <th scope="col">Venue</th>
              <th scope="col">Live status</th>
            </tr>
          </thead>
          <tbody>
            {matches.map((row) => (
              <tr key={row.id} data-testid={`live-preflight-venue-${row.id}`}>
                <th scope="row">{row.name}</th>
                <td>
                  {row.qualified ? (
                    <>
                      Qualified for live trading on{" "}
                      <span title={`Pack pair: ${row.packPair}`}>{row.market}</span>.{" "}
                      {releaseText.preflightQualifiedNote}
                    </>
                  ) : (
                    <>
                      Paper only: not qualified for live trading. Paper runs use{" "}
                      <span title={`Pack pair: ${row.packPair}`}>{row.market}</span>.
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function LivePreflightPanel({ formInPanel }: { formInPanel: boolean }): JSX.Element {
  const request = useSharedLivePreflightRequest();
  const { result, errorMessage } = request;

  // Verdict reinforcement only: sage for an ok verdict, coral-derived
  // for a refusal. The verbatim code label and ok flag carry the state.
  const verdictModifier =
    result?.ok === true
      ? "kbot-feature__live-preflight-root__result-line--ok"
      : "kbot-feature__live-preflight-root__result-line--refused";

  const balanceEntries =
    result?.balances !== null && result?.balances !== undefined
      ? Object.entries(result.balances)
      : null;
  const permissions = result?.permissions ?? null;

  return (
    <section
      className="kbot-feature__live-preflight-root"
      role="region"
      aria-label="Live preflight"
      data-testid="live-preflight-panel"
    >
      <header className="kbot-feature__live-preflight-root__head">
        <h2 className="kbot-feature__live-preflight-root__title">
          Live preflight
        </h2>
        <p>
          Check the selected account and strategy revision. A preflight check
          cannot place an order or enable live trading.
        </p>
      </header>
      {formInPanel ? <PreflightRequestForm request={request} /> : null}
      {result !== null ? (
        <div
          className="kbot-feature__live-preflight-root__result"
          data-testid="live-preflight-result"
          id="live-preflight-answer"
          tabIndex={-1}
        >
          <strong role="status">
            {result.ok === true
              ? result.order_checked === false
                ? "Account checks passed. The order was not checked."
                : "Preflight passed. No order was placed."
              : "Preflight did not pass. No order was placed."}
          </strong>
          <p
            className={
              "kbot-feature__live-preflight-root__result-line " +
              verdictModifier
            }
          >
            code: {summarizePreflightCode(result.code).label}
          </p>
          <p
            className={
              "kbot-feature__live-preflight-root__result-line " +
              verdictModifier
            }
          >
            ok: {result.ok === true ? "true" : "false"}
          </p>
          <p className="kbot-feature__live-preflight-root__result-line">
            message: {result.message}
          </p>
          <p
            className={
              "kbot-feature__live-preflight-root__result-line kbot-feature__live-preflight-root__result-line--tech"
            }
          >
            account_id: {result.account_id}
          </p>
          <p
            className={
              "kbot-feature__live-preflight-root__result-line kbot-feature__live-preflight-root__result-line--tech"
            }
          >
            revision_id: {result.revision_id}
          </p>
          {permissions !== null ? (
            <p
              className="kbot-feature__live-preflight-root__result-line"
              data-testid="live-preflight-permissions"
            >
              permissions: trade {permissions.can_trade === true ? "on" : "off"},
              withdraw {permissions.can_withdraw === true ? "on" : "off"}
            </p>
          ) : null}
          {balanceEntries !== null ? (
            <div
              className="kbot-feature__live-preflight-root__balances"
              data-testid="live-preflight-balances"
            >
              <p className="kbot-feature__live-preflight-root__result-line">
                balances
              </p>
              {balanceEntries.length === 0 ? (
                <p
                  className="kbot-feature__live-preflight-root__result-line kbot-feature__live-preflight-root__result-line--tech"
                  data-testid="live-preflight-balances-empty"
                >
                  (none)
                </p>
              ) : (
                <ul className="kbot-feature__live-preflight-root__balances-list">
                  {balanceEntries.map(([asset, free]) => (
                    <li
                      key={asset}
                      className="kbot-feature__live-preflight-root__result-line kbot-feature__live-preflight-root__result-line--tech"
                      data-testid={`live-preflight-balance-${asset}`}
                    >
                      {asset}: {String(free)}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ) : null}
        </div>
      ) : null}
      {errorMessage !== null ? (
        <p
          className="kbot-feature__live-preflight-root__error"
          role="alert"
          data-testid="live-preflight-error"
          id="live-preflight-answer"
          tabIndex={-1}
        >
          {errorMessage}
        </p>
      ) : null}
      <VenueDirectory />
    </section>
  );
}
