import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const revision = "a".repeat(64);

it("shows actual and target weights, freeze and cash without claiming a missed target", async () => {
  const pack = { ...seedOwnedStrategyPack("Basket"), schema_version: 1.1,
    execution: { basket: { model: "next_open", signal_pair: "BTCUSD" } } };
  const result = {
    version: 1, mode: "paper_replay", cash: "320", quote: "USD", equity:"1000", within_tolerance:false,
    model:{id:"next_open",size:"unknown",assumptions:"Signal fills on next open."},
    weights:[{symbol:"BTC",quantity:"2",weight_pct:"68",target_pct:"70",stop:"280"},
      {symbol:"USD",quantity:"320",weight_pct:"32",target_pct:"30",stop:null}],
    fills:[{bar:2,symbol:"BTC",qty:"2",side:"buy",price:"340",cash:"320",fee:"0",reason:"rebalance"}],
    decisions:[{bar:3,reason:"frozen",equity:"1000",max_drift_pct:"2"}],
    sha256:{pack:revision,recording:"b".repeat(64),decisions:"c".repeat(64),cash:"d".repeat(64)},
  };
  const http = vi.fn().mockResolvedValue(new Response(JSON.stringify({revision_id:revision,result})));
  vi.stubGlobal("fetch", http);
  const client = {create:vi.fn(),edit:vi.fn(),validate:vi.fn(),arm:vi.fn()};
  render(<Editor client={client} initial={{revision_id:revision,state:"validated",bytes:JSON.stringify(pack)}}/>);
  fireEvent.change(screen.getByLabelText("Recording JSON"), {target:{value:"{}"}});
  fireEvent.click(screen.getByRole("button",{name:"Replay basket"}));
  expect(await screen.findByText(/outside the drift band/i)).toBeTruthy();
  expect(screen.getByText(/BTC .*68% .*70%/i)).toBeTruthy();
  expect(screen.getByText(/320 USD/i)).toBeTruthy();
  expect(screen.getByText(/bar 3 .*frozen/i)).toBeTruthy();
  expect(http).toHaveBeenCalledWith("/api/v1/strategies/drafts/"+revision+"/basket-replay",
    expect.objectContaining({method:"POST",headers:expect.objectContaining({"X-Krellbot-CSRF":"csrf"})}));
  expect(client.arm).not.toHaveBeenCalled();
});
