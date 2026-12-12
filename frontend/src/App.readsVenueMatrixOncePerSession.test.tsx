/**
 * The workstation reads the engine's venue capability matrix once for each
 * session the engine has answered for, and forgets it when a new session
 * starts (M32.2).
 *
 * Nothing is read before the engine answers the session's release read, so
 * the matrix request never goes out without a working session. A read from
 * an earlier session never outlives it, and an answer still on its way from
 * one is dropped. A read that fails leaves the build's own answers, which
 * are the answers the workstation gave before it read the matrix.
 *
 * Fake fetch and fake clients only: no network, no keys, no orders.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { JSX } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { App, VenueCapabilityMatrixLoader } from "./App";
import type { LiveWizardHonesty } from "./features/onboarding/client";
import { paperMarketAvailability, paperPairOptions } from "./features/paper/marketAvailability";
import {
  forgetVenueCapabilityMatrix,
  qualifiedLiveVenues,
  venueCapabilityMatrixRead,
  type VenueCapability,
} from "./markets/qualifiedLiveVenues";
import { ReleasePolicyProvider, useReleasePolicy } from "./release/ReleasePolicyProvider";

vi.mock("./session", () => ({
  redeemBootstrap: (): Promise<void> => Promise.resolve(),
  recoverCsrf: (): Promise<boolean> => Promise.resolve(true),
  getCsrf: (): string => "test-csrf",
}));

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

beforeEach(() => {
  window.localStorage.clear();
  window.history.pushState({}, "", "/");
});

afterEach(() => {
  cleanup();
  forgetVenueCapabilityMatrix();
  window.localStorage.clear();
  window.history.pushState({}, "", "/");
  document.head.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const MATRIX_PATH = "/api/v1/venues/capabilities";

function record(venue: string, qualified: boolean): VenueCapability {
  return {
    venue,
    region: "global endpoint only",
    paper: true,
    live: { qualified, paper_only: !qualified },
    public_data: { scheduled: true, host: `api.${venue}.example` },
    research: { batch: qualified, load_candles: true },
    keys: { web_onboarding: qualified },
    preflight: { supported: qualified, web_live_arm: qualified },
    stop: {
      capability: "unsupported",
      mechanism: "orders_disabled",
      qualification: "unqualified",
      limit_buffer_bps: null,
      expiry_seconds: null,
    },
  };
}

/** A matrix whose live-qualified venues are `qualified`, beside MEXC. */
function matrix(...qualified: string[]) {
  return {
    schema_version: "1",
    venues: [...qualified.map((venue) => record(venue, true)), record("mexc", false)],
  };
}

/** The release read's answer, as the engine's trust route gives it. */
const TRUST_BODY = { schema_version: "1", paper_only_release: true, release_policy_message: null };

function trustView(): LiveWizardHonesty {
  return {
    schema_version: "1",
    trust: {
      home: "/tmp/krellbot-home",
      home_mode: "0o700",
      home_mode_ok: true,
      keychain_backend: "FakeKeyring",
      keychain_ok: true,
      posture_ok: true,
      posture_warning: null,
      bind: "127.0.0.1",
      live_arm_ui_allowed: false,
      trade_only_required: true,
    },
    paper_only_release: true,
    release_policy: null,
    release_policy_code: null,
    release_policy_message: null,
    live_grant_active: false,
    live_grant: { active: false, expires_at: null, grants: [] },
    live_ready: false,
    live_arm_ui_allowed: false,
    trade_only_required: true,
    license_required_for_exchange: false,
    keys_leave_machine: false,
  };
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

/** One matrix request the test answers when it chooses. */
type HeldRequest = {
  answer: (payload: unknown, status?: number) => void;
  /** True once the workstation has read the answer's body. */
  consumed: () => boolean;
};

type Engine = {
  /** Every request, as "METHOD /path". */
  requests: string[];
  /** The matrix requests, oldest first. */
  matrixRequests: HeldRequest[];
};

/**
 * A fake engine. The trust route answers with `trust()`; each matrix request
 * waits for the test unless `matrixAnswer` answers it at once. Every other
 * route answers 404, as an unused route would.
 */
function fakeEngine(
  options: {
    trust?: () => Promise<Response>;
    matrixAnswer?: { payload: unknown; status: number };
  } = {},
): Engine {
  const engine: Engine = { requests: [], matrixRequests: [] };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      const path = new URL(url, "http://127.0.0.1").pathname;
      engine.requests.push(`${init?.method ?? "GET"} ${path}`);
      if (path === "/api/v1/trust") {
        return options.trust ? options.trust() : Response.json(TRUST_BODY);
      }
      if (path === MATRIX_PATH) {
        let consumed = false;
        const reply = deferred<Response>();
        engine.matrixRequests.push({
          answer: (payload, status = 200) => {
            const response = Response.json(payload, { status });
            const json = response.json.bind(response);
            response.json = async () => {
              const body: unknown = await json();
              consumed = true;
              return body;
            };
            reply.resolve(response);
          },
          consumed: () => consumed,
        });
        if (options.matrixAnswer) {
          engine.matrixRequests[engine.matrixRequests.length - 1].answer(
            options.matrixAnswer.payload,
            options.matrixAnswer.status,
          );
        }
        return reply.promise;
      }
      return Response.json({ detail: "unused" }, { status: 404 });
    }),
  );
  return engine;
}

