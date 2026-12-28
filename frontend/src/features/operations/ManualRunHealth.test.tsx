import { afterEach,expect,it,vi } from "vitest";
import { cleanup,fireEvent,render,screen } from "@testing-library/react";
import { OperationsHealth } from "./OperationsHealth";

afterEach(()=>{cleanup();vi.unstubAllGlobals();});

const grid={venue:"kraken",markets:["SUIUSD"],kind:"grid",state:"closing",health:"catch_up",
  revision:"1234abcd5678",last_ms:14400000,next_ms:18000000};
const maker={venue:"coinbase",markets:["BTC-USD"],kind:"maker",state:"active",health:"new_book",
  revision:null,last_ms:14000000,next_ms:null};

async function open(manual:unknown) {
  const onOpenManual=vi.fn();
  const fetch=vi.fn(async()=>Response.json({schema_version:1,as_of_ms:22200000,frozen:true,
    schedule:{capacity:2,enabled:false,offline:false,error:false,period_ms:3600000,next_tick_ms:null},
    spot:[],events:[],manual}));
  vi.stubGlobal("fetch",fetch);
  vi.stubGlobal("EventSource",undefined);
  render(<OperationsHealth onOpenManual={onOpenManual}/>);
  fireEvent.click(await screen.findByText("Read once"));
  await screen.findByText(/No paper spot runs/);
  return {fetch,onOpenManual};
}

it("separates manual exits from the scheduler and offers the correct tools without an order",async()=>{
  const {fetch,onOpenManual}=await open({unavailable:false,closed:1,accounts:[grid,maker]});
  expect(screen.getByText("No paper spot runs.")).toBeTruthy();
  expect(screen.getByText("No paper event runs.")).toBeTruthy();
  expect(screen.getByText(/kraken · SUIUSD/)).toBeTruthy();
  expect(screen.getByText(/Closing · Submit missing bars in order/)).toBeTruthy();
  expect(screen.getByText(/1234abcd5678/)).toBeTruthy();
  expect(screen.getByText(/1970-01-01T05:00:00.000Z/)).toBeTruthy();
  expect(screen.getByText(/Record a new book/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button",{name:"Open Strategies"}));
  fireEvent.click(screen.getByRole("button",{name:"Open Run in Advanced"}));
  expect(onOpenManual.mock.calls).toEqual([["strategies"],["maker"]]);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("preserves a closing row while another account cannot be read",async()=>{
  await open({unavailable:true,accounts:[grid],closed:0});
  expect(screen.getByText(/Closing · Submit missing bars/)).toBeTruthy();
  expect(screen.getByText(/Some manual checks unavailable/)).toBeTruthy();
});

it.each([undefined,{unavailable:false,closed:0,accounts:[{...maker,revision:"private"}]}])(
  "does not treat missing or malformed manual state as an empty home",async manual=>{
    await open(manual);
    expect(screen.getByText(/Manual account status unknown/)).toBeTruthy();
    expect(screen.queryByText(/No manual accounts|private/)).toBeNull();
  });

it("keeps every manual account reachable beyond the first page",async()=>{
  const accounts=Array.from({length:9},(_,i)=>({...grid,revision:String(i).padStart(12,"0")}));
  const {fetch}=await open({unavailable:false,accounts,closed:3});
  expect(screen.queryByText(/000000000008/)).toBeNull();
  fireEvent.click(screen.getByText("Show more manual accounts"));
  expect(screen.getByText(/000000000008/)).toBeTruthy();
  expect(screen.getByText(/Closed accounts · 3/)).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(1);
});
