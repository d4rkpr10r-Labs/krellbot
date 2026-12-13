import {test, expect, runGuardedCli} from "./journey-harness/journey-harness";
import {chooseAdvancedRunMode, clickNav, openTechnicalJson, validateRevision} from "../journeys/helpers/journey-steps";

test("a saved grid starts flat, reloads and closes through the workstation", async ({journey}) => {
  const {page, workstation} = journey;
  const source = runGuardedCli(["-c", [
    "import json",
    "from tests.test_grid_replay import pack, recording",
    "print(json.dumps([pack(),recording()]))",
  ].join("\n")], {home: workstation.homeDir, commandLog: workstation.commandLog});
  expect(source.status, source.stderr).toBe(0);
  const [pack, tape] = JSON.parse(source.stdout);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await page.getByRole("button", {name:"Create new owned strategy", exact:true}).click();
  await (await openTechnicalJson(page)).fill(JSON.stringify(pack));
  await page.getByRole("button", {name:"Save", exact:true}).click();
  await expect(page.getByTestId("editor-revision-id")).toBeVisible();
  await validateRevision(page, "validated");
  await page.setViewportSize({width:390,height:844});
  await page.getByText("Forward paper account",{exact:true}).click();
  const hour = 3600000;
  const end = Date.now() - 30000;
  tape.frames.forEach((frame:{ts_ms:number}, i:number) => {frame.ts_ms=end-(tape.frames.length-i)*hour;});
  await page.getByLabel("Forward observation JSON").fill(JSON.stringify(tape));
  await page.getByRole("button",{name:"Start forward paper"}).click();
  await expect(page.getByText(/Account active/)).toBeVisible();
  await expect(page.getByText(/0 simulated fills/)).toBeVisible();
  await page.getByRole("button",{name:"Read account"}).click();
  await page.getByLabel("Type CLOSE to exit this account").fill("CLOSE");
  await page.getByRole("button",{name:"Request closure"}).click();
  await expect(page.getByText(/Account closed/)).toBeVisible();
  expect(await page.locator(".kbot-forward").evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
  journey.assertGuards();
});

test("a forward quote survives until a later recorded crossing and closes against a new bid", async ({journey})=>{
  const {page,workstation}=journey;
  function observe(i:number) {
    const seed=runGuardedCli(["-c",[
      "import os, json",
      "from pathlib import Path",
      "from krellbot.application.observation_store import ObservationStore",
      "from krellbot.data import spot_books",
      "home=Path(os.environ['KRELLBOT_HOME'])",
      "i="+i,
      "bid,ask=[(99,101),(97,98),(96,98)][i-1]",
      "wire={'sequence':i,'bids':[[str(bid),'1',1]],'asks':[[str(ask),'1',1]]}",
      "spot_books._fetch=lambda *_:json.dumps(wire).encode()",
      "book=spot_books.observe('coinbase','ETH-USD')",
      "at=book['observed_ms']",
      "ObservationStore(home).append('spot-coinbase','ETH-USD',sample=book,observed_ms=at,next_due_ms=at+15000,expires_ms=None,rules_digest=None,gap=None)",
    ].join("\n")],{home:workstation.homeDir,commandLog:workstation.commandLog});
    expect(seed.status,seed.stderr).toBe(0);
  }
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Workstation");
  await page.getByText("Spot order books",{exact:true}).click();
  await page.getByRole("combobox",{name:"Spot venue",exact:true}).selectOption("coinbase");
  await page.getByRole("textbox",{name:"Spot pair",exact:true}).fill("ETH-USD");
  await page.getByText("Record watched pairs",{exact:true}).click();
  await page.getByText("Forward quotes for coinbase ETH-USD",{exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  observe(1);
  await page.getByRole("button",{name:"Start paper quotes"}).click();
  await expect(page.getByText(/Order 1 · buy 1 at 99/)).toBeVisible();
  observe(2);
  await page.getByRole("button",{name:"Check newest book"}).click();
  await expect(page.getByText(/buy 1 at 99 · Fee/)).toBeVisible();
  await page.getByLabel("Type CLOSE to exit quotes").fill("CLOSE");
  await page.getByRole("button",{name:"Cancel quotes and exit"}).click();
  await expect(page.getByText(/Account closing/)).toBeVisible();
  observe(3);
  await page.getByRole("button",{name:"Check newest book"}).click();
  await expect(page.getByText(/Account closed/)).toBeVisible();
  await expect(page.getByText(/sell 1 at 96 · Fee/)).toBeVisible();
  journey.assertGuards();
});
