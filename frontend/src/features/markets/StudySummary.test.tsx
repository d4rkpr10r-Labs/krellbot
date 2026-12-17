import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StudyPanel } from "./StudyPanel";

vi.mock("../../session",()=>({getCsrf:()=>"guard"}));
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const score={available:0};
const summary={status:"compared",study_sha256:"a".repeat(64),common:0,clusters:0,coverage_only:true,
  decisions:[{input_sha256:"b".repeat(64),cutoff_ms:1796256001800,effect:"unknown",target_yes:null,
    probabilities:{market:"0.45",spot:"0.55",removed:"0.50"},
    skips:{market:"missing_later_depth",spot:"missing_later_depth",removed:"missing_later_depth"}}],
  scores:{market:score,spot:score,removed:score}};

function compare(reply:unknown){
  vi.stubGlobal("fetch",vi.fn(async()=>Response.json(reply)));
  render(<StudyPanel />);
  fireEvent.click(screen.getByText("Frozen BTC studies"));
  const change=()=>fireEvent.change(screen.getByLabelText("Local study cases JSON"),
    {target:{files:[new File(["{}"],"fixture.json")]}});
  change();
  fireEvent.click(screen.getByRole("button",{name:"Compare local cases"}));
  return change;
}

it("preserves missing outcomes, uncertainty and skipped depth",async()=>{
  const replace=compare(summary);
  await screen.findByText(/No common resolved cases/);
  expect(screen.getAllByText(/missing later depth/)).toHaveLength(3);
  expect(screen.getByText(/Outcome · Unknown/)).toBeDefined();
  expect(screen.getByText(/UTC cutoff/)).toBeDefined();
  replace();
  expect(screen.queryByText(/No common resolved cases/)).toBeNull();
});

it.each([{...summary,common:1},{...summary,decisions:[]},{...summary,clusters:5}])(
  "invalid score coverage is unavailable",async bad=>{
    compare(bad);
    await screen.findByRole("alert");
    expect(screen.queryByText(/No common resolved cases/)).toBeNull();
  });

const sparse={...summary,coverage_only:false,common:2,clusters:2,
  decisions:[{...summary.decisions[0],effect:"helped",target_yes:"1"},
    {...summary.decisions[0],input_sha256:"c".repeat(64),cutoff_ms:1796256001799,effect:"failed",target_yes:"0"}],
  scores:{market:{available:2,brier:"0.2525",difference:"0",interval:["0","0"]},
    spot:{available:2,brier:"0.2525",difference:"0",interval:["-0.1","0.1"]},
    removed:{available:2,brier:"0.25",difference:"0.0025",interval:["-0.0475","0.0525"]}}};

it("never accepts unmasked scores for a sparse sample",async()=>{
  compare(sparse);
  await screen.findByRole("alert");
  expect(screen.queryByText(/Brier|Difference|95% interval/)).toBeNull();
});

const resolved={...sparse,common:100,clusters:30,
  decisions:Array.from({length:100},(_,i)=>({...sparse.decisions[i%2],cutoff_ms:1796256001800-i%30,input_sha256:i.toString(16).padStart(64,"0")})),
  scores:{market:{...sparse.scores.market,available:100},spot:{...sparse.scores.spot,available:100},
    removed:{...sparse.scores.removed,available:100}}};

it("shows the shared sample, difference interval and opposite effects",async()=>{
  compare(resolved);
  await screen.findByText(/100 common resolved cases/);
  expect(screen.getByText(/-0.1 to 0.1/)).toBeDefined();
  expect(screen.getByText(/Decision 1 · helped/)).toBeDefined();
  expect(screen.getByText(/Decision 2 · failed/)).toBeDefined();
  expect(screen.getByText(/Difference · 0.0025/)).toBeDefined();
});

it.each([{interval:null},{interval:["0.1","-0.1"]},{available:1},{brier:"not a score"},{difference:0}])(
  "refuses malformed or incomplete paired evidence",async bad=>{
    compare({...resolved,scores:{...resolved.scores,spot:{...resolved.scores.spot,...bad}}});
    await screen.findByRole("alert");
  });


it.each([
  {...resolved,decisions:resolved.decisions.map((v,i)=>i===0?{...v,effect:"failed"}:v)},
  {...resolved,scores:{...resolved.scores,market:{...resolved.scores.market,difference:"0.1"}}},
  {...resolved,clusters:29},
  {...resolved,clusters:31},
  {...resolved,decisions:resolved.decisions.map((v,i)=>i===0?{...v,cutoff_ms:0}:v)},
  {...resolved,decisions:resolved.decisions.map((v,i)=>i===0?{...v,skips:{...v.skips,market:"missing_midpoint"}}:v)},
])("rejects contradictory per-case or aggregate labels",async bad=>{
  compare(bad);
  await screen.findByRole("alert");
});
