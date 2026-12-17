import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { startJourneyWorkstation } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

test("a detached BTC study verifies in another clean home and reruns one comparison",async({journey})=>{
  const {page}=journey;
  const example=(name:string)=>JSON.parse(readFileSync(resolve("../docs/examples/joint/"+name+".json"),"utf8"));
  const joint=example("pack");
  const cases=[{...example("inputs"),mapping:joint.spot_input,decision_ms:joint.decision_ms,
    as_of_ms:joint.as_of_ms, pack:joint.event_contract}];
  const local={name:"local.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(cases))};
  await page.route("**/api/v1/markets/prediction**",route=>route.fulfill({
    json:{origin:"Fixture",observed_at_ms:Date.now(),stale:false,markets:[],next_cursor:null},
  }));
  async function open(baseURL:string){
    await page.goto(baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page,"Markets");
    await page.getByText("Frozen BTC studies",{exact:true}).click();
  }
  await open(journey.workstation.baseURL);
  await page.getByLabel("Local study cases JSON").setInputFiles(local);
  await page.getByRole("button",{name:"Compare local cases"}).click();
  const result=page.getByTestId("btc-score");
  await expect(result.getByText(/1 common resolved case/)).toBeVisible();
  await expect(result.getByText(/Coverage only/)).toBeVisible();
  await expect(result.getByText(/Brier|Difference|95% interval/)).toHaveCount(0);
  await result.getByText("Decision 1 · helped").click();
  await expect(result.getByText("Outcome · YES")).toBeVisible();
  await expect(result.getByText(/Spot blend · YES 0.55/)).toBeVisible();
  const hash=await result.getByText(/Study SHA-256/).textContent();
  await page.getByRole("button",{name:"Create study draft"}).click();
  await expect(page.getByText(hash!,{exact:true})).toBeVisible();
  await expect(result).toHaveCount(0);
  const pending=page.waitForEvent("download");
  await page.getByRole("button",{name:"Download study"}).click();
  const file=await (await pending).path();
  const other=await startJourneyWorkstation();
  try{
    expect(other.homeDir).not.toEqual(journey.workstation.homeDir);
    await page.context().clearCookies();
    await page.setViewportSize({width:390,height:844});
    await open(other.baseURL);
    await page.getByLabel("Study evidence JSON").setInputFiles(file);
    await page.getByRole("button",{name:"Inspect study draft"}).click();
    await expect(page.getByText("Unverified draft · 1 decision")).toBeVisible();
    await page.getByLabel("Local study cases JSON").setInputFiles(local);
    await page.getByRole("button",{name:"Verify full study"}).click();
    await expect(page.getByText("Verified full study · 1 fill · 0 skips")).toBeVisible();
    await page.getByRole("button",{name:"Replay selected decision"}).click();
    await expect(page.getByText("Decision 1 reproduced")).toBeVisible();
    await expect(page.getByText(/buy yes · 2 at 0.5 · Fee 0.035/).first()).toBeVisible();
    expect(await page.getByTestId("btc-study").evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
    other.commandLog.assertAll();
  }finally{await other.stop();}
  journey.assertGuards();
});

test("BTC score coverage uses the exact common fraction and preserves skipped decisions on a phone",async({journey})=>{
  const {page,workstation}=journey;
  const example=(name:string)=>JSON.parse(readFileSync(resolve("../docs/examples/joint/"+name+".json"),"utf8"));
  const joint=example("pack");
  const inputs=example("inputs");
  const cases=Array.from({length:126},(_,index)=>{
    const sample=structuredClone({...inputs,mapping:joint.spot_input,decision_ms:joint.decision_ms,
      as_of_ms:joint.as_of_ms,pack:joint.event_contract});
    const ticker="KXBTC-"+index;
    sample.recording.market_id=sample.pack.market.market_id=ticker;
    for(const frame of sample.recording.observations) frame.market.id.market_ticker=ticker;
    sample.recording.observations[1].book=null;
    sample.mapping.cutoff_ms-=index%30;
    if(index>=100) sample.spot.candles=[];
    return sample;
  });
  await page.route("**/api/v1/markets/prediction**",route=>route.fulfill({
    json:{origin:"Fixture",observed_at_ms:Date.now(),stale:false,markets:[],next_cursor:null},
  }));
  await page.setViewportSize({width:390,height:844});
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Markets");
  await page.getByText("Frozen BTC studies",{exact:true}).click();
  const result=page.getByTestId("btc-score");
  async function compare(count:number){
    await page.getByLabel("Local study cases JSON").setInputFiles({name:"cases-"+count+".json",
      mimeType:"application/json",buffer:Buffer.from(JSON.stringify(cases.slice(0,count)))});
    await expect(result).toHaveCount(0);
    await page.getByRole("button",{name:"Compare local cases"}).click();
    await expect(result.getByRole("status")).toContainText("100 common resolved cases of "+count+" · 30 cutoff groups");
  }
  await compare(126);
  await expect(result.getByText(/Coverage only/)).toBeVisible();
  await expect(result.getByText(/Brier|Difference|95% interval/)).toHaveCount(0);
  await compare(125);
  await expect(result.getByText("Brier · 0.2025",{exact:true})).toBeVisible();
  await expect(result.getByText("Difference · 0.1",{exact:true})).toBeVisible();
  await expect(result.getByText("95% interval · 0.1 to 0.1",{exact:true})).toBeVisible();
  await result.getByText("Decision 101 · unavailable",{exact:true}).click();
  await expect(result.getByText(/Spot blend · YES Unknown · Skipped · no available close/).first()).toBeVisible();
  expect(await result.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
  journey.assertGuards();
});
