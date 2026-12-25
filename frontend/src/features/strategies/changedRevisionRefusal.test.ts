import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient } from "./client";
import { createLibraryClient } from "./libraryClient";

/**
 * A saved revision whose file changed since it was saved is refused by the
 * engine with `revision_changed` and plain words (ADR 0719). Every draft
 * read or save shows those words alone: no status, no code.
 */

const WORDS =
  "This saved revision's file has changed since it was saved, so Krellbot won't use it. " +
  "Open another saved revision of this strategy, save it as a new revision and validate it.";
const REVISION = "a".repeat(64);

afterEach(() => {
  vi.unstubAllGlobals();
});

function answer(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

function answering(status: number, body: unknown): void {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(status, body)));
}

async function failure(pending: Promise<unknown>): Promise<string> {
  try {
    await pending;
  } catch (err) {
    return err instanceof Error ? err.message : String(err);
  }
  throw new Error("expected a refusal");
}

const CHANGED = { schema_version: "1", code: "revision_changed", message: WORDS };

describe("a saved revision whose file changed", () => {
  it("is refused in the engine's own words when the library opens it", async () => {
    answering(409, CHANGED);
    expect(await failure(createLibraryClient().getJson(REVISION))).toBe(WORDS);
  });

  it("is refused in the engine's own words when it is validated, edited or saved again", async () => {
    const client = createHttpClient();
    answering(409, CHANGED);
    expect(await failure(client.validate(REVISION))).toBe(WORDS);
    answering(409, CHANGED);
    expect(await failure(client.edit(REVISION, { id: "x" }))).toBe(WORDS);
    answering(409, CHANGED);
    expect(await failure(client.create({ id: "x" }))).toBe(WORDS);
  });

  it("is refused in the engine's own words when its layout is saved", async () => {
    answering(409, CHANGED);
    expect(await failure(createHttpClient().saveEditor!(REVISION, { layout: {} }))).toBe(WORDS);
  });
});

describe("other refusals of a draft read or save", () => {
  it("keep the messages they had", async () => {
    answering(500, { detail: "boom" });
    expect(await failure(createLibraryClient().getJson(REVISION))).toBe("library open failed: 500");
    answering(404, { code: "draft_not_found", message: "no saved revision has that id" });
    expect(await failure(createHttpClient().validate(REVISION))).toBe(
      "404 draft_not_found no saved revision has that id",
    );
    answering(404, { code: "draft_not_found", message: "no saved revision has that id" });
    expect(await failure(createHttpClient().saveEditor!(REVISION, { layout: {} }))).toBe(
      "editor save failed: 404",
    );
  });

  it("keep their messages when the answer is not JSON or names the code without words", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 409,
        json: async () => {
          throw new SyntaxError("not JSON");
        },
      } as unknown as Response),
    );
    expect(await failure(createLibraryClient().getJson(REVISION))).toBe("library open failed: 409");
    answering(409, { code: "revision_changed" });
    expect(await failure(createHttpClient().saveEditor!(REVISION, { layout: {} }))).toBe(
      "editor save failed: 409",
    );
  });
});
