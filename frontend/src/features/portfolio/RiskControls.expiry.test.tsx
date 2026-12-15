import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RiskControls } from "./RiskControls";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

async function show(age: unknown) {
  vi.useFakeTimers();
  const limits = {USD: "5", pUSD: "2", USDT: "10"};
  const usage = {
    USD: {state:"clear", loss:"3.000000000000000001"},
    pUSD: {state:"breach", loss:"2.05"},
    USDT: {state:"clear", loss:"0"},
  };
  const fetch = vi.fn(async (url: string) => Response.json(url.endsWith("global-loss")
    ? {schema_version:1, revision:2, limits, usage, frozen:true, max_age_seconds:60, fresh_for_ms:age}
    : url.endsWith("protections") ? {schema_version:1, runs:[]}
    : {schema_version:1, revision:0, families:[], usage:[], limits:[], unknown_units:[]}));
  vi.stubGlobal("fetch", fetch);
  await act(async () => { render(<RiskControls refreshKey={0} onChange={vi.fn()} />); });
  return fetch;
}

it("expires clear and breached amounts separately without an automatic write or losing precision", async () => {
  const fetch = await show({USD: 55, pUSD: 110, USDT:null});
  expect(screen.getByText("3.000000000000000001 of 5 USD · clear")).toBeTruthy();
  await act(async () => {await vi.advanceTimersByTimeAsync(55);});
  expect(screen.queryByText(/3\.000000000000000001/)).toBeNull();
  expect(screen.getByText("Unknown of 5 USD · stale")).toBeTruthy();
  expect(screen.getByText("2.05 of 2 pUSD · breach")).toBeTruthy();
  await act(async () => {await vi.advanceTimersByTimeAsync(55);});
  expect(screen.getByText("Unknown of 2 pUSD · stale")).toBeTruthy();
  expect(screen.getByText("0 of 10 USDT · clear")).toBeTruthy();
  expect(screen.getByText("New entries frozen")).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(3);
});

it("missing observation lifetime cannot support a clear amount", async () => {
  await show({pUSD: 30, USDT:null});
  expect(screen.getByText("Unknown of 5 USD · unknown")).toBeTruthy();
});
