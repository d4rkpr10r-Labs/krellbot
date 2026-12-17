import { test, expect } from "./journey-harness/journey-harness";

test.use({ predictionVenueFixtures: true });

test("historical score files stay outside local forecasts and retain duplicate JSON errors", async ({journey}) => {
  const {page, workstation} = journey;
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto(workstation.baseURL + "?view=markets&provider=kalshi");
  await journey.waitForSessionReady(page);
  await page.getByText("Historical forecast research", {exact:true}).click();
  const choose = async (contents:string) => {
    await page.getByLabel("Forecast history JSON").setInputFiles({
      name:"historical.json", mimeType:"application/json", buffer:Buffer.from(contents),
    });
    await page.getByRole("button",{name:"Score historical file"}).click();
  };
  const rows = Array.from({length:100}, (_,i) => ({
    provider:"kalshi",market_id:"KX-DEMO-"+i,family:"demo-"+i,source:"offline",input_version:"demo-1",
    horizon:"resolution",as_of_ms:1000,declared_ms:1100,expires_at_ms:1500,probability_yes:"0.8",
    close_ms:2000,outcome_ms:3000,result:"yes",quote:{at_ms:900,yes_bid:"0.49",yes_ask:"0.51"},
  }));
  const format = "forecast-history/v1";
  const sparse = JSON.stringify({format,rows:rows.slice(0,1)});
  const result = page.getByRole("region", {name:"Unverified history"});
  await choose(sparse);
  await expect(result).toContainText("Coverage only");
  await expect(result.getByRole("table")).toHaveCount(0);
  await choose(sparse.replace("{", '{"rows":[],'));
  await expect(result).toHaveCount(0);
  await expect(page.getByText(/Could not score/)).toBeVisible();
  await choose(JSON.stringify({format,rows}));
  await expect(result).toContainText("100 of 100");
  await expect(result).toContainText("0.04");
  await expect(result).toContainText("0.25");
  await expect(result.getByRole("table")).toHaveCount(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole("button", {name:"Forecast evaluation"}).click();
  await expect(page.getByText("Local declarations (0)")).toBeVisible();
  journey.assertGuards();
});
