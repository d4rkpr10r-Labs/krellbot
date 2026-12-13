import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { chooseAdvancedRunMode, clickNav } from "../journeys/helpers/journey-steps";

test("two-sided resting quotes show a partial fill and a recorded freeze on a phone",async({journey})=>{
  const {page,workstation}=journey;
  const seed=runGuardedCli(["-c",[
    "import pytest, os",
    "from pathlib import Path",
    "from tests.test_market_maker import record",
    "from krellbot.application.spot_capture import SpotCaptureService",
    "home = Path(os.environ['KRELLBOT_HOME'])",
    "SpotCaptureService(home).watch('coinbase','ETH-USD', True)",
    "record(home,pytest.MonkeyPatch())",
  ].join("\n")],{home:workstation.homeDir,commandLog:workstation.commandLog});
  expect(seed.status,seed.stderr).toBe(0);
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page,"Workstation");
  await page.getByText("Spot order books",{exact:true}).click();
  await page.getByText("Record watched pairs",{exact:true}).click();
  await page.getByText("Replay two-sided quotes",{exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  const section=page.getByRole("region",{name:"Maker quotes"});
  await section.getByLabel("Starting units").fill("1");
  await section.getByLabel("Units per quote").fill("2");
  await section.getByLabel("Maximum units").fill("3");
  await section.getByLabel("Reprice threshold (bps)").fill("1000");
  await section.getByRole("button",{name:"Replay quotes"}).click();
  await expect(section).toContainText("3 simulated fills");
  await expect(section).toContainText("partial");
  expect(await section.evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
  await section.getByLabel("Frozen sequences").fill("2,3,4,5");
  await section.getByRole("button",{name:"Replay quotes"}).click();
  await expect(section).toContainText("1 simulated fill");
  await expect(section).toContainText("cancelled · frozen");
  journey.assertGuards();
});
