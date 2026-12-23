import { useCallback, useEffect, useRef, useState, type JSX, type RefObject } from "react";
import "./AssetExposurePanel.signal.css";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import {
  exactTitle,
  formatMoney,
  formatPercent,
  formatPrice,
  formatQuantity,
} from "../../components/format/decimalFormat";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";

/**
 * Account-wide exposure by asset (M30.9, KRELL-SIGNAL-20261010), beside
 * Portfolio history under Advanced. For each venue and coin: what the armed
 * paper runs own (the M30.1 ledger's own quantity, never clamped), valued at
 * the last paper fill price on the pair, and its share of the venue's paper
 * wallet value in the same currency. Labelled "paper, last fill mark".
 *
 * Amounts in different currencies are never added: a coin priced in USD and
 * in USDT is two rows. A value or share that isn't known reads "not known",
 * never 0. A row whose figures the ledger can't confirm says so in plain
 * words and is never shown as exact; raw codes stay under a closed Details.
 * It sets no limits and reads nothing while its section is closed. Amounts
 * round on screen only (`decimalFormat`); times read in local time
 * (`timeFormat`), with the exact stamp in the markup.
 *
 * It sits on Run, so its words never say "P&L" or "equity" without "not
 * live P&L" (J10.1): the wallet's value is "paper wallet value".
 */

// ---- wire shape --------------------------------------------------------------

export type ExposureMark = {
  pair: string;
  source: string;
  price: string;
  /** Null when the fill carries no usable time: the row stays, its time reads unknown. */
  ts_ms: number | null;
  side: string;
};

export type ExposureRun = {
  pack_id: string;
  pair: string;
  owned_qty: string;
  wallet_qty: string | null;
  shortfall: string | null;
  reasons: string[];
};

export type ExposureAsset = {
  venue: string;
  asset: string;
  quote: string;
  pairs: string[];
  owned_qty: string;
  marks: ExposureMark[];
  value: string | null;
  value_reason: string | null;
  share: string | null;
  share_reason: string | null;
  figures: "exact" | "not_exact";
  reasons: string[];
  wallet_qty: string | null;
  held_by_all_runs: string | null;
  runs: ExposureRun[];
};

export type ExposureWallet = {
  venue: string;
  quote: string;
  /** The paper wallet's value in `quote`, replayed from its fills as Portfolio history does. */
  equity: string | null;
  equity_ts_ms: number | null;
  equity_reason: string | null;
  reasons: string[];
};

export type AssetExposure = {
  label: string;
  wallets: ExposureWallet[];
  assets: ExposureAsset[];
  /** Rows the server sent that couldn't be read, and so aren't shown. */
  unreadable: number;
};

export type AssetExposureClient = {
  getExposure(): Promise<AssetExposure>;
};

const DECIMAL = /^-?\d+(?:\.\d+)?$/;

function decimalOrNull(value: unknown): string | null | undefined {
  if (value === null) return null;
  return typeof value === "string" && DECIMAL.test(value) ? value : undefined;
}

