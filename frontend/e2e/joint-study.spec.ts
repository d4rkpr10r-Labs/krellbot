import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { startJourneyWorkstation } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

test("the original joint files can reproduce a downloaded study in a second workstation",async({journey})=>{
  const {page}=journey;
  const source=(name:string)=>resolve("../docs/examples/joint/"+name+".json");
  await page.route("**/api/v1/markets/prediction**",route=>route.fulfill({
    json:{origin:"Fixture",observed_at_ms:Date.now(),stale:false,markets:[],next_cursor:null},
  }));
  await page.setViewportSize({width:390,height:844});
  const joint=page.getByTestId("joint-paper");
  const study=joint.getByTestId("joint-study");
  async function open(baseURL:string){
    await page.goto(baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page,"Markets");
    await joint.getByText("Joint BTC paper experiment",{exact:true}).click();
    await joint.getByLabel("Joint pack JSON").setInputFiles(source("pack"));
    await joint.getByRole("button",{name:"Inspect joint pack"}).click();
    await joint.getByRole("button",{name:"Save as draft"}).click();
    await joint.getByLabel("Spot and event inputs JSON").setInputFiles(source("inputs"));
    await joint.getByRole("button",{name:"Replay joint decision"}).click();
    await expect(joint.getByText(/settled · Cash 5.165 · Payout 2/)).toBeVisible();
    await study.getByText("Study this joint decision",{exact:true}).click();
    await expect(study.getByLabel("Local study cases JSON")).toHaveCount(0);
  }
  await open(journey.workstation.baseURL);
  await study.getByRole("button",{name:"Compare local cases"}).click();
  await expect(study.getByText(/Coverage only/)).toBeVisible();
  await study.getByText("Decision 1 · helped").click();
  await expect(study.getByText(/Spot blend · YES 0.55/)).toBeVisible();
  const hash=await study.getByText(/Study SHA-256/).innerText();
  await study.getByRole("button",{name:"Create study draft"}).click();
  await expect(study.getByText(hash,{exact:true})).toBeVisible();
  const pending=page.waitForEvent("download");
  await study.getByRole("button",{name:"Download study"}).click();
  const file=await (await pending).path();
  expect(readFileSync(file,"utf8")).not.toMatch(/KXBTC|rules_primary|candles|forecast/);
  const other=await startJourneyWorkstation();
  try{
    expect(other.homeDir).not.toEqual(journey.workstation.homeDir);
    await page.context().clearCookies();
    await open(other.baseURL);
    await study.getByLabel("Study evidence JSON").setInputFiles(file);
    await study.getByRole("button",{name:"Inspect study draft"}).click();
    await expect(study.getByText("Unverified draft · 1 decision")).toBeVisible();
    await study.getByRole("button",{name:"Verify full study"}).click();
    await expect(study.getByText("Verified full study · 1 fill · 0 skips")).toBeVisible();
    await study.getByRole("button",{name:"Replay selected decision"}).click();
    await expect(study.getByText("Decision 1 reproduced")).toBeVisible();
    await expect(study.getByText(/buy yes · 2 at 0.5 · Fee 0.035/)).toHaveCount(2);
    expect(await joint.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
    await joint.getByLabel("Spot and event inputs JSON").setInputFiles([]);
    await expect(study).toHaveCount(0);
    other.commandLog.assertAll();
  }finally{await other.stop();}
  journey.assertGuards();
});
