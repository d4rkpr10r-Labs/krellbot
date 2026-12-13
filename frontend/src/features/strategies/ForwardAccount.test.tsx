import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { GridReplay } from "./GridReplay";

vi.mock("../../session", () => ({getCsrf: () => "token"}));
afterEach(() => {cleanup(); vi.unstubAllGlobals();});
const revision = "a".repeat(64);
const stamp = 1700000000000;
const receipt = "d".repeat(64);
const row = {
  revision_id:revision, receipt, status:"active", next_close_ms:stamp, blocked:false,
  result: {
    version:1, mode:"forward_paper", cash:"400",
    model:{id:"grid_cross",size:"unknown",assumptions:"No touch fills"},
    fills:[], levels:[],
    sha256:{pack:revision,recording:revision,cash:receipt,decisions:receipt},
  },
};
function open(kind:"grid"|"margin"|"basket" = "grid"){
  const http=vi.fn();
  vi.stubGlobal("fetch",http);
  render(<GridReplay revision={revision} kind={kind}/>);
  fireEvent.click(screen.getByText("Forward paper account"));
  expect(http).not.toHaveBeenCalled();
  return http;
}
function button(name:string){
  return screen.getByRole("button",{name}) as HTMLButtonElement;
}
function observation(text:string){
  fireEvent.change(screen.getByLabelText("Forward observation JSON"),{target:{value:text}});
}

it("starts explicitly, binds the prior receipt and asks for confirmation before requesting an exit", async()=>{
  const http=open();
  http.mockResolvedValueOnce(Response.json(row));
  expect(button("Start forward paper").disabled).toBe(true);
  observation('{"cash":"400"}');
  fireEvent.click(button("Start forward paper"));
  await screen.findByText(/Account active/);
  expect(http).toHaveBeenCalledWith("/api/v1/strategies/drafts/"+revision+"/forward-paper",
    expect.objectContaining({method:"POST",headers:expect.objectContaining({"X-Krellbot-CSRF":"token"})}));
  expect(JSON.parse(http.mock.calls[0][1].body)).toEqual({action:"start",observation:{cash:"400"}});
  expect(button("Process next close").disabled).toBe(true);
  http.mockResolvedValueOnce(Response.json({...row,blocked:true,receipt:revision}));
  observation('{"frames":[{}]}');
  fireEvent.click(button("Process next close"));
  await screen.findByText(/No new exposure/);
  expect(JSON.parse(http.mock.calls[1][1].body)).toEqual({action:"advance",receipt,observation:{frames:[{}]}});
  expect(button("Request closure").disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Type CLOSE to exit this account"),{target:{value:"CLOSE"}});
  http.mockResolvedValueOnce(Response.json({...row,status:"closing"}));
  fireEvent.click(button("Request closure"));
  await screen.findByText(/Account closing/);
  expect(JSON.parse(http.mock.calls[2][1].body)).toEqual({action:"close",receipt:revision});
  expect(screen.queryByRole("button",{name:"Request closure"})).toBeNull();
});

it("leaves the account unknown on wrong revision or invalid receipt",async()=>{
  const http=open();
  for(const answer of [{...row,revision_id:receipt},{...row,receipt:"na"}]){
    http.mockResolvedValueOnce(Response.json(answer));
    fireEvent.click(button("Read account"));
    expect((await screen.findByRole("alert")).textContent).toMatch(/verify/i);
    expect(screen.queryByText(/Account active/)).toBeNull();
  }
});

it.each(["basket","margin"] as const)("exposes forward paper with %s observation requirements",kind=>{
  open(kind);
  screen.getByText(kind==="basket"?/one aligned candle per pair/i:/one aligned mark/i);
  expect(button("Start forward paper").disabled).toBe(true);
});

it("never replays a stale step or trusts a wrong account mode",async()=>{
  const http=open();
  http.mockResolvedValueOnce(Response.json({...row,result:{...row.result,mode:"paper_replay"}}));
  fireEvent.click(button("Read account"));
  await screen.findByRole("alert");
  http.mockResolvedValueOnce(Response.json(row));
  fireEvent.click(button("Read account"));
  await screen.findByText(/Account active/);
  observation("{}");
  http.mockResolvedValueOnce(new Response("",{status:409}));
  fireEvent.click(button("Process next close"));
  expect((await screen.findByRole("alert")).textContent).toMatch(/Read account/);
  expect(screen.queryByText(/Account active/)).toBeNull();
  expect(http).toHaveBeenCalledTimes(3);
});
