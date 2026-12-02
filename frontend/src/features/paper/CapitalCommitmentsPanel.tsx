import { useCallback, useEffect, useRef, useState, type JSX, type RefObject } from "react";
import "./CapitalCommitmentsPanel.signal.css";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { exactTitle, formatMoney } from "../../components/format/decimalFormat";
import {
  createCapitalCommitmentsHttpClient,
  type CapitalCommitmentsClient,
  type PaperCapital,
  type PaperCapitalArm,
  type PaperCapitalWallet,
} from "./client";

/**
 * Committed versus available paper cash (M30.4, KRELL-SIGNAL-20261010),
 * behind Advanced. Spot paper only. For each venue wallet: the free quote
 * cash, what its runs reserved when they were armed, any shortfall, and the
 * runs in the order they size from that cash (declared order, decision 21).
 * Above them, the arm-time reservation check's own totals.
 *
 * It reads nothing while its Advanced section is closed. Amounts round on
 * screen only (`decimalFormat`); the exact value is in the title. Raw codes
 * stay under a closed Details. It never shows an open order's quantity, or
 * any base balance, as a holding: the client keeps none.
 */

const TITLE = "Committed and free paper cash";
const SUMMARY = "Spot paper only: what each run reserved when armed, and the cash each wallet has free.";
const NOTE_SCOPE = "Spot paper only. Live runs are not shown.";
const NOTE_RESERVATION =
  "A reservation is checked once, when you arm. Each tick sizes a new buy from the wallet's free cash at that moment.";
const NOTE_ORDER =
  "Runs on one venue size in the order they were armed: earlier runs size first, and later runs get what is left.";
const RESERVATIONS_TITLE = "Reservations, checked when you arm";
const RESERVATIONS_RULE =
  "Each run reserves its starting cash times its percent. A new arm is refused if reservations would pass the largest starting cash.";
const WALLETS_TITLE = "Wallets, with runs in the order they size";
const WALLETS_RULE = "Free cash is the cash the paper wallet holds now. Cash a run has spent on a position is not free.";
const EMPTY_TEXT = "No paper runs armed, so nothing is committed.";
const LOADING_TEXT = "Loading paper cash…";
const ERROR_TEXT = "Could not load paper cash. Check the workstation is running.";
const CONFIG_UNREADABLE_TEXT = "The run config can't be read, so nothing can be counted.";

const VENUE_NAMES: Readonly<Record<string, string>> = {
  kraken: "Kraken",
  coinbase: "Coinbase",
  binance: "Binance",
  gate: "Gate",
  pionex: "Pionex",
  okx: "OKX",
  bybit: "Bybit",
  kucoin: "KuCoin",
  ourbit: "Ourbit",
  toobit: "Toobit",
  xt: "XT",
  mexc: "MEXC",
  deepcoin: "Deepcoin",
  lbank: "LBank",
  bitget: "Bitget",
  htx: "HTX",
  btcc: "BTCC",
  cryptocom: "Crypto.com",
};

/** Why a config entry is not counted, in plain words. */
const SKIPPED_BECAUSE: Readonly<Record<string, string>> = {
  unreadable_entry: "the engine can't read this entry",
  unknown_mode: "its mode is neither paper nor live",
  unknown_venue: "its venue isn't one Krellbot knows",
  no_quote_asset: "its market names no quote currency",
  cap_not_usable: "its percent isn't above 0 and at most 100",
  starting_cash_not_usable: "its starting cash isn't a positive amount",
};

function venueName(venue: string): string {
  return Object.hasOwn(VENUE_NAMES, venue) ? VENUE_NAMES[venue] : venue;
}

function Money({ value, code, testId }: { value: string; code: string; testId?: string }): JSX.Element {
  const shown = formatMoney(value, code) ?? value;
  return (
    <span className="kbot-paper-capital__amount" title={exactTitle(value, code, shown)} data-testid={testId}>
      {shown}
    </span>
  );
}

