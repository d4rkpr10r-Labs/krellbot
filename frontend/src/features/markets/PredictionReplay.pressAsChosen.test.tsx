import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionReplay } from "./PredictionReplay";
import type { PredictionPack } from "./PredictionPack";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const pack: PredictionPack = {
  schema_version:2, asset_class:"event_contract", id:"demo", minimum_edge:"0.02", leg_policy:"best_edge",
  market:{provider:"kalshi",market_id:"KX"},
  forecast:{probability_yes:"0.84",source:"station",input_version:"2",as_of_ms:1,expires_at_ms:1000000},
  risk:{per_order_contracts:"2",per_market_capital:"10",per_run_capital:"14",max_loss:"4",max_open_markets:1},
};
const choose = (file: File) => fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[file]}});

it("sends a large file's replay when it is pressed the instant the file is chosen", async () => {
  const fetch = vi.fn(async () => Response.json({error:{message:"Refused."}},{status:400}));
  vi.stubGlobal("fetch", fetch);
  render(<PredictionReplay {...pack.market} saved={{pack,pack_revision:"1".repeat(64)}} />);
  // Nothing is awaited between choosing the file and the press.
  choose(new File([" ".repeat(2*1024*1024), '{"observations":[]}'], "observations.json"));
  expect(screen.queryByText("Processing observations…")).toBeNull();
  const replay = screen.getByRole("button",{name:"Replay recording"}) as HTMLButtonElement;
  expect(replay.disabled).toBe(false);
  fireEvent.click(replay);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect((await screen.findByRole("alert")).textContent).toBe("Refused.");
  // Another large file starts clean.
  choose(new File([" ".repeat(2*1024*1024)], "second.json"));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByText(/second\.json · 2\.00 MiB/)).toBeDefined();
});

it("still refuses a file over the import limit and keeps no recording", async () => {
  render(<PredictionReplay {...pack.market} />);
  const file = new File(["{}"], "huge.json");
  Object.defineProperty(file,"size",{value:257*1024*1024});
  choose(file);
  expect((await screen.findByRole("alert")).textContent).toMatch(/^Choose a smaller recording\./);
  expect(screen.queryByRole("button",{name:"Replay recording"})).toBeNull();
});
