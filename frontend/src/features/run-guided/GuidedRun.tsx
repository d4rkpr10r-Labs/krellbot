import { SpotStartContract } from "../paper/PaperContract";
/**
 * Guided run (M39.12, owner decision 9): a paper run set up one decision at
 * a time. Contract: KRELL-SIGNAL-20261010.
 *
 * Steps: strategy, market, balance and limits, review. Each shows a step
 * indicator, a short plain explanation and only its own decision; Back keeps
 * every choice. All data comes from existing routes, through the same
 * clients the Advanced screen, Strategies and Settings use:
 *
 * - runnable drafts: `PaperClient.listOwnedDrafts` (`GET /api/v1/strategies/drafts`);
 * - installed packs: `listInstalled` (`GET /api/v1/packs`);
 * - the chosen strategy's risk per buy: `LibraryClient.getJson`
 *   (`GET /api/v1/strategies/drafts/{revision_id}`), from `risk.max_account_pct`;
 * - the person's limits: `loadUserPolicy` (`GET /api/v1/user-policy`).
 *
 * M39.13, arm and watch:
 *
 * - "Arm on paper" sends the same `paper.arm` request (`PaperClient.arm`)
 *   the Advanced arm form sends, and treats its answer the same way: only
 *   `ok: true` is an arm; a refusal shows the engine's own message; a thrown
 *   request is an unknown outcome that is never sent again, only checked
 *   with a status read. A chosen daily loss limit follows the arm as
 *   `risk.set_daily_loss_limit`, since `paper.arm` takes none.
 * - After an arm, and whenever Run opens with paper runs going, the watch
 *   step shows them instead of the setup steps (`GuidedWatch.tsx`), until
 *   the person presses "Start another paper run" (M39.40): that goes to
 *   step 1 for a new strategy, and "Back to your runs" returns. Which
 *   runs are going comes from the engine's fleet read
 *   (`GET /api/v1/paper/fleet`), read when Guided opens, after an arm, and
 *   whenever the shell's operations read counts a different number of runs.
 *   One run is shown in full; several are listed, each linked to Advanced.
 * - M41, "Run's controls where a person looks": one run's watch step offers
 *   Pause new buys as its secondary action (`GuidedWatch.tsx`, the Advanced
 *   panel's own request and reading of the answer), and reaches Advanced
 *   through a link, "See every detail in Advanced". Resuming and stopping
 *   stay in Advanced. What the step shows is reported to the shell
 *   (`onPhaseChange`), so the Run page's subtitle follows it.
 * - M41, "What your bot did and why": with a client that reads the forward
 *   paper ledger, one run's watch step lists that run's market checks
 *   (`WhatYourBotDid.tsx`), in the right column on a desktop and under the
 *   run on a phone. It reads again when the run's health read reports a new
 *   check, and writes nothing.
 */
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type JSX,
  type MouseEvent,
  type ReactNode,
} from "react";
import {
  PaperCommandRefusalError,
  type FleetArmedClient,
  type FleetArmedDeployment,
  type ForwardPaperLedgerClient,
  type PaperArmDraftSummary,
  type PaperClient,
  type PaperDailyLossLimitClient,
} from "../paper/client";
import { formatWholeOrCents, groupThousands, isUnderText } from "../../components/format/decimalFormat";
import { NameDetails } from "../../components/format/NameDetails";
import { formatStrategyName } from "../../components/format/strategyName";
import { paperMarketAvailability, paperPairOptions } from "../paper/marketAvailability";
import { summarizePaperCommandRefusal } from "../paper/paperCommandRefusalSummary";
import { isValidLossLimitPct } from "../paper/StatusPanel";
import type { PackLibraryClient, PackRow } from "../packs/client";
import { SpotSummary } from "../paper/RunSummary";
import type { LibraryClient } from "../strategies/libraryClient";
import { loadUserPolicy, type PolicyRead } from "../settings/userPolicyClient";
import {
  PRICE_DATA_BARS,
  PRICE_DATA_HOSTS,
  canLoadPriceData,
  checkPriceData as checkPriceDataDefault,
  loadPriceData as loadPriceDataDefault,
  loadTimeframe as loadTimeframeDefault,
  setDailyLossLimit as setDailyLossLimitDefault,
  type CheckPriceData,
  type LoadPriceData,
  type LoadTimeframe,
  type PriceDataOutcome,
  type SetDailyLossLimit,
} from "./guidedEngine";
import {
  GUIDED_STEPS,
  WATCH_STEP,
  armableMarkets,
  initialGuidedBalance,
  isUsableBalance,
  marketText,
  percentOf,
  rememberArmedBalance,
  riskCapFromPack,
  runnableStrategies,
  sameMarket,
  strategyDescription,
  timeframeWords,
  type GuidedChoices,
  type GuidedMarket,
  type GuidedStepId,
  type GuidedViewId,
} from "./guidedSteps";
import { paperRunsGoing } from "./watchFacts";
import { RunsList, WatchRunFacts, plainClick, useGuidedPauses, type LossLimitOutcome } from "./GuidedWatch";
import { WhatYourBotDid } from "./WhatYourBotDid";
import type { RunRead } from "./botActivity";
import type { GuidedPhase } from "./guidedPhase";
import "./RunGuided.signal.css";

/**
 * The paper client Guided reads and arms with. The shell passes its full
 * client; a narrower one (as in older tests) keeps the setup steps and says
 * what it can't do, as the Advanced form does for a client without `arm`.
 */
export type GuidedPaperClient = Pick<PaperClient, "listOwnedDrafts"> &
  Partial<Pick<PaperClient, "arm" | "getStatus" | "getHealth" | "getPosition" | "getChart">> &
  Partial<FleetArmedClient>;

export type GuidedRunProps = {
  /**
   * With `getDailyLossLimit` (the shell's client has it), the watch step
   * reads the run's loss limit and any hold from the engine; without it, it
   * shows what this screen armed, as before. With `pauseEntries`, one run's
   * watch step offers Pause new buys. With `listForwardLedger`, one run's
   * watch step lists what the bot did and why.
   */
  paperClient: GuidedPaperClient &
    Partial<PaperDailyLossLimitClient> &
    Partial<Pick<PaperClient, "pauseEntries">> &
    Partial<ForwardPaperLedgerClient>;
  packsClient: Pick<PackLibraryClient, "listInstalled">;
  libraryClient: Pick<LibraryClient, "getJson">;
  /** Defaults to the Settings → Agents & limits client. */
  loadPolicy?: () => Promise<PolicyRead>;
  /** Defaults to `risk.set_daily_loss_limit` through `POST /api/v1/commands`. */
  setDailyLossLimit?: SetDailyLossLimit;
  /** Defaults to the armed run's timeframe from `GET /api/v1/paper/assumptions`. */
  loadTimeframe?: LoadTimeframe;
  /** Defaults to one `data.fetch_history` job through `POST /api/v1/data/jobs` (Load price data). */
  loadPriceData?: LoadPriceData;
  /** Defaults to following the same job again (`GET /api/v1/jobs/{id}`); posts nothing (Check again). */
  checkPriceData?: CheckPriceData;
  /** Paper runs already going (from the shell's operations read). */
  armedRunCount?: number;
  onOpenStrategies(): void;
  onAskKrell(): void;
  onOpenAgentLimits(): void;
  onWatchInAdvanced(): void;
  /** Show Advanced, where the built-in synthetic rehearsal lives. */
  onOpenRehearsal(): void;
  /** After a backend-confirmed arm from Guided. */
  onPaperArmed?(): void;
  /** Opens one of several runs in Advanced; without it, its link navigates to that run. */
  onOpenRunInAdvanced?(href: string, venue: string, pair: string): void;
  /** What Guided shows, for the Run page's subtitle; null once Guided is gone. */
  onPhaseChange?(phase: GuidedPhase | null): void;
  /** Fired after a pause the engine confirms on the watch step, as the Advanced panel's `onStatusMutated`. */
  onStatusMutated?(): void;
};

