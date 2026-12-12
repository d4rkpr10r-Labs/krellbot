/**
 * Deploy's first reads wait for the page's session: a deep link to Deploy
 * mounts Live guardrails and the live arm before the bootstrap is answered.
 * A session that could not start does not hide the reads: the engine's
 * refusal comes back and each panel shows its own error.
 * Contract: KRELL-SIGNAL-20261010.
 */
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LiveArmConfirm } from "./LiveArmConfirm";
import { LiveGuardrails } from "./LiveGuardrails";

const session = vi.hoisted(() => ({ waiting: [] as Array<(ok: boolean) => void> }));

vi.mock("../../api/sessionReady", () => ({
  whenSessionReady: (): Promise<boolean> =>
    new Promise<boolean>((resolve) => {
      session.waiting.push(resolve);
    }),
}));

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const GUARDRAILS = {
  schema_version: "1",
  venue: "kraken",
  pair: null,
  pack: null,
  ok: false,
  code: "live_not_authorized",
  effect: "refused",
  blocking_codes: ["live_not_authorized"],
  rails: [{ id: "kill_switch", active: true, blocking: false, code: null, message: "kill switch clear" }],
};

const AUTHORIZATION = {
  release_policy: "live_allowed",
  release_policy_code: "ok",
  confirmation_required: "LIVE",
};

/** The engine as it answers with a session, or (`session: false`) without one. */
function stubEngine({ session: held }: { session: boolean }): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    if (!held) return json({ detail: "session required" }, 403);
    const path = new URL(String(input), "http://127.0.0.1").pathname;
    if (path === "/api/v1/operations/live-guardrails") return json(GUARDRAILS);
    if (path === "/api/v1/operations/live-authorization") return json(AUTHORIZATION);
    return json({ detail: "not stubbed" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function readPaths(fetchMock: ReturnType<typeof vi.fn>): string[] {
  return fetchMock.mock.calls.map(([input]) => new URL(String(input), "http://127.0.0.1").pathname);
}

async function flush(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 5; i += 1) await Promise.resolve();
  });
}

async function answerSession(ok: boolean): Promise<void> {
  await act(async () => {
    for (const resolve of session.waiting.splice(0)) resolve(ok);
  });
}

afterEach(() => {
  cleanup();
  session.waiting = [];
  vi.unstubAllGlobals();
});

describe("Deploy's first reads on a page whose session is still starting", () => {
  it("are sent only once the session is ready, and load with no error", async () => {
    const fetchMock = stubEngine({ session: true });
    render(
      <>
        <LiveGuardrails />
        <LiveArmConfirm />
      </>,
    );
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(session.waiting).toHaveLength(2);
    expect(screen.getByTestId("live-guardrails-refresh").textContent).toBe("Loading…");
    expect(screen.getByTestId("live-arm-confirm-refresh").textContent).toBe("Loading…");

    await answerSession(true);
    await waitFor(() => {
      expect(screen.getByTestId("live-guardrails-result")).toBeTruthy();
      expect(screen.getByTestId("live-arm-confirm-refresh").textContent).toBe("Retry");
    });
    expect(readPaths(fetchMock).sort()).toEqual([
      "/api/v1/operations/live-authorization",
      "/api/v1/operations/live-guardrails",
    ]);
    expect(screen.queryByTestId("live-guardrails-load-error")).toBeNull();
    expect(screen.queryByTestId("live-arm-confirm-load-error")).toBeNull();
  });

  it("are still sent when no session could start, and each panel shows the refusal", async () => {
    const fetchMock = stubEngine({ session: false });
    render(
      <>
        <LiveGuardrails />
        <LiveArmConfirm />
      </>,
    );
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();

    await answerSession(false);
    expect((await screen.findByTestId("live-guardrails-load-error")).textContent).toMatch(/403/);
    expect((await screen.findByTestId("live-arm-confirm-load-error")).textContent).toMatch(/403/);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
