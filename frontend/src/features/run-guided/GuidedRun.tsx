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
 * Nothing here arms a run: review ends at a disabled "Arm on paper", which
 * M39.13 wires to the existing paper-arm confirmation, then adds a watch step.
 */
import { useEffect, useId, useRef, useState, type JSX, type ReactNode } from "react";
import type { PaperArmDraftSummary, PaperClient } from "../paper/client";
import { paperMarketAvailability } from "../paper/marketAvailability";
import { isValidLossLimitPct } from "../paper/StatusPanel";
import type { PackLibraryClient, PackRow } from "../packs/client";
import type { LibraryClient } from "../strategies/libraryClient";
import { loadUserPolicy, type PolicyRead } from "../settings/userPolicyClient";
import {
  GUIDED_STEPS,
  armableMarkets,
  initialGuidedBalance,
  isUsableBalance,
  marketText,
  percentOf,
  riskCapFromPack,
  runnableStrategies,
  sameMarket,
  strategyDescription,
  timeframeWords,
  type GuidedChoices,
  type GuidedStepId,
} from "./guidedSteps";
import "./RunGuided.signal.css";

export type GuidedRunProps = {
  paperClient: Pick<PaperClient, "listOwnedDrafts">;
  packsClient: Pick<PackLibraryClient, "listInstalled">;
  libraryClient: Pick<LibraryClient, "getJson">;
  /** Defaults to the Settings → Agents & limits client. */
  loadPolicy?: () => Promise<PolicyRead>;
  /** Paper runs already going (from the shell's operations read). */
  armedRunCount?: number;
  onOpenStrategies(): void;
  onAskKrell(): void;
  onOpenAgentLimits(): void;
  onWatchInAdvanced(): void;
  /** Show Advanced, where the built-in synthetic rehearsal lives. */
  onOpenRehearsal(): void;
};

type Load<T> =
  | { status: "loading" }
  | { status: "failed"; message: string }
  | { status: "ready"; value: T };

const LIMITS_PLACE = "Settings → Agents & limits";
/** The same instructions the Advanced arm form links for replay markets. */
const OFFLINE_REPLAY_DOCS = "https://github.com/d4rkpr10r-Labs/krellbot/blob/main/docs/paper.md#run-a-tick";

const STEP_COPY: Record<GuidedStepId, { title: string; explain: string }> = {
  strategy: {
    title: "Pick a strategy",
    explain:
      "A strategy is a set of rules that decides when to buy and when to sell. Only strategies that passed their check in Strategies can run, so those are the ones listed here.",
  },
  market: {
    title: "Pick a market",
    explain:
      "The market is the coin pair the strategy trades, on one exchange. The note under your choice says how the run gets that market's prices.",
  },
  limits: {
    title: "Set the balance and limits",
    explain:
      "The paper balance is pretend money the run starts with. Nothing real is bought or sold, and the money never leaves this computer.",
  },
  review: {
    title: "Review",
    explain:
      "Check your choices before the run starts. Everything here is paper: pretend money and simulated trades, with no real orders.",
  },
};

function errorText(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason);
}

