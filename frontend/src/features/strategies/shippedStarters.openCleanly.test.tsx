/**
 * Every shipped starter opens cleanly in Strategies (M39.40).
 *
 * The packs come from the engine's own catalogue
 * (`src/krellbot/packs/examples/catalogue.json` and the files it names), so a
 * new or changed starter is covered here without a test edit. For each one:
 * - the Editor never shows the "not supported by the form" warning or the
 *   imported-pack ownership line;
 * - a starter the form can edit opens in the form, and one whose rules the
 *   form doesn't cover gets one plain line pointing at Technical JSON;
 * - the explanation explains its rules from the unsaved draft, never "not
 *   readable JSON" and never an unknown construct;
 * - saved and reopened, or copied as new, it is still the person's own: no
 *   ownership line. A pasted pack or a pack file is imported, whatever it
 *   says about itself.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { useState, type JSX } from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { Editor, type StrategyClient } from "./Editor";
import { StrategyExplanation } from "./StrategyExplanation";
import { fetchStarters, type StarterExample } from "./StarterPicker.client";
import { readOwnedStrategy } from "./ownedStrategy";
import { buildOwnedDraftCopy } from "./ownedDraftCopy";
import type { Pack } from "./client";
import { formatStrategyName } from "../../components/format/strategyName";

vi.mock("./StarterPicker.client", async (importOriginal) => {
  const original = await importOriginal<typeof import("./StarterPicker.client")>();
  return { ...original, fetchStarters: vi.fn() };
});

const EXAMPLES = resolve(__dirname, "../../../../src/krellbot/packs/examples");

type CatalogueRow = { id: string; file: string; label: string; description: string };

const SHIPPED: StarterExample[] = (
  JSON.parse(readFileSync(resolve(EXAMPLES, "catalogue.json"), "utf8")) as { examples: CatalogueRow[] }
).examples.map((row) => ({
  id: row.id,
  label: row.label,
  description: row.description,
  pack: JSON.parse(readFileSync(resolve(EXAMPLES, row.file), "utf8")) as Pack,
}));

const JSON_ONLY_LINE = "Edit this strategy's rules in Technical JSON below. The form doesn't cover them.";

class VisibleIntersectionObserver {
  callback: IntersectionObserverCallback;
  constructor(callback: IntersectionObserverCallback) {
    this.callback = callback;
  }
  observe(target: Element): void {
    this.callback([{ isIntersecting: true, target } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
  }
  disconnect(): void {}
  unobserve(): void {}
  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }
}

beforeAll(() => {
  vi.stubGlobal("IntersectionObserver", VisibleIntersectionObserver as unknown as typeof IntersectionObserver);
});

afterAll(() => {
  vi.unstubAllGlobals();
});

beforeEach(() => {
  vi.mocked(fetchStarters).mockReset();
  vi.mocked(fetchStarters).mockResolvedValue({ schema_version: "1", catalogue_version: "1", examples: SHIPPED });
});

afterEach(cleanup);

function makeClient(): StrategyClient {
  return {
    create: vi.fn(),
    edit: vi.fn(),
    validate: vi.fn(),
    arm: vi.fn(),
  };
}

/** The Editor beside the explanation, wired as the Strategies view wires them. */
function Strategies(): JSX.Element {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <>
      <Editor client={makeClient()} onUnsavedDraftChange={setDraft} />
      <StrategyExplanation bytes={draft ?? ""} revisionId={null} />
    </>
  );
}

async function pick(example: StarterExample): Promise<void> {
  fireEvent.click(await screen.findByRole("button", { name: `Use ${formatStrategyName(example.id, example.label)}` }));
}