/**
 * The run this screen armed. Until a runs read that started after the arm
 * answers, the watch step shows it from here; that read keeps it (listed)
 * or drops it (no longer going). Its label and loss limit name it on the
 * watch step while it is listed.
 */
type JustArmed = GuidedMarket & {
  label: string | null;
  lossLimit: LossLimitOutcome | null;
  /** The last runs read started before the arm; only later reads settle it. */
  afterRead: number;
};

/** What an arm was sent with, kept so a check reads that market, never the current choice. */
type SentArm = { market: GuidedMarket; label: string | null; lossLimitPct: string };

type ArmState =
  | { kind: "idle" }
  | { kind: "pending" }
  | { kind: "refused"; message: string }
  | { kind: "unknown"; message: string; sent: SentArm }
  | { kind: "checking"; message: string; sent: SentArm }
  | { kind: "not-started"; sent: SentArm };

/** A runs read still unanswered after this long gets a plain note and Try again. */
const RUNS_SLOW_MS = 10_000;

type Watch =
  | { kind: "one"; market: GuidedMarket; row: FleetArmedDeployment | null }
  | { kind: "many"; rows: FleetArmedDeployment[] }
  | { kind: "count"; count: number };

type Load<T> =
  | { status: "loading" }
  | { status: "failed"; message: string }
  | { status: "ready"; value: T };

const LIMITS_PLACE = "Settings → Agents & limits";
/** One Load price data press, for the market and timeframe it was pressed for. */
type PriceDataLoad =
  | { key: string; state: "loading" }
  | { key: string; state: "done"; outcome: PriceDataOutcome };

function priceDataKey(market: GuidedMarket, timeframe: string): string {
  return `${market.venue}|${market.pair}|${timeframe}`;
}

/** What a finished load says: what was stored and where it came from, why nothing was, or why it isn't known yet. */
function priceDataWords(outcome: PriceDataOutcome): string {
  if (outcome.status === "failed") {
    return `${outcome.message} Try again, or pick another market.`;
  }
  if (outcome.status === "unconfirmed") {
    return outcome.reason === "running"
      ? `The load from ${outcome.host} hasn't finished yet. Check again to see what it saved; that doesn't start another load.`
      : `Krellbot couldn't read what the load from ${outcome.host} saved. Check again to read it once more; that doesn't start another load.`;
  }
  const bars =
    outcome.rows === null
      ? "Closed price bars"
      : `${outcome.rows} closed price ${outcome.rows === 1 ? "bar" : "bars"}`;
  return (
    `Price data loaded: ${bars} from ${outcome.host}, saved on this computer. ` +
    "The paper run asks the same place for this market's prices at each check."
  );
}

/** The same instructions the Advanced arm form links for replay markets. */
const OFFLINE_REPLAY_DOCS = "https://github.com/d4rkpr10r-Labs/krellbot/blob/main/docs/paper.md#run-a-tick";

const STEP_COPY: Record<GuidedStepId, { label: string; title: string; explain: string }> = {
  strategy: {
    label: "Strategy",
    title: "Pick a strategy",
    explain: "Choose the rules for buying and selling crypto. Only validated strategies can run.",
  },
  market: {
    label: "Market",
    title: "Pick a market",
    explain: "Choose a coin pair and exchange. Check how the strategy gets its prices before continuing.",
  },
  limits: {
    label: "Limits",
    title: "Set the balance and limits",
    explain: "Choose how much simulated cash to start with. You can also limit new buys after a loss.",
  },
  review: {
    label: "Review",
    title: "Review",
    explain: "Check the market and amounts. This paper run simulates orders on your computer.",
  },
};

function errorText(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason);
}

function trimEnd(message: string): string {
  return message.replace(/[.\s]+$/, "");
}

/** The run and its actions: their own column when what the bot did sits beside them, as before otherwise. */
function WatchRunColumn({ beside, children }: { beside: boolean; children: ReactNode }): JSX.Element {
  return beside ? <div className="kbot-guided-run__watch-run">{children}</div> : <>{children}</>;
}

/** A run's address in Advanced, written the way the engine writes a runs row's `detail_href`. */
function runDetailHref(market: GuidedMarket): string {
  return `/?${new URLSearchParams({ view: "workstation", venue: market.venue, pair: market.pair }).toString()}`;
}

/**
 * The exact venue and symbol an unknown arm was sent with, beside the line
 * that names it by its one name (M41.15): the sent market, never the current
 * choice, the same market Check the run reads.
 */
function SentMarketDetails({ market }: { market: GuidedMarket }): JSX.Element | null {
  return <NameDetails venue={market.venue} pair={market.pair} testId="run-guided-arm-sent-market-details" />;
}

/** Titles and explanations for the watch step; each run trades pretend money. */
function watchCopy(watch: Watch): { progress: string; title: string; explain: string } {
  if (watch.kind === "one") {
    return {
      progress: "1 paper run going",
      title: "Your paper run",
      explain: "Follow market checks, simulated cash and positions here.",
    };
  }
  const count = watch.kind === "many" ? watch.rows.length : watch.count;
  if (count === 1) {
    return {
      progress: "1 paper run going",
      title: "Your paper run",
      explain: "Open Advanced to see the status of this run.",
    };
  }
  return {
    progress: `${count} paper runs going`,
    title: "Your paper runs",
    explain: "Open a run in Advanced to inspect simulated fills, pause new buys or stop the run.",
  };
}

/**
 * `pct`% of a typed balance, as the explanations show it: worked out
 * exactly, then rounded to cents for the screen without ".00" (M39.41).
 * Null when it rounds under a cent, so the sentence drops that clause.
 */
function shareOf(balance: string, pct: string): string | null {
  const exact = percentOf(balance, pct);
  const shown = exact === null ? null : (formatWholeOrCents(exact) ?? exact);
  return shown === null || isUnderText(shown) ? null : shown;
}

/**
 * The example amounts in the plain explanations: the person's own, else
 * 10% of 1000. Null when the example would be under a cent.
 */
function example(balance: string, pct: string): { balance: string; pct: string; amount: string } | null {
  const b = isUsableBalance(balance) ? balance : "1000";
  const p = isValidLossLimitPct(pct) ? pct : "10";
  const amount = shareOf(b, p);
  return amount === null ? null : { balance: b, pct: p, amount };
}

function PaperTag(): JSX.Element {
  return <span className="kbot-guided-run__tag">Paper · simulated</span>;
}

function LimitsButton({ onClick }: { onClick(): void }): JSX.Element {
  return (
    <button type="button" className="kbot-guided-run__settings" onClick={onClick}>
      {LIMITS_PLACE}
    </button>
  );
}

/**
 * Why no paper run can start, from the policy read: paper arming is turned
 * off, or the engine reads the policy file as invalid and refuses every
 * paper arm until it is fixed (`user_policy.check`).
 */
type PaperBlock = { kind: "off" } | { kind: "invalid"; message: string } | null;

function paperBlockOf(read: PolicyRead | null): PaperBlock {
  if (read === null || !read.ok) {
    return null;
  }
  if (read.invalid !== null) {
    return { kind: "invalid", message: read.invalid.message.replace(/[.\s]+$/, "") };
  }
  return read.policy.allow_paper_arm ? null : { kind: "off" };
}

