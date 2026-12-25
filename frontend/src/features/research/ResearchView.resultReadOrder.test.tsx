import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import type { ResearchJobSnapshot, StoredResult } from "./client";

afterEach(cleanup);

// An in-memory fake of the loopback research API that answers only when a
// step says so; no engine runs. Result reads are numbered in the order
// they are asked, and each result carries its number as the fee, so the
// screen names the read it shows.
function fakeApi() {
  const reads: Array<(answer: string) => void> = [];
  const jobs: Array<() => void> = [];
  let submit = (): void => {};
  let nextJob = "";
  const client: ResearchClient = {
    submitRun: vi.fn(() => new Promise<{ id: string; state: string }>((resolve) => {
      submit = () => resolve({ id: nextJob, state: "queued" });
    })),
    getJob: vi.fn((id: string) => new Promise<ResearchJobSnapshot>((resolve) => {
      jobs.push(() => resolve({ id, state: "succeeded" }));
    })),
    getResult: vi.fn(() => new Promise<StoredResult | null>((resolve, reject) => {
      const fee = reads.length + 1;
      reads.push((answer) => answer === "result" ? resolve({ legacy_receipt: { fee_bps: fee }, trace: [] })
        : answer === "null" ? resolve(null) : reject(new Error(`read ${fee} failed`)));
    })),
    cancelJob: vi.fn(), getResultDownload: vi.fn(),
  };
  return { client, reads, jobs, submit: () => submit(), next: (id: string) => { nextJob = id; } };
}

type Screen = { job: string; shows: number | "waiting" | "job error"; loadError?: true };

// Steps: "open A" opens job A from Jobs; "run B" presses Run, whose submit
// answers job B at "submit"; "done" tells the poll the job succeeded;
// "load" presses Load result; "2 result", "2 null" ("no result yet") and
// "2 fails" answer result read 2. After the last step the screen must show
// the newest read of the current job that found a result, never wait while
// one has, and show no error under a result that started after it.
const orders: Array<[string, string, Screen]> = [
  ["the open read answers after Load result", "open A, load, 2 result, 1 result", { job: "A", shows: 2 }],
  ["Load result answers after the open read", "open A, load, 1 result, 2 result", { job: "A", shows: 2 }],
  ["Load result finds no result yet, then the open read answers", "open A, load, 2 null, 1 result", { job: "A", shows: 1 }],
  ["the open read finds no result yet, then Load result answers", "open A, load, 1 null, 2 result", { job: "A", shows: 2 }],
  ["Load result fails, then the open read answers", "open A, load, 2 fails, 1 result", { job: "A", shows: 1 }],
  ["the open read fails, then Load result answers", "open A, load, 1 fails, 2 result", { job: "A", shows: 2 }],
  ["the open read fails after Load result answered", "open A, load, 2 result, 1 fails", { job: "A", shows: 2 }],
  ["only the open read, which finds no result yet", "open A, 1 null", { job: "A", shows: "waiting" }],
  ["a reload fails beside the result it could not replace", "open A, 1 result, load, 2 fails", { job: "A", shows: 1, loadError: true }],
  ["two reloads, the earlier answers last", "open A, 1 result, load, load, 3 result, 2 result", { job: "A", shows: 3 }],
  ["two reloads, the earlier fails first", "open A, 1 result, load, load, 2 fails, 3 result", { job: "A", shows: 3 }],
  ["two reloads, the earlier fails last", "open A, 1 result, load, load, 3 result, 2 fails", { job: "A", shows: 3 }],
  ["two reloads, the later finds no result yet", "open A, 1 result, load, load, 3 null, 2 result", { job: "A", shows: 2 }],
  ["a reload for A answers after B opened", "open A, 1 result, load, open B, 3 result, 2 result", { job: "B", shows: 3 }],
  ["a reload for A answers before B's read", "open A, 1 result, load, open B, 2 result, 3 result", { job: "B", shows: 3 }],
  ["a reload for A fails after B opened", "open A, 1 result, load, open B, 3 result, 2 fails", { job: "B", shows: 3 }],
  ["Load result before the poll's read finds no result yet", "run B, submit, load, done, 1 null, 2 result", { job: "B", shows: 2 }],
  ["Load result before the poll's read fails", "run B, submit, load, done, 1 fails, 2 result", { job: "B", shows: 2 }],
  ["Load result before the poll's read answers first", "run B, submit, load, done, 1 result, 2 result", { job: "B", shows: 2 }],
  ["Load result after the poll's read answers first", "run B, submit, done, load, 2 result, 1 result", { job: "B", shows: 2 }],
  ["Load result after the poll's read answers last", "run B, submit, done, load, 1 result, 2 result", { job: "B", shows: 2 }],
  ["a reload for A, pressed during Run, answers after B's submit", "open A, 1 result, run B, load, submit, done, 2 result, 3 result", { job: "B", shows: 3 }],
  ["a reload for A answers during Run, then B's read fails", "open A, 1 result, run B, load, 2 result, submit, done, 3 fails", { job: "B", shows: "job error" }],
  ["a reload for A fails during Run", "open A, 1 result, run B, load, 2 fails, submit, done, 3 result", { job: "B", shows: 3 }],
  ["Run again while the first run's read is out", "run B, submit, done, run C, submit, done, 1 result, 2 result", { job: "C", shows: 2 }],
  ["Run again; the first run's read answers last", "run B, submit, done, run C, submit, done, 2 result, 1 result", { job: "C", shows: 2 }],
  ["open a job while a run's read is out", "run B, submit, done, open A, 1 result, 2 result", { job: "A", shows: 2 }],
];

it.each(orders)("%s", async (_name, steps, expected) => {
  const api = fakeApi();
  const view = render(<ResearchView client={api.client} />);
  for (const [label, value] of [[/dataset path/i, "fixture.csv"], [/fee basis points/i, "10"], [/^from$/i, "0"], [/^to$/i, "4000"]] as const) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  for (const step of steps.split(", ")) {
    const [verb, detail] = step.split(" ");
    await act(async () => {
      if (verb === "open") view.rerender(<ResearchView client={api.client} openedJob={{ id: detail }} />);
      else if (verb === "run") {
        api.next(detail);
        fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
      } else if (verb === "submit") api.submit();
      else if (verb === "done") api.jobs.splice(0).forEach((succeed) => succeed());
      else if (verb === "load") fireEvent.click(screen.getByRole("button", { name: /^load result$/i }));
      else api.reads[Number(verb) - 1](detail);
    });
  }
  expect(screen.getByTestId("research-job-id").textContent).toContain(expected.job);
  if (typeof expected.shows === "number") {
    expect(screen.getByTestId("research-result-fee-bps").textContent).toBe(String(expected.shows));
  } else {
    expect(screen.queryByTestId("research-result")).toBeNull();
  }
  expect(screen.queryByTestId("research-job-status") !== null).toBe(expected.shows === "waiting");
  expect(screen.queryByTestId("research-job-error") !== null).toBe(expected.shows === "job error");
  expect(screen.queryByTestId("research-load-result-error") !== null).toBe(expected.loadError === true);
});
