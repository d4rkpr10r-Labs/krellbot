/**
 * Strategies explains the Editor's unsaved draft (M39.40), so a typo in it
 * mid-edit is about the draft, not saved content. A saved revision that
 * can't be read still says so.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { StrategyExplanation } from "./StrategyExplanation";

afterEach(cleanup);

describe("an unreadable strategy is named for what it is", () => {
  it("an unsaved draft that isn't readable JSON yet says so, without calling it saved", () => {
    render(<StrategyExplanation bytes={'{"label": "My breakout",'} revisionId={null} />);
    const unparsed = screen.getByTestId("strategy-explanation-unparsed");
    expect(unparsed.textContent).toBe(
      "This draft isn't readable JSON yet, so its rules cannot be explained here. Nothing about it is assumed or invented.",
    );
  });

  it("a saved revision that isn't readable JSON still says the saved content isn't", () => {
    render(<StrategyExplanation bytes="not json at all" revisionId="rev-bad" />);
    expect(screen.getByTestId("strategy-explanation-unparsed").textContent).toMatch(
      /^The saved content is not readable JSON, so its rules cannot be explained\s+here\. Nothing about it is assumed or invented\.$/,
    );
  });
});