/** True while this element's Advanced section is open (or when it sits in none). */
function useDisclosureOpen(ref: RefObject<HTMLElement | null>): boolean {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const body = ref.current?.closest(".kbot-disclosure__body") as HTMLElement | null;
    if (!body) {
      setOpen(true);
      return;
    }
    const sync = (): void => {
      setOpen(!body.hasAttribute("hidden"));
    };
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(body, { attributes: true, attributeFilter: ["hidden"] });
    return () => {
      observer.disconnect();
    };
  }, [ref]);
  return open;
}

function Reservations({ capital }: { capital: PaperCapital }): JSX.Element {
  const res = capital.reservations;
  // The check adds every run's amount as a plain number; name the quote only when there is one.
  const code = res.quotes.length === 1 ? res.quotes[0] : "";
  const over = res.over_reserved !== null && /[1-9]/.test(res.over_reserved);
  return (
    <div className="kbot-paper-capital__section" data-testid="paper-capital-reservations">
      <h3 className="kbot-paper-capital__heading">{RESERVATIONS_TITLE}</h3>
      <p className="kbot-paper-capital__text">{RESERVATIONS_RULE}</p>
      {res.check === "unavailable" ? (
        <p className="kbot-paper-capital__callout" role="status" data-testid="paper-capital-check-unavailable">
          The arm-time check can't add up the reservations right now.
        </p>
      ) : (
        <dl className="kbot-paper-capital__figures">
          {res.pool !== null ? (
            <div className="kbot-paper-capital__figure">
              <dt>Largest starting cash</dt>
              <dd>
                <Money value={res.pool} code={code} testId="paper-capital-pool" />
              </dd>
            </div>
          ) : null}
          {res.reserved !== null ? (
            <div className="kbot-paper-capital__figure">
              <dt>Reserved</dt>
              <dd>
                <Money value={res.reserved} code={code} testId="paper-capital-reserved" />
              </dd>
            </div>
          ) : null}
          {over && res.over_reserved !== null ? (
            <div className="kbot-paper-capital__figure kbot-paper-capital__figure--caution">
              <dt>Over the limit by</dt>
              <dd>
                <Money value={res.over_reserved} code={code} testId="paper-capital-over" />
              </dd>
            </div>
          ) : res.left_to_reserve !== null ? (
            <div className="kbot-paper-capital__figure">
              <dt>Left to reserve</dt>
              <dd>
                <Money value={res.left_to_reserve} code={code} testId="paper-capital-left" />
              </dd>
            </div>
          ) : null}
        </dl>
      )}
      {res.check === "mismatch" && res.reserved !== null ? (
        <p className="kbot-paper-capital__callout" role="status" data-testid="paper-capital-check-mismatch">
          The runs listed here reserve {formatMoney(res.listed, code)}, but the arm-time check counts{" "}
          {formatMoney(res.reserved, code)}. It counts an entry that is not listed.
        </p>
      ) : null}
      {res.quotes.length > 1 ? (
        <p className="kbot-paper-capital__text" data-testid="paper-capital-mixed-quotes">
          The arm-time check adds {res.quotes.join(" and ")} together as plain numbers.
        </p>
      ) : null}
    </div>
  );
}

function freeCashLine(wallet: PaperCapitalWallet): JSX.Element {
  if (wallet.state === "no_wallet") {
    return <>No paper wallet yet. The first tick creates it.</>;
  }
  if (wallet.state === "unreadable") {
    return <>This paper wallet can't be read.</>;
  }
  if (wallet.state === "invalid_balance" || wallet.free_cash === null) {
    return <>This wallet's {wallet.quote} balance isn't a usable amount.</>;
  }
  return <Money value={wallet.free_cash} code={wallet.quote} testId="paper-capital-free" />;
}

function ShortfallLine({ wallet }: { wallet: PaperCapitalWallet }): JSX.Element {
  if (wallet.shortfall === null) {
    return (
      <p className="kbot-paper-capital__text" data-testid="paper-capital-shortfall-unknown">
        Shortfall not known until the wallet can be read.
      </p>
    );
  }
  if (!/[1-9]/.test(wallet.shortfall)) {
    return (
      <p className="kbot-paper-capital__text" data-testid="paper-capital-covered">
        Free cash covers what these runs reserved.
      </p>
    );
  }
  return (
    <p className="kbot-paper-capital__callout" role="status" data-testid="paper-capital-short">
      Short by <Money value={wallet.shortfall} code={wallet.quote} testId="paper-capital-shortfall" />: these runs
      reserved more than this wallet's free cash, so later runs get less or skip the buy.
      {wallet.state === "no_quote" ? ` This wallet holds no ${wallet.quote}.` : null}
    </p>
  );
}

