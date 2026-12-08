/** Fresh guarded workstation and browser per scenario: no order-dependent state. */
import {test as base, expect, chromium, type Page} from "@playwright/test";
import {seedDismissedFirstRunWizard, skipFirstRunWizard} from "../../journeys/helpers/journey-steps";
import {attachNetworkGuard, assertNoOffLoopback, type NetworkGuard} from "./network-guard";
import {attachCommandLog, assertNoLiveOrderCommands, type CommandLog} from "./command-log";
import {attachSchedulerFake, assertNoRealScheduler, type SchedulerFake, type SchedulerFakeMode} from "./scheduler-fake";
import {startJourneyWorkstation, runGuardedCli, spawnGuardedPython, sanitizedJourneyEnv, type JourneyWorkstationHandle} from "./spawn-layer";

export {runGuardedCli, spawnGuardedPython};
export type {JourneyWorkstationHandle};
export type JourneyScope = {
  workstation: JourneyWorkstationHandle;
  page: Page;
  waitForSessionReady(page: Page): Promise<void>;
  guards: {network: NetworkGuard; commands: CommandLog; scheduler: SchedulerFake};
  assertGuards(): void;
};

export async function waitForSessionReady(page: Page): Promise<void> {
  // M26.4: cold open mounts FirstRunWizard alone — dismiss so shell can bootstrap.
  await skipFirstRunWizard(page);
  await page.waitForFunction(() => document.querySelector('[data-testid="kbot-shell"]')?.getAttribute("data-bootstrap-done") === "1", undefined, {timeout: 20_000});
}

export const jTest = base.extend<{
  journey: JourneyScope;
  /** `fresh` leaves the wizard on cold open. Default seeds a skip. */
  wizardColdOpen: "dismissed" | "fresh";
  predictionVenueFixtures: boolean;
  /** `harness` answers the scheduler routes in memory. `own`: the spec fakes them with page routes. */
  schedulerFake: SchedulerFakeMode;
}>({
  wizardColdOpen: ["dismissed", { option: true }],
  predictionVenueFixtures: [false, { option: true }],
  schedulerFake: ["harness", { option: true }],
  journey: [async ({ wizardColdOpen, predictionVenueFixtures, schedulerFake }, use, testInfo) => {
    const workstation = await startJourneyWorkstation(predictionVenueFixtures);
    const browserEnv = Object.fromEntries(Object.entries(sanitizedJourneyEnv(workstation.homeDir)).filter((entry): entry is [string, string] => entry[1] !== undefined));
    const context = await chromium.launchPersistentContext(`${workstation.homeDir}/.chromium-profile`, {headless: true, serviceWorkers: "block", acceptDownloads: true, env: browserEnv});
    // Shell suites seed a skip so cold open mounts WorkstationShell.
    // Wizard-first specs set wizardColdOpen: "fresh".
    if (wizardColdOpen !== "fresh") {
      await seedDismissedFirstRunWizard(context);
    }
    const page = context.pages()[0] ?? await context.newPage();
    // Install the guards while the page is still about:blank. Scenario
    // beforeEach performs the first real navigation only after fixture yield.
    // Context routes run last-registered first: the command log and network
    // guard see a scheduler request before the scheduler fake answers it.
    const scheduler = await attachSchedulerFake(page, schedulerFake);
    const network = await attachNetworkGuard(page);
    const commands = await attachCommandLog(page);
    const assertGuards = () => {
      assertNoOffLoopback(network);
      assertNoLiveOrderCommands(commands);
      assertNoRealScheduler(scheduler, workstation.homeDir);
      workstation.commandLog.assertAll();
      if (!workstation.intentionallyStopped() && (workstation.child().exitCode !== null || workstation.child().signalCode !== null)) throw new Error("guarded workstation exited unexpectedly");
    };
    try {
      await use({workstation, page, waitForSessionReady, guards: {network, commands, scheduler}, assertGuards});
    } finally {
      const evidence = {home: workstation.homeDir, network: network.offLoopback, http: commands.records,
        subprocesses: workstation.commandLog.commands, pythonRefusals: workstation.commandLog.netGuardRefusals(),
        scheduler: {faked: scheduler.calls, refused: scheduler.refused, programsRefused: workstation.commandLog.schedulerRefusals()}};
      await testInfo.attach("journey-safety-audit", {body: Buffer.from(JSON.stringify(evidence, null, 2)), contentType: "application/json"});
      try {
        assertGuards();
      } catch (error) {
        // An unrelated test.fail annotation must never hide a safety failure.
        testInfo.expectedStatus = "passed";
        throw error;
      } finally {
        await context.close();
        await workstation.stop();
      }
    }
  }, {auto: true}],
});
export {expect};
export {jTest as test};
