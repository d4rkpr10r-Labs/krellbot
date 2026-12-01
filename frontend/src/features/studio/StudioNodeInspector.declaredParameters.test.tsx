import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StudioNodeInspector } from "./StudioNodeInspector";

afterEach(cleanup);

// A pack's declared sweep values (`parameters`, docs/pack-format.md).
const PARAMETERS = [{ path: "indicators.sma2.len", type: "integer", values: [2, 3, 5] }];

it("an indicator length edit keeps the declared parameters", () => {
  const onChange = vi.fn();
  const pack = {
    id: "sweep-demo",
    timeframe: "1h",
    indicators: { sma2: { fn: "sma", src: "close", len: 2 } },
    entry: ["close", "crosses_above", "sma2"],
    exit: ["close", "crosses_below", "sma2"],
    parameters: PARAMETERS,
  };
  render(<StudioNodeInspector nodeId="sma2" pack={pack} onChange={onChange} />);

  fireEvent.change(screen.getByTestId("studio-indicator-len"), { target: { value: "3" } });

  expect(onChange).toHaveBeenCalledTimes(1);
  const next = onChange.mock.calls[0][0] as Record<string, unknown>;
  expect(next).toEqual({ ...pack, indicators: { sma2: { fn: "sma", src: "close", len: 3 } } });
  expect(next.parameters).toEqual(PARAMETERS);
});
