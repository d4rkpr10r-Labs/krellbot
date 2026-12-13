import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DiscoveryFeed, useDiscovery } from "./Discovery";

afterEach(()=>{cleanup();vi.unstubAllGlobals();});

function Harness(){
  return <DiscoveryFeed discovery={useDiscovery()} url={()=>"#market"}/>;
}

it("retains public price context without offering an unavailable simulation",async()=>{
  const now=Date.now();
  const fetch=vi.fn(async()=>Response.json({version:1,now_ms:now,items:[{
    provider:"kalshi",market_id:"KX-0",title:"Moved contract",source:"Fixture",matches:["mover"],
    at_ms:now,book_ms:now,from_ms:now-15000,open_ms:now-30000,close_ms:now+90000,
    midpoint:"0.29",change_points:"-16",trial:null,reason:"trial_unavailable",
  }]}));
  vi.stubGlobal("fetch",fetch);
  render(<Harness/>);
  fireEvent.click(screen.getByRole("button",{name:"Read watchlist feed"}));
  const feed=within(screen.getByRole("region",{name:"Discovery feed"}));
  await feed.findByText("Paper trial unavailable for this evidence.");
  expect(feed.getByText(/YES midpoint 0.29/)).toBeDefined();
  expect(feed.queryByRole("button",{name:"Try on paper"})).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});