describe("shipped starters open cleanly", () => {
  it("covers the Range breakout and Dual moving-average starters", () => {
    expect(SHIPPED.map((example) => example.id)).toEqual(
      expect.arrayContaining(["starter-range-breakout", "starter-dual-ma-crossover"]),
    );
  });

  it.each(SHIPPED.map((example) => [example.label, example] as const))(
    "%s opens without the unsupported warning and is explained",
    async (_label, example) => {
      render(<Strategies />);
      await pick(example);

      expect(screen.queryByTestId("owned-strategy-form-unsupported")).toBeNull();
      expect(document.body.textContent).not.toMatch(/not supported by the form/i);
      expect(document.body.textContent).not.toMatch(/ownership is not verified/i);
      if (readOwnedStrategy(example.pack) !== null) {
        expect(screen.getByTestId("owned-strategy-form")).toBeDefined();
        expect(screen.queryByTestId("owned-strategy-form-json-only")).toBeNull();
      } else {
        expect(screen.queryByTestId("owned-strategy-form")).toBeNull();
        expect(screen.getByTestId("owned-strategy-form-json-only").textContent).toBe(JSON_ONLY_LINE);
      }

      const explanation = screen.getByTestId("strategy-explanation");
      await waitFor(() => {
        expect(within(explanation).queryByTestId("strategy-explanation-unparsed")).toBeNull();
      });
      expect(explanation.textContent).not.toMatch(/not readable JSON/i);
      expect(within(explanation).queryByTestId("strategy-explanation-unknowns")).toBeNull();
      expect(within(explanation).getByTestId("strategy-explanation-revision").textContent).toBe(
        "No saved revision yet (showing stored draft content as unsaved)",
      );
      expect(within(explanation).getByTestId("strategy-explanation-metadata").textContent).toContain(
        `Label: ${example.pack.label as string}`,
      );
      const indicators = within(explanation).getByTestId("strategy-explanation-indicators");
      for (const name of Object.keys(example.pack.indicators as Record<string, unknown>)) {
        expect(indicators.textContent).toContain(`"${name}"`);
      }
      expect(within(explanation).getByTestId("strategy-explanation-entry").textContent).not.toBe("");
      expect(within(explanation).getByTestId("strategy-explanation-exit").textContent).not.toBe("");
    },
  );

  it("opens the Dual moving-average starter in the form, with its own average names", async () => {
    const dual = SHIPPED.find((example) => example.id === "starter-dual-ma-crossover") as StarterExample;
    render(<Strategies />);
    await pick(dual);
    const form = screen.getByTestId("owned-strategy-form");
    expect((within(form).getByLabelText(/^fast average length/i) as HTMLInputElement).value).toBe("10");
    expect((within(form).getByLabelText(/^average length/i) as HTMLInputElement).value).toBe("30");

    fireEvent.change(within(form).getByLabelText(/^fast average length/i), { target: { value: "12" } });
    const after = JSON.parse((screen.getByLabelText(/raw json/i) as HTMLTextAreaElement).value) as Pack;
    expect(after.indicators).toEqual({
      fast_sma: { fn: "sma", src: "close", len: 12 },
      slow_sma: { fn: "sma", src: "close", len: 30 },
    });
    expect(after.entry).toEqual(["fast_sma", "crosses_above", "slow_sma"]);
    expect(after.exit).toEqual(["fast_sma", "crosses_below", "slow_sma"]);
  });

  it("keeps the plain line while a starter is edited in Technical JSON", async () => {
    const breakout = SHIPPED.find((example) => example.id === "starter-range-breakout") as StarterExample;
    render(<Strategies />);
    await pick(breakout);
    const edited = { ...breakout.pack, label: "My breakout" };
    fireEvent.change(screen.getByLabelText(/raw json/i), { target: { value: JSON.stringify(edited, null, 2) } });
    expect(screen.getByTestId("owned-strategy-form-json-only").textContent).toBe(JSON_ONLY_LINE);
    expect(screen.queryByTestId("owned-strategy-form-unsupported")).toBeNull();
    await waitFor(() => {
      expect(screen.getByTestId("strategy-explanation-metadata").textContent).toContain("Label: My breakout");
    });
  });

  it("still says imported pack ownership is not verified for a pasted pack the form doesn't cover", () => {
    const breakout = SHIPPED.find((example) => example.id === "starter-range-breakout") as StarterExample;
    render(<Strategies />);
    fireEvent.change(screen.getByLabelText(/raw json/i), {
      target: { value: JSON.stringify(breakout.pack, null, 2) },
    });
    expect(screen.getByTestId("owned-strategy-form-unsupported").textContent).toMatch(
      /Imported pack ownership is not verified/,
    );
    expect(screen.queryByTestId("owned-strategy-form-json-only")).toBeNull();
  });
});

