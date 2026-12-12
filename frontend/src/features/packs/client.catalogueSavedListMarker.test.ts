/**
 * When the store's latest list can't be used (it can't be reached, or what it
 * sent is refused), the engine serves the list it saved the last time it
 * verified one, with `stale: true` and `verified_at` (M46.A5). The client
 * carries both, and trusts them only for display: `stale` is true only for
 * the boolean true, and `verified_at` is kept only when it is a string that
 * reads as a date. Fixture bodies only.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
});

const FROM_THE_STORE = {
  schema_version: "1",
  catalogue_version: "1",
  updated: "2026-11-15T00:00:00Z",
  packs: [{ id: "free-dual-ma", tier: "free", version: "1.0.0", permissions: [] }],
};

const SAVED_AT = "2027-01-15T08:00:00Z";

async function listCatalogue(body: Record<string, unknown>) {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => body } as Response);
  vi.stubGlobal("fetch", fetchMock);
  return createHttpClient().listCatalogue();
}

describe("the catalogue says when it is the list Krellbot saved", () => {
  it("marks a saved list and keeps the time the engine sent", async () => {
    const doc = await listCatalogue({ ...FROM_THE_STORE, stale: true, verified_at: SAVED_AT });

    expect(doc.stale).toBe(true);
    expect(doc.verified_at).toBe(SAVED_AT);
    expect(doc.catalogue_version).toBe("1");
    expect(doc.updated).toBe("2026-11-15T00:00:00Z");
    expect(doc.packs.map((pack) => pack.id)).toEqual(["free-dual-ma"]);
  });

  it("reads an answer with no marker as the store's own list", async () => {
    const doc = await listCatalogue(FROM_THE_STORE);

    expect(doc.stale).toBe(false);
    expect(doc.verified_at).toBeNull();
  });

  it.each([
    { stale: "true" },
    { stale: 1 },
    { stale: "yes" },
    { stale: null },
    { stale: {} },
    { stale: [true] },
    { stale: false },
  ])("takes stale $stale for the store's own list: only the boolean true marks a saved list", async ({ stale }) => {
    const doc = await listCatalogue({ ...FROM_THE_STORE, stale, verified_at: SAVED_AT });

    expect(doc.stale).toBe(false);
  });

  it.each([
    { verified_at: 1_800_000_000 },
    { verified_at: "yesterday" },
    { verified_at: "" },
    { verified_at: null },
    { verified_at: {} },
    { verified_at: [SAVED_AT] },
    { verified_at: true },
  ])("drops a saved time $verified_at that is not a date string", async ({ verified_at }) => {
    const doc = await listCatalogue({ ...FROM_THE_STORE, stale: true, verified_at });

    expect(doc.stale).toBe(true);
    expect(doc.verified_at).toBeNull();
  });
});
