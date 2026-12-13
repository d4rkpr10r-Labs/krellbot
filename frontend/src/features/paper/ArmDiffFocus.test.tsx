import { useLayoutEffect } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ArmDiffBeforeArmView, type ArmDiffState } from "./ArmedRecordsList";

afterEach(cleanup);

it("focuses the replacement question before the first visible frame", () => {
  const state: ArmDiffState = { kind: "confirm", plan: {
    market: { venue: "kraken", pair: "SUIUSD" },
    revisionId: "next", balance: "1000", packId: "trend", armedBytes: "{}",
    changes: [], runningBalance: "1000", holds: [],
  }};
  let focused: Element | null = null;
  function Form() {
    useLayoutEffect(() => {
      focused = document.activeElement;
    }, []);
    return <ArmDiffBeforeArmView state={state} pending={false} onConfirm={vi.fn()} onCancel={vi.fn()} />;
  }
  render(<Form />);
  expect(focused).toBe(screen.getByRole("heading"));
});
