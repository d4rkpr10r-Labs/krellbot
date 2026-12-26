import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";
import { answer, DIGEST, example, KALSHI, openExample, serve } from "./pairStudyFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const notUsd = /(^|[^p])USD/;

it("shows declarations as declarations and never calls an unapproved pair the same bet", async () => {
  const calls = serve({ candidates: [answer("candidates")] });
  render(<PairStudy />);
  expect(calls).toHaveLength(0);
  fireEvent.click(await openExample());
  expect(calls.map(c => c.route)).toEqual(["candidates"]);
  // The original bytes go to the shortlist.
  expect(calls[0].body).toBe(JSON.stringify(example));
  const page = document.body.textContent!;
  expect(page).toContain("no unedited Kalshi and Polymarket pair can be approved yet");
  expect(page).toContain("Not shown to be the same bet.");
  expect(page).not.toContain("Same bet.");
  expect(screen.queryByRole("button", { name: "Simulate pair" })).toBeNull();
  const kalshi = within(screen.getByRole("region", { name: "Kalshi terms" }));
  expect(kalshi.getByText("Proposition side · declared")).toBeTruthy();
  expect(kalshi.getByText("Void treatment · declared")).toBeTruthy();
  expect(kalshi.getByText("Rule text · matches the capture")).toBeTruthy();
  expect(kalshi.getByText("Settlement source · declared")).toBeTruthy();
  const kalshiText = screen.getByRole("region", { name: "Kalshi terms" }).textContent!;
  // One order of the minimum, in USD, with the waiver end beside the zero fee.
  expect(kalshiText).toContain("one order of 0.01 costs 0.005 USD, fee 0 USD");
  expect(kalshiText).toContain("fee waived until 2026-12-10 00:00:00 UTC");
  expect(kalshiText).not.toContain("pUSD");
  const polymarket = screen.getByRole("region", { name: "Polymarket terms" });
  expect(within(polymarket).getByText("Settlement source · matches the capture")).toBeTruthy();
  expect(polymarket.textContent).toContain("one order of 5 costs 2.06 pUSD, fee 0.06 pUSD · fee rate 0.05");
  expect(polymarket.textContent).not.toMatch(notUsd);
  expect(screen.getByRole("button", { name: "Approve exact terms…" })).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: `Review ${KALSHI} and 124` }));
  const blocked = document.body.textContent!;
  expect(blocked).toContain("Approval is blocked:");
  expect(blocked).toContain("Proposition side is unknown or differs between the venues.");
  expect(blocked).toContain("Rule text is unknown or differs between the venues.");
  expect(blocked).toContain("A capture is missing or not current.");
  expect(screen.getByRole("region", { name: "Polymarket terms" }).textContent).toContain("No quotes: there is no capture.");
  expect(screen.queryByRole("button", { name: "Approve exact terms…" })).toBeNull();
});

