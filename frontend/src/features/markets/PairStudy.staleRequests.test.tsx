import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";
import { answer, example, held, KALSHI, openExample, serve, UNCONFIRMED } from "./pairStudyFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function approve() {
  fireEvent.click(screen.getByRole("button", { name: "Approve exact terms…" }));
  fireEvent.click(screen.getByRole("checkbox", { name: /approve this digest/ }));
  // A pressed button takes focus in a browser. jsdom needs to be told.
  const confirm = screen.getByRole("button", { name: "Confirm approval" });
  confirm.focus();
  fireEvent.click(confirm);
}

it.each<[string, unknown]>([
  ["unavailable", Response.json({ error: { code: "busy", message: "Public market data is unavailable." } }, { status: 503 })],
  ["unreadable", new Response("not json", { status: 200 })],
  ["missing a check", { ...answer("approve"), equivalent: false }],
  ["unanswered", () => { throw new TypeError("Failed to fetch"); }],
])("hides the list after a decision whose outcome is %s, until a fresh scan reads it back", async (_, reply) => {
  const calls = serve({ candidates: [answer("candidates"), answer("approved")], "rule-review": [reply] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  await approve();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe(UNCONFIRMED);
  expect(document.activeElement).toBe(alert);
  expect(screen.queryByRole("button", { name: /^Review / })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Scan again" }));
  fireEvent.click(await screen.findByRole("button", { name: `Review ${KALSHI} and 123` }));
  expect(document.body.textContent).toContain("Same bet.");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(calls.map(c => c.route)).toEqual(["candidates", "rule-review", "candidates"]);
});

it("keeps the list after a read-only session refuses a decision before anything is saved", async () => {
  const readOnly = { code: "remote_read_only", ok: false, effect: "refused", detail: "Tailscale sessions are read-only." };
  serve({ candidates: [answer("candidates")], "rule-review": [Response.json(readOnly, { status: 403 })] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  await approve();
  expect((await screen.findByRole("alert")).textContent).toBe(
    "This Tailscale session is read-only, so it cannot run this research. Use a local session on this computer.");
  expect(screen.getByRole("button", { name: `Review ${KALSHI} and 123` })).toBeTruthy();
  // Focus stays on the confirmation, which is still there.
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Confirm approval" }));
  expect(document.body.textContent).not.toContain("Same bet.");
});

it("drops a scan answer that arrives after the panel closed or a newer batch was chosen", async () => {
  const slow = held(answer("candidates"));
  const later = held(answer("candidates"));
  const calls = serve({ candidates: [slow.reply, later.reply, answer("approved")] });
  render(<PairStudy />);
  const toggle = screen.getByRole("button", { name: "Compare two venues" });
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
  expect(screen.getByRole("status").textContent).toBe("Scanning the snapshots…");
  fireEvent.click(toggle);
  expect(calls[0].signal?.aborted).toBe(true);
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
  // A newer batch replaces the scan still running.
  const file = new File([JSON.stringify(example)], "mine.json");
  fireEvent.change(screen.getByLabelText("Contract snapshots"), { target: { files: [file] } });
  await waitFor(() => expect(calls).toHaveLength(3));
  expect(calls[1].signal?.aborted).toBe(true);
  expect(await screen.findByText(/Unverified local snapshots/)).toBeTruthy();
  await act(async () => { slow.release(); later.release(); });
  expect(screen.queryByText(/Synthetic example/)).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("drops a study answer when the number of contracts changes while it runs", async () => {
  const study = held(answer("study"));
  const calls = serve({ candidates: [answer("approved")], "paired-simulation": [study.reply] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  const simulate = screen.getByRole("button", { name: "Simulate pair" });
  fireEvent.click(simulate);
  fireEvent.click(simulate);
  expect(calls.map(c => c.route)).toEqual(["candidates", "paired-simulation"]);
  expect(simulate.getAttribute("aria-disabled")).toBe("true");
  fireEvent.change(screen.getByRole("textbox", { name: "Contracts per leg" }), { target: { value: "4" } });
  expect(calls[1].signal?.aborted).toBe(true);
  await act(async () => { study.release(); });
  expect(screen.queryByRole("region", { name: "Paired simulation" })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("refuses a study request without a positive number of contracts", async () => {
  const calls = serve({ candidates: [answer("approved")] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  for (const value of ["0", "", "-1", "1e3"]) {
    fireEvent.change(screen.getByRole("textbox", { name: "Contracts per leg" }), { target: { value } });
    fireEvent.click(screen.getByRole("button", { name: "Simulate pair" }));
    expect(screen.getByRole("alert").textContent).toBe("Enter a positive number of contracts, such as 5.");
  }
  expect(calls).toHaveLength(1);
});

it("hides the list after a decision refused as a bad request, because a failed save answers the same way", async () => {
  const invalid = { error: { code: "invalid_pair", message: "Check both contracts and review their exact terms." } };
  const calls = serve({
    candidates: [answer("candidates"), answer("approved")], "rule-review": [Response.json(invalid, { status: 400 })],
  });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  await approve();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe("Krellbot refused this decision or could not finish saving it. " +
    "Scan the snapshots again to see whether it was saved, and check both sets of terms.");
  expect(document.activeElement).toBe(alert);
  expect(screen.queryByRole("button", { name: /^Review / })).toBeNull();
  expect(document.body.textContent).not.toContain("Check both contracts");
  fireEvent.click(screen.getByRole("button", { name: "Scan again" }));
  fireEvent.click(await screen.findByRole("button", { name: `Review ${KALSHI} and 123` }));
  expect(document.body.textContent).toContain("Same bet.");
  expect(calls.map(c => c.route)).toEqual(["candidates", "rule-review", "candidates"]);
});

it("moves focus from Scan again to the alert when the scan fails again, and to the list when it answers", async () => {
  const busy = () => Response.json({ error: { code: "unavailable", message: "Busy." } }, { status: 503 });
  serve({ candidates: [busy(), busy(), answer("candidates")] });
  render(<PairStudy />);
  fireEvent.click(screen.getByRole("button", { name: "Compare two venues" }));
  fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
  await screen.findByRole("alert");
  for (const expected of ["alert", "list"]) {
    // A pressed button takes focus in a browser. jsdom needs to be told.
    const again = screen.getByRole("button", { name: "Scan again" });
    again.focus();
    fireEvent.click(again);
    const target = expected === "alert"
      ? await screen.findByRole("alert")
      : await screen.findByRole("heading", { name: "Synthetic example · 2 candidates" });
    expect(document.activeElement).toBe(target);
  }
});
