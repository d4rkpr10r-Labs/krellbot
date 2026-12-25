/** Exchange-wide mode conflicts need distinct guidance. Contract KRELL-SIGNAL-20261010. */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { ToolResultCard } from "./ToolResultCard";

afterEach(cleanup);

it("does not suggest another pair on the same exchange when a live run may block paper", () => {
  const message = "Stop the live run existing on kraken ETHUSD before starting a paper run on this exchange, or use another exchange.";
  const { container } = render(
    <ToolResultCard
      name="paper_arm"
      result={{ ok: false, effect: "refused", code: "venue_mode_conflict", message, tool: "paper_arm", labels: ["paper"] }}
    />,
  );
  expect(screen.getByText(/Paper and live runs cannot share an exchange/).closest("details, [hidden]")).toBeNull();
  expect(screen.getByText(/Open Details to see what to check/).closest("details, [hidden]")).toBeNull();
  expect(container.textContent).not.toContain("another pair");
  const details = container.querySelector("details");
  expect(details?.open).toBe(false);
  expect(details?.textContent).toContain(message);
});