it("approves only after an explicit confirmation of the exact digest, then reads the pair back", async () => {
  const calls = serve({ candidates: [answer("candidates"), answer("approved")], "rule-review": [answer("approve")] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  fireEvent.click(screen.getByRole("button", { name: "Approve exact terms…" }));
  const question = screen.getByRole("heading", { name: "Approve these exact terms?" });
  expect(document.activeElement).toBe(question);
  const group = screen.getByRole("group", { name: "Approve these exact terms?" });
  expect(group.textContent).toContain(DIGEST);
  const confirm = within(group).getByRole("button", { name: "Confirm approval" }) as HTMLButtonElement;
  expect(confirm.disabled).toBe(true);
  fireEvent.click(within(group).getByRole("button", { name: "Cancel" }));
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Approve exact terms…" }));
  expect(calls).toHaveLength(1);

  fireEvent.click(screen.getByRole("button", { name: "Approve exact terms…" }));
  fireEvent.click(screen.getByRole("checkbox", { name: /approve this digest/ }));
  // A double press sends one decision.
  fireEvent.click(screen.getByRole("button", { name: "Confirm approval" }));
  fireEvent.click(screen.getByRole("button", { name: "Confirm approval" }));
  expect(await screen.findByText("Same bet.")).toBeTruthy();
  expect(calls.map(c => c.route)).toEqual(["candidates", "rule-review", "candidates"]);
  expect(JSON.parse(calls[1].body)).toEqual({
    contracts: { kalshi: example.kalshi[0].terms, polymarket: example.polymarket[0].terms },
    sha256: DIGEST, decision: "approve",
  });
  expect(calls[2].body).toBe(calls[0].body);
  expect(document.activeElement?.textContent).toBe("Approved. The decision covers only this digest.");
  expect(screen.getByRole("button", { name: "Simulate pair" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Approve exact terms…" })).toBeNull();
});

type Shortlist = ReturnType<typeof answer<"approved">>;
it.each<[string, string[], string]>([
  ["one term", ["rules"], "but the rule text is unknown or differs between the venues."],
  ["two terms", ["rules", "source"], "but the rule text and the settlement source are unknown or differ between the venues."],
  ["a term and a capture", ["rules", "unverified_frame"],
    "but the rule text is unknown or differs between the venues, and a capture is missing or not current."],
  ["a capture", ["unverified_frame"], "but a capture is missing or not current."],
])("says what keeps an approved pair from being the same bet: %s", async (_, blocked, words) => {
  const body: Shortlist = answer("approved");
  const pair = body.candidates[0] as Shortlist["candidates"][0] & Record<string, unknown>;
  Object.assign(pair, { blocked, equivalent: false, orientation: "unknown" });
  if (blocked.includes("unverified_frame")) (pair.quotes as Record<string, unknown>).kalshi = { status: "stale" };
  serve({ candidates: [body] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  const page = document.body.textContent!;
  expect(page).toContain("Not shown to be the same bet. These exact terms are approved, " + words);
  if (!blocked.includes("unverified_frame")) expect(page).not.toContain("capture is missing or not current");
  expect(screen.queryByRole("button", { name: "Simulate pair" })).toBeNull();
});

it("shows both unmatched legs plainly in their own cash and clears the study when an input changes", async () => {
  const calls = serve({ candidates: [answer("approved")], "paired-simulation": [answer("study")] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  expect(document.body.textContent).toContain("Same bet.");
  fireEvent.click(screen.getByRole("button", { name: "Simulate pair" }));
  const result = await screen.findByRole("region", { name: "Paired simulation" });
  expect(JSON.parse(calls[1].body)).toEqual({
    contracts: { kalshi: example.kalshi[0].terms, polymarket: example.polymarket[0].terms },
    observations: { kalshi: example.kalshi[0].frame, polymarket: example.polymarket[0].frame },
    at_ms: example.at_ms, quantity: "5", kalshi_side: "yes",
  });
  const text = result.textContent!;
  expect(within(result).getByRole("heading", { level: 3 }).textContent).toBe("3 matched · 2 unmatched on Polymarket");
  expect(text).toContain("Kalshi · YES · partly filled");
  expect(text).toContain("3 of 5 filled in simulation · 0 unmatched");
  expect(text).toContain("Polymarket · NO · filled");
  expect(text).toContain("5 of 5 filled in simulation · 2 unmatched");
  expect(text).toContain("2 Polymarket contracts have no partner on Kalshi. They would stay exposed on their own.");
  expect(text).toContain("Cost 1.5 USD, fee 0 USD · fee waived until 2026-12-10 00:00:00 UTC");
  expect(text).toContain("Cost 2.06 pUSD, fee 0.06 pUSD · fee rate 0.05");

  fireEvent.change(screen.getByRole("textbox", { name: "Contracts per leg" }), { target: { value: "6" } });
  expect(screen.queryByRole("region", { name: "Paired simulation" })).toBeNull();
  const toggle = screen.getByRole("button", { name: "Compare two venues" });
  fireEvent.click(toggle);
  fireEvent.click(toggle);
  expect(screen.queryByRole("button", { name: `Review ${KALSHI} and 123` })).toBeNull();
  expect(calls).toHaveLength(2);
});

it("refuses a file that is not a JSON batch without sending it", async () => {
  const calls = serve({});
  render(<PairStudy />);
  fireEvent.click(screen.getByRole("button", { name: "Compare two venues" }));
  const input = screen.getByLabelText("Contract snapshots");
  fireEvent.change(input, { target: { files: [new File(["{\"at_ms\":1.5}"], "bad.json")] } });
  expect((await screen.findByRole("alert")).textContent).toBe(
    "This file is not a batch this page can read. Compare it with the example format.");
  fireEvent.change(input, { target: { files: [new File([new Uint8Array(2 * 1024 * 1024 + 1)], "big.json")] } });
  expect((await screen.findByRole("alert")).textContent).toBe("Choose a JSON batch between 1 byte and 2 MiB.");
  expect(calls).toHaveLength(0);
});
