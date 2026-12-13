import {test, expect, runGuardedCli} from "./journey-harness/journey-harness";
import {clickNav, openTechnicalJson, validateRevision} from "../journeys/helpers/journey-steps";

test("a validated isolated short takes explicit public terms and prompts for the next mark", async ({journey})=>{
  const {page,workstation} = journey;
  const fixture=runGuardedCli(["-c","import json; from tests.test_margin_replay import plan; print(json.dumps(plan()))"],
    {home:workstation.homeDir,commandLog:workstation.commandLog});
  expect(fixture.status,fixture.stderr).toBe(0);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Strategies");
  await page.getByRole("button",{name:"Create new owned strategy",exact:true}).click();
  await (await openTechnicalJson(page)).fill(fixture.stdout.trim());
  await page.getByRole("button",{name:"Save",exact:true}).click();
  await expect(page.getByTestId("editor-revision-id")).toBeVisible();
  await validateRevision(page,"validated");
  await page.setViewportSize({width:390,height:844});
  await page.getByRole("button", {name: "Read account", exact: true}).click();
  await page.getByRole("button",{name:"Enter starting data"}).click();
  const end=Date.now()-30000;
  const times=[end-7200000,end-3600000];
  const bars=times.map(stamp=>[stamp,100,101,99,100,2].join(",")).join("\n");
  for (const [label,value] of Object.entries({
    "Initial cash":"1000","Trading fee (bps)":"0","BTCUSDT candles":bars,"Mark candles":bars,
    "Quote currency":"USDT","Contract lot":"0.001","Maximum leverage":"10",
    "Maintenance (bps)":"500","Liquidation fee (bps)":"25","Bars between rates":"1",
    "Rate history":times.map(stamp=>stamp+",0.001").join("\n"),
  })) await page.getByLabel(label,{exact:true}).fill(value);
  await page.getByLabel("I checked the public contract terms and rates").check();
  const panel=page.locator(".kbot-forward");
  expect(await panel.evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
  await page.getByRole("button",{name:"Start forward paper"}).click();
  await expect(panel).toContainText("Account started");
  await expect(panel).toContainText("Funding rate due");
  await expect(page.getByLabel("BTCUSDT close",{exact:true})).toHaveValue("");
  await expect(page.getByLabel("Mark close",{exact:true})).toHaveValue("");
  await expect(page.getByLabel("Rate fraction",{exact:true})).toHaveValue("");
  expect(await panel.evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
  journey.assertGuards();
});
