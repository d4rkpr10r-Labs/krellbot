import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SpotRecorder } from "./SpotRecorder";

vi.mock("../../session",()=>({getCsrf:()=>"csrf"}));
afterEach(()=>{cleanup(); vi.unstubAllGlobals();});
const market={venue:"coinbase",pair:"ETH-USD"};
const row={
  market,status:"active",sequence:10,observed_ms:1700000000000,receipt:"a".repeat(64),
  cash:"500",reserved_cash:"99.5",inventory:"0",reserved_units:"0",fee_bps:30,bid:"99",
  settings:{cash:"500",quantity:"1",max_inventory:"2",lifetime:3,reprice_bps:40},
  orders:[{number:1,side:"buy",left:"1",price:"99"}],events:[],fills:[],
};
async function setup(){
  const http=vi.fn().mockResolvedValueOnce(Response.json({schema_version:"1",items:[]}));
  vi.stubGlobal("fetch",http);
  render(<SpotRecorder {...market}/>);
  fireEvent.click(screen.getByText("Record watched pairs"));
  fireEvent.click(await screen.findByText(/Forward quotes for coinbase ETH-USD/));
  expect(http).toHaveBeenCalledTimes(1);
  return http;
}
function button(name:string){return screen.getByRole("button",{name}) as HTMLButtonElement;}

it("uses the chosen market and applies the latest receipt to each explicit command",async()=>{
  const http=await setup();
  http.mockResolvedValueOnce(Response.json(row));
  fireEvent.change(screen.getByLabelText("Quote cash"),{target:{value:"500"}});
  fireEvent.click(button("Start paper quotes"));
  expect((await screen.findByText(/Order 1/)).textContent).toMatch(/buy 1 at 99/);
  expect(http.mock.calls[1][0]).toEqual("/api/v1/paper/forward-maker");
  const request=http.mock.calls[1][1];
  expect(request.headers["X-Krellbot-CSRF"]).toEqual("csrf");
  expect(JSON.parse(request.body)).toEqual({...market,action:"start",settings:row.settings});
  http.mockResolvedValueOnce(Response.json({...row,receipt:"b".repeat(64),sequence:11,inventory:"1",
    orders:[],events:[{side:"buy",order:1,status:"partial",reason:"cross"}],fills:[{side:"buy",quantity:"1",price:"99",fee:"0.3"}]}));
  fireEvent.click(button("Check newest book"));
  await screen.findByText(/partial .*cross/);
  screen.getByText(/Fee 0.3/);
  expect(JSON.parse(http.mock.calls[2][1].body)).toEqual({...market,action:"advance",receipt:row.receipt});
  expect(button("Cancel quotes and exit").disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Type CLOSE to exit quotes"),{target:{value:"CLOSE"}});
  http.mockResolvedValueOnce(Response.json({...row,status:"closing",orders:[]}));
  fireEvent.click(button("Cancel quotes and exit"));
  await screen.findByText(/Keep checking/);
  expect(JSON.parse(http.mock.calls[3][1].body)).toEqual({...market,action:"close",receipt:"b".repeat(64)});
});

it("allows an existing account to be read without an active watch and rejects stale replies",async()=>{
  const http=await setup();
  http.mockResolvedValueOnce(Response.json(row));
  fireEvent.click(button("Read quote account"));
  await screen.findByText(/Order 1/);
  http.mockResolvedValueOnce(new Response("",{status:409}));
  fireEvent.click(button("Check newest book"));
  await screen.findByRole("alert");
  expect(screen.queryByText(/Order 1/)).toBeNull();
  expect(http).toHaveBeenCalledTimes(3);
});

it.each([{market:{...market,pair:"BTC-USD"}},{receipt:"x"},{orders:[null]}])("never exposes controls on a mismatched reply",async bad=>{
  const http=await setup();
  http.mockResolvedValueOnce(Response.json({...row,...bad}));
  fireEvent.click(button("Read quote account"));
  await screen.findByRole("alert");
  expect(screen.queryByText("Check newest book")).toBeNull();
});

it.each([29999,30000])("labels only a book expired at commit as expired at %i ms",async age=>{
  const http=await setup();
  http.mockResolvedValueOnce(Response.json({...row,frozen:true,committed_ms:row.observed_ms+age,
    orders:[],events:[{side:"buy",order:1,status:"cancelled",reason:"frozen"}]}));
  fireEvent.click(button("Read quote account"));
  await screen.findByText(/cancelled .*bids blocked/);
  expect(Boolean(screen.queryByText(/Book expired/))).toBe(age===30000);
  expect(Boolean(screen.queryByText(/available cash and entry freeze/))).toBe(age<30000);
});

it("discards a pending receipt after a market switch",async()=>{
  const http=vi.fn().mockResolvedValueOnce(Response.json({schema_version:"1",items:[]}));
  vi.stubGlobal("fetch",http);
  const {rerender}=render(<SpotRecorder {...market}/>);
  fireEvent.click(screen.getByText("Record watched pairs"));
  fireEvent.click(await screen.findByText(/Forward quotes for coinbase ETH-USD/));
  let finish!: (value:Response)=>void;
  http.mockReturnValueOnce(new Promise<Response>(resolve=>{finish=resolve;}));
  fireEvent.click(button("Read quote account"));
  await screen.findByText(/Checking quote account/);
  const next={...market,pair:"BTC-USD"};
  rerender(<SpotRecorder {...next}/>);
  fireEvent.click(await screen.findByText(/Forward quotes for coinbase BTC-USD/));
  await act(async()=>finish(Response.json(row)));
  expect(screen.queryByText("Check newest book")).toBeNull();
  http.mockResolvedValueOnce(Response.json({...row,market:next,receipt:"b".repeat(64)}));
  fireEvent.click(button("Read quote account"));
  await screen.findByText(/Order 1/);
  http.mockResolvedValueOnce(Response.json({...row,market:next,receipt:"c".repeat(64)}));
  fireEvent.click(button("Check newest book"));
  expect(JSON.parse(http.mock.calls.at(-1)![1].body)).toEqual({...next,action:"advance",receipt:"b".repeat(64)});
  await screen.findByText(/Order 1/);
});
