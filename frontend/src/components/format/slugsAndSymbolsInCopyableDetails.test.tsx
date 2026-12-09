/**
 * The exact names behind a strategy's and a market's one name (M41.15): the
 * slug, and the venue with its own symbol, sit in a closed Details, one row
 * each, with a Copy button that copies exactly what the row shows and says
 * so, to a screen reader too.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NameDetails } from "./NameDetails";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function stubClipboard(writeText: (text: string) => Promise<void>): void {
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
}

describe("NameDetails", () => {
  it("keeps the slug and the venue symbol behind a closed Details", () => {
    render(<NameDetails strategyId="starter-dual-ma-crossover" venue="kraken" pair="XXBTZUSD" testId="d" />);
    const details = screen.getByTestId("d") as HTMLDetailsElement;
    expect(details.tagName).toBe("DETAILS");
    expect(details.open).toBe(false);
    expect(within(details).getByText("Details").tagName).toBe("SUMMARY");
    const strategy = screen.getByTestId("d-strategy-id");
    expect(within(strategy).getByText("Strategy id").tagName).toBe("DT");
    expect(within(strategy).getByText("starter-dual-ma-crossover").tagName).toBe("CODE");
    const market = screen.getByTestId("d-market-id");
    expect(within(market).getByText("Venue symbol").tagName).toBe("DT");
    expect(within(market).getByText("kraken XXBTZUSD").tagName).toBe("CODE");
  });

  it("shows only the rows it is given", () => {
    render(<NameDetails strategyId="sma-cross" testId="d" />);
    expect(screen.getByTestId("d-strategy-id")).toBeTruthy();
    expect(screen.queryByTestId("d-market-id")).toBeNull();
    cleanup();
    render(<NameDetails venue="coinbase" pair="BTC-USD" testId="d" />);
    expect(screen.queryByTestId("d-strategy-id")).toBeNull();
    expect(screen.getByTestId("d-market-id").textContent).toContain("coinbase BTC-USD");
  });

  it("renders nothing when it has nothing exact to show", () => {
    const { container } = render(<NameDetails strategyId="" venue="" pair="" testId="d" />);
    expect(container.innerHTML).toBe("");
  });

  it("copies exactly the value a row shows, and says so", async () => {
    const writeText = vi.fn(async () => undefined);
    stubClipboard(writeText);
    render(<NameDetails strategyId="starter-dual-ma-crossover" venue="kraken" pair="XXBTZUSD" testId="d" />);
    const market = within(screen.getByTestId("d-market-id")).getByRole("button", {
      name: "Copy venue symbol kraken XXBTZUSD",
    });
    await act(async () => {
      fireEvent.click(market);
    });
    expect(writeText).toHaveBeenCalledWith("kraken XXBTZUSD");
    expect(market.textContent).toBe("Copied");
    const slug = within(screen.getByTestId("d-strategy-id")).getByRole("button", {
      name: "Copy strategy id starter-dual-ma-crossover",
    });
    await act(async () => {
      fireEvent.click(slug);
    });
    expect(writeText).toHaveBeenLastCalledWith("starter-dual-ma-crossover");
    expect(slug.textContent).toBe("Copied");
    expect(market.textContent).toBe("Copy");
  });

  it("says when the clipboard refuses, and the value stays there to select", async () => {
    stubClipboard(vi.fn(async () => Promise.reject(new Error("denied"))));
    render(<NameDetails venue="kraken" pair="XXBTZUSD" testId="d" />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy venue symbol kraken XXBTZUSD" }));
    });
    expect(screen.getByRole("alert").textContent).toBe("Couldn't copy kraken XXBTZUSD. Select it and copy it instead.");
    expect(within(screen.getByTestId("d-market-id")).getByText("kraken XXBTZUSD").tagName).toBe("CODE");
  });

  it("says so when there is no clipboard at all", async () => {
    vi.stubGlobal("navigator", { ...navigator, clipboard: undefined });
    render(<NameDetails strategyId="sma-cross" testId="d" />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy strategy id sma-cross" }));
    });
    expect(screen.getByRole("alert").textContent).toBe("Couldn't copy sma-cross. Select it and copy it instead.");
  });

  it("tells a screen reader the copy worked: the button's name says Copied and a live line says what was copied", async () => {
    vi.useFakeTimers();
    stubClipboard(vi.fn(async () => undefined));
    render(<NameDetails strategyId="sma-cross" venue="kraken" pair="SUIUSD" testId="d" />);
    const live = screen.getByTestId("d").querySelector("[aria-live='polite']") as HTMLElement;
    expect(live).not.toBeNull();
    expect(live.textContent).toBe("");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy venue symbol kraken SUIUSD" }));
    });
    expect(screen.getByRole("button", { name: "Copied venue symbol kraken SUIUSD" }).textContent).toBe("Copied");
    expect(live.textContent).toBe("Copied venue symbol kraken SUIUSD");
    await act(async () => {
      vi.advanceTimersByTime(5000);
    });
    expect(screen.getByRole("button", { name: "Copy venue symbol kraken SUIUSD" }).textContent).toBe("Copy");
    expect(live.textContent).toBe("");
  });

  it("puts Copied back to Copy after a moment", async () => {
    vi.useFakeTimers();
    stubClipboard(vi.fn(async () => undefined));
    render(<NameDetails strategyId="sma-cross" testId="d" />);
    const copy = screen.getByRole("button", { name: "Copy strategy id sma-cross" });
    await act(async () => {
      fireEvent.click(copy);
    });
    expect(copy.textContent).toBe("Copied");
    await act(async () => {
      vi.advanceTimersByTime(5000);
    });
    expect(copy.textContent).toBe("Copy");
  });
});
