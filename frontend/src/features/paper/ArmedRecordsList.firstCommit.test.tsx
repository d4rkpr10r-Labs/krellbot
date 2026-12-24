import { useLayoutEffect } from "react";
import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { clickPaperArmSubmit } from "../onboarding/workspaceSetupTourLaunch";
import { useArmDiffBeforeArm } from "./ArmedRecordsList";
import { PaperCommandRefusalError, type PaperClient } from "./client";

afterEach(cleanup);

it.each([false, true])("binds an immediate tour click to the committed form (changed again: %s)", async changed => {
  const result = vi.fn();
  const read = vi.fn(async () => {
    throw new PaperCommandRefusalError("not_armed", "No run on this market");
  });
  const client = { exportPaperPack: read } as unknown as PaperClient;

  function Form({ revisionId }: { revisionId: string }) {
    const { checkBeforeArm } = useArmDiffBeforeArm(client, {}, revisionId);
    // Exercise the enabled control before passive effects, without a timer race.
    useLayoutEffect(() => {
      if (revisionId === "starter") expect(clickPaperArmSubmit()).toBe(true);
    }, [revisionId]);
    return <button data-testid="paper-arm-submit" disabled={!revisionId} onClick={() => {
      void checkBeforeArm({ market: { venue: "kraken", pair: "SUIUSD" }, revisionId, balance: "1000" })
        .then(answer => result(answer.kind));
    }}>Start paper run</button>;
  }

  const view = render(<Form revisionId="" />);
  view.rerender(<Form revisionId="starter" />);
  if (changed) view.rerender(<Form revisionId="other" />);
  await waitFor(() => expect(result).toHaveBeenCalledTimes(1));
  expect(result).toHaveBeenCalledWith(changed ? "hold" : "arm");
  expect(read).toHaveBeenCalledTimes(1);
});
