import { useLayoutEffect } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PaperPnlPositionChart } from "./PaperPnlPositionChart";
import type { PaperChart, PaperStatusSelect } from "./client";

afterEach(cleanup);

it("starts the selected market read before the loading row is visible to its parent", () => {
  const client = { getChart: vi.fn((_market?: PaperStatusSelect) => new Promise<PaperChart>(() => {})) };
  const starts: string[] = [];
  function Panel({ pair }: { pair: string }) {
    useLayoutEffect(() => {
      if (screen.queryByTestId("paper-chart-loading")) {
        starts.push(client.getChart.mock.calls.at(-1)?.[0]?.pair ?? "none");
      }
    }, [pair]);
    return <PaperPnlPositionChart key={pair} armed client={client} market={{ venue: "kraken", pair }} />;
  }

  const view = render(<Panel pair="BTCUSD" />);
  view.rerender(<Panel pair="SOLUSD" />);
  expect(starts).toEqual(["BTCUSD", "SOLUSD"]);
  expect(client.getChart).toHaveBeenCalledTimes(2);
});
