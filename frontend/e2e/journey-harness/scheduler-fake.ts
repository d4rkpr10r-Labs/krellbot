/**
 * Fake the scheduler routes so no e2e spec or journey installs a real one.
 *
 * The wizard's Start step turns on the hourly check by default (M41.12): it
 * reads `GET /api/v1/scheduler`, then `POST /api/v1/scheduler/install` and
 * `/enable`. Against the guarded workstation those would write unit files
 * and run `systemctl` / `launchctl` / `schtasks`. The harness answers them
 * here, in memory, before they leave the browser.
 *
 * `own` is for a spec that brings its own fake as page routes, which run
 * before these context routes. Anything its fake lets through is refused
 * here and fails the scenario, never reaching the workstation.
 *
 * Process and disk backstops: the Python guard refuses the scheduler
 * programs (spawn-layer `assertNoSchedulerPrograms`), and
 * `schedulerUnitFiles` finds unit files written under the workstation home.
 */
import type {Page, Route} from "@playwright/test";
import {existsSync} from "node:fs";
import {join} from "node:path";

export type SchedulerFakeMode = "harness" | "own";
export type SchedulerFakeState = {installed: boolean; enabled: boolean; last_error: string | null};
export type SchedulerCall = {method: string; path: string};
export type SchedulerFake = {
  mode: SchedulerFakeMode;
  state: SchedulerFakeState;
  /** Requests the harness fake answered. */
  calls: SchedulerCall[];
  /** Scheduler requests refused because nothing faked them. */
  refused: SchedulerCall[];
};

const SCHEDULER_PATH = /^\/api\/v1\/scheduler(\/|$)/;

/** Unit files `service.install` and the heartbeat install write, per platform, under the home. */
const UNIT_FILES = [
  [".config", "systemd", "user", "krellbot-tick.timer"],
  [".config", "systemd", "user", "krellbot-tick.service"],
  [".config", "systemd", "user", "krellbot-heartbeat.timer"],
  [".config", "systemd", "user", "krellbot-heartbeat.service"],
  ["Library", "LaunchAgents", "dev.krellbot.tick.plist"],
  ["Library", "LaunchAgents", "dev.krellbot.heartbeat.plist"],
  ["Tasks", "krellbot-tick.xml"],
  ["Tasks", "krellbot-heartbeat.xml"],
] as const;

function statusBody(state: SchedulerFakeState): string {
  return JSON.stringify({schema_version: "1", installed: state.installed, enabled: state.enabled, last_error: state.last_error});
}

function isSchedulerUrl(url: URL): boolean {
  return SCHEDULER_PATH.test(url.pathname);
}

export async function attachSchedulerFake(page: Page, mode: SchedulerFakeMode = "harness"): Promise<SchedulerFake> {
  const fake: SchedulerFake = {mode, state: {installed: false, enabled: false, last_error: null}, calls: [], refused: []};
  await page.context().route(isSchedulerUrl, async (route: Route) => {
    const request = route.request();
    const call = {method: request.method(), path: new URL(request.url()).pathname};
    if (mode !== "harness" || !applyCall(fake.state, call)) {
      fake.refused.push(call);
      await route.abort("blockedbyclient");
      return;
    }
    fake.calls.push(call);
    await route.fulfill({status: 200, contentType: "application/json", headers: {"Cache-Control": "no-store"}, body: statusBody(fake.state)});
  });
  return fake;
}

/** Apply `call` to `state` as the real route does when it succeeds; false for any other scheduler request. */
function applyCall(state: SchedulerFakeState, call: SchedulerCall): boolean {
  if (call.method === "GET" && call.path === "/api/v1/scheduler") return true;
  if (call.method === "POST" && call.path === "/api/v1/scheduler/install") {
    if (!state.installed) Object.assign(state, {installed: true, enabled: false});
    state.last_error = null;
    return true;
  }
  if (call.method === "POST" && call.path === "/api/v1/scheduler/enable") {
    if (state.installed) Object.assign(state, {enabled: true, last_error: null});
    else state.last_error = "not_installed";
    return true;
  }
  return false;
}

/** Scheduler unit files present under `home`: any one means a real install reached the workstation. */
export function schedulerUnitFiles(home: string): string[] {
  return UNIT_FILES.map((parts) => join(home, ...parts)).filter((path) => existsSync(path));
}

export function assertNoRealScheduler(fake: SchedulerFake, home: string): void {
  if (fake.refused.length) throw new Error(`scheduler fake: unfaked scheduler requests refused: ${JSON.stringify(fake.refused)}`);
  const units = schedulerUnitFiles(home);
  if (units.length) throw new Error(`scheduler guard: a real scheduler install wrote unit files: ${JSON.stringify(units)}`);
}
