import { useCallback, useEffect, useRef, useState, type JSX, type RefObject } from "react";
import "./AccountsPanel.signal.css";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { exactTitle, formatMoney } from "../../components/format/decimalFormat";
import { formatPair, formatVenueName } from "../../components/format/marketName";
import { plainTimeFromSeconds } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";

/**
 * Accounts (M32.8, KRELL-SIGNAL-20261010), in the portfolio area of Run under
 * Advanced, after Exposure by asset. Each venue has one account today, so
 * there is one row per venue the engine lists (`GET /api/v1/accounts`, built
 * from the engine's one venue list), in its order. A row says:
 *
 * - whether a key is stored, yes or no in plain words, never anything of the
 *   key;
 * - the paper wallet's free cash, rounded on screen (`decimalFormat`) with
 *   the exact amount in its title. Live balances are never shown: reading
 *   them needs a signed request to the exchange;
 * - each run armed there, paper or live: a run the engine can't name as
 *   either reads "mode not known", never paper;
 * - the last market check in local time (`timeFormat`), overdue when the
 *   engine's scheduler check says so.
 *
 * A failed read is an alert, never "no accounts"; a malformed row is dropped
 * and counted, never guessed. It reads nothing while its section is closed.
 * It sits on Run, so its words never say "P&L" or "equity" (J10.1).
 */

// ---- wire shape --------------------------------------------------------------

export type KeyState = "stored" | "none" | "incomplete" | "unknown" | "not_checked";
export type WalletState = "ok" | "none_yet" | "unreadable" | "not_offered";
export type RunMode = "paper" | "live" | "unknown";
export type TickState = "ok" | "stale" | "no_tick_yet" | "unknown" | "not_armed";

export type AccountCash = {
  asset: string;
  /** Exact decimal text; null when the stored balance is not an amount. */
  free: string | null;
};

export type AccountRun = { pack_id: string; pair: string; mode: RunMode };

export type Account = {
  venue: string;
  key: KeyState;
  wallet: WalletState;
  cash: AccountCash[];
  runs: AccountRun[];
  tick: TickState;
  /** The last market check in epoch seconds, for `ok` and `stale`. */
  tickTs: number | null;
};

export type UnlistedRun = AccountRun & { venue: string };

export type AccountsOverview = {
  accounts: Account[];
  /** Runs armed on a venue the engine doesn't list. */
  unlisted: UnlistedRun[];
  /** Armed entries that couldn't be read, by the engine or here. */
  unreadableRuns: number;
  /** Venue rows the server sent that couldn't be read, and so aren't shown. */
  unreadableRows: number;
};

export type AccountsClient = {
  getAccounts(): Promise<AccountsOverview>;
};

/** A refused read: its HTTP status, and the engine's code when it sent one. */
export class AccountsReadError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, code: string | null) {
    super(`accounts refused: ${status}`);
    this.name = "AccountsReadError";
    this.status = status;
    this.code = code;
  }
}

/** The engine's code for a config.json it can't read. */
const CONFIG_UNREADABLE = "accounts_config_unreadable";
const DECIMAL = /^-?\d+(?:\.\d+)?$/;
const KEY_STORED: Readonly<Record<KeyState, boolean | null>> = {
  stored: true,
  none: false,
  incomplete: false,
  unknown: null,
  not_checked: null,
};
const WALLET_STATES: readonly WalletState[] = ["ok", "none_yet", "unreadable", "not_offered"];
const RUN_MODES: readonly RunMode[] = ["paper", "live", "unknown"];
const TICK_STATES: readonly TickState[] = ["ok", "stale", "no_tick_yet", "unknown", "not_armed"];

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function text(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[]): T | null {
  return typeof value === "string" && (allowed as readonly string[]).includes(value) ? (value as T) : null;
}

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null;
}

/** A key state, only when `stored` agrees with it: never "stored" unless the engine says yes. */
function adaptKey(raw: unknown): KeyState | null {
  const key = record(raw);
  if (key === null || typeof key.state !== "string" || !Object.hasOwn(KEY_STORED, key.state)) return null;
  const state = key.state as KeyState;
  return key.stored === KEY_STORED[state] ? state : null;
}

function adaptCash(raw: unknown): AccountCash | null {
  const cash = record(raw);
  if (cash === null) return null;
  const asset = text(cash.asset);
  // Exact decimal text, or null: a number on the wire is never shown as an amount.
  const free = cash.free === null ? null : typeof cash.free === "string" && DECIMAL.test(cash.free) ? cash.free : undefined;
  return asset === null || free === undefined ? null : { asset, free };
}