/** Let every answer already given run to its end. */
async function settle(): Promise<void> {
  await act(async () => {
    for (let turn = 0; turn < 5; turn += 1) {
      await new Promise((resolve) => setTimeout(resolve, 0));
    }
  });
}

/** Answer a held matrix request and wait until the workstation has handled it. */
async function answer(request: HeldRequest, payload: unknown, status = 200): Promise<void> {
  request.answer(payload, status);
  await waitFor(() => expect(request.consumed()).toBe(true));
  await settle();
}

function matrixRequestCount(engine: Engine): number {
  return engine.requests.filter((request) => request === `GET ${MATRIX_PATH}`).length;
}

// Markets the build's own lists answer for: scheduled, replay, a one-hour pair, an unknown venue.
const MARKETS: ReadonlyArray<readonly [string, string, string]> = [
  ["kraken", "XXBTZUSD", "4h"],
  ["kraken", "ETHUSD", "4h"],
  ["coinbase", "ETH-USD", "1h"],
  ["mexc", "BTCUSDT", "1h"],
  ["pionex", "BTC-USDT", "1h"],
  ["binance", "BTCUSDT", "1d"],
  ["examplex", "BTCUSDT", "1h"],
];

describe("the workstation reads the venue matrix once per session", () => {
  it("reads it once, and only after the engine has answered for the session", async () => {
    const trustAnswer = deferred<Response>();
    const engine = fakeEngine({ trust: () => trustAnswer.promise });
    const { rerender } = render(<App />);

    await waitFor(() => expect(engine.requests).toContain("GET /api/v1/trust"));
    await settle();
    expect(matrixRequestCount(engine)).toBe(0);
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });

    trustAnswer.resolve(Response.json(TRUST_BODY));
    await waitFor(() => expect(engine.matrixRequests).toHaveLength(1));
    await answer(engine.matrixRequests[0], matrix("kraken", "coinbase"));

    expect(venueCapabilityMatrixRead().state).toBe("read");
    expect(qualifiedLiveVenues()).toEqual(["kraken", "coinbase"]);

    rerender(<App />);
    await settle();
    expect(matrixRequestCount(engine)).toBe(1);
  });

  it("reads nothing while the engine has not answered for the session", async () => {
    const engine = fakeEngine({
      trust: async () => Response.json({ detail: "session required" }, { status: 403 }),
    });
    render(<App />);

    await waitFor(() => expect(engine.requests).toContain("GET /api/v1/trust"));
    await settle();

    expect(matrixRequestCount(engine)).toBe(0);
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    expect(qualifiedLiveVenues()).toEqual([]);
  });

  it.each([404, 503])("keeps the build's own answers when the read fails with %i", async (status) => {
    const before = MARKETS.map(([venue, pair, timeframe]) => [
      paperMarketAvailability(venue, pair, timeframe),
      paperPairOptions(venue),
    ]);
    const engine = fakeEngine({ matrixAnswer: { payload: { detail: "not found" }, status } });
    render(<App />);

    await waitFor(() => expect(venueCapabilityMatrixRead()).toEqual({ state: "failed" }));
    expect(matrixRequestCount(engine)).toBe(1);

    expect(
      MARKETS.map(([venue, pair, timeframe]) => [
        paperMarketAvailability(venue, pair, timeframe),
        paperPairOptions(venue),
      ]),
    ).toEqual(before);
    expect(paperMarketAvailability("mexc", "BTCUSDT", "1h")).toBe(
      "Scheduled public prices are available for this market.",
    );
    expect(qualifiedLiveVenues()).toEqual([]);
  });
});