function RunLine({ arm }: { arm: PaperCapitalArm }): JSX.Element {
  return (
    <li value={arm.venue_order} className="kbot-paper-capital__run" data-testid="paper-capital-run">
      <span className="kbot-paper-capital__pack">{arm.pack_id}</span>{" "}
      <span className="kbot-paper-capital__pair">{arm.pair}</span>{" "}
      {arm.commitment !== null && arm.starting_cash !== null ? (
        <span className="kbot-paper-capital__reserve">
          reserves <Money value={arm.commitment} code={arm.quote} /> ({arm.cap_pct}% of{" "}
          <Money value={arm.starting_cash} code={arm.quote} />)
        </span>
      ) : (
        <span className="kbot-paper-capital__reserve">reserves nothing: no starting cash recorded</span>
      )}
    </li>
  );
}

function Wallet({ wallet, arms }: { wallet: PaperCapitalWallet; arms: PaperCapitalArm[] }): JSX.Element {
  const runs = wallet.positions
    .map((position) => arms.find((arm) => arm.position === position))
    .filter((arm): arm is PaperCapitalArm => arm !== undefined);
  return (
    <div className="kbot-paper-capital__wallet" data-testid="paper-capital-wallet">
      <h4 className="kbot-paper-capital__wallet-title">
        {venueName(wallet.venue)} paper wallet, {wallet.quote}
      </h4>
      <dl className="kbot-paper-capital__figures">
        <div className="kbot-paper-capital__figure">
          <dt>Free cash</dt>
          <dd>{freeCashLine(wallet)}</dd>
        </div>
        <div className="kbot-paper-capital__figure">
          <dt>Reserved by its runs</dt>
          <dd>
            <Money value={wallet.committed} code={wallet.quote} testId="paper-capital-committed" />
          </dd>
        </div>
      </dl>
      <ShortfallLine wallet={wallet} />
      <ol className="kbot-paper-capital__order" aria-label={`${venueName(wallet.venue)} runs, in the order they size`}>
        {runs.map((arm) => (
          <RunLine key={arm.position} arm={arm} />
        ))}
      </ol>
    </div>
  );
}

