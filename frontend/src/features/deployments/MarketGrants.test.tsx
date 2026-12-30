import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { createHttpClient } from "../operations/client";
import { LiveAuthorizationPanel } from "../operations/LiveAuthorizationPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("matches expiries by exact market and revokes only the clicked grant", async () => {
  const first = { venue: "kraken", pair: "XXBTZUSD" };
  const second = { venue: "kraken", pair: "SUIUSD" };
  const third = { venue: "coinbase", pair: "BTC-USD" };
  const rows = [
    { ...third, expires_at: 1900000003 },
    { ...second, expires_at: 1900000002 },
    { ...first, expires_at: 1900000001 },
  ];
  const view = (grants: typeof first[]) => Response.json({
    schema_version: "1",
    release_policy: "live_capable",
    confirmation_required: "LIVE",
    authorization: {
      active: true, grants, unreadable: true,
      expiries: rows.filter((r) => grants.some((g) => r.pair === g.pair)),
    },
  });
  const request = vi.fn()
    .mockResolvedValueOnce(view([first, second, third]))
    .mockResolvedValueOnce(Response.json({ ok: true }))
    .mockResolvedValueOnce(view([first, third]));
  vi.stubGlobal("fetch", request);
  render(<LiveAuthorizationPanel client={createHttpClient()} />);
  expect((await screen.findByRole("alert")).textContent).toContain("Grant that market again");
  for (const row of rows) {
    const at = new Date(row.expires_at * 1000).toISOString();
    expect(screen.getByText(`Authorized: ${row.venue} ${row.pair} until ${at}`)).toBeTruthy();
  }
  const name = "Revoke authorization for kraken SUIUSD";
  fireEvent.click(screen.getByRole("button", { name }));
  await waitFor(() => expect(request).toHaveBeenCalledTimes(3));
  expect(request.mock.calls[1][0]).toBe("/api/v1/operations/live-authorization");
  expect(request.mock.calls[1][1]).toMatchObject({
    method: "DELETE", credentials: "include", body: JSON.stringify(second),
    headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": expect.any(String) },
  });
  await waitFor(() => expect(screen.getAllByTestId("ops-live-auth-revoke")).toHaveLength(2));
  expect(screen.queryByRole("button", { name })).toBeNull();
  expect(screen.getByText(/Authorized: coinbase BTC-USD/)).toBeTruthy();
  expect(screen.getByText(/Authorized: kraken XXBTZUSD/)).toBeTruthy();
});
