import {act,cleanup,fireEvent,render,screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {ForwardAccount} from "./ForwardAccount";
import examples from "./forwardPaperExamples.json";
import {ObservationFields} from "./ObservationFields";

vi.mock("../../session",()=>({getCsrf:()=>"token"}));
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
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
  const {plan, answers} = examples.grid;
  const {revision_id: revision, receipt} = answers.start;
  const http = vi.fn().mockResolvedValueOnce(Response.json(answers.start))
    .mockResolvedValueOnce(Response.json(answers.bought));
  vi.stubGlobal("fetch", http);
  render(<ForwardAccount revision={revision} kind="grid" plan={plan}/>);
  fireEvent.click(screen.getByRole("button", {name: "Read account"}));
  fireEvent.click(await screen.findByRole("button", {name: "Enter observed fields"}));
  await screen.findByLabelText("SUIUSD open");
  expect((screen.getByLabelText("SUIUSD open") as HTMLInputElement).value).toBe("");
  fill("SUIUSD");
  submit();
  await screen.findByText(/^Bar added · /);
  expect(JSON.parse(http.mock.calls[1][1].body)).toEqual({action:"advance",receipt,observation:{
    venue:"kraken",pair:"SUIUSD",timeframe:"1h",frames:[candle]}});
  expect((screen.getByLabelText("SUIUSD open") as HTMLInputElement).value).toBe("");
});

it("discards a pending file read when switching observation modes", async () => {
  const { plan, answers } = examples.grid;
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(answers.start)));
  render(<ForwardAccount revision={answers.start.revision_id} kind="grid" plan={plan} />);
  fireEvent.click(screen.getByRole("button", { name: "Read account" }));
  let finish!: (value: string) => void;
  const text = vi.fn(() => new Promise<string>(resolve => { finish = resolve; }));
  fireEvent.change(await screen.findByLabelText("Next bar file"), { target: { files: [{ size: 2, text }] } });
  expect(text).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Enter observed fields" }));
  fireEvent.click(screen.getByRole("button", { name: "Enter observation as JSON" }));
  enter("Next bar JSON", '{"newer":true}');
  await act(async () => finish('{"stale":true}'));
  expect((screen.getByLabelText("Next bar JSON") as HTMLTextAreaElement).value).toBe('{"newer":true}');
});

it("refuses a missing basket leg and an impossible range before submission",()=>{
  const send=vi.fn();
  render(<ObservationFields input={{...input,pairs:["ETHUSD","SUIUSD"]}} model="basket_next_open" busy={false} send={send}/>);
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