function PaperBlockLine({ block }: { block: NonNullable<PaperBlock> }): JSX.Element {
  return block.kind === "invalid" ? (
    <p className="kbot-guided-run__caution" data-testid="run-guided-policy-invalid">
      Your limits file can&apos;t be read: {block.message}. No paper run can start until you fix or
      remove user-policy.json in your Krellbot folder, or reset it in {LIMITS_PLACE}.
    </p>
  ) : (
    <p className="kbot-guided-run__caution" data-testid="run-guided-paper-off">
      Paper runs are turned off in {LIMITS_PLACE}. Turn them on there before you start one.
    </p>
  );
}

export function GuidedRun({
  paperClient,
  packsClient,
  libraryClient,
  loadPolicy = loadUserPolicy,
  setDailyLossLimit = setDailyLossLimitDefault,
  loadTimeframe = loadTimeframeDefault,
  loadPriceData = loadPriceDataDefault,
  checkPriceData = checkPriceDataDefault,
  armedRunCount = 0,
  onOpenStrategies,
  onAskKrell,
  onOpenAgentLimits,
  onWatchInAdvanced,
  onOpenRehearsal,
  onPaperArmed,
  onOpenRunInAdvanced,
  onPhaseChange,
  onStatusMutated,
}: GuidedRunProps): JSX.Element {
  const ids = useId();
  const canListRuns = typeof paperClient.listFleet === "function";
  const canArm = typeof paperClient.arm === "function";
  /** The paper runs going, from the last fleet read that answered; null before one has. */
  const [runs, setRuns] = useState<FleetArmedDeployment[] | null>(null);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [runsSlow, setRunsSlow] = useState(false);
  const [runsEpoch, setRunsEpoch] = useState(0);
  const runsReadSeq = useRef(0);
  const [justArmed, setJustArmed] = useState<JustArmed | null>(null);
  const [armState, setArmState] = useState<ArmState>({ kind: "idle" });
  const armInFlight = useRef(false);
  const armRef = useRef<HTMLButtonElement>(null);
  const focusArmNext = useRef(false);
  const [stepIndex, setStepIndex] = useState(0);
  /** The person pressed Start another paper run: the setup steps show while runs go. */
  const [addingRun, setAddingRun] = useState(false);
  /** Pause new buys per market, kept here so leaving the watch and coming back forgets nothing. */
  const pauses = useGuidedPauses();
  const [choices, setChoices] = useState<GuidedChoices>(() => ({
    revisionId: null,
    market: null,
    balance: initialGuidedBalance(),
    lossLimitPct: "",
  }));
  const [drafts, setDrafts] = useState<Load<PaperArmDraftSummary[]>>({ status: "loading" });
  const [draftsEpoch, setDraftsEpoch] = useState(0);
  const [installed, setInstalled] = useState<Load<PackRow[]>>({ status: "loading" });
  const [policy, setPolicy] = useState<Load<PolicyRead>>({ status: "loading" });
  const [packBytes, setPackBytes] = useState<Record<string, string>>({});
  const [riskCaps, setRiskCaps] = useState<Record<string, Load<number | null>>>({});
  /** Load price data for one market and timeframe (`priceDataKey`); a newer load or a new market supersedes it. */
  const [priceData, setPriceData] = useState<PriceDataLoad | null>(null);
  const priceDataSeq = useRef(0);
  /** Stops following the load in flight (the job itself runs on) when its market is left or the wizard closes. */
  const priceDataFollow = useRef<{ key: string; controller: AbortController } | null>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const sectionRef = useRef<HTMLElement>(null);
  const moved = useRef(false);
  /** One run's strategy and last market check, as its watch facts read them, by market. */
  const [runRead, setRunRead] = useState<{ key: string; read: RunRead } | null>(null);

  // Which paper runs are going: read on open, after an arm, and whenever the
  // shell's operations read (polled by the shell) counts a different number.
  useEffect(() => {
    const list = paperClient.listFleet;
    if (typeof list !== "function") {
      return;
    }
    let cancelled = false;
    const seq = ++runsReadSeq.current;
    setRunsSlow(false);
    const slow = window.setTimeout(() => {
      if (!cancelled) setRunsSlow(true);
    }, RUNS_SLOW_MS);
    list.call(paperClient).then(
      (view) => {
        if (cancelled) return;
        window.clearTimeout(slow);
        const going = paperRunsGoing(view);
        setRuns(going);
        setRunsError(null);
        setRunsSlow(false);
        // A read that started after the arm settles it: still listed, or no longer going.
        setJustArmed((current) =>
          current === null || seq <= current.afterRead || going.some((row) => sameMarket(row, current))
            ? current
            : null,
        );
      },
      (reason: unknown) => {
        if (cancelled) return;
        window.clearTimeout(slow);
        // The runs last read stay on screen, and the note says this read failed; never "none".
        setRunsError(errorText(reason));
        setRunsSlow(false);
      },
    );
    return () => {
      cancelled = true;
      window.clearTimeout(slow);
    };
  }, [paperClient, runsEpoch, armedRunCount]);

  useEffect(() => {
    const list = paperClient.listOwnedDrafts;
    if (typeof list !== "function") {
      setDrafts({ status: "failed", message: "this screen has no strategy list" });
      return;
    }
    let cancelled = false;
    setDrafts({ status: "loading" });
    list.call(paperClient).then(
      (rows) => {
        if (!cancelled) setDrafts({ status: "ready", value: runnableStrategies(rows) });
      },
      (reason: unknown) => {
        // A failed listing is unknown, never an empty list.
        if (!cancelled) setDrafts({ status: "failed", message: errorText(reason) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [paperClient, draftsEpoch]);

  useEffect(() => {
    let cancelled = false;
    packsClient.listInstalled().then(
      (rows) => {
        if (!cancelled) setInstalled({ status: "ready", value: rows });
      },
      (reason: unknown) => {
        if (!cancelled) setInstalled({ status: "failed", message: errorText(reason) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [packsClient]);

  useEffect(() => {
    let cancelled = false;
    loadPolicy().then(
      (read) => {
        if (!cancelled) setPolicy({ status: "ready", value: read });
      },
      (reason: unknown) => {
        if (!cancelled) setPolicy({ status: "failed", message: errorText(reason) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [loadPolicy]);

  const revisionId = choices.revisionId;
  useEffect(() => {
    if (revisionId === null || riskCaps[revisionId] !== undefined) {
      return;
    }
    setRiskCaps((caps) => ({ ...caps, [revisionId]: { status: "loading" } }));
    libraryClient.getJson(revisionId).then(
      (revision) => {
        if (revision.revision_id === revisionId && (revision.state === "validated" || revision.state === "deployed")) {
          setPackBytes(current => ({ ...current, [revisionId]: revision.bytes }));
        }
        setRiskCaps((caps) => ({
          ...caps,
          [revisionId]: { status: "ready", value: riskCapFromPack(revision.bytes) },
        }));
      },
      (reason: unknown) => {
        setRiskCaps((caps) => ({ ...caps, [revisionId]: { status: "failed", message: errorText(reason) } }));
      },
    );
  }, [libraryClient, revisionId, riskCaps]);

  const stepId = GUIDED_STEPS[stepIndex];

  // With paper runs going, Guided shows them, never the setup steps.
  let watch: Watch | null = null;
  let checkingRuns = false;
  const armedHere = (market: GuidedMarket): JustArmed | null =>
    justArmed !== null && sameMarket(justArmed, market) ? justArmed : null;
  const armedWatch: Watch | null =
    justArmed !== null ? { kind: "one", market: { venue: justArmed.venue, pair: justArmed.pair }, row: null } : null;
  if (runs !== null) {
    if (runs.length > 1) {
      watch = { kind: "many", rows: runs };
    } else if (runs.length === 1) {
      watch = { kind: "one", market: { venue: runs[0].venue, pair: runs[0].pair }, row: runs[0] };
    } else {
      // No read since the arm has answered yet: the armed run is still shown.
      watch = armedWatch;
    }
  } else if (armedWatch !== null) {
    watch = armedWatch;
  } else if (canListRuns && runsError === null) {
    checkingRuns = true;
  } else if (armedRunCount > 0) {
    // No list to read: the shell's count is all there is.
    watch = { kind: "count", count: armedRunCount };
  }
  // Starting another run shows the setup steps even while runs go.
  const showWatch = watch !== null && !addingRun;
  const showChecking = checkingRuns && !addingRun;
  const viewId: GuidedViewId = showWatch ? WATCH_STEP : showChecking ? "loading" : stepId;

  const previousView = useRef<GuidedViewId>(viewId);
  // Focus moves in the same commit that mounts the new title (a layout
  // effect, before paint), never in a later pass.
  useLayoutEffect(() => {
    const was = previousView.current;
    previousView.current = viewId;
    // The watch step giving way to setup (the run stopped) moves focus to the
    // new title when focus was on the watch step or nowhere, never elsewhere.
    if (was === WATCH_STEP && viewId !== WATCH_STEP && viewId !== "loading") {
      const active = document.activeElement;
      if (active === null || active === document.body || sectionRef.current?.contains(active)) {
        moved.current = true;
      }
    }
    // Back, Next, a confirmed arm and the change above put focus on the new title, never on first show.
    if (moved.current) {
      moved.current = false;
      titleRef.current?.focus();
    }
  }, [viewId]);

  // What this screen shows, for the Run page's subtitle: reported in the
  // commit that shows it (before paint), and null once Guided is gone.
  const phaseKind: GuidedPhase["kind"] = showChecking
    ? "checking"
    : showWatch
      ? "watch"
      : addingRun && watch !== null
        ? "another"
        : "setup";
  const phaseRuns = watch === null ? 0 : watch.kind === "many" ? watch.rows.length : watch.kind === "count" ? watch.count : 1;
  const onPhaseChangeRef = useRef(onPhaseChange);
  onPhaseChangeRef.current = onPhaseChange;
  useLayoutEffect(() => {
    onPhaseChangeRef.current?.(phaseKind === "watch" ? { kind: "watch", runs: phaseRuns } : { kind: phaseKind });
  }, [phaseKind, phaseRuns]);
  useLayoutEffect(
    () => () => {
      onPhaseChangeRef.current?.(null);
    },
    [],
  );

  useLayoutEffect(() => {
    // "Check the run" found nothing started: focus goes back to Arm.
    if (armState.kind === "not-started" && focusArmNext.current) {
      focusArmNext.current = false;
      const arm = armRef.current;
      (arm !== null && !arm.disabled ? arm : titleRef.current)?.focus();
    }
  }, [armState.kind]);

  const copy = STEP_COPY[stepId];
  const strategies = drafts.status === "ready" ? drafts.value : [];
  const strategiesEmpty = drafts.status === "ready" && strategies.length === 0;
  const selected = strategies.find((row) => row.revision_id === choices.revisionId) ?? null;
  const markets = selected ? armableMarkets(selected) : [];
  const marketChosen = markets.some((market) => sameMarket(market, choices.market));
  const balanceOk = isUsableBalance(choices.balance);
  const lossLimitOk = choices.lossLimitPct === "" || isValidLossLimitPct(choices.lossLimitPct);
  const riskCap = choices.revisionId !== null ? riskCaps[choices.revisionId] : undefined;
  const policyRead = policy.status === "ready" ? policy.value : null;
  const paperBlock = paperBlockOf(policyRead);

  const canContinue: Record<GuidedStepId, boolean> = {
    strategy: selected !== null,
    market: selected !== null && marketChosen,
    limits: balanceOk && lossLimitOk,
    review: false,
  };

  const go = (delta: 1 | -1): void => {
    moved.current = true;
    setArmState((current) => (current.kind === "refused" || current.kind === "not-started" ? { kind: "idle" } : current));
    setStepIndex((index) => Math.min(GUIDED_STEPS.length - 1, Math.max(0, index + delta)));
  };

  const armBusy = armState.kind === "pending" || armState.kind === "checking";
  const armReady =
    canArm &&
    selected !== null &&
    choices.market !== null &&
    marketChosen &&
    balanceOk &&
    lossLimitOk &&
    policy.status !== "loading" &&
    paperBlock === null &&
    !armBusy &&
    armState.kind !== "unknown";

  /** A run is going on `market`: show it, and read the runs again. */
  const enterWatch = (market: GuidedMarket, label: string | null, lossLimit: LossLimitOutcome | null): void => {
    onPaperArmed?.();
    setJustArmed({ venue: market.venue, pair: market.pair, label, lossLimit, afterRead: runsReadSeq.current });
    setArmState({ kind: "idle" });
    setAddingRun(false);
    setStepIndex(0);
    moved.current = true;
    setRunsEpoch((epoch) => epoch + 1);
  };

  const armNow = async (): Promise<void> => {
    const arm = paperClient.arm;
    const market = choices.market;
    const revisionId = choices.revisionId;
    if (!armReady || arm === undefined || market === null || revisionId === null || armInFlight.current) {
      return;
    }
    // Everything after the send uses what was sent, never a choice made later.
    const sent: SentArm = { market, label: selected?.label || null, lossLimitPct: choices.lossLimitPct };
    const balance = choices.balance;
    armInFlight.current = true;
    setArmState({ kind: "pending" });
    try {
      let result;
      try {
        // The same request, and the same reading of its answer, as the Advanced arm form.
        result = await arm.call(paperClient, {
          revision_id: revisionId,
          venue: market.venue,
          mode: "paper",
          paper_balance: balance,
        });
      } catch (reason) {
        if (reason instanceof PaperCommandRefusalError && reason.code !== "http_error") {
          // The engine answered with a refusal body (`ok: false`): nothing started.
          setArmState({ kind: "refused", message: reason.message || "Arm on paper refused" });
          return;
        }
        // The run may or may not have started: never send it again on its own.
        setArmState({ kind: "unknown", message: errorText(reason), sent });
        return;
      }
      if (result?.ok !== true) {
        setArmState({ kind: "refused", message: summarizePaperCommandRefusal("Arm on paper", result).label });
        return;
      }
      rememberArmedBalance(balance);
      let lossLimit: LossLimitOutcome | null = null;
      const pct = sent.lossLimitPct;
      if (pct !== "") {
        try {
          const set = await setDailyLossLimit(sent.market.venue, sent.market.pair, pct);
          lossLimit =
            set?.ok === true
              ? { kind: "set", pct }
              : { kind: "refused", pct, message: summarizePaperCommandRefusal("Daily loss limit", set).label };
        } catch (reason) {
          lossLimit = { kind: "unknown", pct, message: errorText(reason) };
        }
      }
      enterWatch(sent.market, sent.label, lossLimit);
    } finally {
      armInFlight.current = false;
    }
  };

  /**
   * After an unknown outcome: read the status of the market the arm was sent
   * for, whatever is chosen now, and never arm again on its own.
   */
  const checkRun = async (): Promise<void> => {
    const read = paperClient.getStatus;
    if (read === undefined || armState.kind !== "unknown") {
      return;
    }
    const { message, sent } = armState;
    setArmState({ kind: "checking", message, sent });
    try {
      const status = await read.call(paperClient, { venue: sent.market.venue, pair: sent.market.pair });
      if (status.armed === true) {
        enterWatch(
          sent.market,
          sent.label,
          sent.lossLimitPct !== "" ? { kind: "not-sent", pct: sent.lossLimitPct } : null,
        );
      } else {
        focusArmNext.current = true;
        setArmState({ kind: "not-started", sent });
      }
    } catch (reason) {
      setArmState({ kind: "unknown", message: errorText(reason), sent });
    }
  };

  const onRunGone = (market: GuidedMarket): void => {
    setJustArmed((current) => (current !== null && sameMarket(current, market) ? null : current));
    setRunsEpoch((epoch) => epoch + 1);
  };

  const pickStrategy = (row: PaperArmDraftSummary): void => {
    const offered = armableMarkets(row);
    setChoices((current) => ({
      ...current,
      revisionId: row.revision_id,
      market: offered.some((market) => sameMarket(market, current.market))
        ? current.market
        : (offered[0] ?? null),
    }));
  };

  const timeframe = selected?.timeframe ?? "";
  const availability =
    choices.market !== null
      ? paperMarketAvailability(choices.market.venue, choices.market.pair, timeframe)
      : "";
  const timeframeLine =
    timeframe !== ""
      ? `${timeframe}, ${timeframeWords(timeframe)}`
      : "not named by this strategy";
  // A market the run has scheduled prices or an offline replay for says so;
  // any other market offers Load price data, or a way to another market. A
  // pair registry v2 adds to an original venue (Coinbase SOL-USD, LINK-USD)
  // is scheduled too, and keeps its optional load and the way back to a
  // pending one.
  const scheduled = availability.startsWith("Scheduled public prices");
  const additionalHistory =
    choices.market !== null &&
    scheduled &&
    !paperPairOptions(choices.market.venue).includes(choices.market.pair) &&
    canLoadPriceData(choices.market, timeframe);
  const marketHasPriceSource = (scheduled && !additionalHistory) || availability.includes("offline candle replay");
  const priceDataHere =
    choices.market !== null && priceData !== null && priceData.key === priceDataKey(choices.market, timeframe)
      ? priceData
      : null;

  /** A load whose outcome isn't known yet: Check again follows the same job. */
  const priceDataUnconfirmed =
    priceDataHere !== null && priceDataHere.state === "done" && priceDataHere.outcome.status === "unconfirmed"
      ? priceDataHere.outcome
      : null;
  // Leaving a load's market stops following it; the job runs on, and coming
  // back to that market offers Check again. Closing the wizard stops it too,
  // and drops what it would have said.
  const priceDataKeyHere = choices.market !== null ? priceDataKey(choices.market, timeframe) : null;
  useEffect(() => {
    const follow = priceDataFollow.current;
    if (follow !== null && follow.key !== priceDataKeyHere) {
      follow.controller.abort();
    }
  }, [priceDataKeyHere]);
  useEffect(() => {
    const seq = priceDataSeq;
    const follow = priceDataFollow;
    return () => {
      seq.current += 1;
      follow.current?.controller.abort();
    };
  }, []);

  /** Start one load or check for `key`; a newer one, or leaving its market, stops following this one. */
  const followPriceData = async (key: string, run: (signal: AbortSignal) => Promise<PriceDataOutcome>): Promise<void> => {
    priceDataFollow.current?.controller.abort();
    const controller = new AbortController();
    priceDataFollow.current = { key, controller };
    priceDataSeq.current += 1;
    const seq = priceDataSeq.current;
    setPriceData({ key, state: "loading" });
    let outcome: PriceDataOutcome;
    try {
      outcome = await run(controller.signal);
    } catch {
      outcome = { status: "failed", message: "The workstation did not answer. Nothing was loaded." };
    }
    if (priceDataFollow.current?.controller === controller) {
      priceDataFollow.current = null;
    }
    if (priceDataSeq.current === seq) {
      setPriceData({ key, state: "done", outcome });
    }
  };

  const onLoadPriceData = async (): Promise<void> => {
    const market = choices.market;
    if (market === null || !canLoadPriceData(market, timeframe)) {
      return;
    }
    await followPriceData(priceDataKey(market, timeframe), (signal) => loadPriceData(market, timeframe, signal));
  };

  const onCheckPriceData = async (jobId: string, host: string): Promise<void> => {
    const market = choices.market;
    if (market === null) {
      return;
    }
    await followPriceData(priceDataKey(market, timeframe), (signal) => checkPriceData(jobId, host, signal));
  };

  const riskPct = riskCap?.status === "ready" ? riskCap.value : null;
  const riskAmount = riskPct !== null && balanceOk ? shareOf(choices.balance, String(riskPct)) : null;
  const lossAmount =
    choices.lossLimitPct !== "" && lossLimitOk && balanceOk
      ? shareOf(choices.balance, choices.lossLimitPct)
      : null;

  let body: ReactNode = null;
  let secondary: ReactNode = null;
  if (stepId === "strategy") {
    body = (
      <>
        {drafts.status === "loading" ? (
          <p className="kbot-guided-run__hint" role="status" data-testid="run-guided-strategies-loading">
            Loading your strategies…
          </p>
        ) : drafts.status === "failed" ? (
          <div className="kbot-guided-run__problem">
            <p role="alert" data-testid="run-guided-strategies-failed">
              Your strategies couldn&apos;t be loaded: {drafts.message}
            </p>
            <button type="button" onClick={() => setDraftsEpoch((epoch) => epoch + 1)}>
              Try again
            </button>
          </div>
        ) : strategies.length === 0 ? (
          <div className="kbot-guided-run__empty" data-testid="run-guided-strategies-empty">
            <p>
              No strategy is ready yet. Pick a free starter in Strategies or validate a draft of your own.
            </p>
            <div className="kbot-guided-run__row">
              <button type="button" className="kbot-guided-run__primary" onClick={onOpenStrategies}>
                Open Strategies
              </button>
              <button type="button" onClick={onAskKrell}>
                Ask Krell to draft one
              </button>
            </div>
          </div>
        ) : (
          <fieldset className="kbot-guided-run__choices" data-testid="run-guided-strategy-list">
            <legend className="kbot-guided-run__legend">Ready to run</legend>
            {strategies.map((row) => {
              const description = strategyDescription(row);
              return (
                <label
                  key={row.revision_id}
                  className="kbot-guided-run__choice"
                  data-testid={`run-guided-strategy-${row.revision_id}`}
                >
                  <input
                    type="radio"
                    name={`${ids}-strategy`}
                    value={row.revision_id}
                    checked={choices.revisionId === row.revision_id}
                    onChange={() => pickStrategy(row)}
                  />
                  <span className="kbot-guided-run__choice-text">
                    <span className="kbot-guided-run__choice-title">
                      {formatStrategyName(row.strategy_id, row.label) || "Untitled strategy"}
                    </span>
                    {description !== "" ? (
                      <span className="kbot-guided-run__choice-detail">{description}</span>
                    ) : null}
                  </span>
                </label>
              );
            })}
          </fieldset>
        )}
      </>
    );
    // Keep the route forward beside the choice, even with a large pack library.
    secondary = (
      <aside className="kbot-guided-run__extras" aria-label="Other ways to start">
        {installed.status === "ready" && installed.value.length > 0 ? (
          <div className="kbot-guided-run__installed" data-testid="run-guided-installed">
            <h3 className="kbot-guided-run__subhead">Installed packs</h3>
            <p className="kbot-guided-run__hint">
              Save and validate a pack in Strategies to run it here.
            </p>
            <ul className="kbot-guided-run__packs">
              {installed.value.map((row) => {
                const name = formatStrategyName(row.pack_id);
                // With no name but its slug, the slug is shown once, as the name.
                const slugOnly = name === row.pack_id;
                return (
                  <li key={row.pack_id}>
                    <span className={slugOnly ? "kbot-guided-run__mono" : undefined}>{name}</span>
                    {row.version !== null ? (
                      <span className="kbot-guided-run__choice-detail"> {row.version}</span>
                    ) : null}
                    {slugOnly ? null : (
                      <NameDetails strategyId={row.pack_id} testId={`run-guided-installed-details-${row.pack_id}`} />
                    )}
                  </li>
                );
              })}
            </ul>
            {/* With nothing to pick, the empty state above already offers it. */}
            {strategiesEmpty ? null : (
              <button type="button" onClick={onOpenStrategies}>
                Open Strategies
              </button>
            )}
          </div>
        ) : installed.status === "failed" ? (
          <p className="kbot-guided-run__hint" data-testid="run-guided-installed-failed">
            Installed packs couldn&apos;t be read: {installed.message}
          </p>
        ) : null}
        <p className="kbot-guided-run__rehearsal" data-testid="run-guided-rehearsal">
          <span>
            Try a rehearsal offline with simulated prices and a separate balance.
          </span>
          <button type="button" onClick={onOpenRehearsal}>
            Show it in Advanced
          </button>
        </p>
      </aside>
    );
  } else if (stepId === "market") {
    body =
      markets.length === 0 ? (
        <div className="kbot-guided-run__problem">
          <p className="kbot-guided-run__caution" data-testid="run-guided-no-market">
            This strategy has no supported market. Go back to pick another strategy or edit its market.
          </p>
          <button type="button" onClick={onOpenStrategies}>Open Strategies</button>
        </div>
      ) : (
        <>
          <fieldset className="kbot-guided-run__choices" data-testid="run-guided-market-list">
            <legend className="kbot-guided-run__legend">Markets in this strategy</legend>
            {markets.flatMap((market) => {
              const choice = (
                <label
                  key={`${market.venue}-${market.pair}`}
                  className="kbot-guided-run__choice"
                  data-testid={`run-guided-market-${market.venue}-${market.pair}`}
                >
                  <input
                    type="radio"
                    name={`${ids}-market`}
                    checked={sameMarket(market, choices.market)}
                    onChange={() => setChoices((current) => ({ ...current, market }))}
                  />
                  <span className="kbot-guided-run__choice-text">
                    <span className="kbot-guided-run__choice-title">{marketText(market)}</span>
                  </span>
                </label>
              );
              // The picked market's exact venue and symbol, one click away under its
              // one name, so the person can check what will be armed before arming.
              // Outside the label, so opening Details never picks a market.
              return sameMarket(market, choices.market)
                ? [
                    choice,
                    <div key={`details:${market.venue}|${market.pair}`} className="kbot-guided-run__choice-details">
                      <NameDetails venue={market.venue} pair={market.pair} testId="run-guided-market-details" />
                    </div>,
                  ]
                : [choice];
            })}
          </fieldset>
          {choices.market !== null && marketChosen && marketHasPriceSource ? (
            <p className="kbot-guided-run__hint" data-testid="run-guided-market-availability">
              {availability}
              {availability.includes("offline candle replay") ? (
                <>
                  {" "}
                  <a href={OFFLINE_REPLAY_DOCS} target="_blank" rel="noreferrer">
                    Offline replay instructions
                  </a>
                </>
              ) : null}
            </p>
          ) : null}
          {choices.market !== null && marketChosen && !marketHasPriceSource ? (
            canLoadPriceData(choices.market, timeframe) ? (
              <div
                className="kbot-guided-run__hint"
                data-testid="run-guided-market-availability"
                data-price-data={
                  priceDataHere === null
                    ? "idle"
                    : priceDataHere.state === "loading"
                      ? "loading"
                      : priceDataHere.outcome.status
                }
                aria-live="polite"
              >
                {additionalHistory && <p>{availability} Loading historical bars is optional.</p>}
                <p data-testid="run-guided-price-data-line">
                  {priceDataHere === null
                    ? `Krellbot hasn't checked this market's prices yet. Load price data asks ${
                        PRICE_DATA_HOSTS[choices.market.venue]
                      } for its last ${PRICE_DATA_BARS} closed price bars and saves them on this computer.`
                    : priceDataHere.state === "loading"
                      ? `Loading price data from ${PRICE_DATA_HOSTS[choices.market.venue]}…`
                      : priceDataWords(priceDataHere.outcome)}
                </p>
                {priceDataUnconfirmed !== null ? (
                  <button
                    type="button"
                    data-testid="run-guided-check-price-data"
                    onClick={() => void onCheckPriceData(priceDataUnconfirmed.jobId, priceDataUnconfirmed.host)}
                  >
                    Check again
                  </button>
                ) : priceDataHere !== null &&
                  priceDataHere.state === "done" &&
                  priceDataHere.outcome.status === "stored" ? null : (
                  <button
                    type="button"
                    data-testid="run-guided-load-price-data"
                    disabled={priceDataHere !== null && priceDataHere.state === "loading"}
                    aria-busy={priceDataHere !== null && priceDataHere.state === "loading"}
                    onClick={() => void onLoadPriceData()}
                  >
                    {priceDataHere === null
                      ? "Load price data"
                      : priceDataHere.state === "loading"
                        ? "Loading…"
                        : "Try again"}
                  </button>
                )}
              </div>
            ) : (
              <div className="kbot-guided-run__hint" data-testid="run-guided-market-availability" data-price-data="none">
                <p data-testid="run-guided-price-data-line">
                  Krellbot can&apos;t load this market&apos;s prices from here. Pick another market, or change the
                  strategy&apos;s market in Strategies.
                </p>
                <button type="button" data-testid="run-guided-open-strategies-for-market" onClick={onOpenStrategies}>
                  Open Strategies
                </button>
              </div>
            )
          ) : null}
          <p className="kbot-guided-run__hint" data-testid="run-guided-timeframe">
            Timeframe: {timeframeLine}. To change it, edit the strategy in Strategies.
          </p>
        </>
      );
  } else if (stepId === "limits") {
    const lossExample = example(choices.balance, choices.lossLimitPct);
    body = (
      <>
        <div className="kbot-guided-run__limits">
          <div className="kbot-guided-run__field">
            <label className="kbot-guided-run__label" htmlFor={`${ids}-balance`}>
              Paper balance
            </label>
            <input
              id={`${ids}-balance`}
              className="kbot-guided-run__input"
              data-testid="run-guided-balance"
              type="text"
              inputMode="decimal"
              aria-invalid={!balanceOk || undefined}
              aria-describedby={`${ids}-risk${!balanceOk ? ` ${ids}-balance-error` : ""}`}
              value={choices.balance}
              onChange={(event) => {
                const balance = event.target.value;
                setChoices((current) => ({ ...current, balance }));
              }}
            />
            {!balanceOk ? (
              <p id={`${ids}-balance-error`} className="kbot-guided-run__error" data-testid="run-guided-balance-error">
                Enter a plain amount above 0, for example 1000 or 250.50
              </p>
            ) : null}
            <p className="kbot-guided-run__hint" id={`${ids}-risk`} data-testid="run-guided-risk-cap">
              {riskCap === undefined || riskCap.status === "loading"
                ? "Reading this strategy's risk per buy…"
                : riskPct === null
                  ? "This strategy's risk per buy couldn't be read."
                  : `This strategy puts at most ${riskPct}% of the balance into each buy${
                      riskAmount !== null ? `, about ${riskAmount} at the start` : ""
                    }. Later buys use the current balance. Edit the strategy to change this limit.`}
            </p>
          </div>

          <div className="kbot-guided-run__field">
            <label className="kbot-guided-run__label" htmlFor={`${ids}-loss`}>
              Daily loss limit, % of the balance (optional)
            </label>
            <input
              id={`${ids}-loss`}
              className="kbot-guided-run__input"
              data-testid="run-guided-loss-limit"
              type="text"
              inputMode="decimal"
              aria-invalid={!lossLimitOk || undefined}
              aria-describedby={`${ids}-loss-explain${!lossLimitOk ? ` ${ids}-loss-error` : ""}`}
              value={choices.lossLimitPct}
              onChange={(event) => {
                const lossLimitPct = event.target.value;
                setChoices((current) => ({ ...current, lossLimitPct }));
              }}
            />
            <p id={`${ids}-loss-explain`} className="kbot-guided-run__hint" data-testid="run-guided-loss-limit-explain">
              If today&apos;s losses reach this share of the balance, the run stops buying until 00:00 UTC.
              Selling and stops keep working.{" "}
              {lossExample !== null
                ? `For example, ${lossExample.pct}% of ${groupThousands(lossExample.balance)} stops new buys for the day after a ${lossExample.amount} loss. `
                : ""}
              Leave it empty for no limit.
            </p>
            {!lossLimitOk ? (
              <p id={`${ids}-loss-error`} className="kbot-guided-run__error" data-testid="run-guided-loss-limit-error">
                Enter a percent above 0 and at most 100, e.g. 5 or 2.5
              </p>
            ) : null}
          </div>
        </div>

        <div className="kbot-guided-run__policy" data-testid="run-guided-policy">
          {policy.status === "loading" ? (
            <p className="kbot-guided-run__hint">Reading your limits…</p>
          ) : (
            <>
              {policyRead === null || !policyRead.ok ? (
                <p className="kbot-guided-run__hint">Your limits in {LIMITS_PLACE} couldn&apos;t be read.</p>
              ) : policyRead.invalid === null ? (
                <details className="kbot-guided-run__agent-limits">
                  <summary>Limits when Krell starts a run for you</summary>
                  <p className="kbot-guided-run__hint">
                    {`When Krell starts a paper run for you, it can use a balance of at most ${groupThousands(
                      policyRead.policy.agents.max_paper_balance,
                    )}, risk at most ${policyRead.policy.agents.max_risk_cap_pct}% per buy, and ${
                      policyRead.policy.agents.require_daily_loss_limit
                        ? "must set a daily loss limit"
                        : "doesn't need a daily loss limit"
                    }. You set these limits in ${LIMITS_PLACE}.`}
                  </p>
                </details>
              ) : null}
              {paperBlock !== null ? <PaperBlockLine block={paperBlock} /> : null}
              <LimitsButton onClick={onOpenAgentLimits} />
            </>
          )}
        </div>
      </>
    );
  } else {
    body = (
      <>
        <dl className="kbot-guided-run__review" data-testid="run-guided-review">
          <div className="kbot-guided-run__review-row">
            <dt>Strategy</dt>
            <dd>
              {formatStrategyName(selected?.strategy_id, selected?.label) || "Untitled strategy"}
              <NameDetails strategyId={selected?.strategy_id} testId="run-guided-review-strategy-details" />
            </dd>
          </div>
          <div className="kbot-guided-run__review-row">
            <dt>Market</dt>
            <dd>
              {choices.market !== null ? marketText(choices.market) : "none"}
              {choices.market !== null ? (
                <NameDetails
                  venue={choices.market.venue}
                  pair={choices.market.pair}
                  testId="run-guided-review-market-details"
                />
              ) : null}
            </dd>
          </div>
          <div className="kbot-guided-run__review-row">
            <dt>Timeframe</dt>
            <dd>{timeframeLine}</dd>
          </div>
          <div className="kbot-guided-run__review-row" data-testid="run-guided-review-balance">
            <dt>Paper balance</dt>
            <dd>
              {groupThousands(choices.balance)} <PaperTag />
            </dd>
          </div>
          <div className="kbot-guided-run__review-row" data-testid="run-guided-review-risk">
            <dt>Risk per buy</dt>
            <dd>
              {riskPct !== null ? (
                <>
                  At most {riskPct}%{riskAmount !== null ? `, about ${riskAmount} at the start` : ""} <PaperTag />
                </>
              ) : (
                "couldn't be read"
              )}
            </dd>
          </div>
          <div className="kbot-guided-run__review-row" data-testid="run-guided-review-loss-limit">
            <dt>Daily loss limit</dt>
            <dd>
              {choices.lossLimitPct !== "" ? (
                <>
                  {choices.lossLimitPct}%{lossAmount !== null ? `, new buys stop for the day after a ${lossAmount} loss` : ""}{" "}
                  <PaperTag />
                </>
              ) : (
                "Off"
              )}
            </dd>
          </div>
        </dl>
        {choices.market && <SpotStartContract venue={choices.market.venue} pair={choices.market.pair} timeframe={timeframe} />}
        {paperBlock !== null ? (
          <div className="kbot-guided-run__policy">
            <PaperBlockLine block={paperBlock} />
            <LimitsButton onClick={onOpenAgentLimits} />
          </div>
        ) : null}
        {policy.status === "loading" ? (
          <p className="kbot-guided-run__hint" role="status" data-testid="run-guided-policy-reading">
            Reading your limits…
          </p>
        ) : null}
        <SpotSummary bytes={revisionId ? packBytes[revisionId] : undefined} market={choices.market ?? undefined} />
        <p className="kbot-guided-run__hint" data-testid="run-guided-arm-note">
          {canArm
            ? availability.includes("offline candle replay")
              ? "Arming saves your setup. Only a file replay can check this market."
              : "Arming saves your setup. Check the run here to see whether automatic checks are on."
            : "Starting a paper run isn't available on this screen. Switch to Advanced to see why."}
        </p>
        {armState.kind === "refused" ? (
          <p className="kbot-guided-run__error" role="alert" data-testid="run-guided-arm-refused">
            The run didn&apos;t start: {trimEnd(armState.message)}. Go Back to change a choice, or arm it
            again.
          </p>
        ) : armState.kind === "unknown" || armState.kind === "checking" ? (
          <>
            <div className="kbot-guided-run__problem" role="alert" data-testid="run-guided-arm-unknown">
              <p className="kbot-guided-run__caution">
                Krellbot couldn&apos;t tell whether the run on {marketText(armState.sent.market)} started:{" "}
                {trimEnd(armState.message)}.{" "}
                {paperClient.getStatus
                  ? "Check the run before you arm again, so it never starts twice."
                  : "Check Run in Advanced before you arm again, so it never starts twice."}
              </p>
              {paperClient.getStatus ? (
                <button type="button" disabled={armState.kind === "checking"} onClick={() => void checkRun()}>
                  {armState.kind === "checking" ? "Checking…" : "Check the run"}
                </button>
              ) : null}
            </div>
            <SentMarketDetails market={armState.sent.market} />
          </>
        ) : armState.kind === "not-started" ? (
          <>
            <p className="kbot-guided-run__hint" role="status" data-testid="run-guided-arm-not-started">
              No run started on {marketText(armState.sent.market)}. You can arm again.
            </p>
            <SentMarketDetails market={armState.sent.market} />
          </>
        ) : null}
      </>
    );
  }

  // The last runs read failed, or is taking long: say so, wherever Guided is.
  const runsNote =
    runsError !== null ? (
      <div className="kbot-guided-run__problem" data-testid="run-guided-runs-failed">
        <p className="kbot-guided-run__caution">
          Krellbot couldn&apos;t check for paper runs going: {trimEnd(runsError)}.
        </p>
        <button type="button" onClick={() => setRunsEpoch((epoch) => epoch + 1)}>
          Try again
        </button>
      </div>
    ) : runsSlow ? (
      <div className="kbot-guided-run__problem" data-testid="run-guided-runs-slow">
        <p className="kbot-guided-run__caution">
          Checking for paper runs going is taking longer than usual.
        </p>
        <button type="button" onClick={() => setRunsEpoch((epoch) => epoch + 1)}>
          Try again
        </button>
      </div>
    ) : null;

  /** Step 1 for a new strategy, with the runs going left as they are. */
  const startAnother = (): void => {
    moved.current = true;
    setAddingRun(true);
    setStepIndex(0);
    setArmState({ kind: "idle" });
    setChoices((current) => ({ ...current, revisionId: null, market: null, lossLimitPct: "" }));
  };
  const backToRuns = (): void => {
    moved.current = true;
    setAddingRun(false);
  };

  const watchRow = watch?.kind === "one" ? watch.row : null;
  /**
   * The run's own address in Advanced, so the link also opens in a new tab:
   * the runs row's, or, before a runs read lists a run just armed, the same
   * address built from its market.
   */
  const advancedHref =
    watchRow?.detail_href ?? (watch?.kind === "one" ? runDetailHref(watch.market) : "/?view=workstation");
  const watchInAdvanced = (event: MouseEvent<HTMLAnchorElement>): void => {
    if (!plainClick(event)) {
      return;
    }
    event.preventDefault();
    // With the run's own link, Advanced opens on this market.
    if (watchRow !== null && onOpenRunInAdvanced) {
      onOpenRunInAdvanced(watchRow.detail_href, watchRow.venue, watchRow.pair);
    } else {
      onWatchInAdvanced();
    }
  };
  /** Where the controls Guided doesn't offer are: one run's watch step pauses new buys itself. */
  const advancedHint =
    watch?.kind === "count" && watch.count > 1
      ? "Pause new buys or stop a run in Advanced."
      : watch?.kind === "one" && typeof paperClient.pauseEntries === "function"
        ? "Resume new buys or stop the run in Advanced."
        : "Pause new buys or stop the run in Advanced.";

  if (showWatch || showChecking) {
    const watchText = watch !== null ? watchCopy(watch) : null;
    let watchBody: ReactNode = null;
    /** One run's "What your bot did and why", beside the run on a desktop and under it on a phone. */
    let activity: ReactNode = null;
    if (watch?.kind === "one") {
      const here = armedHere(watch.market);
      const watchKey = `${watch.market.venue}|${watch.market.pair}`;
      watchBody = (
        <WatchRunFacts
          key={watchKey}
          client={paperClient}
          market={watch.market}
          row={watch.row}
          label={here?.label ?? null}
          lossLimit={here?.lossLimit ?? null}
          strategies={drafts.status === "ready" ? drafts.value : null}
          loadTimeframe={loadTimeframe}
          onGone={onRunGone}
          onStatusMutated={onStatusMutated}
          pauses={pauses}
          onRunRead={(read) => setRunRead({ key: watchKey, read })}
        />
      );
      if (typeof paperClient.listForwardLedger === "function") {
        const read = runRead?.key === watchKey ? runRead.read : null;
        activity = (
          <WhatYourBotDid
            key={watchKey}
            client={paperClient as ForwardPaperLedgerClient}
            market={watch.market}
            packId={read?.packId ?? null}
            lastCheck={read?.lastCheck}
          />
        );
      }
    } else if (watch?.kind === "many") {
      watchBody = (
        <RunsList
          runs={watch.rows}
          client={paperClient}
          strategies={drafts.status === "ready" ? drafts.value : null}
          onOpenRunInAdvanced={onOpenRunInAdvanced}
        />
      );
    }
    return (
      <section
        ref={sectionRef}
        className="kbot-guided-run"
        data-testid="run-guided"
        data-guided-step={viewId}
        aria-labelledby={`${ids}-title`}
      >
        {runsNote}
        {watchText !== null ? (
          <p className="kbot-guided-run__progress" data-testid="run-guided-progress">
            {watchText.progress}
          </p>
        ) : null}
        <h2
          // A new view mounts a new title, so focusing it is announced.
          key={`title-${viewId}`}
          id={`${ids}-title`}
          ref={titleRef}
          tabIndex={-1}
          className="kbot-guided-run__title"
          data-testid="run-guided-title"
        >
          {watchText !== null ? watchText.title : "Paper runs"}
        </h2>
        {watchText !== null ? (
          <p className="kbot-guided-run__explain" data-testid="run-guided-explain">
            {watchText.explain}
          </p>
        ) : (
          <p className="kbot-guided-run__hint" role="status" data-testid="run-guided-loading">
            Checking for paper runs already going…
          </p>
        )}
        {watch !== null ? (
          <div
            className={`kbot-guided-run__body kbot-guided-run__watch${
              activity !== null ? " kbot-guided-run__watch--with-activity" : ""
            }`}
            data-testid="run-guided-running"
          >
            <WatchRunColumn beside={activity !== null}>
              {watchBody}
              {watch.kind !== "many" || canArm ? (
                <div className="kbot-guided-run__nav">
                  {watch.kind !== "many" ? <p className="kbot-guided-run__hint">{advancedHint}</p> : null}
                  {canArm ? (
                    <button
                      type="button"
                      className="kbot-guided-run__back"
                      data-testid="run-guided-start-another"
                      onClick={startAnother}
                    >
                      Start another paper run
                    </button>
                  ) : null}
                  {watch.kind !== "many" ? (
                    <a
                      className="kbot-guided-run__link"
                      href={advancedHref}
                      data-testid="run-guided-advanced-link"
                      onClick={watchInAdvanced}
                    >
                      See every detail in Advanced
                    </a>
                  ) : null}
                </div>
              ) : null}
            </WatchRunColumn>
            {activity}
          </div>
        ) : null}
      </section>
    );
  }

  return (
    <section
      ref={sectionRef}
      className="kbot-guided-run"
      data-testid="run-guided"
      data-guided-step={stepId}
      aria-labelledby={`${ids}-title`}
    >
      {runsNote}
      <div className="kbot-guided-run__outline">
        <p className="kbot-guided-run__progress" data-testid="run-guided-progress">
          Step {stepIndex + 1} of {GUIDED_STEPS.length}
        </p>
        <ol className="kbot-guided-run__steps" aria-label="Crypto paper run setup">
          {GUIDED_STEPS.map((step, index) => (
            <li key={step} aria-current={step === stepId ? "step" : undefined} data-complete={index < stepIndex}>
              {STEP_COPY[step].label}
            </li>
          ))}
        </ol>
      </div>
      <h2
        // A new view mounts a new title, so focusing it is announced.
        key={`title-${viewId}`}
        id={`${ids}-title`}
        ref={titleRef}
        tabIndex={-1}
        className="kbot-guided-run__title"
        data-testid="run-guided-title"
      >
        {copy.title}
      </h2>
      <p className="kbot-guided-run__explain" data-testid="run-guided-explain">
        {copy.explain}
      </p>
      <div className="kbot-guided-run__body" key={`body-${stepId}`}>
        {body}
      </div>
      <div className="kbot-guided-run__nav" hidden={stepId === "strategy" && strategiesEmpty && !addingRun}>
        {stepIndex === 0 && addingRun && watch !== null ? (
          <button
            type="button"
            className="kbot-guided-run__back"
            data-testid="run-guided-back"
            disabled={armBusy}
            onClick={backToRuns}
          >
            Back to your runs
          </button>
        ) : (
          <button
            type="button"
            className="kbot-guided-run__back"
            data-testid="run-guided-back"
            disabled={stepIndex === 0 || armBusy}
            onClick={() => go(-1)}
          >
            Back
          </button>
        )}
        {stepId === "review" ? (
          <button
            ref={armRef}
            type="button"
            className="kbot-guided-run__primary"
            data-testid="run-guided-arm"
            aria-busy={armBusy}
            disabled={!armReady}
            onClick={() => void armNow()}
          >
            {armState.kind === "pending" ? "Arming…" : "Arm on paper"}
          </button>
        ) : (
          <button
            type="button"
            className="kbot-guided-run__primary"
            data-testid="run-guided-next"
            title={stepId === "limits" ? "Review your choices" : STEP_COPY[GUIDED_STEPS[stepIndex + 1]].title}
            disabled={!canContinue[stepId]}
            onClick={() => go(1)}
          >
            Next
          </button>
        )}
      </div>
      {secondary}
    </section>
  );
}