function adaptRun(raw: unknown): AccountRun | null {
  const run = record(raw);
  if (run === null) return null;
  const pack = typeof run.pack_id === "string" ? run.pack_id : null;
  const pair = typeof run.pair === "string" ? run.pair : null;
  const mode = oneOf(run.mode, RUN_MODES);
  return pack === null || pair === null || mode === null ? null : { pack_id: pack, pair, mode };
}

function adaptAccount(raw: unknown): Account | null {
  const row = record(raw);
  if (row === null) return null;
  const venue = text(row.venue);
  const key = adaptKey(row.key);
  const wallet = record(row.paper_wallet);
  const armed = record(row.armed);
  const tick = record(row.last_tick);
  if (venue === null || key === null || wallet === null || armed === null || tick === null) return null;
  const walletState = oneOf(wallet.state, WALLET_STATES);
  const tickState = oneOf(tick.state, TICK_STATES);
  if (walletState === null || tickState === null) return null;
  if (!Array.isArray(wallet.cash) || !Array.isArray(armed.runs)) return null;
  const cash = wallet.cash.map(adaptCash);
  const runs = armed.runs.map(adaptRun);
  if (cash.includes(null) || runs.includes(null) || count(armed.count) !== runs.length) return null;
  // A time only with a check that has one.
  const timed = tickState === "ok" || tickState === "stale";
  const ts = count(tick.ts);
  if (timed ? ts === null || ts === 0 : tick.ts !== null) return null;
  return {
    venue,
    key,
    wallet: walletState,
    cash: walletState === "ok" ? (cash as AccountCash[]) : [],
    runs: runs as AccountRun[],
    tick: tickState,
    tickTs: timed ? ts : null,
  };
}

function adaptUnlisted(raw: unknown): UnlistedRun | null {
  const run = adaptRun(raw);
  const venue = text(record(raw)?.venue);
  return run === null || venue === null ? null : { ...run, venue };
}

/** Keep only what the panel shows, each field checked. A malformed row is dropped and counted, never guessed. */
export function adaptAccounts(raw: Record<string, unknown>): AccountsOverview {
  const unreadable = count(raw.unreadable_runs);
  if (!Array.isArray(raw.venues) || !Array.isArray(raw.unlisted_runs) || unreadable === null) {
    throw new Error("accounts body malformed");
  }
  const accounts = raw.venues.map(adaptAccount).filter((a): a is Account => a !== null);
  const unlisted = raw.unlisted_runs.map(adaptUnlisted).filter((r): r is UnlistedRun => r !== null);
  return {
    accounts,
    unlisted,
    unreadableRuns: unreadable + (raw.unlisted_runs.length - unlisted.length),
    unreadableRows: raw.venues.length - accounts.length,
  };
}

