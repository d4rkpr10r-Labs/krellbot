import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const revision = "a".repeat(64);
const draft = { ...seedOwnedStrategyPack("Margin"), schema_version: 1.1,
  execution:{margin:{product:"linear_perpetual",side:"short",leverage:4}} };
const result = {
  version: 1, mode: "paper_replay", cash: "500", quote: "USDT", equity:"1004", signed_quantity:"-20", margin:"504",
  product:"linear_perpetual", side:"short", leverage:4, venue:"binance", pair:"BTCUSDT",
  model:{id:"isolated_mark",size:"unknown",assumptions:"Carry applies before trading."},
  liquidated:false, uncovered:"0", carrying_cash:"4",
  funding:[{bar:3,mark:"100",rate:"0.002",cash_change:"4"}],
  fills:[{bar:2,qty:"20",side:"sell",price:"100",cash:"500",fee:"0",reason:"entry"}],
  decisions:[{bar:3,liquidation_price:"119",maintenance:"100",frozen:false}],
  sha256:{pack:revision,recording:"b".repeat(64),decisions:"c".repeat(64),cash:"d".repeat(64)},
};

function setup(answer:unknown) {
  const http = vi.fn().mockResolvedValue(new Response(JSON.stringify({revision_id:revision,result:answer})));
  vi.stubGlobal("fetch", http);
  const client = {create:vi.fn(),edit:vi.fn(),validate:vi.fn(),arm:vi.fn()};
  render(<Editor client={client} initial={{revision_id:revision,state:"validated",bytes:JSON.stringify(draft)}}/>);
  fireEvent.change(screen.getByLabelText("Recording JSON"), {target:{value:"{}"}});
  fireEvent.click(screen.getByRole("button",{name:"Replay margin"}));
  return {http,client};
}

it("shows isolated collateral and the recorded funding credit without opening an account", async () => {
  const {http,client} = setup(result);
  expect(await screen.findByText(/binance .*BTCUSDT .*short .*4×/i)).toBeTruthy();
  expect(screen.getByText(/signed quantity -20/i)).toBeTruthy();
  expect(screen.getByText(/collateral 504 USDT/i)).toBeTruthy();
  expect(screen.getByText(/liquidation mark 119/i)).toBeTruthy();
  expect(screen.getByText(/bar 3 .*0.002 .*100 .*credit 4 USDT/i)).toBeTruthy();
  expect(screen.queryByText(/level undefined/i)).toBeNull();
  expect(http).toHaveBeenCalledWith("/api/v1/strategies/drafts/"+revision+"/margin-replay",
    expect.objectContaining({method:"POST",headers:expect.objectContaining({"X-Krellbot-CSRF":"csrf"})}));
  expect(client.arm).not.toHaveBeenCalled();
});

it.each([{funding:null},{decisions:[]},{model:{id:"next_open"}},{liquidated:"false"},{carrying_cash:"NaN"}])(
  "refuses incomplete margin evidence %j", async bad => {
    setup({...result,...bad});
    expect(await screen.findByText(/cannot verify this margin result/i)).toBeTruthy();
    expect(screen.queryByText(/collateral 504 USDT/i)).toBeNull();
  });