function text(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

function textOrNull(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function codes(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string" && v !== "") : [];
}

function stamp(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;
}

function adaptMark(raw: unknown): ExposureMark | null {
  if (raw === null || typeof raw !== "object") return null;
  const row = raw as Record<string, unknown>;
  const pair = text(row.pair);
  const price = decimalOrNull(row.price);
  if (pair === null || typeof price !== "string") return null;
  return { pair, source: text(row.source) ?? "", price, ts_ms: stamp(row.ts_ms), side: text(row.side) ?? "" };
}

function adaptRun(raw: unknown): ExposureRun | null {
  if (raw === null || typeof raw !== "object") return null;
  const row = raw as Record<string, unknown>;
  const pack = text(row.pack_id);
  const pair = text(row.pair);
  const owned = decimalOrNull(row.owned_qty);
  const wallet = decimalOrNull(row.wallet_qty);
  const shortfall = decimalOrNull(row.shortfall);
  if (pack === null || pair === null || typeof owned !== "string" || wallet === undefined || shortfall === undefined) {
    return null;
  }
  return { pack_id: pack, pair, owned_qty: owned, wallet_qty: wallet, shortfall, reasons: codes(row.reasons) };
}

function adaptAsset(raw: unknown): ExposureAsset | null {
  if (raw === null || typeof raw !== "object") return null;
  const row = raw as Record<string, unknown>;
  const venue = text(row.venue);
  const asset = text(row.asset);
  const quote = textOrNull(row.quote);
  const owned = decimalOrNull(row.owned_qty);
  const value = decimalOrNull(row.value);
  const share = decimalOrNull(row.share);
  const wallet = decimalOrNull(row.wallet_qty);
  const held = decimalOrNull(row.held_by_all_runs);
  if (
    venue === null ||
    asset === null ||
    quote === null ||
    typeof owned !== "string" ||
    value === undefined ||
    share === undefined ||
    wallet === undefined ||
    held === undefined ||
    (row.figures !== "exact" && row.figures !== "not_exact")
  ) {
    return null;
  }
  const marks = (Array.isArray(row.marks) ? row.marks : []).map(adaptMark);
  const runs = (Array.isArray(row.runs) ? row.runs : []).map(adaptRun);
  if (marks.includes(null) || runs.includes(null)) return null;
  const reasons = codes(row.reasons);
  return {
    venue,
    asset,
    quote,
    pairs: codes(row.pairs),
    owned_qty: owned,
    marks: marks as ExposureMark[],
    value,
    value_reason: text(row.value_reason),
    share,
    share_reason: text(row.share_reason),
    // A row the server didn't call exact, or that names a reason, is never shown as exact.
    figures: row.figures === "exact" && reasons.length === 0 ? "exact" : "not_exact",
    reasons,
    wallet_qty: wallet,
    held_by_all_runs: held,
    runs: runs as ExposureRun[],
  };
}

function adaptWallet(raw: unknown): ExposureWallet | null {
  if (raw === null || typeof raw !== "object") return null;
  const row = raw as Record<string, unknown>;
  const venue = text(row.venue);
  const quote = textOrNull(row.quote);
  const equity = decimalOrNull(row.equity);
  if (venue === null || quote === null || equity === undefined) return null;
  return {
    venue,
    quote,
    equity,
    equity_ts_ms: stamp(row.equity_ts_ms),
    equity_reason: text(row.equity_reason),
    reasons: codes(row.reasons),
  };
}

/** Keep only what the panel shows, each field checked. A malformed row is dropped, never guessed. */
export function adaptAssetExposure(raw: Record<string, unknown>): AssetExposure {
  if (!Array.isArray(raw.assets) || !Array.isArray(raw.wallets)) {
    throw new Error("paper exposure body malformed");
  }
  const assets = raw.assets.map(adaptAsset).filter((a): a is ExposureAsset => a !== null);
  return {
    label: text(raw.label) ?? LABEL,
    wallets: raw.wallets.map(adaptWallet).filter((w): w is ExposureWallet => w !== null),
    assets,
    unreadable: raw.assets.length - assets.length,
  };
}

/** ``GET /api/v1/portfolio/exposure``: the same authenticated GET as the other paper reads. Read-only. */
async function getAssetExposure(): Promise<AssetExposure> {
  const response = await fetch("/api/v1/portfolio/exposure", {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    throw new Error(`paper exposure refused: ${response.status}`);
  }
  return adaptAssetExposure((await response.json()) as Record<string, unknown>);
}

export function createAssetExposureHttpClient(): AssetExposureClient {
  return { getExposure: getAssetExposure };
}

// ---- words -------------------------------------------------------------------

const TITLE = "Exposure by asset";
const SUMMARY = "What armed paper runs hold, per venue and coin, at the last paper fill price.";
const LABEL = "paper, last fill mark";
const NOTE_PAPER =
  "Simulated paper fills, not live P&L. Each coin is valued at the last paper fill price on its pair, which may be old.";
const NOTE_SHARE =
  "Share is of the venue's paper wallet value in the same currency: its cash plus each coin at its last paper fill price, replayed from the wallet's fills (derived).";
const NOTE_OWN =
  "Only armed runs' own coins count. Coins from fills no run made, and coins a stopped run left in the wallet, are in the wallet's value but not in these rows.";
const LOADING_TEXT = "Reading paper exposure…";
const ERROR_TEXT = "Could not read paper exposure. Check the workstation is running.";
const EMPTY_TEXT = "No paper runs armed, so nothing is held.";

/** How many rows couldn't be read: never "nothing is held" when the server sent rows. */
function unreadableText(count: number): string {
  return count === 1
    ? "1 row couldn't be read, so it isn't shown."
    : `${count} rows couldn't be read, so they aren't shown.`;
}

/** Why the wallet's value may be off, in plain words. */
const WALLET_REASON_WORDS: Readonly<Record<string, string>> = {
  wallet_differs_from_fills: "the paper wallet holds coins its fills don't explain",
  fills_skipped: "some fill records in the paper wallet can't be read",
};
const WALLET_REASON_UNKNOWN = "Krellbot can't confirm it";

/** Why a row's value isn't known, in plain words. */
function valueUnknown(row: ExposureAsset, missing: string[]): string {
  switch (row.value_reason) {
    case "holding_unknown":
      return "Not known: a run's holding isn't certain.";
    case "owned_exceeds_wallet":
      return "Not known: the runs' fills hold more of this coin than the paper wallet does.";
    case "wallet_unreadable":
      return "Not known: the paper wallet can't be read.";
    case "balance_unreadable":
      return "Not known: the paper wallet's balance of this coin can't be read.";
    case "no_fill":
      return `Not known: no paper fill on ${(missing.length > 0 ? missing : row.pairs).join(" or ")} yet.`;
    default:
      return "Not known.";
  }
}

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
  binanceus: "Binance.US",
  phemex: "Phemex",
  bingx: "BingX",
  coinex: "CoinEx",
  bitmart: "BitMart",
  weex: "WEEX",
};

/** Why a row's figures may be off, in plain words. */
const REASON_WORDS: Readonly<Record<string, string>> = {
  owned_exceeds_wallet:
    "The runs' own fills hold more of this coin than the paper wallet does. The fills' figure is shown, never cut down to the wallet's.",
  unlinked_sale: "A sale on this market isn't linked to any run, so it may be a run's own and is left out here.",
  order_records_unreadable: "The order records can't be read, so sales may not be linked to their runs.",
  journal_ambiguous: "Some journal records can't be tied to one run, so a run's holding isn't certain.",
  journal_differs: "A run's fills and its journal disagree on how much it holds.",
  quantity_unchecked: "A run's holding can't be checked against its journal.",
  wallet_unchecked: "A run's holding can't be checked against the paper wallet.",
  no_wallet: "The journal records a holding, but this venue has no paper wallet yet.",
  fills_skipped: "Some fill records in the paper wallet can't be read.",
  fill_linked_to_two_runs: "A fill is linked to two runs, so neither counts it.",
  wallet_unreadable: "The paper wallet can't be read.",
  balance_unreadable: "The paper wallet's balance of this coin can't be read.",
  wallet_differs_from_fills:
    "The paper wallet holds coins its fills don't explain, so its value, and each share of it, may be off.",
};
const REASON_UNKNOWN = "Krellbot can't confirm these figures.";

/** Why a wallet's value isn't known, in plain words. */
function walletValueUnknown(reason: string | null, quote: string): string {
  switch (reason) {
    case "no_fills":
      return `not known until this wallet has a ${quote} fill`;
    case "deposit_unknown":
      return `not known: the ${quote} cash this paper wallet started with can't be read back from it`;
    case "wallet_unreadable":
      return "not known: the paper wallet can't be read";
    default:
      return `not known: this wallet's ${quote} value can't be worked out`;
  }
}

/** Why a row's share isn't known, in plain words. */
function shareUnknown(reason: string | null, quote: string): string {
  switch (reason) {
    case "value_unknown":
      return "Not known without a value.";
    case "wallet_value_not_positive":
      return `Not known: this wallet's ${quote} value is zero or less.`;
    case "share_out_of_range":
      return "Not known: it is too large to show.";
    default: {
      const why = walletValueUnknown(reason, quote);
      return `${why[0].toUpperCase()}${why.slice(1)}.`;
    }
  }
}

function venueName(venue: string): string {
  return Object.hasOwn(VENUE_NAMES, venue) ? VENUE_NAMES[venue] : venue;
}

/** A Decimal ratio as a percent with two places, shifted on the digits ("0.1439…" → "14.40%"). */
export function sharePercent(share: string): string {
  const shown = formatPercent(`${share}e2`);
  if (shown === null) return share;
  return shown === "0.00%" && /[1-9]/.test(share) ? "under 0.01%" : shown;
}

// ---- pieces --------------------------------------------------------------------

function Money({ value, code, testId }: { value: string; code: string; testId?: string }): JSX.Element {
  const shown = formatMoney(value, code) ?? value;
  return (
    <span className="kbot-asset-exposure__amount" title={exactTitle(value, code, shown)} data-testid={testId}>
      {shown}
    </span>
  );
}

function Quantity({ value, asset, testId }: { value: string; asset: string; testId?: string }): JSX.Element {
  const shown = formatQuantity(value, asset) ?? value;
  return (
    <span className="kbot-asset-exposure__amount" title={exactTitle(value, asset, shown)} data-testid={testId}>
      {shown}
    </span>
  );
}

function LocalTime({ ms, testId }: { ms: number | null; testId?: string }): JSX.Element {
  if (ms === null) {
    return <span data-testid={testId}>an unknown time</span>;
  }
  const at = plainTime(ms);
  return (
    <time dateTime={at.iso ?? undefined} title={at.iso ?? undefined} data-testid={testId}>
      {at.text}
    </time>
  );
}

/** True while this element's Advanced section is open (or when it sits in none). */
export function useDisclosureOpen(ref: RefObject<HTMLElement | null>): boolean {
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

function WalletLine({ wallet }: { wallet: ExposureWallet }): JSX.Element {
  const exact = wallet.reasons.length === 0;
  const why = wallet.reasons.map((r) => (Object.hasOwn(WALLET_REASON_WORDS, r) ? WALLET_REASON_WORDS[r] : WALLET_REASON_UNKNOWN));
  return (
    <p className="kbot-asset-exposure__text" data-testid="asset-exposure-wallet" data-exact={exact ? "1" : "0"}>
      Paper wallet value in {wallet.quote} (derived)
      {exact ? null : (
        <span className="kbot-asset-exposure__tag" data-testid="asset-exposure-wallet-not-exact">
          {" "}
          not exact
        </span>
      )}
      :{" "}
      {wallet.equity !== null ? (
        <>
          <Money value={wallet.equity} code={wallet.quote} testId="asset-exposure-wallet-value" />
          {wallet.equity_ts_ms !== null ? (
            <>
              , after the last paper fill at <LocalTime ms={wallet.equity_ts_ms} />
            </>
          ) : null}
          .
        </>
      ) : (
        <span data-testid="asset-exposure-wallet-unknown">{walletValueUnknown(wallet.equity_reason, wallet.quote)}.</span>
      )}
      {exact || wallet.equity === null ? null : (
        <span className="kbot-asset-exposure__caution" data-testid="asset-exposure-wallet-may-be-off">
          {" "}
          It may be off: {[...new Set(why)].join("; ")}.
        </span>
      )}
    </p>
  );
}

function NotExact({ row }: { row: ExposureAsset }): JSX.Element {
  const lines: string[] = [];
  if (row.reasons.includes("owned_exceeds_wallet")) {
    for (const run of row.runs) {
      if (run.reasons.includes("owned_exceeds_wallet") && run.wallet_qty !== null) {
        lines.push(
          `${run.pack_id}'s own fills hold ${formatQuantity(run.owned_qty, row.asset) ?? run.owned_qty}, but the paper wallet holds ${formatQuantity(run.wallet_qty, row.asset) ?? run.wallet_qty}.`,
        );
      }
    }
    if (lines.length === 0 && row.held_by_all_runs !== null && row.wallet_qty !== null) {
      lines.push(
        `The runs' fills hold ${formatQuantity(row.held_by_all_runs, row.asset) ?? row.held_by_all_runs} in all, but the paper wallet holds ${formatQuantity(row.wallet_qty, row.asset) ?? row.wallet_qty}.`,
      );
    }
  }
  for (const reason of row.reasons) {
    const words = Object.hasOwn(REASON_WORDS, reason) ? REASON_WORDS[reason] : REASON_UNKNOWN;
    if (!lines.includes(words)) lines.push(words);
  }
  return (
    <div className="kbot-asset-exposure__callout" data-testid="asset-exposure-not-exact">
      <p className="kbot-asset-exposure__text">Not exact: these figures may be off.</p>
      <ul className="kbot-asset-exposure__reasons">
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}

function AssetRow({ row }: { row: ExposureAsset }): JSX.Element {
  const noMark = row.pairs.filter((pair) => !row.marks.some((mark) => mark.pair === pair));
  const exact = row.figures === "exact";
  return (
    <li className="kbot-asset-exposure__row" data-testid="asset-exposure-row" data-exact={exact ? "1" : "0"}>
      <h4 className="kbot-asset-exposure__row-title">
        {row.asset} in {row.quote || "an unnamed currency"}
        {exact ? null : (
          <span className="kbot-asset-exposure__tag" data-testid="asset-exposure-not-exact-tag">
            {" "}
            not exact
          </span>
        )}
      </h4>
      <dl className="kbot-asset-exposure__figures">
        <div className="kbot-asset-exposure__figure">
          <dt>Held by armed runs</dt>
          <dd>
            <Quantity value={row.owned_qty} asset={row.asset} testId="asset-exposure-owned" />
          </dd>
        </div>
        <div className="kbot-asset-exposure__figure">
          <dt>Last paper fill price</dt>
          <dd data-testid="asset-exposure-mark">
            {row.marks.length === 0
              ? "None yet"
              : row.marks.map((mark, index) => (
                  <span key={mark.pair} className="kbot-asset-exposure__mark">
                    {index > 0 ? "; " : null}
                    <span className="kbot-asset-exposure__amount">{formatPrice(mark.price, row.quote) ?? mark.price}</span>{" "}
                    on {mark.pair} at <LocalTime ms={mark.ts_ms} testId="asset-exposure-mark-time" />
                  </span>
                ))}
          </dd>
        </div>
        <div className="kbot-asset-exposure__figure">
          <dt>Value</dt>
          <dd data-testid="asset-exposure-value">
            {row.value !== null ? (
              <Money value={row.value} code={row.quote} />
            ) : (
              valueUnknown(row, noMark)
            )}
          </dd>
        </div>
        <div className="kbot-asset-exposure__figure">
          <dt>Share of paper wallet value</dt>
          <dd data-testid="asset-exposure-share">
            {row.share !== null ? (
              <span className="kbot-asset-exposure__amount" title={row.share}>
                {sharePercent(row.share)}
              </span>
            ) : (
              shareUnknown(row.share_reason, row.quote)
            )}
          </dd>
        </div>
        {row.wallet_qty !== null ? (
          <div className="kbot-asset-exposure__figure">
            <dt>In the paper wallet</dt>
            <dd>
              <Quantity value={row.wallet_qty} asset={row.asset} testId="asset-exposure-wallet-qty" />
            </dd>
          </div>
        ) : null}
      </dl>
      {row.runs.length > 1 ? (
        <p className="kbot-asset-exposure__text" data-testid="asset-exposure-runs">
          From{" "}
          {row.runs
            .map((run) => `${run.pack_id} (${formatQuantity(run.owned_qty, row.asset) ?? run.owned_qty})`)
            .join(", ")}
          .
        </p>
      ) : row.runs.length === 1 ? (
        <p className="kbot-asset-exposure__text" data-testid="asset-exposure-runs">
          From {row.runs[0].pack_id}.
        </p>
      ) : null}
      {exact ? null : <NotExact row={row} />}
    </li>
  );
}

function Venue({ venue, exposure }: { venue: string; exposure: AssetExposure }): JSX.Element {
  const rows = exposure.assets.filter((row) => row.venue === venue);
  const wallets = exposure.wallets.filter((wallet) => wallet.venue === venue);
  const quotesByAsset = new Map<string, string[]>();
  for (const row of rows) {
    quotesByAsset.set(row.asset, [...(quotesByAsset.get(row.asset) ?? []), row.quote]);
  }
  const split = [...quotesByAsset.entries()].filter(([, quotes]) => quotes.length > 1);
  return (
    <div className="kbot-asset-exposure__venue" data-testid="asset-exposure-venue">
      <h3 className="kbot-asset-exposure__venue-title">{venueName(venue)} paper wallet</h3>
      {wallets.map((wallet) => (
        <WalletLine key={wallet.quote} wallet={wallet} />
      ))}
      {split.map(([asset, quotes]) => (
        <p key={asset} className="kbot-asset-exposure__text" data-testid="asset-exposure-split">
          {asset} is priced in {quotes.join(" and ")} here, so it has a row for each. Amounts in different
          currencies are never added.
        </p>
      ))}
      <ul className="kbot-asset-exposure__rows" aria-label={`${venueName(venue)} coins held by armed paper runs`}>
        {rows.map((row) => (
          <AssetRow key={`${row.asset}-${row.quote}`} row={row} />
        ))}
      </ul>
    </div>
  );
}

/** Raw codes, for a bug report, under a closed Details. */
function Codes({ exposure }: { exposure: AssetExposure }): JSX.Element {
  const lines = [
    ...(exposure.unreadable > 0 ? [`unreadable rows: ${exposure.unreadable}`] : []),
    ...exposure.wallets.map(
      (w) => `wallet ${w.venue} ${w.quote}: ${w.equity_reason ?? "known"}${w.reasons.length ? ` [${w.reasons.join(", ")}]` : ""}`,
    ),
    ...exposure.assets.map(
      (a) =>
        `asset ${a.venue} ${a.asset}/${a.quote}: ${a.figures}` +
        (a.reasons.length ? ` [${a.reasons.join(", ")}]` : "") +
        (a.value_reason ? ` value ${a.value_reason}` : "") +
        (a.share_reason ? ` share ${a.share_reason}` : ""),
    ),
  ];
  return (
    <details className="kbot-asset-exposure__details" data-testid="asset-exposure-details">
      <summary className="kbot-asset-exposure__details-toggle">Details</summary>
      <pre className="kbot-asset-exposure__codes" data-testid="asset-exposure-codes">
        {lines.join("\n")}
      </pre>
    </details>
  );
}

function ExposureBody({ client, refreshKey }: { client: AssetExposureClient; refreshKey: number }): JSX.Element {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const open = useDisclosureOpen(rootRef);
  const [exposure, setExposure] = useState<AssetExposure | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const requestRef = useRef(0);

  // One read. The last answer stays on screen meanwhile; a late answer for a superseded read is dropped.
  const load = useCallback(async (): Promise<void> => {
    const requestId = ++requestRef.current;
    setLoading(true);
    setFailed(false);
    try {
      const next = await client.getExposure();
      if (requestId === requestRef.current) setExposure(next);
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

  const venues = exposure === null ? [] : [...new Set(exposure.assets.map((row) => row.venue))];

  return (
    <div className="kbot-asset-exposure" ref={rootRef} data-testid="asset-exposure">
      <p>Historical fill replay. For current observed prices, open Paper exposure by capital pool.</p>
      <div className="kbot-asset-exposure__head">
        <span className="kbot-asset-exposure__label" data-testid="asset-exposure-label">
          {LABEL}
        </span>
        <button
          type="button"
          className="kbot-asset-exposure__button"
          data-testid="asset-exposure-refresh"
          disabled={loading}
          aria-busy={loading || undefined}
          onClick={() => {
            void load();
          }}
        >
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      <ul className="kbot-asset-exposure__notes" data-testid="asset-exposure-notes">
        <li>{NOTE_PAPER}</li>
        <li>{NOTE_SHARE}</li>
        <li>{NOTE_OWN}</li>
      </ul>
      {exposure === null && loading ? (
        <p className="kbot-asset-exposure__text" data-testid="asset-exposure-loading">
          {LOADING_TEXT}
        </p>
      ) : null}
      {failed ? (
        <div className="kbot-asset-exposure__callout" role="alert" data-testid="asset-exposure-error">
          <p className="kbot-asset-exposure__text">{ERROR_TEXT}</p>
          {exposure !== null ? (
            <p className="kbot-asset-exposure__text" data-testid="asset-exposure-stale">
              The figures below are from the last read.
            </p>
          ) : null}
        </div>
      ) : null}
      {exposure !== null && exposure.assets.length === 0 && exposure.unreadable === 0 ? (
        <p className="kbot-asset-exposure__text" data-testid="asset-exposure-empty">
          {EMPTY_TEXT}
        </p>
      ) : null}
      {exposure !== null && exposure.unreadable > 0 ? (
        <p className="kbot-asset-exposure__callout" data-testid="asset-exposure-unreadable">
          {unreadableText(exposure.unreadable)}
        </p>
      ) : null}
      {exposure !== null
        ? venues.map((venue) => <Venue key={venue} venue={venue} exposure={exposure} />)
        : null}
      {exposure !== null && (exposure.assets.length > 0 || exposure.unreadable > 0) ? (
        <Codes exposure={exposure} />
      ) : null}
    </div>
  );
}

export type AssetExposurePanelProps = {
  /** Defaults to the HTTP client for ``GET /api/v1/portfolio/exposure``. */
  client?: AssetExposureClient;
  /** Incrementing this re-reads once while the section is open (a run changed). */
  refreshKey?: number;
};

export function AssetExposurePanel({ client, refreshKey = 0 }: AssetExposurePanelProps): JSX.Element {
  const [fallback] = useState(createAssetExposureHttpClient);
  return (
    <DisclosureSection
      title={TITLE}
      summary={SUMMARY}
      badge="Advanced"
      badgeTone="advanced"
      defaultOpen={false}
      storageKey="krellbot.disclosure.paper.exposure"
      data-testid="asset-exposure-disclosure"
    >
      <ExposureBody client={client ?? fallback} refreshKey={refreshKey} />
    </DisclosureSection>
  );
}