/** Starts a new shell session, as a reconnect or a recovery does. */
function NewSession(): JSX.Element {
  const { renewSession } = useReleasePolicy();
  return (
    <button type="button" onClick={renewSession}>
      new session
    </button>
  );
}

let renewSessionNow: () => void = () => undefined;

/** Hands out the provider's `renewSession`, for a recovery that does not start from a click. */
function RenewSessionHandle(): null {
  renewSessionNow = useReleasePolicy().renewSession;
  return null;
}

describe("a new session forgets the matrix and reads it again", () => {
  it("drops the earlier read at once, drops a late answer, and reads again once the engine answers", async () => {
    const engine = fakeEngine();
    const secondSession = deferred<LiveWizardHonesty>();
    const getTrust = vi
      .fn<() => Promise<LiveWizardHonesty>>()
      .mockResolvedValueOnce(trustView())
      .mockReturnValueOnce(secondSession.promise)
      .mockResolvedValueOnce(trustView());
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <VenueCapabilityMatrixLoader />
        <NewSession />
      </ReleasePolicyProvider>,
    );

    // The first session: read.
    await waitFor(() => expect(engine.matrixRequests).toHaveLength(1));
    await answer(engine.matrixRequests[0], matrix("kraken", "coinbase"));
    expect(qualifiedLiveVenues()).toEqual(["kraken", "coinbase"]);

    // A new session: the read is gone at once, and nothing is read until the engine answers.
    fireEvent.click(screen.getByRole("button", { name: "new session" }));
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    await settle();
    expect(getTrust).toHaveBeenCalledTimes(2);
    expect(engine.matrixRequests).toHaveLength(1);

    await act(async () => {
      secondSession.resolve(trustView());
    });
    await waitFor(() => expect(engine.matrixRequests).toHaveLength(2));

    // Another session starts while that read is on its way: its answer is dropped.
    fireEvent.click(screen.getByRole("button", { name: "new session" }));
    await waitFor(() => expect(engine.matrixRequests).toHaveLength(3));
    await answer(engine.matrixRequests[1], matrix("kraken", "coinbase"));
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    expect(qualifiedLiveVenues()).toEqual([]);

    // The current session's answer is the read.
    await answer(engine.matrixRequests[2], matrix("kraken"));
    expect(venueCapabilityMatrixRead().state).toBe("read");
    expect(qualifiedLiveVenues()).toEqual(["kraken"]);
    expect(matrixRequestCount(engine)).toBe(3);
  });

  it("reads again when the engine answers the new session before the workstation shows it", async () => {
    const engine = fakeEngine();
    const getTrust = vi.fn<() => Promise<LiveWizardHonesty>>().mockResolvedValue(trustView());
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <VenueCapabilityMatrixLoader />
        <RenewSessionHandle />
      </ReleasePolicyProvider>,
    );
    await waitFor(() => expect(engine.matrixRequests).toHaveLength(1));
    await answer(engine.matrixRequests[0], matrix("kraken", "coinbase"));

    // A recovery outside any click; the engine answers for the new session at once,
    // so the workstation renders the new session already answered.
    await act(async () => {
      renewSessionNow();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(getTrust).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(engine.matrixRequests).toHaveLength(2));
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    await answer(engine.matrixRequests[1], matrix("kraken"));
    expect(qualifiedLiveVenues()).toEqual(["kraken"]);
  });
});
