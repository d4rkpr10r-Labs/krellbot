import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";
vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const base = "/api/v1/prediction-forecasts";
const inputs = {
  provider:"polymarket", market_id:"123", total:10, yes:8,
  as_of_ms:Date.UTC(2026,11,13,10), expires_at_ms:Date.UTC(2026,11,13,11),
};
const preview = {
  forecast:{
    provider:inputs.provider, market_id:inputs.market_id, horizon:"resolution", probability_yes:"0.750000000000",
    input_version:"operator-counts-v1/8/10",source:"Local Beta-Bernoulli v1",
    as_of_ms:inputs.as_of_ms,expires_at_ms:inputs.expires_at_ms,
  },
  sha256:"a".repeat(64),
};

async function entry(reply = preview, saved = true) {
  const posts: unknown[] = [];
  let registered = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    let data: unknown;
    if (url === base + "/assessment/scores") data = {state:"unlocked"};
    else if (url === base) data = {forecasts:registered ? [{...preview.forecast,outcome:"pending"}] : []};
    else if (url === base + "/local-model") {
      expect(options.headers).toMatchObject({"X-Krellbot-CSRF":"csrf"});
      const body = JSON.parse(options.body as string);
      posts.push(body);
      registered = Boolean(body.confirm && saved);
      data = body.confirm ? {registered:saved} : reply;
    } else throw new Error("unexpected request");
    return new Response(JSON.stringify(data));
  }));
  render(<ForecastPanel />);
  fireEvent.click(screen.getByText("Forecast evaluation"));
  fireEvent.click(await screen.findByText("Estimate from past outcomes"));
  for (const [name,value] of [
    ["Forecast venue","polymarket"], ["Market ID","123"], ["Resolved examples","10"], ["YES outcomes","8"],
    ["Data through (UTC)","2026-12-13T10:00"], ["Forecast expires (UTC)","2026-12-13T11:00"],
  ]) fireEvent.change(screen.getByLabelText(name),{target:{value}});
  fireEvent.click(screen.getByText("Preview probability"));
  return posts;
}

it("reviews a sourced local result, invalidates changes, then declares only reviewed evidence", async () => {
  const posts = await entry();
  expect(await screen.findByText(/YES probability · 75%/)).toBeTruthy();
  expect(posts).toEqual([{inputs}]);
  fireEvent.change(screen.getByLabelText("YES outcomes"),{target:{value:"7"}});
  expect(screen.queryByText("Register forecast")).toBeNull();
  fireEvent.change(screen.getByLabelText("YES outcomes"),{target:{value:"8"}});
  fireEvent.click(screen.getByText("Preview probability"));
  fireEvent.click(await screen.findByText("Register forecast"));
  expect(await screen.findByText(/polymarket · 123 · resolution · pending/)).toBeTruthy();
  expect(screen.getByText(/Local Beta-Bernoulli v1/)).toBeTruthy();
  expect(screen.getByText(/Forecast registered/)).toBeTruthy();
  expect(posts).toEqual([{inputs},{inputs},{inputs,confirm:preview.sha256}]);
});

it("refuses a mismatched market preview", async () => {
  await entry({...preview,forecast:{...preview.forecast,market_id:"124"}});
  await screen.findByRole("alert");
  expect(screen.queryByText("Register forecast")).toBeNull();
});

it("does not report an unchanged declaration as saved", async () => {
  await entry(preview, false);
  fireEvent.click(await screen.findByText("Register forecast"));
  await screen.findByText(/existing declaration stays unchanged/);
});
