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
  await page.getByRole("button",{name:"Create study draft"}).click();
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
