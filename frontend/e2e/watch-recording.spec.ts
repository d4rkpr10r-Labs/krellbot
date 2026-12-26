import {createHash} from "node:crypto";
import {readFileSync, writeFileSync} from "node:fs";
import {join} from "node:path";
import {test, expect} from "./journey-harness/journey-harness";
import {REPO_ROOT} from "./journey-harness/spawn-layer";
import {clickNav} from "../journeys/helpers/journey-steps";

test.use({predictionVenueFixtures:true});

for(const provider of ["kalshi","polymarket"] as const) {
  test(provider+" watched range and saved pack replay after provider loss", async ({journey})=>{
    const {page,workstation}=journey;
    await page.setViewportSize({width:390,height:844});
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page,"Markets");
    await page.getByLabel("Provider").selectOption(provider);
    const venue=provider==="kalshi"?"Kalshi":"Polymarket";
    await expect(page.locator(".market-list a").first()).toHaveAttribute("href",new RegExp("provider="+provider));
    await page.getByRole("button",{name:/^Watch /}).first().click();
    const list=page.getByRole("region",{name:"Watchlist"});
    const watch=list.getByRole("link",{name:new RegExp("^"+venue)});
    await expect(watch).toBeVisible();
    const market_id=new URL((await watch.getAttribute("href"))!,page.url()).searchParams.get("market");
    await list.getByText("Watched recording").click();
    const capture=list.getByRole("button",{name:"Capture due "+venue+" watches"});
    const coverage=list.getByRole("button",{name:"Check local coverage"});
    for(const i of [1,2]) {
      if(i===2) {
        // Each simulated venue GET advances the fixture clock one second.
        await page.evaluate(async()=>{
          for(let j=0;j<15;j++) {
            const response=await fetch("/api/v1/markets/prediction?provider=kalshi");
            if(!response.ok) throw new Error("Fixture clock did not advance");
          }
        });
      }
      await capture.click();
      await expect(list).toContainText(venue+" · 1 checked · 1 captured · 0 gaps recorded");
      await coverage.click();
      await expect(list).toContainText("Latest sequence "+i+" · captured");
    }
    await list.getByRole("button",{name:"Review range"}).click();
    const preview=list.getByRole("region",{name:"Recording preview"});
    await expect(preview).toContainText("2 of 2 observations");
    const digest=await preview.locator("code").innerText();
    const download=page.waitForEvent("download");
    await list.getByRole("button",{name:"Download recording"}).click();
    const file=join(workstation.homeDir,"watched.json");
    await (await download).saveAs(file);
    const raw=readFileSync(file);
    expect(createHash("sha256").update(raw).digest("hex")).toBe(digest);
    expect(JSON.parse(raw.toString())).toMatchObject({provider,market_id});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    // Every control of the watched range stays a 44 px touch target on a 390 px screen.
    for(const control of await list.locator("button, summary, input").all()) {
      if(await control.isVisible()) expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    }

    await watch.click();
    const pack=JSON.parse(readFileSync(join(REPO_ROOT,"tests/fixtures/predictions/probability-edge-v2.json"),"utf8"));
    pack.id="watched-"+provider;
    pack.market={provider,market_id};
    const size=provider==="kalshi"?"2":"5";
    pack.risk.per_order_contracts=size;
    pack.forecast.probability_yes=provider==="kalshi"?"0.9":"0.1";
    await page.getByRole("button",{name:"Paper trade this market"}).click();
    await page.getByLabel("Strategy setup").selectOption("pack");
    await page.getByLabel("Strategy pack JSON").setInputFiles({
      name:"strategy.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(pack)),
    });
    await page.getByRole("button",{name:"Start paper run from pack"}).click();
    const run=page.getByRole("article",{name:pack.id});
    await run.getByText("Replay this pack").click();
    writeFileSync(join(workstation.homeDir,"provider-unavailable"),"");
    await run.getByLabel("Import recording").setInputFiles(file);
    await run.getByRole("button",{name:"Preview recording"}).click();
    await expect(run.getByRole("region",{name:"Recording preview"})).toContainText(digest);
    await run.getByLabel(/Expected recording SHA/).fill(digest);
    const result=run.getByRole("region",{name:"Replay result"});
    let hashes:string[]|undefined;
    for(const source of ["download","archive"]) {
      if(source==="archive") {
        await run.getByRole("button",{name:"Clear recording"}).click();
        await run.getByText("Watched recording").click();
        await run.getByRole("button",{name:"Review range"}).click();
        await run.getByRole("button",{name:"Use in paper replay"}).click();
        await expect(run.getByLabel(/Expected recording SHA/)).toHaveValue(digest);
      }
      await run.getByRole("button",{name:"Replay recording"}).click();
      await expect(result).toContainText("Exact saved pack");
      await expect(result).toContainText(digest);
      await expect(result).toContainText("filled "+size);
      const evidence=await result.locator("dd code").allTextContents();
      expect(evidence.length).toBeGreaterThanOrEqual(7);
      hashes??=evidence;
      expect(evidence).toEqual(hashes);
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    }
    if(provider==="polymarket") {
      // The fixture has a five-contract minimum. Exercise the refusal below it too.
      await run.getByLabel("Try a variant").check();
      await run.getByLabel("Variant contracts per order").fill("2");
      await run.getByRole("button",{name:"Replay variant"}).click();
      await expect(result).toContainText("Strategy variant");
      await expect(result).toContainText("no affordable positive edge");
      await expect(result).not.toContainText("filled 2");
    }
    journey.assertGuards();
  });
}
