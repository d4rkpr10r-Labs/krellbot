import { readFile } from "node:fs/promises";
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { waitForResearchResult } from "../journeys/helpers/journey-steps";

test("a restored ETH run zooms both recorded curves and exports every completed trade", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", `
import os
from pathlib import Path
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _submit_job
from tests.test_paper_vs_replay_attribution import J10_ROWS, _catalog_dataset, _eth_engine_run
from tests.test_research_run_identity import _wait_state
home = Path(os.environ["KRELLBOT_HOME"])
armed = _eth_engine_run(home)
_catalog_dataset(home, J10_ROWS, "j10-eth")
app = _build_app(home)
auth = _bootstrap_session(app)
_, job = _submit_job(app, *auth, {"kind": "research.backtest", "pack_path": armed.pack_path, "dataset_id": "j10-eth"})
_wait_state(app, *auth, job["id"], "succeeded", timeout=30)
print(job["id"])
`], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  const id = seed.stdout.trim().split("\n").at(-1)!;
  await workstation.restartSameHome();
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await page.getByRole("button", { name: "Jobs", exact: true }).click();
  const row = page.getByTestId("job-row").filter({ hasText: id });
  await row.focus({ timeout: 5000 });
  await page.keyboard.press("Enter");
  await waitForResearchResult(page);
  await page.getByRole("button", { name: "Load timed equity" }).click();
  await expect(page.getByTestId("timed-strategy")).toBeVisible({ timeout: 5000 });
  await page.getByLabel("Start bar", { exact: true }).press("ArrowRight");
  for (const line of ["strategy", "benchmark", "drawdown"]) {
    await expect(page.getByTestId("timed-" + line)).toHaveAttribute("points", /^\S+(?: \S+){22}$/);
  }
  await page.getByTestId("research-analytics-disclosure-toggle").click();
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith("/jobs/" + id + "/analytics")),
    page.getByTestId("research-analytics-load").click(),
  ]);
  const trades = (await response.json()).trades;
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Export completed trades CSV" }).click({ timeout: 5000 }),
  ]);
  const [header, ...lines] = (await readFile(await file.path(), "utf8")).trim().split("\r\n");
  const names = header.split(",");
  expect(lines.length).toBeGreaterThan(0);
  expect(lines.map(line => Object.fromEntries(line.split(",").map((v, index) =>
    [names[index], index < 3 ? Number(v) : v || null])))).toEqual(trades);
  journey.assertGuards();
});
