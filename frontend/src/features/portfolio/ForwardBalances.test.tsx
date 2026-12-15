import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CapitalPools } from "./CapitalPools";

afterEach(()=>{cleanup(); vi.unstubAllGlobals();});

async function show(kind: string, cost: string) {
  const pool = {
    pool_id:"forward:"+kind+":"+"a".repeat(64), venue:"binance", currency:"USDT", available:"500",
    reserved:"2.00000001",positions:[],status:"recorded",open_cost:cost,
    valuation:{state:"fresh",open_value:"580",net_after_fees:"80"},
  };
  vi.stubGlobal("fetch", vi.fn(async()=>Response.json({
    schema_version:"1",mode:"paper",sources:{spot:"available",events:"available"},pools:[pool],
  })));
  render(<CapitalPools refreshKey={0}/>);
  fireEvent.click(screen.getByTestId("capital-pools-toggle"));
  return (await screen.findByRole("article")).textContent;
}

it("shows signed margin after carrying charges separately from its marked value", async()=>{
  const content=await show("margin", "-220");
  expect(content).toContain("-220 USDT");
  expect(content).toContain("580 USDT");
  expect(content).toContain("80 USDT");
});

it("keeps grid bids distinct from spendable funds and displays the fee-inclusive amount",async()=>{
  const content=await show("grid", "100");
  expect(content).toContain("Planned for bids");
  expect(content).toContain("2.00000001 USDT");
  expect(content).toContain("500 USDT");
});

it("never accepts a negative cost on an unleveraged wallet",async()=>{
  expect(await show("grid","-220")).not.toContain("-220 USDT");
});
