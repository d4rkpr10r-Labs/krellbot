import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PackCatalogue } from "./PackCatalogue";
import { createHttpClient } from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function show(reply: Response) {
  vi.stubGlobal("fetch", vi.fn(async () => reply));
  render(<PackCatalogue client={{ ...createHttpClient(), subscriptionAvailable: async () => false }} />);
}

it("explains why the verified saved list is being used", async () => {
  show(Response.json({ stale: true, packs: [] }, { headers: { "X-Krellbot-Catalogue-Update": "rejected" } }));
  expect((await screen.findByTestId("pack-catalogue-saved-list-note")).textContent).toContain("saved");
  expect(screen.getByText(/couldn’t verify the new pack list/i)).toBeDefined();
});

it("distinguishes a rejected catalogue from an unreachable store without a saved copy", async () => {
  show(Response.json({ detail: "catalogue signature rejected" }, { status: 502 }));
  const message = (await screen.findByTestId("pack-catalogue-error")).textContent;
  expect(message).toContain("couldn’t verify the new pack list");
  expect(message).not.toContain("Couldn't reach");
});

it("never echoes arbitrary error detail or treats it as a verification failure", async () => {
  show(Response.json({ detail: "catalogue signature rejected: private text" }, { status: 502 }));
  const message = (await screen.findByTestId("pack-catalogue-error")).textContent;
  expect(message).toContain("Couldn't reach");
  expect(message).not.toContain("private text");
});

it("ignores an update warning on a fresh list", async () => {
  show(Response.json({ stale: false, packs: [] }, { headers: { "X-Krellbot-Catalogue-Update": "rejected" } }));
  await screen.findByTestId("pack-catalogue-version");
  expect(screen.queryByText(/couldn’t verify the new pack list/i)).toBeNull();
});
