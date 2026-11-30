/**
 * Several paper runs (M39.40, finding B7).
 *
 * - Starting another run from Paper status ("Start another paper run", or the
 *   form Library → Open in Run opens) shows that new run, not the first one.
 *   The arm's one follow-up read is for the new run, and the form folds back
 *   with focus on Paper status's title. A new request for a market (the
 *   shell's `selectRequest`) still wins over the run it followed.
 * - A run stopped somewhere else (the fleet, the armed records) comes into
 *   view on Run's refresh signal: "Showing 1 of N" counts what is left, and
 *   when the stopped run was the one shown, Paper status follows another
 *   running one with the same note as its own Stop (M39.30), without taking
 *   focus from where the person stopped it.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperArmDraftSummary, PaperArmInput, PaperClient, PaperStatus, PaperStatusSelect } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

type Run = { venue: string; pair: string; pack_id: string };

const SOL: Run = { venue: "kraken", pair: "SOLUSD", pack_id: "mode-dca" };
const ETH: Run = { venue: "coinbase", pair: "ETH-USD", pack_id: "x-eth-breakout" };
const BTC: Run = { venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma-cross" };

const ethDraft: PaperArmDraftSummary = {
  revision_id: "rev-eth",
  strategy_id: "strat-eth",
  state: "validated",
  runnable: true,
  label: "ETH range breakout",
  pair: "ETH-USD",
  timeframe: "1h",
  markets: [{ venue: "coinbase", pair: "ETH-USD" }],
};

/** A paper engine with `running` armed in order; arm and disarm change it. */
function engine(running: Run[]) {
  const status = (select?: PaperStatusSelect): PaperStatus => {
    const run = select === undefined ? running[0] : running.find((r) => r.venue === select.venue && r.pair === select.pair);
    return run === undefined
      ? { schema_version: "1", armed: false, armed_count: running.length }
      : { schema_version: "1", armed: true, ...run, mode: "paper", entries_paused: false, armed_count: running.length };
  };
  const client = {
    getStatus: vi.fn(async (select?: PaperStatusSelect) => status(select)),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn(async () => [ethDraft]),
    arm: vi.fn(async (input: PaperArmInput) => {
      running.push({ venue: input.venue, pair: "ETH-USD", pack_id: "x-eth-breakout" });
      return { schema_version: "1", code: "armed", ok: true, message: "armed", effect: "changed" };
    }),
  };
  /** Stop a run the way the fleet or the armed records do: behind Paper status's back. */
  const stopElsewhere = (run: Run): void => {
    running.splice(running.findIndex((r) => r.venue === run.venue && r.pair === run.pair), 1);
  };
  return { client: client as typeof client & PaperClient, stopElsewhere };
}

function pack(): string {
  return screen.getByTestId("paper-status-pack").textContent ?? "";
}

