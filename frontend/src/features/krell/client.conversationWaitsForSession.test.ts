/**
 * Krell's conversation read waits for the page's session: a deep link to
 * the Krell tab mounts before the bootstrap is answered. A session that
 * could not start does not hide the read: the engine's refusal comes back.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { createKrellClient } from "./client";

const session = vi.hoisted(() => ({ ready: null as null | ((ok: boolean) => void) }));

vi.mock("../../api/sessionReady", () => ({
  whenSessionReady: (): Promise<boolean> =>
    new Promise<boolean>((resolve) => {
      session.ready = resolve;
    }),
}));

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

async function settle(): Promise<void> {
  for (let i = 0; i < 5; i += 1) await Promise.resolve();
}

afterEach(() => {
  session.ready = null;
  vi.unstubAllGlobals();
});

describe("Krell's conversation read", () => {
  it("is sent only once the page's session is ready", async () => {
    const fetchMock = vi.fn(async () =>
      json({ schema_version: "1", ok: true, messages: [], profile: { mode: null }, budget: null, connection: null }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const read = createKrellClient().conversation();
    await settle();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(session.ready).not.toBeNull();

    session.ready?.(true);
    const result = await read;
    expect(result.ok).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toBe("/api/v1/krell/conversation");
  });

  it("is still sent when no session could start, so the engine's refusal shows", async () => {
    const fetchMock = vi.fn(async () => json({ detail: "session required" }, 403));
    vi.stubGlobal("fetch", fetchMock);

    const read = createKrellClient().conversation();
    await settle();
    session.ready?.(false);

    await expect(read).resolves.toEqual({ ok: false, code: "http_403", message: "session required" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