function Skipped({ capital }: { capital: PaperCapital }): JSX.Element | null {
  if (capital.skipped.length === 0) return null;
  const count = capital.skipped.length;
  return (
    <div className="kbot-paper-capital__callout" role="status" data-testid="paper-capital-skipped">
      <p className="kbot-paper-capital__text">
        Not counted: {count === 1 ? "1 entry" : `${count} entries`} in the run config.
      </p>
      <ul className="kbot-paper-capital__skipped">
        {capital.skipped.map((item, index) => {
          const why = Object.hasOwn(SKIPPED_BECAUSE, item.reason)
            ? SKIPPED_BECAUSE[item.reason]
            : "it can't be counted";
          return (
            <li key={`${item.reason}-${index}`}>
              {item.pack_id !== null ? `${item.pack_id}: ${why}.` : `${why[0].toUpperCase()}${why.slice(1)}.`}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** Raw codes, for a bug report, under a closed Details. */
function Codes({ capital }: { capital: PaperCapital }): JSX.Element {
  const lines = [
    `config: ${capital.config}`,
    `check: ${capital.reservations.check}`,
    ...capital.wallets.map((w) => `wallet ${w.venue} ${w.quote}: ${w.state}`),
    ...capital.skipped.map((s) => `skipped ${s.pack_id ?? "-"}: ${s.reason}`),
  ];
  return (
    <details className="kbot-paper-capital__details" data-testid="paper-capital-details">
      <summary className="kbot-paper-capital__details-toggle">Details</summary>
      <pre className="kbot-paper-capital__codes">{lines.join("\n")}</pre>
    </details>
  );
}

function CapitalBody({ client, refreshKey }: { client: CapitalCommitmentsClient; refreshKey: number }): JSX.Element {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const open = useDisclosureOpen(rootRef);
  const [capital, setCapital] = useState<PaperCapital | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const requestRef = useRef(0);

  const load = useCallback(async (): Promise<void> => {
    const requestId = ++requestRef.current;
    setLoading(true);
    setFailed(false);
    try {
      const next = await client.getCapital();
      if (requestId === requestRef.current) setCapital(next);
    } catch {
      if (requestId === requestRef.current) setFailed(true);
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }, [client]);

  // Read on opening, and again when a run changes while it is open. Closed, it reads nothing.
  useEffect(() => {
    if (open) void load();
  }, [open, refreshKey, load]);

  const unreadable = capital !== null && capital.config === "unreadable";
  const empty =
    capital !== null && !unreadable && capital.arms.length === 0 && capital.skipped.length === 0;

  return (
    <div className="kbot-paper-capital" ref={rootRef} data-testid="paper-capital">
      <div className="kbot-paper-capital__head">
        <span className="kbot-paper-capital__badge">Paper</span>
        <button
          type="button"
          className="kbot-paper-capital__button"
          data-testid="paper-capital-refresh"
          disabled={loading}
          aria-busy={loading || undefined}
          onClick={() => {
            void load();
          }}
        >
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      <ul className="kbot-paper-capital__notes" data-testid="paper-capital-notes">
        <li>{NOTE_SCOPE}</li>
        <li>{NOTE_RESERVATION}</li>
        <li>{NOTE_ORDER}</li>
      </ul>
      {capital === null && loading ? (
        <p className="kbot-paper-capital__text" data-testid="paper-capital-loading">
          {LOADING_TEXT}
        </p>
      ) : null}
      {failed ? (
        <div className="kbot-paper-capital__callout" role="alert" data-testid="paper-capital-error">
          <p className="kbot-paper-capital__text">{ERROR_TEXT}</p>
          <button
            type="button"
            className="kbot-paper-capital__button"
            data-testid="paper-capital-retry"
            onClick={() => {
              void load();
            }}
          >
            Retry
          </button>
        </div>
      ) : null}
      {unreadable ? (
        <p className="kbot-paper-capital__callout" role="status" data-testid="paper-capital-config-unreadable">
          {CONFIG_UNREADABLE_TEXT}
        </p>
      ) : null}
      {empty ? (
        <p className="kbot-paper-capital__text" data-testid="paper-capital-empty">
          {EMPTY_TEXT}
        </p>
      ) : null}
      {capital !== null && !unreadable && !empty ? (
        <>
          <Reservations capital={capital} />
          {capital.wallets.length > 0 ? (
            <div className="kbot-paper-capital__section" data-testid="paper-capital-wallets">
              <h3 className="kbot-paper-capital__heading">{WALLETS_TITLE}</h3>
              <p className="kbot-paper-capital__text">{WALLETS_RULE}</p>
              {capital.wallets.map((wallet) => (
                <Wallet key={`${wallet.venue}-${wallet.quote}`} wallet={wallet} arms={capital.arms} />
              ))}
            </div>
          ) : null}
          <Skipped capital={capital} />
        </>
      ) : null}
      {capital !== null ? <Codes capital={capital} /> : null}
    </div>
  );
}

export type CapitalCommitmentsPanelProps = {
  /** Defaults to the HTTP client for ``GET /api/v1/paper/capital``. */
  client?: CapitalCommitmentsClient;
  /** Incrementing this re-reads once while the section is open (a run changed). */
  refreshKey?: number;
};

export function CapitalCommitmentsPanel({ client, refreshKey = 0 }: CapitalCommitmentsPanelProps): JSX.Element {
  const [fallback] = useState(createCapitalCommitmentsHttpClient);
  return (
    <DisclosureSection
      title={TITLE}
      summary={SUMMARY}
      badge="Advanced"
      badgeTone="advanced"
      defaultOpen={false}
      storageKey="krellbot.disclosure.paper.capital"
      data-testid="paper-capital-disclosure"
    >
      <CapitalBody client={client ?? fallback} refreshKey={refreshKey} />
    </DisclosureSection>
  );
}
