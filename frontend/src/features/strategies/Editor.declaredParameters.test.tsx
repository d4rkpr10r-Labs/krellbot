import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor, type StrategyClient } from "./Editor";
import { readOwnedStrategy, seedOwnedStrategyPack } from "./ownedStrategy";

afterEach(cleanup);

// A pack's declared sweep values (`parameters`, docs/pack-format.md). The
// Editor never drops them: the guided form does not take such a pack, and
// Technical JSON and the label field keep every key.
const PARAMETERS = [
  { path: "indicators.ma.len", type: "integer", values: [10, 20, 40] },
  { path: "risk.stop.pct", type: "number", values: [2.5, 5] },
];

// Seeded once: a seeded pack id carries a random suffix.
const PLAIN = seedOwnedStrategyPack("Synthetic sweep");
const DECLARED: Record<string, unknown> = { ...PLAIN, parameters: PARAMETERS };

function declaredPack(): Record<string, unknown> {
  return structuredClone(DECLARED);
}

function setup(bytes: string) {
  // Synthetic client; the backend round trip is pinned in pytest.
  const client: StrategyClient = {
    create: vi.fn(),
    edit: vi.fn(async (_id, pack) => ({ revision_id: "edited", state: "draft" as const, pack, errors: [] })),
    validate: vi.fn(),
    arm: vi.fn(),
  };
  render(<Editor client={client} initial={{ revision_id: "original", state: "draft", bytes }} />);
  const raw = screen.getByLabelText(/raw json/i) as HTMLTextAreaElement;
  return { client, raw };
}

it("keeps a pack with declared parameters out of the guided form", () => {
  expect(readOwnedStrategy(structuredClone(PLAIN))).not.toBeNull();
  expect(readOwnedStrategy(declaredPack())).toBeNull();

  setup(JSON.stringify(declaredPack()));
  expect(screen.queryByTestId("owned-strategy-form")).toBeNull();
  expect(screen.getByTestId("owned-strategy-form-unsupported")).toBeDefined();
});

it("saves a label edit with the declared parameters intact", async () => {
  const { client, raw } = setup(JSON.stringify(declaredPack()));

  fireEvent.change(screen.getByLabelText("Label"), { target: { value: "Synthetic sweep, renamed" } });
  expect(JSON.parse(raw.value).parameters).toEqual(PARAMETERS);
  fireEvent.click(screen.getByRole("button", { name: /^Save$/ }));

  await waitFor(() => expect(client.edit).toHaveBeenCalled());
  expect(vi.mocked(client.edit).mock.calls[0][1]).toEqual({
    ...declaredPack(),
    label: "Synthetic sweep, renamed",
  });
});

it("saves parameters added in Technical JSON and stops offering the form", async () => {
  const { client, raw } = setup(JSON.stringify(PLAIN));
  expect(screen.getByTestId("owned-strategy-form")).toBeDefined();

  fireEvent.change(raw, { target: { value: JSON.stringify(declaredPack(), null, 2) } });
  expect(screen.queryByTestId("owned-strategy-form")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /^Save$/ }));

  await waitFor(() => expect(client.edit).toHaveBeenCalled());
  expect(vi.mocked(client.edit).mock.calls[0][1]).toEqual(declaredPack());
});
