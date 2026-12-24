import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";
import { answer, openExample, serve, UNREADABLE } from "./pairStudyFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each(["yes", "no"] as const)("refuses two %s legs even when the Kalshi side matches the request", async side => {
  const study = answer("study");
  study.legs.kalshi.side = side;
  study.legs.polymarket.side = side;
  const calls = serve({ candidates: [answer("approved")], "paired-simulation": [study] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  fireEvent.change(screen.getByRole("combobox", { name: "Kalshi side" }), { target: { value: side } });
  fireEvent.click(screen.getByRole("button", { name: "Simulate pair" }));
  expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
  expect(JSON.parse(calls[1].body).kalshi_side).toBe(side);
  expect(screen.queryByRole("region", { name: "Paired simulation" })).toBeNull();
});
