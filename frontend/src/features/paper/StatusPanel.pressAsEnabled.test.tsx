/**
 * A press of Start paper run in the instant it turns on still starts the run.
 *
 * The setup tour's one-click start presses the button as soon as it is enabled. Renders here run outside `act`, as in a
 * browser: `act` flushes every effect before a test can press, which hides the gap this pins.
 */
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { PaperCommandRefusalError, type PaperArmDraftSummary, type PaperClient } from "./client";
import { StatusPanel } from "./StatusPanel";

const scope = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
let actEnvironment: boolean | undefined;
let root: Root;
let host: HTMLElement;
let press: MutationObserver | undefined;

beforeEach(() => {
  actEnvironment = scope.IS_REACT_ACT_ENVIRONMENT;
  scope.IS_REACT_ACT_ENVIRONMENT = false;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});

afterEach(async () => {
  press?.disconnect();
  root.unmount();
  await new Promise(resolve => setTimeout(resolve, 0));
  host.remove();
  scope.IS_REACT_ACT_ENVIRONMENT = actEnvironment;
  window.localStorage.clear();
  window.sessionStorage.clear();
});

it("starts the run when the button is pressed as soon as it is enabled", async () => {
  const draft: PaperArmDraftSummary = {
    revision_id: "rev-1", strategy_id: "strat-1", state: "validated", runnable: true, label: "SMA cross",
    pair: "SUIUSD", timeframe: "1h", markets: [{ venue: "kraken", pair: "SUIUSD" }],
  };
  const arm = vi.fn(async () => ({ schema_version: "1", code: "armed", ok: true, message: "armed", effect: "changed" }));
  const client = {
    getStatus: vi.fn(async () => ({ schema_version: "1", armed: false, armed_count: 0 })),
    listOwnedDrafts: vi.fn(async () => [draft]),
    exportPaperPack: vi.fn(async () => {
      throw new PaperCommandRefusalError("not_armed", "not armed: kraken SUIUSD");
    }),
    arm,
  } as unknown as PaperClient;

  // Runs right after React changes the page, before the browser's next task.
  let pressed = false;
  press = new MutationObserver(() => {
    const submit = host.querySelector<HTMLButtonElement>('[data-testid="paper-arm-submit"]');
    if (!pressed && submit && !submit.disabled) {
      pressed = true;
      submit.click();
    }
  });
  press.observe(host, { attributes: true, childList: true, subtree: true });
  root.render(<StatusPanel client={client} />);

  await vi.waitFor(() => expect(pressed).toBe(true));
  await vi.waitFor(() => expect(arm).toHaveBeenCalledTimes(1));
  expect(arm).toHaveBeenCalledWith({ revision_id: "rev-1", venue: "kraken", mode: "paper", paper_balance: expect.any(String) });
});