describe("a new run comes into view", () => {
  it("shows the run just started from Start another paper run, not the first one", async () => {
    const { client } = engine([SOL, BTC]);
    render(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} />);
    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
    fireEvent.click(screen.getByTestId("paper-arm-another-disclosure-toggle"));
    const submit = (await screen.findByTestId("paper-arm-submit")) as HTMLButtonElement;
    await waitFor(() => expect(submit.disabled).toBe(false));
    const readsBefore = client.getStatus.mock.calls.length;

    fireEvent.click(submit);

    await waitFor(() => expect(pack()).toBe("x-eth-breakout on coinbase ETH-USD"));
    expect(screen.getByTestId("paper-status-multi-deploy").textContent).toContain("Showing 1 of 3 armed deployments");
    // One follow-up read, for the new run.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(client.getStatus.mock.calls.slice(readsBefore)).toEqual([[{ venue: "coinbase", pair: "ETH-USD" }]]);
  });

  it("shows the run just started from the form Library → Open in Run opens", async () => {
    const { client } = engine([SOL]);
    render(
      <StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} preferredRevisionId="rev-eth" />,
    );
    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
    const submit = (await screen.findByTestId("paper-arm-submit")) as HTMLButtonElement;
    await waitFor(() => expect(submit.disabled).toBe(false));
    fireEvent.click(submit);
    await waitFor(() => expect(pack()).toBe("x-eth-breakout on coinbase ETH-USD"));
    expect(screen.getByTestId("paper-status-multi-deploy").textContent).toContain("Showing 1 of 2 armed deployments");
    // Its job done, the form folds back as a reload would show it.
    expect(screen.getByTestId("paper-arm-another-disclosure").getAttribute("data-open")).toBe("0");
  });

  it("moves focus to Paper status's title once the form that started the run folds away", async () => {
    const { client } = engine([SOL]);
    render(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} />);
    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
    fireEvent.click(screen.getByTestId("paper-arm-another-disclosure-toggle"));
    const submit = (await screen.findByTestId("paper-arm-submit")) as HTMLButtonElement;
    await waitFor(() => expect(submit.disabled).toBe(false));
    submit.focus();
    fireEvent.click(submit);
    await waitFor(() => expect(pack()).toBe("x-eth-breakout on coinbase ETH-USD"));
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Paper status" }));
  });

  it("an arm of the market already shown re-reads it once, and a later selection reads once", async () => {
    const { client } = engine([BTC]);
    const view = render(
      <StatusPanel client={client} select={{ venue: ETH.venue, pair: ETH.pair }} preferredRevisionId="rev-eth" />,
    );
    const submit = (await screen.findByTestId("paper-arm-submit")) as HTMLButtonElement;
    await waitFor(() => expect(submit.disabled).toBe(false));
    const beforeArm = client.getStatus.mock.calls.length;
    fireEvent.click(submit);
    await waitFor(() => expect(pack()).toBe("x-eth-breakout on coinbase ETH-USD"));
    expect(client.getStatus.mock.calls.slice(beforeArm)).toEqual([[{ venue: "coinbase", pair: "ETH-USD" }]]);

    const beforeSelect = client.getStatus.mock.calls.length;
    view.rerender(
      <StatusPanel client={client} select={{ venue: BTC.venue, pair: BTC.pair }} preferredRevisionId="rev-eth" />,
    );
    await waitFor(() => expect(pack()).toBe("btc-sma-cross on binance BTCUSDT"));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(client.getStatus.mock.calls.slice(beforeSelect)).toEqual([[{ venue: "binance", pair: "BTCUSDT" }]]);
  });

  it("a new request for the market already selected shows it again after following a new run", async () => {
    const { client } = engine([SOL, BTC]);
    const view = render(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} selectRequest={1} />);
    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
    fireEvent.click(screen.getByTestId("paper-arm-another-disclosure-toggle"));
    const submit = (await screen.findByTestId("paper-arm-submit")) as HTMLButtonElement;
    await waitFor(() => expect(submit.disabled).toBe(false));
    fireEvent.click(submit);
    await waitFor(() => expect(pack()).toBe("x-eth-breakout on coinbase ETH-USD"));

    // A rerender alone keeps the run it followed.
    view.rerender(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} selectRequest={1} />);
    expect(pack()).toBe("x-eth-breakout on coinbase ETH-USD");

    view.rerender(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} selectRequest={2} />);
    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
  });
});

describe("a run stopped elsewhere comes into view", () => {
  it("counts what is left after another run is stopped", async () => {
    const { client, stopElsewhere } = engine([SOL, ETH, BTC]);
    const view = render(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} refreshKey={0} />);
    await waitFor(() =>
      expect(screen.getByTestId("paper-status-multi-deploy").textContent).toContain("Showing 1 of 3 armed deployments"),
    );
    stopElsewhere(BTC);
    view.rerender(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} refreshKey={1} />);
    await waitFor(() =>
      expect(screen.getByTestId("paper-status-multi-deploy").textContent).toContain("Showing 1 of 2 armed deployments"),
    );
    expect(pack()).toBe("mode-dca on kraken SOLUSD");
    expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
  });

  it("follows another running run when the one shown was stopped, and leaves focus alone", async () => {
    const { client, stopElsewhere } = engine([SOL, ETH, BTC]);
    const view = render(
      <>
        <button type="button">Stop paper run elsewhere</button>
        <StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} refreshKey={0} />
      </>,
    );
    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
    const elsewhere = screen.getByRole("button", { name: "Stop paper run elsewhere" });
    elsewhere.focus();
    stopElsewhere(SOL);
    view.rerender(
      <>
        <button type="button">Stop paper run elsewhere</button>
        <StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} refreshKey={1} />
      </>,
    );
    await waitFor(() => expect(pack()).toBe("x-eth-breakout on coinbase ETH-USD"));
    expect(screen.getByTestId("paper-status-stopped-note").textContent).toBe(
      "Stopped mode-dca on kraken SOLUSD. Showing x-eth-breakout on coinbase ETH-USD, still running.",
    );
    expect(screen.getByTestId("paper-status-multi-deploy").textContent).toContain("Showing 1 of 2 armed deployments");
    expect(screen.queryByTestId("paper-first-session-arm")).toBeNull();
    expect(document.activeElement).toBe(elsewhere);
  });

  it("says what stopped and offers the start form when the last run was stopped elsewhere", async () => {
    const { client, stopElsewhere } = engine([SOL]);
    const view = render(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} refreshKey={0} />);
    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
    stopElsewhere(SOL);
    view.rerender(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} refreshKey={1} />);
    await waitFor(() => {
      expect(screen.getByTestId("paper-status-next-action").textContent).toMatch(/start your paper run/i);
    });
    expect(screen.getByTestId("paper-status-stopped-note").textContent).toBe("Stopped mode-dca on kraken SOLUSD.");
  });
});
