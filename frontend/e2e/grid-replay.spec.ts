import {test, expect, runGuardedCli} from "./journey-harness/journey-harness";
import {clickNav, openTechnicalJson} from "../journeys/helpers/journey-steps";

test("a saved local grid replays five fills and never arms on a phone", async ({journey}) => {
  const {page, workstation} = journey;
  const inputs = runGuardedCli(["-c", [
    "import json",
    "from tests.test_grid_replay import pack, recording",
    "print(json.dumps([pack(),recording()]))",
  ].join("\n")], {home: workstation.homeDir, commandLog: workstation.commandLog});
  expect(inputs.status, inputs.stderr).toBe(0);
  const [pack, tape] = JSON.parse(inputs.stdout);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await page.getByRole("button", {name:"Create new owned strategy", exact:true}).click();
  await (await openTechnicalJson(page)).fill(JSON.stringify(pack));
  await page.getByRole("button", {name:"Save", exact:true}).click();
  await expect(page.getByTestId("editor-revision-id")).toBeVisible();
  await page.getByRole("button", {name:"Validate",exact:true}).click();
  await page.setViewportSize({width: 390, height: 844});
  const replay = page.getByRole("region", {name:"Grid replay", exact:true});
  await replay.getByLabel("Recording file").setInputFiles({
    name:"market.json", mimeType:"application/json", buffer:Buffer.from(JSON.stringify(tape)),
  });
  await replay.getByRole("button", {name:"Replay grid"}).click();
  await expect(replay).toContainText("5 simulated fills");
  await expect(replay).toContainText("Simulated on this recording. Not market performance.");
  await expect(replay).toContainText(/Remaining cash 378/);
  await expect(replay).toContainText(/Realized 8/);
  await expect(replay).toContainText(/Realized 10/);
  await replay.getByText("SHA-256 digests").click();
  expect(await replay.evaluate(node=>node.scrollWidth <= node.clientWidth+1)).toBe(true);
  await expect(page.getByTestId("editor-open-in-run")).toBeDisabled();
  journey.assertGuards();
});
