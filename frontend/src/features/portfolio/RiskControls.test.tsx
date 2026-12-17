import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RiskControls } from "./RiskControls";

vi.mock("../../session", () => ({getCsrf: () => "local"}));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const ready = { schema_version: 1, revision: 4, limits: {}, usage: {}, frozen: false, max_age_seconds: 300 };
function mount(loss: typeof ready | object) {
  const submit = vi.fn();
  vi.stubGlobal("fetch", async (path: string, options: RequestInit) => {
    if (options.method === "PUT") {
      submit(options);
      return new Response(null,{status:409});
    }
    return Response.json(path.endsWith("global-loss") ? loss : path.endsWith("protections")
      ? {schema_version: 1,runs: []}
      : {schema_version:1, revision:0, families:[], usage:[], limits:[], unknown_units:[]});
  });
  render(<RiskControls refreshKey={0} onChange={vi.fn()} />);
  return submit;
}

it("leaves independent risk checks usable when a limits response is incomplete", async () => {
  mount({schema_version: 1, revision:4});
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.queryByText("Save loss limits")).toBeNull();
  expect(screen.getByText("Add event family")).toBeTruthy();
});

it("shows stale revision conflicts without retrying a write", async () => {
  const submit = mount(ready);
  fireEvent.click(await screen.findByText("Save loss limits"));
  expect(await screen.findByText(/Settings changed elsewhere/)).toBeTruthy();
  expect(submit).toHaveBeenCalledTimes(1);
  expect(submit.mock.calls[0][0].headers["X-Krellbot-CSRF"]).toBe("local");
  expect(JSON.parse(submit.mock.calls[0][0].body).revision).toBe(4);
});
