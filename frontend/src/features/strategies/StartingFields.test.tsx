import {cleanup,fireEvent,render,screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {ForwardAccount} from "./ForwardAccount";
import {seedOwnedStrategyPack} from "./ownedStrategy";

vi.mock("../../session",()=>({getCsrf:()=>"csrf"}));
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const revision="a".repeat(64);
const bars="0,10,11,9,10.02,2\n3600000,10,11,9,10.03,3";
const frames=[
  {ts_ms:0,open:"10",high:"11",low:"9",close:"10.02",volume:"2"},
  {ts_ms:3600000,open:"10",high:"11",low:"9",close:"10.03",volume:"3"},
];
const one=[{venue:"kraken",pair:"SUIUSD"}];
function enter(label:string,value:string){
  fireEvent.change(screen.getByLabelText(label),{target:{value}});
}
async function setup(execution:object,markets=one){
  const pack={...seedOwnedStrategyPack("Setup"),schema_version:1.1,execution,markets,timeframe:"1h"};
  const kind = "basket" in execution ? "basket" : "margin" in execution ? "margin" : "grid";
  const post = vi.fn().mockResolvedValueOnce(Response.json({
    error: { code: "forward_account_not_found" },
  }, { status: 404 })).mockResolvedValue(Response.json({
    error: { code: "invalid_forward_observation" },
  }, { status: 400 }));
  vi.stubGlobal("fetch", post);
  render(<ForwardAccount revision={revision} kind={kind} plan={pack}/>);
  expect(post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"Read account"}));
  fireEvent.click(await screen.findByRole("button",{name:"Enter starting data"}));
  expect(post).toHaveBeenCalledTimes(1);
  expect(JSON.parse(post.mock.calls[0][1].body)).toEqual({action:"read"});
  post.mockClear();
  enter("Initial cash","400.01");
  enter("Trading fee (bps)","0");
  return post;
}
function submit(){fireEvent.click(screen.getByRole("button",{name:"Start forward paper"}));}

it("uses the exact saved market, explicit cash and explicit fee without asking for JSON",async()=>{
  const post=await setup({grid:{model:"grid_cross"}});
  enter("SUIUSD candles",bars);
  submit();
  expect(JSON.parse(post.mock.calls[0][1].body)).toEqual({action:"start",observation:{
    venue:"kraken",pair:"SUIUSD",timeframe:"1h",cash:"400.01",fee_bps:0,frames,
  }});
});

it("cannot silently substitute a missing basket observation or fee",async()=>{
  const post=await setup({basket:{}},[...one,{venue:"kraken",pair:"ETHUSD"}]);
  enter("SUIUSD candles",bars);
  enter("ETHUSD candles",bars.replace("3600000","7200000"));
  submit();expect(post).not.toHaveBeenCalled();
  enter("ETHUSD candles",bars);
  enter("Trading fee (bps)","");
  submit();expect(post).not.toHaveBeenCalled();
  enter("Trading fee (bps)","10");
  submit();
  expect(JSON.parse(post.mock.calls[0][1].body).observation.series).toEqual({SUIUSD:frames,ETHUSD:frames});
});

it("binds both book sides to the observed close, rejecting an omitted side",async()=>{
  const post=await setup({grid:{model:"depth_constrained"}});
  enter("SUIUSD candles",bars);
  const books="3600000,bid,none\n3600000,ask,11,3\n7200000,bid,10,2";
  enter("Book levels",books);submit();
  expect(post).not.toHaveBeenCalled();
  enter("Book levels",books+"\n7200000,ask,11,2");submit();
  expect(JSON.parse(post.mock.calls[0][1].body).observation.frames[0].book).toEqual({
    observed_at_ms:3600000,bids:[],asks:[["11","3"]],
  });
});

it("requires mark alignment, complete rates and an explicit public economics declaration",async()=>{
  const post=await setup({margin:{product:"linear_perpetual"}});
  enter("SUIUSD candles",bars);enter("Mark candles",bars);
  enter("Quote currency","USD");enter("Contract lot","0.01");enter("Maximum leverage","10");
  enter("Maintenance (bps)","300");enter("Liquidation fee (bps)","10");
  enter("Bars between rates","1");
  enter("Rate history","0,0.001");submit();
  expect(post).not.toHaveBeenCalled();
  enter("Rate history","0,0.001\n3600000,-0.002");submit();
  expect(post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText("I checked the public contract terms and rates"));
  submit();
  const observation=JSON.parse(post.mock.calls[0][1].body).observation;
  expect(observation.instrument).toEqual({...one[0],quote:"USD",lot:"0.01",product:"linear_perpetual",max_leverage:10,
    maintenance_bps:300,liquidation_fee_bps:10,rate_period_bars:1,first_rate_ms:0,source:"public_recording"});
  expect(observation.rates[1]).toEqual({ts_ms:3600000,rate:"-0.002"});
  expect(observation.marks).toEqual(frames);
});

it("asks which market to fund for a multi-market grid",async()=>{
  const post=await setup({grid:{model:"grid_cross"}},[...one,{venue:"coinbase",pair:"SOL-USD"}]);
  expect((screen.getByRole("combobox",{name:"Grid market"}) as HTMLSelectElement).selectedOptions[0].textContent)
    .toContain("Choose a market");
  submit();expect(post).not.toHaveBeenCalled();
  fireEvent.change(screen.getByRole("combobox",{name:"Grid market"}),{target:{value:"1"}});
  enter("SOL-USD candles",bars);enter("Initial cash","250");enter("Trading fee (bps)","20");
  submit();
  expect(JSON.parse(post.mock.calls[0][1].body).observation).toMatchObject({venue:"coinbase",pair:"SOL-USD"});
});

it("refuses a full-balance commission on a basket before submitting",async()=>{
  const post=await setup({basket:{}},[...one,{venue:"kraken",pair:"ETHUSD"}]);
  enter("SUIUSD candles",bars);enter("ETHUSD candles",bars);
  enter("Trading fee (bps)","10000");submit();
  expect(post).not.toHaveBeenCalled();
  expect(screen.getByRole("alert").textContent).toContain("9999");
  enter("Trading fee (bps)","9999");submit();
  expect(JSON.parse(post.mock.calls[0][1].body).observation.fee_bps).toBe(9999);
});

it("refuses 10000 bps for margin and submits the exact upper bound",async()=>{
  const post=await setup({margin:{product:"linear_perpetual"}});
  enter("SUIUSD candles",bars);enter("Mark candles",bars);
  enter("Quote currency","USD");enter("Contract lot","0.01");enter("Maximum leverage","10");
  enter("Maintenance (bps)","300");enter("Liquidation fee (bps)","10");
  enter("Bars between rates","1");enter("Rate history","0,0.001\n3600000,-0.002");
  const confirmation=screen.getByLabelText("I checked the public contract terms and rates") as HTMLInputElement;
  enter("Trading fee (bps)","10000");
  fireEvent.click(confirmation);submit();
  expect(post).not.toHaveBeenCalled();
  expect(screen.getByRole("alert").textContent).toContain("9999");
  enter("Trading fee (bps)","9999");
  expect(confirmation.checked).toBe(false);
  submit();
  expect(post).not.toHaveBeenCalled();
  expect(screen.getByRole("alert").textContent).toContain("Check the public contract terms");
  fireEvent.click(confirmation);submit();
  expect(post).toHaveBeenCalledTimes(1);
  expect(JSON.parse(post.mock.calls[0][1].body).observation.fee_bps).toBe(9999);
});
