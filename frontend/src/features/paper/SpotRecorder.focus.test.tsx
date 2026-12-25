import { Profiler } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SpotBooks } from "./SpotBooks";

vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const START = "Start a new watch list";
const button = (name: string) => screen.queryByRole("button", { name });

/** A browser may paint any commit, so focus must have moved on in the commit that removes the focused button. */
it("moves focus to the next step in the same commit that removes Start a new watch list", async () => {
  const replies = [
    Response.json({ code: "spot_watchlist_unreadable" }, { status: 409 }),
    Response.json({ schema_version: "1", items: [] }),
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => replies.shift()),
  );
  const commits: { start: boolean; focused: string | null }[] = [];
  render(
    <Profiler
      id="recorder"
      onRender={() =>
        commits.push({
          start: button(START) !== null,
          focused: document.activeElement === document.body ? null : (document.activeElement?.textContent ?? null),
        })
      }
    >
      <SpotBooks />
    </Profiler>,
  );
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  const start = await screen.findByRole("button", { name: START });
  start.focus();
  fireEvent.click(start);
  await vi.waitFor(() => expect(button(START)).toBeNull());
  const shown = commits.findIndex((commit) => commit.start);
  expect(commits.slice(shown).find((commit) => !commit.start)).toEqual({ start: false, focused: "Watch pair" });
});
