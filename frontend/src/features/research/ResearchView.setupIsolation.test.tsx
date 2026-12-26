import { Profiler } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { ResearchView, type ResearchClient } from "./ResearchView";
import type { PackMarket } from "./client";

// Count renders at the history form's boundary while exercising its real controls.
vi.mock("../../components/disclosure/DisclosureSection", { spy: true });

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function client(): ResearchClient {
  return {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({ legacy_receipt: {}, trace: [{ bar_ts: 123, input: { close: 10 } }] }),
  };
}

it("mounts the empty setup once without a redundant market reset", () => {
  const commits = vi.fn();
  render(
    <Profiler id="setup" onRender={commits}>
      <ResearchView client={client()} />
    </Profiler>,
  );
  expect(screen.queryByTestId("research-market")).toBeNull();
  expect(commits).toHaveBeenCalledTimes(1);
});

it("updates the history form on exchange changes and leaves it alone on setup edits and loads", async () => {
  const api = client();
  const { rerender } = render(<ResearchView client={api} />);
  const history = within(screen.getByTestId("research-history-fetch"));
  fireEvent.click(history.getByTestId("research-history-fetch-disclosure-toggle"));
  const renders = () => vi.mocked(DisclosureSection).mock.calls.filter(
    ([props]) => props["data-testid"] === "research-history-fetch-disclosure",
  ).length;
  const before = renders();
  expect(before).toBeGreaterThan(0);
  fireEvent.change(history.getByLabelText("Exchange"), { target: { value: "coinbase" } });
  expect(history.getByTestId("research-history-host").textContent).toContain("api.coinbase.com");
  expect(renders()).toBe(before + 1);
  for (const [label, value] of [["Dataset path", "example.csv"], ["Fee basis points", "40"], ["From", "0"], ["To", "200"]]) {
    const field = screen.getByLabelText(label) as HTMLInputElement;
    fireEvent.change(field, { target: { value } });
    expect(field.value).toBe(value);
  }
  await act(async () => { rerender(<ResearchView client={api} openedJob={{ id: "saved" }} />); });
  expect(screen.getByTestId("research-trace-scroll").textContent).toContain("123");
  expect(history.getByTestId("research-history-host").textContent).toContain("api.coinbase.com");
  expect(renders()).toBe(before + 1);
});

it("clears populated markets and resets the chosen index as revision and client change", async () => {
  const markets = [{ venue: "kraken", pair: "XBTUSD" }, { venue: "coinbase", pair: "ETH-USD" }];
  let finish!: (value: PackMarket[]) => void;
  const pending = new Promise<PackMarket[]>(resolve => { finish = resolve; });
  const getPackMarkets = vi.fn().mockResolvedValueOnce(markets).mockReturnValueOnce(pending)
    .mockResolvedValueOnce([...markets].reverse()).mockResolvedValueOnce(markets);
  const api = { ...client(), getPackMarkets };
  const { rerender } = render(<ResearchView client={api} revisionId="one" />);
  const select = await screen.findByTestId("research-market") as HTMLSelectElement;
  fireEvent.change(select, { target: { value: "1" } });
  expect(select.value).toBe("1");
  rerender(<ResearchView client={api} revisionId="empty" />);
  expect(screen.queryByTestId("research-market")).toBeNull();
  await act(async () => { finish([]); });
  expect(screen.queryByTestId("research-market")).toBeNull();
  await act(async () => { rerender(<ResearchView client={api} revisionId="two" />); });
  const next = screen.getByTestId("research-market") as HTMLSelectElement;
  expect(next.value).toBe("0");
  expect(next.options[0].textContent).toBe("coinbase ETH-USD");
  rerender(<ResearchView client={client()} revisionId="two" />);
  expect(screen.queryByTestId("research-market")).toBeNull();
  await act(async () => { rerender(<ResearchView client={api} revisionId="two" />); });
  expect(screen.getByTestId("research-market").textContent).toContain("kraken XBTUSD");
  rerender(<ResearchView client={api} />);
  expect(screen.queryByTestId("research-market")).toBeNull();
  expect(getPackMarkets.mock.calls).toEqual([["one"], ["empty"], ["two"], ["two"]]);
});
