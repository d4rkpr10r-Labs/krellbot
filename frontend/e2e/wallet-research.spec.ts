import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const width of [390,1440]) {
  test("inspect recorded wallet decisions offline at "+width+"px", async ({journey})=>{
    const {page,workstation}=journey;
    const seed = runGuardedCli(["-c",[
      "import os, time",
      "from decimal import Decimal",
      "from pathlib import Path",
      "from unittest.mock import patch",
      "from tests.test_wallet_copy import NOW, CONDITION, read_book",
      "from tests.test_wallet_research import ADDRESS, trade",
      "from krellbot.application import wallet_research as reader",
      "home = Path(os.environ['KRELLBOT_HOME'])",
      "for stamp in [NOW,NOW+15000,NOW+30000]:",
      "    with patch.object(time,'time_ns',return_value=stamp*1000000), patch.dict(os.environ,KRELLBOT_PREDICTIONS_OFFLINE='0'):",
      "        assert read_book(home, stamp)['captured'] == 1",
      "reader.change(home,dict(action='track',address=ADDRESS),lambda:NOW+4000)",
      "legs=[trade(conditionId=CONDITION,price=Decimal('0.62'),timestamp=NOW//1000+1), trade(price=Decimal('0.55'),timestamp=NOW//1000+2)]",
      "with patch.object(reader,'_read',return_value=legs), patch.object(reader,'prediction_offline',return_value=False):",
      "    reader.change(home,dict(action='refresh',address=ADDRESS),lambda:NOW+4000)",
    ].join("\n")],{home:workstation.homeDir,commandLog:workstation.commandLog});
    expect(seed.status,seed.stderr).toBe(0);
    await page.setViewportSize({width,height:900});
    await page.route("**/api/v1/markets/prediction**", route=>route.fulfill({
      json:{origin:"Fixture",observed_at_ms:Date.now(),stale:false,markets:[],next_cursor:null},
    }));
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page,"Markets");
    const panel = page.getByRole("region",{name:"Wallet research"});
    await panel.getByRole("button",{name:"Open wallet research"}).click();
    await expect(panel).toContainText("2 trades retained");
    await panel.getByText("Observed trades",{exact:true}).click();
    await expect(panel).toContainText("BUY 5 at 0.62");
    await panel.getByLabel("Numeric market ID").fill("123");
    await panel.getByRole("button",{name:"Run paper copy"}).click();
    await expect(panel).toContainText("1 trade with a fill · 1 skipped");
    await expect(panel).toContainText("A different contract was traded");
    await expect(panel).toContainText("Open 5 YES · Value unknown");
    await panel.getByText("Evidence fingerprints",{exact:true}).click();
    expect(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
    await panel.getByRole("button",{name:"Remove history"}).click();
    await panel.getByRole("button",{name:"Confirm removal"}).click();
    await expect(panel).toContainText("No tracked wallets");
    journey.assertGuards();
  });
}