/** `GET /api/v1/accounts`: the same authenticated GET as the other paper reads. Read-only. */
async function getAccounts(): Promise<AccountsOverview> {
  const response = await fetch("/api/v1/accounts", {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    let code: string | null = null;
    try {
      code = text(record(await response.json())?.code);
    } catch {
      code = null;
    }
    throw new AccountsReadError(response.status, code);
  }
  return adaptAccounts((await response.json()) as Record<string, unknown>);
}

export function createAccountsHttpClient(): AccountsClient {
  return { getAccounts };
}

// ---- words -------------------------------------------------------------------

const TITLE = "Accounts";
const SUMMARY = "Each venue has one account today. Its key, paper cash, armed runs and last market check.";
const LABEL = "paper cash only";
const NOTE_ONE =
  "One account per venue: one exchange key in your keychain and one paper wallet on this computer.";
const NOTE_LIVE =
  "Live balances aren't shown: reading them needs a signed request to the exchange. Paper cash is simulated.";
const NOTE_KEY = "Key stored says only whether a key is in your keychain, never the key itself.";
const LOADING_TEXT = "Reading accounts…";
const ERROR_TEXT = "Could not read accounts. Check the workstation is running.";
const CONFIG_ERROR_TEXT =
  "Krellbot can't read config.json, the file that lists armed runs, so it can't show accounts.";
const STALE_TEXT = "The rows below are from the last read.";
const EMPTY_TEXT = "Krellbot lists no venues, so there are no accounts to show.";

const KEY_WORDS: Readonly<Record<KeyState, string>> = {
  stored: "Key stored",
  none: "No key stored",
  incomplete: "Part of a key is stored, so it can't be used",
  unknown: "Couldn't check the keychain",
  not_checked: "Not checked: the workstation doesn't add keys for this venue",
};

const WALLET_WORDS: Readonly<Record<Exclude<WalletState, "ok">, string>> = {
  none_yet: "No paper wallet yet. A paper run's first market check makes one.",
  unreadable: "The paper wallet can't be read",
  not_offered: "No paper trading on this venue",
};

const MODE_WORDS: Readonly<Record<RunMode, string>> = {
  paper: "paper",
  live: "live",
  unknown: "mode not known",
};

const TICK_WORDS: Readonly<Record<Exclude<TickState, "ok" | "stale">, string>> = {
  no_tick_yet: "No market check yet",
  unknown: "Couldn't read the market check record",
  not_armed: "None: nothing is armed here",
};

function runWords(run: AccountRun, venue: string): string {
  return `${run.pack_id} on ${formatPair({ venue, pair: run.pair })} (${MODE_WORDS[run.mode]})`;
}

function unlistedWords(run: UnlistedRun): string {
  const pair = formatPair({ venue: run.venue, pair: run.pair });
  return `${run.pack_id} on ${pair} at ${formatVenueName(run.venue)} (${MODE_WORDS[run.mode]})`;
}

/** How many venue rows couldn't be read: never "no accounts" when the server sent rows. */
function unreadableRowsText(n: number): string {
  return n === 1 ? "1 venue couldn't be read, so it isn't shown." : `${n} venues couldn't be read, so they aren't shown.`;
}

function unreadableRunsText(n: number): string {
  return n === 1
    ? "1 armed run in config.json can't be read, so it isn't shown."
    : `${n} armed runs in config.json can't be read, so they aren't shown.`;
}

// ---- pieces --------------------------------------------------------------------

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

function CheckTime({ seconds }: { seconds: number }): JSX.Element {
  const at = plainTimeFromSeconds(seconds);
  return (
    <time dateTime={at.iso ?? undefined} title={at.iso ?? undefined}>
      {at.text}
    </time>
  );
}

function Cash({ account }: { account: Account }): JSX.Element {
  if (account.wallet !== "ok") {
    return <>{WALLET_WORDS[account.wallet]}</>;
  }
  if (account.cash.length === 0) {
    return <>No paper cash recorded</>;
  }
  return (
    <ul className="kbot-accounts__list" aria-label={`${formatVenueName(account.venue)} paper cash`}>
      {account.cash.map((cash) => {
        if (cash.free === null) {
          return <li key={cash.asset}>{`${cash.asset} balance can't be read`}</li>;
        }
        const shown = formatMoney(cash.free, cash.asset) ?? cash.free;
        return (
          <li key={cash.asset}>
            <span
              className="kbot-accounts__amount"
              title={exactTitle(cash.free, cash.asset, shown)}
              data-testid="accounts-cash-amount"
            >
              {shown}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function Armed({ account }: { account: Account }): JSX.Element {
  if (account.runs.length === 0) {
    return <>Nothing armed</>;
  }
  return (
    <ul className="kbot-accounts__list" aria-label={`Runs armed on ${formatVenueName(account.venue)}`}>
      {account.runs.map((run, index) => (
        <li key={`${run.pack_id}-${run.pair}-${index}`} data-testid="accounts-run" data-mode={run.mode}>
          {runWords(run, account.venue)}
        </li>
      ))}
    </ul>
  );
}

function LastCheck({ account }: { account: Account }): JSX.Element {
  if (account.tick === "stale" && account.tickTs !== null) {
    return (
      <span className="kbot-accounts__caution">
        Overdue. Last check <CheckTime seconds={account.tickTs} />
      </span>
    );
  }
  if (account.tick === "ok" && account.tickTs !== null) {
    return <CheckTime seconds={account.tickTs} />;
  }
  return <>{account.tick === "ok" || account.tick === "stale" ? TICK_WORDS.unknown : TICK_WORDS[account.tick]}</>;
}

function AccountRow({ account }: { account: Account }): JSX.Element {
  return (
    <li className="kbot-accounts__row" data-testid="accounts-row" data-venue={account.venue}>
      <h3 className="kbot-accounts__venue">{formatVenueName(account.venue)}</h3>
      <dl className="kbot-accounts__facts">
        <div className="kbot-accounts__fact">
          <dt>Key</dt>
          <dd data-testid="accounts-key">{KEY_WORDS[account.key]}</dd>
        </div>
        <div className="kbot-accounts__fact">
          <dt>Paper cash</dt>
          <dd data-testid="accounts-cash">
            <Cash account={account} />
          </dd>
        </div>
        <div className="kbot-accounts__fact">
          <dt>Armed</dt>
          <dd data-testid="accounts-armed">
            <Armed account={account} />
          </dd>
        </div>
        <div className="kbot-accounts__fact">
          <dt>Last market check</dt>
          <dd data-testid="accounts-tick" data-overdue={account.tick === "stale" ? "1" : "0"}>
            <LastCheck account={account} />
          </dd>
        </div>
      </dl>
    </li>
  );
}

function AccountsBody({ client, refreshKey }: { client: AccountsClient; refreshKey: number }): JSX.Element {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const open = useDisclosureOpen(rootRef);
  const [overview, setOverview] = useState<AccountsOverview | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState<"config" | "other" | null>(null);
  const requestRef = useRef(0);

  // One read. The last answer stays on screen meanwhile; a late answer for a superseded read is dropped.
  const load = useCallback(async (): Promise<void> => {
    const requestId = ++requestRef.current;
    setLoading(true);
    setFailed(null);
    try {
      const next = await client.getAccounts();
      if (requestId === requestRef.current) setOverview(next);
    } catch (error) {
      if (requestId === requestRef.current) {
        setFailed(error instanceof AccountsReadError && error.code === CONFIG_UNREADABLE ? "config" : "other");
      }
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }, [client]);

  // Read on opening, and again when a run changes while it is open. Closed, it reads nothing.
  useEffect(() => {
    if (open) void load();
  }, [open, refreshKey, load]);

  return (
    <div className="kbot-accounts" ref={rootRef} data-testid="accounts">
      <div className="kbot-accounts__head">
        <span className="kbot-accounts__label" data-testid="accounts-label">
          {LABEL}
        </span>
        <button
          type="button"
          className="kbot-accounts__button"
          data-testid="accounts-refresh"
          disabled={loading}
          aria-busy={loading || undefined}
          onClick={() => {
            void load();
          }}
        >
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      <ul className="kbot-accounts__notes" data-testid="accounts-notes">
        <li>{NOTE_ONE}</li>
        <li>{NOTE_LIVE}</li>
        <li>{NOTE_KEY}</li>
      </ul>
      {overview === null && loading ? (
        <p className="kbot-accounts__text" data-testid="accounts-loading">
          {LOADING_TEXT}
        </p>
      ) : null}
      {failed !== null ? (
        <div className="kbot-accounts__callout" role="alert" data-testid="accounts-error">
          <p className="kbot-accounts__text">{failed === "config" ? CONFIG_ERROR_TEXT : ERROR_TEXT}</p>
          {overview !== null ? (
            <p className="kbot-accounts__text" data-testid="accounts-stale">
              {STALE_TEXT}
            </p>
          ) : null}
        </div>
      ) : null}
      {overview !== null && overview.accounts.length === 0 && overview.unreadableRows === 0 ? (
        <p className="kbot-accounts__text" data-testid="accounts-empty">
          {EMPTY_TEXT}
        </p>
      ) : null}
      {overview !== null && overview.unreadableRows > 0 ? (
        <p className="kbot-accounts__callout" data-testid="accounts-unreadable-rows">
          {unreadableRowsText(overview.unreadableRows)}
        </p>
      ) : null}
      {overview !== null && overview.accounts.length > 0 ? (
        <ul className="kbot-accounts__rows" aria-label="One account per venue">
          {overview.accounts.map((account) => (
            <AccountRow key={account.venue} account={account} />
          ))}
        </ul>
      ) : null}
      {overview !== null && overview.unlisted.length > 0 ? (
        <p className="kbot-accounts__callout" data-testid="accounts-unlisted">
          Also armed on a venue not listed here: {overview.unlisted.map(unlistedWords).join("; ")}.
        </p>
      ) : null}
      {overview !== null && overview.unreadableRuns > 0 ? (
        <p className="kbot-accounts__callout" data-testid="accounts-unreadable-runs">
          {unreadableRunsText(overview.unreadableRuns)}
        </p>
      ) : null}
    </div>
  );
}

export type AccountsPanelProps = {
  /** Defaults to the HTTP client for `GET /api/v1/accounts`. */
  client?: AccountsClient;
  /** Incrementing this re-reads once while the section is open (a run changed). */
  refreshKey?: number;
};

export function AccountsPanel({ client, refreshKey = 0 }: AccountsPanelProps): JSX.Element {
  const [fallback] = useState(createAccountsHttpClient);
  return (
    <DisclosureSection
      title={TITLE}
      summary={SUMMARY}
      badge="Advanced"
      badgeTone="advanced"
      defaultOpen={false}
      storageKey="krellbot.disclosure.paper.accounts"
      data-testid="accounts-disclosure"
    >
      <AccountsBody client={client ?? fallback} refreshKey={refreshKey} />
    </DisclosureSection>
  );
}
