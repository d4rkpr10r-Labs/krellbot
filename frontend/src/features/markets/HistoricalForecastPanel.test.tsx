import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { HistoricalForecastPanel } from "./HistoricalForecastPanel";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function history(n = 100, paired = 80, clusters = 30) {
  return {
    origin: "unverified_history", input_sha256: "c".repeat(64),
    scores: {
      n, excluded: 3, clusters, paired, unmatched: n - paired,
      brier:"0.04", paired_brier:"0.04", midpoint_brier:"0.25", difference:"0.21", interval:["0.21","0.21"],
      deciles:Array.from({length:10}, (_,i) => i===8 ? { n,forecast:"0.8",observed:"1" } :
        { n:0,forecast:null,observed:null }),
      spreads: [{ n:paired,brier:"0.04",midpoint_brier:"0.25" },...Array(2).fill({ n:0,brier:null,midpoint_brier:null })],
    },
  };
}

function open(response: unknown) {
  const request = vi.fn(async (_url:string, _init:RequestInit) => Response.json(response));
  vi.stubGlobal("fetch", request);
  render(<HistoricalForecastPanel />);
  fireEvent.click(screen.getByText("Historical forecast research"));
  const choose = (file:File) => fireEvent.change(screen.getByLabelText("Forecast history JSON"), {target:{files:[file]}});
  const submit = () => fireEvent.click(screen.getByRole("button",{name:"Score historical file"}));
  return { request, choose, submit };
}

it("posts only the selected raw file to protected history and labels even a positive sample unverified", async () => {
  const {request, choose, submit} = open(history());
  const file = new File(['{"rows":[],"rows":[] }'], "history.json");
  choose(file);
  expect(request).not.toHaveBeenCalled();
  submit();
  const result = await screen.findByRole("region", {name:"Unverified history"});
  expect(request).toHaveBeenCalledTimes(1);
  const [url, init] = request.mock.calls[0];
  expect(url).toBe("/api/v1/prediction-forecasts/history");
  expect(init.method).toBe("POST");
  expect(init.credentials).toBe("same-origin");
  expect(init.body).toBe(file);
  const headers = new Headers(init.headers);
  expect(headers.get("Content-Type")).toBe("application/json");
  expect(headers.get("X-Krellbot-CSRF")).toBe("csrf");
  expect(result.textContent).toContain("80 of 100");
  expect(result.textContent).toContain("0.04");
  expect(result.textContent).toContain("0.25");
  expect(within(result).getAllByRole("table")).toHaveLength(2);
  expect(document.body.textContent).toContain("3 excluded");
  expect(document.body.textContent).toContain("c".repeat(64));
  expect(document.body.textContent).not.toMatch(/had lower error|reveal test|lock forecast|skill/i);
  choose(new File([], "empty.json"));
  expect(screen.queryByRole("region", {name:"Unverified history"})).toBeNull();
  expect(request).toHaveBeenCalledTimes(1);
});

it.each([[99,80,30],[100,79,30],[100,80,29]])("shows counts only at %i scored, %i pairs and %i groups",async(n,pairs,groups)=>{
  const {choose,submit} = open(history(n,pairs,groups));
  choose(new File(["{}"], "sparse.json")); submit();
  const result = await screen.findByRole("region", {name:"Unverified history"});
  expect(result.textContent).toContain("Coverage only");
  expect(result.textContent).toContain(pairs + " of " + n);
  expect(document.body.textContent).not.toMatch(/Brier|0\.21|0\.04|0\.25|skill|interval|lower error/i);
  expect(screen.queryByRole("table")).toBeNull();
});

it("refuses oversized and empty files before any request", () => {
  const {request,choose,submit} = open(history());
  for (const length of [0, 2097153]) {
    choose(new File([new Uint8Array(length)], "history.json")); submit();
    expect(screen.getByRole("alert").textContent).toContain("2 MiB");
  }
  expect(request).not.toHaveBeenCalled();
});

it.each([
  {...history(), origin:"verified"},
  {...history(), input_sha256:"incorrect"},
  {...history(), scores:{...history().scores, comparison:"lower_error"}},
  {...history(), scores:{...history().scores, paired:81}},
  {...history(), scores:{...history().scores, excluded:1901}},
])("refuses an inconsistent or misattributed response",async data=>{
  const {choose,submit} = open(data);
  choose(new File(["{}"], "damaged.json"));submit();
  expect((await screen.findByRole("alert")).textContent).toContain("Could not score");
  expect(screen.queryByRole("table")).toBeNull();
});
