import {cleanup,fireEvent,render,screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {GridReplay} from "./GridReplay";
import {ObservationFields} from "./ObservationFields";

vi.mock("../../session",()=>({getCsrf:()=>"token"}));
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const revision="a".repeat(64);
const receipt="b".repeat(64);
const input={venue:"kraken",pairs:["SUIUSD"],timeframe:"1h",open_ms:10800000,rate_due:null};
const candle={ts_ms:10800000,open:"10.01",high:"11",low:"10",close:"10.2",volume:"0"};
function enter(name:string,value:string){
  fireEvent.change(screen.getByLabelText(name),{target:{value}});
}
function fill(asset:string){
  for(const [name,value] of Object.entries(candle)){
    if(name!=="ts_ms") enter(asset+" "+name,String(value));
  }
}
const submit=()=>fireEvent.click(screen.getByRole("button",{name:"Process next close"}));

it("submits a single exact grid bar with the account receipt and no invented prices",async()=>{
  const answer={revision_id:revision,receipt,next_close_ms:14400000,next_input:input,blocked:false,status:"active",
    result:{mode:"forward_paper",version:1,cash:"400",model:{id:"grid_cross",assumptions:"Model"},levels:[],fills:[],
      sha256:{pack:revision,decisions:revision,cash:revision,recording:revision}}};
  const http=vi.fn().mockResolvedValueOnce(Response.json(answer)).mockResolvedValueOnce(Response.json({...answer,receipt:revision}));
  vi.stubGlobal("fetch",http);
  render(<GridReplay revision={revision}/>);
  fireEvent.click(screen.getByText("Forward paper account"));
  fireEvent.click(screen.getByRole("button",{name:"Read account"}));
  await screen.findByLabelText("SUIUSD open");
  expect((screen.getByLabelText("SUIUSD open") as HTMLInputElement).value).toBe("");
  fill("SUIUSD");
  submit();
  await screen.findByText(/Receipt aaaaa/);
  expect(JSON.parse(http.mock.calls[1][1].body)).toEqual({action:"advance",receipt,observation:{
    venue:"kraken",pair:"SUIUSD",timeframe:"1h",frames:[candle]}});
  expect((screen.getByLabelText("SUIUSD open") as HTMLInputElement).value).toBe("");
});

it("refuses a missing basket leg and an impossible range before submission",()=>{
  const send=vi.fn();
  render(<ObservationFields input={{...input,pairs:["ETHUSD","SUIUSD"]}} model="next_open" busy={false} send={send}/>);
  fill("SUIUSD");submit();
  expect(send).not.toHaveBeenCalled();
  fill("ETHUSD");enter("ETHUSD low","12");submit();
  expect(send).not.toHaveBeenCalled();
  enter("ETHUSD low","10");submit();
  expect(send).toHaveBeenCalledWith({venue:"kraken",timeframe:"1h",series:{SUIUSD:[candle],ETHUSD:[candle]}});
});

it.each([true,false])("collects an independent mark and only the scheduled rate when due=%s",due=>{
  const send=vi.fn();
  render(<ObservationFields input={{...input,rate_due:due}} model="isolated_mark" busy={false} send={send}/>);
  fill("SUIUSD");fill("Mark");
  enter("Mark high","13");
  if(due){
    submit();expect(send).not.toHaveBeenCalled();
    enter("Rate fraction","-0.0004");
  }else expect(screen.queryByLabelText("Rate fraction")).toBeNull();
  submit();
  expect(send).toHaveBeenCalledWith({venue:"kraken",timeframe:"1h",pair:"SUIUSD",frames:[candle],
    marks:[{...candle,high:"13"}],rates:due?[{ts_ms:10800000,rate:"-0.0004"}]:[]});
});

it("requires explicit empty sides and validates book ordering before matching",()=>{
  const send=vi.fn();
  render(<ObservationFields input={input} model="depth_constrained" busy={false} send={send}/>);
  fill("SUIUSD");submit();
  expect(send).not.toHaveBeenCalled();
  enter("Bids","none"); enter("Asks","9 1\n8 2");submit();
  expect(send).not.toHaveBeenCalled();
  enter("Asks","8 2\n9 1");submit();
  expect(send.mock.calls[0][0].frames[0].book).toEqual({observed_at_ms:14400000,asks:[["8","2"],["9","1"]],bids:[]});
});
