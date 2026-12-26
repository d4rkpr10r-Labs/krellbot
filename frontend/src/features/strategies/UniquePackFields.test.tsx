/**
 * Strategy text that names one field twice is refused in words that say what to do, never
 * saved or previewed with one of its values (ADR 0720). The owner's text stays as written.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ImportPredictionPack } from "../markets/PredictionPack";
import { Editor, type LoadedRevision, type StrategyClient } from "./Editor";

afterEach(cleanup);

const REPEATED = "The same field appears twice. Keep one value for each field, then save.";
const REPEATED_IN_FILE =
  "The same field appears twice in this file. Keep one value for each field, then choose the file again.";

const pack = {
  schema_version: 1,
  id: "trend-follow",
  version: "1.0.0",
  label: "Trend follow",
  author: "unique fields test",
  timeframe: "1h",
  indicators: { sma20: { fn: "sma", src: "close", len: 20 } },
  entry: ["close", ">", "sma20"],
  exit: ["close", "<", "sma20"],
  risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
};
const once = JSON.stringify(pack, null, 2);
const twice = once.replace('"max_account_pct": 25', '"max_account_pct": 5,\n    "max_account_pct": 25');
const escaped = once.replace('"max_account_pct": 25', '"max_account_pct": 5,\n    "max_\\u0061ccount_pct": 25');

function editor(initial?: LoadedRevision): StrategyClient {
  const client: StrategyClient = {
    create: vi.fn().mockImplementation(async (saved: Record<string, unknown>) => ({
      revision_id: "rev-created",
      state: "draft",
      pack: saved,
      errors: [],
      outcome: "created",
    })),
    edit: vi.fn(),
    validate: vi.fn(),
    arm: vi.fn(),
  };
  render(<Editor client={client} initial={initial} />);
  return client;
}

const rawJson = () => screen.getByLabelText(/raw json/i) as HTMLTextAreaElement;
const typeJson = (text: string) => fireEvent.change(rawJson(), { target: { value: text } });
const save = () => fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
const chooseFile = (text: string) =>
  fireEvent.change(screen.getByLabelText(/import pack file/i), {
    target: { files: [new File([text], "pack.json", { type: "application/json" })] },
  });

describe("the Strategies editor", () => {
  it.each([["twice", twice], ["twice, once escaped", escaped]])(
    "refuses to save a field typed %s, keeps the text as typed and lets typing go on",
    async (_case, text) => {
      const client = editor();
      typeJson(text);
      save();

      expect(screen.getByTestId("editor-import-error").textContent).toBe(REPEATED);
      expect(screen.getByTestId("editor-save-status").textContent).toBe("Repeated field; save blocked");
      expect(rawJson().value).toBe(text);
      expect(rawJson().getAttribute("aria-invalid")).toBe("true");
      expect(client.create).not.toHaveBeenCalled();

      typeJson(once);
      expect(screen.queryByTestId("editor-import-error")).toBeNull();
      save();
      await waitFor(() => expect(client.create).toHaveBeenCalledExactlyOnceWith(pack));
    },
  );

  it.each([["twice", twice], ["twice, once escaped", escaped]])(
    "refuses a pack file naming a field %s and leaves the draft on screen untouched",
    async (_case, text) => {
      const client = editor();
      typeJson(once);
      chooseFile(text);

      expect((await screen.findByTestId("editor-import-error")).textContent).toBe(REPEATED_IN_FILE);
      expect(screen.getByTestId("editor-save-status").textContent).toBe("Repeated field; save blocked");
      expect(rawJson().value).toBe(once);

      // Import acts on the refused file, as it does for a file that is not JSON.
      fireEvent.click(screen.getByRole("button", { name: "Import" }));
      expect(screen.getByTestId("editor-import-error").textContent).toBe(REPEATED_IN_FILE);
      expect(rawJson().value).toBe(once);
      expect(client.create).not.toHaveBeenCalled();
    },
  );

  it("never rewrites text with a repeated field from the Label field, and says why", () => {
    editor();
    typeJson(twice);
    fireEvent.change(screen.getByLabelText("Label"), { target: { value: "Renamed" } });

    expect(rawJson().value).toBe(twice);
    expect(screen.getByTestId("editor-import-error").textContent).toBe(REPEATED);
  });

  const starter = { ...pack, author: "krellbot", origin: "Shipped starter example. Trend follow." };
  it.each([
    ["a new draft", undefined, once],
    ["a draft from a shipped starter", { revision_id: "rev-starter", state: "draft", bytes: JSON.stringify(starter, null, 2) }, JSON.stringify(starter, null, 2)],
  ] as const)("names the repeated field where the form would be in %s, not an unsupported pack", (_case, initial, text) => {
    editor(initial);
    const repeated = text.replace('"max_account_pct": 25', '"max_account_pct": 5,\n    "max_account_pct": 25');
    typeJson(repeated);

    expect(screen.getByTestId("owned-strategy-form-repeated-field").textContent).toBe(REPEATED);
    expect(screen.queryByTestId("owned-strategy-form-unsupported")).toBeNull();
    expect(screen.queryByTestId("owned-strategy-form-json-only")).toBeNull();
    expect(rawJson().value).toBe(repeated);

    typeJson(text);
    expect(screen.queryByTestId("owned-strategy-form-repeated-field")).toBeNull();
  });

  it("still opens a pack file that names each field once", async () => {
    const client = editor();
    chooseFile(once + "\n");

    await waitFor(() => expect(rawJson().value).toBe(once + "\n"));
    expect(screen.queryByTestId("editor-import-error")).toBeNull();
    save();
    await waitFor(() => expect(client.create).toHaveBeenCalledExactlyOnceWith(pack));
  });
});

const event = {
  schema_version: 2,
  asset_class: "event_contract",
  id: "demo",
  market: { provider: "kalshi", market_id: "DEMO" },
  forecast: { probability_yes: "0.58", source: "manual", input_version: "manual-v1", as_of_ms: 1234567890000, expires_at_ms: 1234567900000 },
  minimum_edge: "0.01",
  leg_policy: "best_edge",
  risk: { per_order_contracts: "1", per_market_capital: "20", per_run_capital: "20", max_loss: "1", max_open_markets: 1 },
};

function chooseEventPack(text: string) {
  const arm = vi.fn().mockResolvedValue(undefined);
  render(<ImportPredictionPack provider="kalshi" market="DEMO" canArm arm={arm} />);
  const file = Object.assign(new File([text], "event.json"), { text: async () => text });
  fireEvent.change(screen.getByLabelText("Strategy pack JSON"), { target: { files: [file] } });
  return arm;
}

describe("a forecast pack in Markets", () => {
  it("is refused before any preview when it names its loss limit twice", async () => {
    const exported = JSON.stringify(event, null, 2) + "\n";
    const arm = chooseEventPack(exported.replace('"max_loss": "1"', '"max_loss": "1",\n    "max_\\u006coss": "20"'));

    expect((await screen.findByRole("alert")).textContent).toBe(REPEATED_IN_FILE);
    expect(screen.queryByText("Maximum loss")).toBeNull();
    expect(screen.queryByRole("button", { name: "Start paper run from pack" })).toBeNull();
    expect(arm).not.toHaveBeenCalled();
  });

  it("still opens a file Markets exported", async () => {
    const arm = chooseEventPack(JSON.stringify(event, null, 2) + "\n");

    fireEvent.click(await screen.findByRole("button", { name: "Start paper run from pack" }));
    await waitFor(() => expect(arm).toHaveBeenCalledExactlyOnceWith(event));
  });
});
