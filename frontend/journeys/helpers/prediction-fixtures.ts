/**
 * Deterministic prediction-market fixtures for J12: fixture files and
 * fixture ticks. Nothing here clicks the workstation.
 *
 * The scenario's guarded workstation runs with `predictionVenueFixtures`
 * (tests/fakes/prediction_workstation.py). It serves one Kalshi market,
 * KXTEST-26DEC-T42, with a fixed book: YES asks 0.50 and NO asks 0.60, 20
 * contracts each. Its event clock starts at FIXTURE_CLOCK_START_MS and moves
 * forward one second per provider read. Its `market-final` file finalizes the
 * market with a YES result.
 *
 * - `predictionPackFile` builds a version 2 strategy pack for that market
 *   from the committed tests/fixtures/predictions/probability-edge-v2.json.
 * - `finalizeFixtureMarket` writes the workstation fixture's `market-final`.
 * - `tickPredictionFixture` ticks one run with a scripted fixture market for
 *   the steps the workstation fixture cannot show (prediction_fixture_tick.py).
 *
 * All of it is fixture data on a local paper account, never market performance.
 */
import {expect, test} from "@playwright/test";
import {readFileSync, writeFileSync} from "node:fs";
import {join} from "node:path";
import {runGuardedCli, type JourneyScope} from "../../e2e/journey-harness/journey-harness";
import {REPO_ROOT} from "../../e2e/journey-harness/spawn-layer";

export const KALSHI_FIXTURE_MARKET = "KXTEST-26DEC-T42";
/** NOW in tests/test_polymarket_public_binary_markets.py, where the fixture clock starts. */
export const FIXTURE_CLOCK_START_MS = 1_796_256_000_000;
const HOUR_MS = 3_600_000;

export type PredictionPackFixture = {
  id: string;
  probabilityYes: string;
  minimumEdge: string;
  perOrderContracts: string;
  /** Used for the per-market and per-run capital caps and the maximum loss. */
  capital: string;
  source: string;
};

/** A pack file for the fixture Kalshi market, as the person would choose it from disk. */
export function predictionPackFile(fixture: PredictionPackFixture) {
  const pack = JSON.parse(readFileSync(join(REPO_ROOT, "tests/fixtures/predictions/probability-edge-v2.json"), "utf8"));
  pack.id = fixture.id;
  pack.market = {provider: "kalshi", market_id: KALSHI_FIXTURE_MARKET};
  pack.minimum_edge = fixture.minimumEdge;
  Object.assign(pack.forecast, {
    probability_yes: fixture.probabilityYes,
    source: fixture.source,
    // Current on the fixture clock, and for any fixture tick started within the hour before it.
    as_of_ms: FIXTURE_CLOCK_START_MS - HOUR_MS,
    expires_at_ms: FIXTURE_CLOCK_START_MS + 24 * HOUR_MS,
  });
  Object.assign(pack.risk, {
    per_order_contracts: fixture.perOrderContracts,
    per_market_capital: fixture.capital,
    per_run_capital: fixture.capital,
    max_loss: fixture.capital,
  });
  return {name: fixture.id + ".json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(pack))};
}

/** The workstation fixture reports the market finalized with a YES result from its next read. */
export function finalizeFixtureMarket(journey: JourneyScope): void {
  writeFileSync(join(journey.workstation.homeDir, "market-final"), "");
}

export type FixtureTickScenario = "thin-book" | "closed" | "determined";
/** The engine's reply: the run's decision and its paper account, as the workstation would serve them. */
export type FixtureTickReply = {
  last_decision: {status: string; reason?: string; pack_revision: string};
  account: {
    cash: string; available: string; reserved: string;
    orders: Array<{status: string; filled: string; requested: string}>;
    positions: Array<{leg: string; quantity: string; status: string; evidence?: {lifecycle: string; result: string; value: string | null}}>;
  };
};

/**
 * Tick `runId` once through the prediction engine, in this scenario's home and
 * under the harness's socket guard, against a scripted fixture market whose
 * clock starts `msBeforeFixtureStart` before the workstation's. Call them in
 * clock order, and only before the workstation has recorded a fill or a closed
 * market for this run's market.
 */
export function tickPredictionFixture(journey: JourneyScope, runId: string, requestId: string,
  scenario: FixtureTickScenario, msBeforeFixtureStart: number): FixtureTickReply {
  if (!/^J12\.\d+\b/.test(test.info().title)) throw new Error("Scripted prediction fixture ticks are authorized only in J12.x");
  const result = runGuardedCli(
    ["frontend/journeys/helpers/prediction_fixture_tick.py", runId, requestId, scenario, String(msBeforeFixtureStart)],
    {home: journey.workstation.homeDir, commandLog: journey.workstation.commandLog},
  );
  expect(result.status, result.stderr + result.stdout).toBe(0);
  return JSON.parse(result.stdout) as FixtureTickReply;
}