/** What the Editor says about a draft: the form, the plain line, or neither, and never the ownership line. */
function expectOwnStarter(example: StarterExample): void {
  expect(screen.queryByTestId("owned-strategy-form-unsupported")).toBeNull();
  expect(document.body.textContent).not.toMatch(/not supported by the form/i);
  expect(document.body.textContent).not.toMatch(/ownership is not verified/i);
  if (readOwnedStrategy(example.pack) !== null) {
    expect(screen.getByTestId("owned-strategy-form")).toBeDefined();
    expect(screen.queryByTestId("owned-strategy-form-json-only")).toBeNull();
  } else {
    expect(screen.queryByTestId("owned-strategy-form")).toBeNull();
    expect(screen.getByTestId("owned-strategy-form-json-only").textContent).toBe(JSON_ONLY_LINE);
  }
}

/** Pick the starter, press Save, and return the bytes the engine stored (as its JSON read returns them). */
async function saveStarter(example: StarterExample): Promise<string> {
  const client = makeClient();
  vi.mocked(client.create).mockImplementation(async (pack) => ({
    revision_id: "rev-saved",
    state: "draft",
    pack,
    errors: [],
  }));
  render(<Editor client={client} />);
  await pick(example);
  fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
  await waitFor(() => expect(client.create).toHaveBeenCalledTimes(1));
  const saved = vi.mocked(client.create).mock.calls[0][0];
  cleanup();
  return JSON.stringify(saved);
}

describe("a saved or copied starter stays the person's own", () => {
  it.each(SHIPPED.map((example) => [example.label, example] as const))(
    "%s, saved and reopened from the Library, shows no ownership line",
    async (_label, example) => {
      const bytes = await saveStarter(example);
      render(<Editor client={makeClient()} initial={{ revision_id: "rev-saved", state: "draft", bytes }} />);
      expectOwnStarter(example);
    },
  );

  it.each(SHIPPED.map((example) => [example.label, example] as const))(
    "%s, copied as new from the Library, shows no ownership line",
    async (_label, example) => {
      const bytes = await saveStarter(example);
      const copy = buildOwnedDraftCopy(bytes, { revision_id: "rev-saved", state: "draft" });
      expect(copy).not.toBeNull();
      render(<Editor client={makeClient()} copiedDraft={copy!} />);
      expectOwnStarter(example);
    },
  );

  it("a pack pasted over a picked starter is an imported pack", async () => {
    const breakout = SHIPPED.find((example) => example.id === "starter-range-breakout") as StarterExample;
    render(<Strategies />);
    await pick(breakout);
    expect(screen.getByTestId("owned-strategy-form-json-only")).toBeDefined();
    const foreign = { ...breakout.pack, id: "someone-elses-breakout", author: "someone else", origin: "a forum post" };
    fireEvent.change(screen.getByLabelText(/raw json/i), { target: { value: JSON.stringify(foreign, null, 2) } });
    expect(screen.getByTestId("owned-strategy-form-unsupported").textContent).toMatch(
      /Imported pack ownership is not verified/,
    );
    expect(screen.queryByTestId("owned-strategy-form-json-only")).toBeNull();
  });

  it("a pack file is imported even when it carries a starter's marks", async () => {
    const breakout = SHIPPED.find((example) => example.id === "starter-range-breakout") as StarterExample;
    const text = JSON.stringify(breakout.pack, null, 2);
    render(<Editor client={makeClient()} />);
    fireEvent.change(screen.getByLabelText(/import pack file/i), {
      target: { files: [new File([text], "pack.json", { type: "application/json" })] },
    });
    await waitFor(() => expect((screen.getByLabelText(/raw json/i) as HTMLTextAreaElement).value).toBe(text));
    expect(screen.getByTestId("owned-strategy-form-unsupported").textContent).toMatch(
      /Imported pack ownership is not verified/,
    );
    expect(screen.queryByTestId("owned-strategy-form-json-only")).toBeNull();
  });

  it("a saved pack that isn't a starter keeps the ownership line", () => {
    const breakout = SHIPPED.find((example) => example.id === "starter-range-breakout") as StarterExample;
    const foreign = { ...breakout.pack, id: "someone-elses-breakout", author: "someone else", origin: "a forum post" };
    render(
      <Editor client={makeClient()} initial={{ revision_id: "rev-x", state: "draft", bytes: JSON.stringify(foreign) }} />,
    );
    expect(screen.getByTestId("owned-strategy-form-unsupported").textContent).toMatch(
      /Imported pack ownership is not verified/,
    );
  });
});
