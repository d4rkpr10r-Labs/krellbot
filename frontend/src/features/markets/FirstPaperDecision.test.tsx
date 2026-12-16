import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ArmPredictionRun, PredictionRunsPanel } from "./PaperMarkets";
import { PROVIDERS, type Provider } from "./client";
import examples from "./waitExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

for (const provider of ["kalshi", "polymarket"] as const) {
  it("shows the pinned " + provider + " trade-off before either setup and keeps the forecast untouched", async () => {
    const send = vi.fn(async () => Response.json({}, {status:503}));
    vi.stubGlobal("fetch", send);
    const start = vi.fn();
    render(<ArmPredictionRun provider={provider} market="other-market" canArm onStarted={start} closeTime={null} />);
    fireEvent.click(screen.getByText("Paper trade this market"));
    const field = screen.getByLabelText(/YES probability/) as HTMLInputElement;
    fireEvent.change(field, {target:{value:"0.33"}});
    const toggle = screen.getByText("Try the pinned " + PROVIDERS[provider] + " example");
    fireEvent.click(toggle);
    const guide = within(toggle.closest("details")!);
    expect(guide.queryByLabelText("Example venue")).toBeNull();
    expect(guide.getByText(/Synthetic market/).textContent).toContain(examples[provider].recording.market_id);
    expect(guide.getByText(/after fees/).textContent).toContain("0.02");
    expect(guide.getByText(/maximum loss/).textContent).toContain(provider === "kalshi" ? "2.5875 USD" : "2.5625 pUSD");
    expect(guide.getByText(/later book/)).toBeDefined();
    expect(send).not.toHaveBeenCalled();
    fireEvent.click(guide.getByRole("button",{name:"Replay the repeated book"}));
    expect((await guide.findByRole("alert")).textContent).toContain("unavailable");
    expect(send.mock.calls).toHaveLength(1);
    expect(send).toHaveBeenCalledWith("/api/v1/prediction-replay", expect.objectContaining({method:"POST"}));
    expect(field.value).toBe("0.33");
    fireEvent.change(screen.getByLabelText("Strategy setup"), {target:{value:"pack"}});
    expect(guide.getByText(/Synthetic market/)).toBeDefined();
    expect(start).not.toHaveBeenCalled();
  });
}

function recorded(provider: Provider) {
  const revision = "a".repeat(64);
  const intent = provider === "kalshi" ? "buy_yes" : "buy_no";
  const run_id = "paper-decision";
  return {
    provider, run_id, market_id:"123", state:"armed", source:"fixture", last_check_ms:1234,
    expires_at_ms:2000, as_of_ms:10, capital:"100", probability_yes:provider === "kalshi" ? "0.90" : "0.10", minimum_edge:"0.02",
    pack_revision:revision,
    account:{cash:"97", available:"97", reserved:"0", positions:[], orders:[], fees:"0.12", realized_pnl:"0"},
    last_decision:{
      status:"filled", pack_revision:revision, request_id:"check", intent, edge_per_contract:"0.38250000",
      forecast:{minimum_edge:"0.02"}, reason:"forecast_exceeds_estimated_cost", decision_book_ms:91,
      order:{status:"filled", intent, filled:"5", created_ms:100, book_observed_ms:200,
        provenance:{pack_id:run_id,pack_revision:revision,intent_id:"check"}},
    },
  };
}

it.each(["kalshi","polymarket"] as const)("explains a recorded %s fill from the decision and its own receipt", async provider=>{
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({runs:[recorded(provider)]})));
  render(<PredictionRunsPanel initiallyOpen/>);
  const line = await screen.findByText(/estimated advantage after fees/);
  expect(line.textContent).toContain(provider === "kalshi" ? "5 YES" : "5 NO");
  expect(line.textContent).toContain("0.38250000");
  expect(line.textContent).toContain("0.02");
  expect(line.textContent).toContain("later book");
});

it.each(["book","revision","edge","request","side"])("leaves fill reasoning unknown on invalid %s evidence", async fault=>{
  const run = recorded("kalshi");
  const d = run.last_decision;
  if(fault==="book") d.order.book_observed_ms = d.order.created_ms;
  if(fault==="revision") d.order.provenance.pack_revision = "b".repeat(64);
  if(fault==="edge") d.edge_per_contract = "1e999";
  if(fault==="request") d.order.provenance.intent_id = "wrong";
  if(fault==="side") d.order.intent = "buy_no";
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({runs:[run]})));
  render(<PredictionRunsPanel initiallyOpen/>);
  await screen.findByText(/Fill explanation unknown/);
  expect(screen.queryByText(/estimated advantage/)).toBeNull();
});

it.each(["kalshi","polymarket"] as const)("rejects an inconsistent %s fee in a pinned loss example", async provider => {
  vi.stubGlobal("fetch", vi.fn(async (_url:string, init:RequestInit) => {
    const {recording} = JSON.parse(String(init.body));
    const observations = recording.observations;
    const pending = observations.length === 2;
    return Response.json({
      provider, market_id:recording.market_id, source:"Fixture", observation_count:observations.length,
      pending_at_end:pending, account:pending ? {cash:"100", fees:"0"} : {cash:"97", fees:"0.5"},
      events:observations.map((frame:{captured_at_ms:number}, i:number)=>({
        at_ms:frame.captured_at_ms,
        ...(i < 2 ? {status:"waiting", reason:"awaiting_post_intent_book"} :
          {status:"filled", order:{filled:"5", intent:"buy_yes", fee:"0.5"}}),
      })),
    });
  }));
  render(<ArmPredictionRun provider={provider} market="other-market" canArm onStarted={vi.fn()} closeTime={null}/>);
  fireEvent.click(screen.getByText("Paper trade this market"));
  fireEvent.click(screen.getByText(/Try the pinned/));
  fireEvent.click(screen.getByRole("button",{name:"Replay the repeated book"}));
  fireEvent.click(await screen.findByRole("button",{name:"Replay a later book"}));
  await screen.findByText(/Example unavailable/);
  expect(screen.queryByText(/YES contracts filled/)).toBeNull();
});
