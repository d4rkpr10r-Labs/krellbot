import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SpotRecorder } from "./SpotRecorder";

vi.mock("../../session", () => ({ getCsrf: () => "session-token" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const market = {venue:"coinbase",pair:"ETH-USD"};
const recent = [4,5].map(sequence=>({sequence, observed_ms:15000*sequence,source_sequence:String(sequence),gap:null}));
const digest = "a".repeat(64);

async function setup(bad: "pair" | "private" | "nested" | null = null) {
  const post = vi.fn(async (_url:string, init:RequestInit) => {
    const plan = JSON.parse(String(init.body));
    return Response.json({ ...(bad==="private"?{private_note:"sensitive"}:{}), plan:bad==="pair" ? {...plan,pair:"foreign"} : plan,mode:"paper_replay",model:"maker_cross_v1",
      queue:"unknown", fee_bps:120, fill_model:{id:"depth_constrained",size:"observed_depth_only"},
      cash:"899.812", inventory:"1", pnl_at_bid:"-1.188",
      events:[{order:1,sequence:4,side:"buy",price:"99",remaining:"2",status:"open",reason:"join"},
        {order:1,sequence:5,side:"buy",price:"99",remaining:"1",status:"partial",reason:"cross"},
        {order:1,sequence:5,side:"buy",price:"99",remaining:"1",status:"cancelled",reason:"end"}],
      fills:[{...(bad==="nested"?{path:"/home/secret"}:{}),sequence:5,order:1,side:"buy",quantity:"1",price:"99",fee:"1.188",cash:"899.812"}],
      ledger:[{sequence:4,frozen:false,cash:"1000",inventory:"0",reserved_cash:"200.376",reserved_units:"0"},
        {sequence:5,frozen:false,cash:"899.812",inventory:"1",reserved_cash:"0",reserved_units:"0"}],
      books_sha256:digest, ordered_events_sha256:digest, ordered_fill_sha256:digest, ledger_sha256:digest,
      receipt_sha256:digest,
    });
  });
  vi.stubGlobal("fetch",vi.fn().mockResolvedValueOnce(Response.json({schema_version:"1",items:[{...market,recent}]}))
    .mockImplementation(post));
  render(<SpotRecorder {...market}/>);
  fireEvent.click(screen.getByText("Record watched pairs"));
  fireEvent.click(await screen.findByText("Replay two-sided quotes"));
  fireEvent.change(screen.getByLabelText("Units per quote"),{target:{value:"2"}});
  fireEvent.click(screen.getByRole("button",{name:"Replay quotes"}));
  return post;
}

it("shows partial fills, expiry and reserved amounts with precise costs, and invalidates edited results",async()=>{
  const post=await setup();
  expect(await screen.findByText(/3 order events/)).toBeTruthy();
  expect(screen.getByText(/partial .*1 remaining/i)).toBeTruthy();
  expect(screen.getByText(/fee 1.188/i)).toBeTruthy();
  expect(screen.getByText(/200.376 reserved/)).toBeTruthy();
  expect(post).toHaveBeenCalledWith("/api/v1/paper/maker-replay",expect.objectContaining({
    method:"POST", headers:expect.objectContaining({"X-Krellbot-CSRF":"session-token"})}));
  const data=JSON.parse(String(post.mock.calls[0][1].body));
  expect(data).toMatchObject({...market,first:4,last:5,quantity:"2",frozen:[]});
  fireEvent.change(screen.getByLabelText("Frozen sequences"),{target:{value:"5"}});
  expect(screen.queryByText(/3 order events/)).toBeNull();
});

it("never displays a ledger for another requested pair",async()=>{
  await setup("pair");
  expect((await screen.findByRole("alert")).textContent).toMatch(/unavailable/i);
  expect(screen.queryByText(/order events/)).toBeNull();
});


it.each(["private","nested"] as const)("rejects unrecognized %s metadata before any export", async bad => {
  await setup(bad);
  expect((await screen.findByRole("alert")).textContent).toMatch(/unavailable/i);
  expect(screen.queryByRole("button",{name:"Download replay"})).toBeNull();
});