/** The example amounts in the plain explanations: the person's own, else 10% of 1000. */
function example(balance: string, pct: string): { balance: string; pct: string; amount: string } {
  const b = isUsableBalance(balance) ? balance : "1000";
  const p = isValidLossLimitPct(pct) ? pct : "10";
  return { balance: b, pct: p, amount: percentOf(b, p) ?? "" };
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
  armedRunCount = 0,
  onOpenStrategies,
  onAskKrell,
  onOpenAgentLimits,
  onWatchInAdvanced,
  onOpenRehearsal,
}: GuidedRunProps): JSX.Element {
  const ids = useId();
  const [stepIndex, setStepIndex] = useState(0);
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
  const [riskCaps, setRiskCaps] = useState<Record<string, Load<number | null>>>({});
  const titleRef = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);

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

  useEffect(() => {
    // Moving between steps puts focus on the new step's title, never on first show.
    if (moved.current) {
      moved.current = false;
      titleRef.current?.focus();
    }
  }, [stepIndex]);

  const stepId = GUIDED_STEPS[stepIndex];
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
    setStepIndex((index) => Math.min(GUIDED_STEPS.length - 1, Math.max(0, index + delta)));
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

  const riskPct = riskCap?.status === "ready" ? riskCap.value : null;
  const riskAmount = riskPct !== null && balanceOk ? percentOf(choices.balance, String(riskPct)) : null;
  const lossAmount =
    choices.lossLimitPct !== "" && lossLimitOk && balanceOk
      ? percentOf(choices.balance, choices.lossLimitPct)
      : null;

  let body: ReactNode = null;
  if (stepId === "strategy") {
    body = (
      <>
        {drafts.status === "loading" ? (
          <p className="kbot-guided-run__hint" data-testid="run-guided-strategies-loading">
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
              You don&apos;t have a strategy that&apos;s ready to run yet. Open Strategies to pick a free
              starter or check one of your own, or ask Krell to draft one.
            </p>
            <div className="kbot-guided-run__row">
              <button type="button" onClick={onOpenStrategies}>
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
                    <span className="kbot-guided-run__choice-title">{row.label || "Untitled strategy"}</span>
                    {description !== "" ? (
                      <span className="kbot-guided-run__choice-detail">{description}</span>
                    ) : null}
                  </span>
                </label>
              );
            })}
          </fieldset>
        )}
        {installed.status === "ready" && installed.value.length > 0 ? (
          <div className="kbot-guided-run__installed" data-testid="run-guided-installed">
            <h3 className="kbot-guided-run__subhead">Installed packs</h3>
            <p className="kbot-guided-run__hint">
              Installed packs can&apos;t run until they are saved and checked in Strategies.
            </p>
            <ul className="kbot-guided-run__packs">
              {installed.value.map((row) => (
                <li key={row.pack_id}>
                  <span className="kbot-guided-run__mono">{row.pack_id}</span>
                  {row.version !== null ? (
                    <span className="kbot-guided-run__choice-detail"> {row.version}</span>
                  ) : null}
                </li>
              ))}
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
            Want to see a run first? Advanced has a built-in Synthetic paper rehearsal on simulated data.
          </span>
          <button type="button" onClick={onOpenRehearsal}>
            Show it in Advanced
          </button>
        </p>
      </>
    );
  } else if (stepId === "market") {
    body =
      markets.length === 0 ? (
        <p className="kbot-guided-run__caution" data-testid="run-guided-no-market">
          This strategy doesn&apos;t name a market a paper run can use. Pick another strategy, or change
          its market in Strategies.
        </p>
      ) : (
        <>
          <fieldset className="kbot-guided-run__choices" data-testid="run-guided-market-list">
            <legend className="kbot-guided-run__legend">Markets in this strategy</legend>
            {markets.map((market) => (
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
            ))}
          </fieldset>
          {choices.market !== null && marketChosen ? (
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
          <p className="kbot-guided-run__hint" data-testid="run-guided-timeframe">
            Timeframe: {timeframeLine}. To change it, edit the strategy in Strategies.
          </p>
        </>
      );
  } else if (stepId === "limits") {
    const lossExample = example(choices.balance, choices.lossLimitPct);
    body = (
      <>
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
            aria-describedby={!balanceOk ? `${ids}-balance-error` : undefined}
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
        </div>

        <div className="kbot-guided-run__field" data-testid="run-guided-risk-cap">
          <p className="kbot-guided-run__label">Risk per buy</p>
          <p className="kbot-guided-run__hint">
            {riskCap === undefined || riskCap.status === "loading"
              ? "Reading this strategy's risk per buy…"
              : riskPct === null
                ? "This strategy's risk per buy couldn't be read."
                : `This strategy puts at most ${riskPct}% of the balance into each buy${
                    riskAmount !== null ? `, about ${riskAmount} at the start` : ""
                  }. Later buys are sized from what the run holds then. To change it, edit the strategy in Strategies.`}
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
            Selling and stops keep working. For example, {lossExample.pct}% of {lossExample.balance} stops
            new buys for the day after a {lossExample.amount} loss. Leave it empty for no limit.
          </p>
          {!lossLimitOk ? (
            <p id={`${ids}-loss-error`} className="kbot-guided-run__error" data-testid="run-guided-loss-limit-error">
              Enter a percent above 0 and at most 100, e.g. 5 or 2.5
            </p>
          ) : null}
        </div>

        <div className="kbot-guided-run__policy" data-testid="run-guided-policy">
          {policy.status === "loading" ? (
            <p className="kbot-guided-run__hint">Reading your limits…</p>
          ) : (
            <>
              {policyRead === null || !policyRead.ok ? (
                <p className="kbot-guided-run__hint">Your limits in {LIMITS_PLACE} couldn&apos;t be read.</p>
              ) : policyRead.invalid === null ? (
                <p className="kbot-guided-run__hint">
                  {`When Krell starts a paper run for you, it can use a balance of at most ${
                    policyRead.policy.agents.max_paper_balance
                  }, risk at most ${policyRead.policy.agents.max_risk_cap_pct}% per buy, and ${
                    policyRead.policy.agents.require_daily_loss_limit
                      ? "must set a daily loss limit"
                      : "doesn't need a daily loss limit"
                  }. You set these limits in ${LIMITS_PLACE}.`}
                </p>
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
            <dd>{selected?.label || "Untitled strategy"}</dd>
          </div>
          <div className="kbot-guided-run__review-row">
            <dt>Market</dt>
            <dd>{choices.market !== null ? marketText(choices.market) : "none"}</dd>
          </div>
          <div className="kbot-guided-run__review-row">
            <dt>Timeframe</dt>
            <dd>{timeframeLine}</dd>
          </div>
          <div className="kbot-guided-run__review-row" data-testid="run-guided-review-balance">
            <dt>Paper balance</dt>
            <dd>
              {choices.balance} <PaperTag />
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
        {paperBlock !== null ? (
          <div className="kbot-guided-run__policy">
            <PaperBlockLine block={paperBlock} />
            <LimitsButton onClick={onOpenAgentLimits} />
          </div>
        ) : null}
        <p className="kbot-guided-run__hint" data-testid="run-guided-arm-note">
          Arming from Guided isn&apos;t ready yet. To start this run now, switch to Advanced above.
        </p>
      </>
    );
  }

  return (
    <section
      className="kbot-guided-run"
      data-testid="run-guided"
      data-guided-step={stepId}
      aria-labelledby={`${ids}-title`}
    >
      {armedRunCount > 0 ? (
        <p className="kbot-guided-run__running" role="status" data-testid="run-guided-running">
          You have a paper run going.{" "}
          <button type="button" onClick={onWatchInAdvanced}>
            Watch it in Advanced
          </button>
        </p>
      ) : null}
      <p className="kbot-guided-run__progress" data-testid="run-guided-progress">
        Step {stepIndex + 1} of {GUIDED_STEPS.length}
      </p>
      <h2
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
      <div className="kbot-guided-run__body">{body}</div>
      <div className="kbot-guided-run__nav">
        <button
          type="button"
          className="kbot-guided-run__back"
          data-testid="run-guided-back"
          disabled={stepIndex === 0}
          onClick={() => go(-1)}
        >
          Back
        </button>
        {stepId === "review" ? (
          <button type="button" className="kbot-guided-run__primary" data-testid="run-guided-arm" disabled>
            Arm on paper
          </button>
        ) : (
          <button
            type="button"
            className="kbot-guided-run__primary"
            data-testid="run-guided-next"
            disabled={!canContinue[stepId]}
            onClick={() => go(1)}
          >
            Next
          </button>
        )}
      </div>
    </section>
  );
}
