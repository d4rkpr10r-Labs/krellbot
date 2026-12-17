import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";

test.use({predictionVenueFixtures:true});
test("preview separates sparse event counts from an irreversible lock and a later reveal", async ({journey})=>{
  const {page,workstation} = journey;
  const seed = runGuardedCli(["-c",`
import os
from dataclasses import replace
from pathlib import Path
from krellbot.application.forecasts import ForecastRegistry
from tests.test_forecast_registry import declared
from tests.test_prediction_run_recovery import Clock, PublicData
clock = Clock()
registry = ForecastRegistry(Path(os.environ["KRELLBOT_HOME"]), clock_ms=clock)
client = PublicData(clock)
client.final = True
print((clock.ms // 60_000 + 1) * 60_000)
for market in ("TRAINING","WITHHELD"):
    registry.declare(declared(market_id=market,as_of_ms=clock.ms))
    clock.ms += 20
    registry.observe(replace(client.get_paper_market(market),event_ticker=market,close_ts_ms=clock.ms))
    clock.ms += 120000
`],{home:workstation.homeDir,commandLog:workstation.commandLog});
  expect(seed.status,seed.stderr).toBe(0);
  const cutoff = new Date(Number(seed.stdout.trim())).toISOString().slice(0,16);
  await page.setViewportSize({width:320,height:740});
  await page.goto(workstation.baseURL+"?view=markets&provider=kalshi");
  await journey.waitForSessionReady(page);
  await page.getByRole("button",{name:"Forecast evaluation"}).click();
  await page.getByLabel("Cutoff (UTC)").fill(cutoff);
  await page.getByRole("button",{name:"Lock forecast split"}).click();
  const preview = page.getByRole("region",{name:"Coverage before lock"});
  await expect(preview).toContainText("0 of 1");
  await expect(preview).not.toContainText(/Brier|WITHHELD|TRAINING/);
  const confirm = preview.getByRole("button",{name:"Confirm permanent lock"});
  await expect(confirm).toBeDisabled();
  await preview.getByRole("checkbox",{name:/remain counts only/}).check();
  await confirm.click();
  await expect(page.getByRole("region",{name:"Training forecasts"})).toContainText("Coverage only");
  await expect(page.getByRole("button",{name:"Reveal test scores"})).toBeDisabled();
  await expect(page.getByRole("region",{name:"Test forecasts"})).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  journey.assertGuards();
});
