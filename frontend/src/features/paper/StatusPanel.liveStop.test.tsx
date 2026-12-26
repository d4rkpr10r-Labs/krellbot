/**
 * Run's Stop on a live run: the live branch of Paper status offers one
 * control, Stop live run, says beside it that nothing is sent to the
 * exchange and what stays there, POSTs `live.disarm` once, and after a
 * confirmed stop says what stays at the exchange. What stays is said as
 * "any stop resting there", never as a stop that rests: nothing reads
 * whether one does. A refusal shows the backend's own words, a transport
 * failure is an unknown outcome that is never retried, and a paper run, or a
 * run whose mode the status does not give, offers no live stop. Nothing is
 * read for a live run until Stop is pressed.
 *
 * Engine evidence: `live.disarm` is `application.paper.stop_live_run`, which
 * removes the stored live record through `run.remove_armed` (as
 * `run.disarm_pack` does), refuses any record that is not live, and sends
 * nothing to the exchange.
 *
 * Every client and `fetch` here is an in-memory vi.fn() fake.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperCommandResult, PaperStatus } from "./client";

vi.mock("../../session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../session")>()),
  getCsrf: () => "live-stop-csrf",
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const DISCLOSURE =
  "Stop live run removes the arm only and sends nothing to Kraken. Any position this run holds on Kraken " +
  "stays open, and any stop resting there for it stays and can still sell. After the stop, Krellbot no longer " +
  "manages that position: it raises or re-places no stop for it and acts on no exit signal. To end it, close " +
  "the position and cancel any stop left for it on Kraken.";

const STOPPED_NOTE =
  "Stopped trend-follow on Kraken · SUI/USD. Nothing was sent to Kraken: any position the run held there " +
  "stays open, and any stop resting there for it stays and can still sell. Krellbot no longer manages that " +
  "position or re-places a stop for it. To end it, close the position and cancel any stop left for it on Kraken.";

const STOPPED: PaperCommandResult = {
  schema_version: "1",
  code: "disarmed",
  ok: true,
  effect: "changed",
  message:
    "Stopped the live run on kraken SUIUSD. Nothing was sent to the exchange: any position the run holds there " +
    "stays open, and any stop resting there for it stays and can still sell. Krellbot no longer manages that " +
    "position or re-places a stop for it. To end it, close the position and cancel any stop left for it on the " +
    "exchange.",
  revision_before: "before",
  revision_after: "after",
};

function status(extra: Partial<PaperStatus> = {}): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    entries_paused: false,
    mode: "live",
    pack_id: "trend-follow",
    ...extra,
  };
}

function makeClient(overrides: Partial<PaperClient> = {}): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue(status()),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    getLeftInPlace: vi.fn().mockResolvedValue([]),
    ...overrides,
  } as PaperClient;
}

function jsonResponse(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

function describedText(control: HTMLElement): string {
  return (control.getAttribute("aria-describedby") ?? "")
    .split(/\s+/)
    .filter(Boolean)
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");
}

function stopButton(): Promise<HTMLButtonElement> {
  return screen.findByRole("button", { name: /^stop live run$/i }) as Promise<HTMLButtonElement>;
}

describe("Stop live run in Paper status", () => {
  it("never offers Stop for a different market than the one selected", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const client = makeClient();
    render(<StatusPanel client={client} select={{ venue: "kraken", pair: "SOLUSD" }} />);

    await waitFor(() => expect(client.getStatus).toHaveBeenCalledWith({ venue: "kraken", pair: "SOLUSD" }));
    expect(await screen.findByText("Controls unavailable")).toBeDefined();
    expect(screen.queryByRole("button", { name: /^stop live run$/i })).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("is the one control a live run offers, says what stays at the exchange beside it, and reads nothing", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const client = makeClient();
    render(<StatusPanel client={client} />);

    const button = await stopButton();
    expect(describedText(button)).toBe(DISCLOSURE);
    expect(button.className).toContain("kbot-paper-status__action--danger");
    expect(button.disabled).toBe(false);
    expect(screen.getByTestId("live-run-market").textContent).toBe("Live run: trend-follow on Kraken · SUI/USD");
    expect(screen.getByTestId("paper-status-empty").textContent).toBe(
      "Controls unavailable for a live run, except Stop live run.",
    );
    for (const name of [/pause new buys/i, /resume new buys/i, /^stop paper run$/i, /close position/i, /raise/i]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(fetchMock).not.toHaveBeenCalled();
    expect(client.getLeftInPlace).not.toHaveBeenCalled();
  });

  it("POSTs live.disarm once with the session's CSRF token, then says what stays at the exchange", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(STOPPED));
    vi.stubGlobal("fetch", fetchMock);
    const getStatus = vi
      .fn()
      .mockResolvedValueOnce(status())
      .mockResolvedValue({ schema_version: "1", armed: false } satisfies PaperStatus);
    const onStatusMutated = vi.fn();
    const client = makeClient({ getStatus });
    render(<StatusPanel client={client} onStatusMutated={onStatusMutated} />);

    fireEvent.click(await stopButton());

    const note = await screen.findByTestId("paper-status-stopped-note");
    expect(note.textContent).toBe(STOPPED_NOTE);
    await waitFor(() => {
      expect(document.activeElement).toBe(note);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/commands");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
    expect(init.headers).toEqual({ "Content-Type": "application/json", "X-Krellbot-CSRF": "live-stop-csrf" });
    expect(JSON.parse(String(init.body))).toEqual({
      schema_version: "1",
      command: "live.disarm",
      payload: { venue: "kraken", pair: "SUIUSD" },
    });
    expect(client.disarm).not.toHaveBeenCalled();
    expect(client.getLeftInPlace).not.toHaveBeenCalled();
    expect(onStatusMutated).toHaveBeenCalledTimes(1);
    expect(getStatus).toHaveBeenCalledTimes(2);
    expect(await screen.findByText("Start a paper run with the strategy you picked")).toBeDefined();
    expect(screen.queryByRole("button", { name: /^stop live run$/i })).toBeNull();
  });

  it("sends one stop however often it is pressed while the first is answered", async () => {
    let answer: (response: Response) => void = () => undefined;
    const fetchMock = vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          answer = resolve;
        }),
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<StatusPanel client={makeClient()} />);

    const button = await stopButton();
    fireEvent.click(button);
    const pending = await screen.findByRole("button", { name: "Stopping…" });
    expect((pending as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(pending);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    answer(jsonResponse(STOPPED));
    await screen.findByTestId("paper-status-stopped-note");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows the backend's refusal and keeps the live run shown, reading nothing more", async () => {
    const refusal: PaperCommandResult = {
      schema_version: "1",
      code: "live_state_needs_newer_build",
      ok: false,
      effect: "refused",
      message:
        "The live run was not stopped. Live trading on kraken is read-only in this build. Reinstall Krellbot 1.0.0 or later to manage it.",
    };
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(refusal));
    vi.stubGlobal("fetch", fetchMock);
    const getStatus = vi.fn().mockResolvedValue(status());
    render(<StatusPanel client={makeClient({ getStatus })} />);

    fireEvent.click(await stopButton());

    expect((await screen.findByTestId("paper-status-error")).textContent).toBe(refusal.message);
    expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();
    expect((await stopButton()).disabled).toBe(false);
    expect(screen.getByTestId("live-run-market").textContent).toBe("Live run: trend-follow on Kraken · SUI/USD");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(getStatus).toHaveBeenCalledTimes(1);
  });

  it("treats a transport failure as an unknown outcome, never retries it and lets status be read again", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ detail: "csrf required" }, 403));
    vi.stubGlobal("fetch", fetchMock);
    const getStatus = vi.fn().mockResolvedValue(status());
    render(<StatusPanel client={makeClient({ getStatus })} />);

    fireEvent.click(await stopButton());

    expect((await screen.findByTestId("paper-status-unknown")).textContent).toBe(
      "Stop live run outcome unknown: live.disarm failed: 403. Refresh status to see the server state before retrying.",
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("paper-status-stopped-note")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /^refresh status$/i }));
    await waitFor(() => {
      expect(getStatus).toHaveBeenCalledTimes(2);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("is never offered for a paper run or a run whose mode the status does not give", async () => {
    render(<StatusPanel client={makeClient({ getStatus: vi.fn().mockResolvedValue(status({ mode: "paper" })) })} />);
    await screen.findByRole("button", { name: /^stop paper run$/i });
    expect(screen.queryByRole("button", { name: /stop live run/i })).toBeNull();
    expect(screen.queryByTestId("live-stop-run-disclosure")).toBeNull();

    cleanup();
    render(<StatusPanel client={makeClient({ getStatus: vi.fn().mockResolvedValue(status({ mode: undefined })) })} />);
    expect((await screen.findByTestId("paper-status-empty")).textContent).toBe("Controls unavailable");
    expect(screen.queryByRole("button", { name: /stop live run/i })).toBeNull();
  });
});
