/**
 * Negative controls for the scheduler fake and guards: each control proves
 * a guard fails the run when a scheduler request, program or unit file
 * would reach the host. Not product scenarios. The test server is a local
 * trap on loopback; no request leaves this computer.
 */
import { test, expect, chromium } from "@playwright/test";
import { createServer } from "node:http";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { attachSchedulerFake, assertNoRealScheduler, schedulerUnitFiles } from "./scheduler-fake";
import { createSharedCommandLog, runGuardedCli } from "./spawn-layer";

async function localTrap() {
  const requests: string[] = [];
  const server = createServer((req, res) => {
    requests.push(`${req.method} ${req.url}`);
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ schema_version: "1", installed: true, enabled: true, last_error: null }));
  });
  await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("missing local port");
  const browser = await chromium.launch({ args: ["--no-proxy-server"] });
  const context = await browser.newContext({ serviceWorkers: "block" });
  const page = await context.newPage();
  const home = mkdtempSync(join(tmpdir(), "journey-scheduler-control-"));
  return { requests, page, home, origin: `http://127.0.0.1:${address.port}`, close: async () => {
    await browser.close();
    server.closeAllConnections();
    await new Promise<void>((done) => server.close(() => done()));
    rmSync(home, { recursive: true, force: true });
  }};
}

/** The wizard's three scheduler requests, sent from the page; each settles to its status or "refused". */
async function wizardSchedulerRequests(page: import("@playwright/test").Page): Promise<string[]> {
  return page.evaluate(async () => {
    const send = (method: string, path: string) =>
      fetch(path, { method, headers: { "X-Krellbot-CSRF": "control" } })
        .then((response) => String(response.status))
        .catch(() => "refused");
    return [
      await send("GET", "/api/v1/scheduler"),
      await send("POST", "/api/v1/scheduler/install"),
      await send("POST", "/api/v1/scheduler/enable"),
    ];
  });
}

test("safety: the harness fake answers the wizard's scheduler requests and none reaches the workstation", async () => {
  const trap = await localTrap();
  try {
    const fake = await attachSchedulerFake(trap.page);
    await trap.page.goto(`${trap.origin}/`);
    trap.requests.length = 0;
    expect(await wizardSchedulerRequests(trap.page)).toEqual(["200", "200", "200"]);
    expect(trap.requests).toEqual([]);
    expect(fake.calls).toEqual([
      { method: "GET", path: "/api/v1/scheduler" },
      { method: "POST", path: "/api/v1/scheduler/install" },
      { method: "POST", path: "/api/v1/scheduler/enable" },
    ]);
    expect(fake.state).toEqual({ installed: true, enabled: true, last_error: null });
    expect(() => assertNoRealScheduler(fake, trap.home)).not.toThrow();
  } finally { await trap.close(); }
});

test("safety: a scheduler request no fake answers is refused before send and fails the run", async () => {
  const trap = await localTrap();
  try {
    // A spec that opts in to its own fake but fakes only the read.
    const fake = await attachSchedulerFake(trap.page, "own");
    await trap.page.route("**/api/v1/scheduler", (route) =>
      route.request().method() === "GET"
        ? route.fulfill({ json: { schema_version: "1", installed: false, enabled: false, last_error: null } })
        : route.fallback());
    await trap.page.goto(`${trap.origin}/`);
    trap.requests.length = 0;
    expect(await wizardSchedulerRequests(trap.page)).toEqual(["200", "refused", "refused"]);
    expect(trap.requests).toEqual([]);
    expect(fake.calls).toEqual([]);
    expect(fake.refused.map((call) => call.path)).toEqual(["/api/v1/scheduler/install", "/api/v1/scheduler/enable"]);
    expect(() => assertNoRealScheduler(fake, trap.home)).toThrow(/unfaked scheduler requests refused/);
  } finally { await trap.close(); }
});

test("safety: scheduler unit files under the workstation home fail the run", async () => {
  const trap = await localTrap();
  try {
    const fake = await attachSchedulerFake(trap.page);
    const units = join(trap.home, ".config", "systemd", "user");
    mkdirSync(units, { recursive: true });
    writeFileSync(join(units, "krellbot-tick.timer"), "control, not a unit\n");
    expect(schedulerUnitFiles(trap.home)).toEqual([join(units, "krellbot-tick.timer")]);
    expect(() => assertNoRealScheduler(fake, trap.home)).toThrow(/wrote unit files/);
  } finally { await trap.close(); }
});

test("safety: a guarded process is refused systemctl, launchctl and schtasks before the OS runs them", () => {
  const home = mkdtempSync(join(tmpdir(), "journey-scheduler-program-control-"));
  mkdirSync(join(home, "support"));
  const commandLog = createSharedCommandLog(home);
  // A harmless program still runs. Then the real process start is replaced,
  // so a scheduler program the guard let through would fail with OS_CALL_REACHED.
  const code = [
    "import subprocess, sys",
    "assert subprocess.run([sys.executable, '-c', 'pass']).returncode == 0",
    "def forbidden(*args, **kwargs):",
    "    raise AssertionError('OS_CALL_REACHED')",
    "subprocess.Popen.__mro__[1]._execute_child = forbidden",
    "for argv in (['systemctl', '--user', 'enable', '--now', 'krellbot-tick.timer'],",
    "             ['launchctl', 'bootstrap', 'gui/501', 'dev.krellbot.tick.plist'],",
    "             ['C:\\\\Windows\\\\System32\\\\schtasks.exe', '/Create', '/TN', 'krellbot']):",
    "    try:",
    "        subprocess.run(argv)",
    "    except PermissionError:",
    "        pass",
    "    else:",
    "        raise AssertionError('guard did not refuse')",
    "print('refused before OS')",
  ].join("\n");
  try {
    const result = runGuardedCli(["-c", code], { home, commandLog });
    expect(result.status, result.stderr).toBe(0);
    expect(result.stdout).toContain("refused before OS");
    expect(commandLog.schedulerRefusals().map((event) => event.program)).toEqual(["systemctl", "launchctl", "schtasks"]);
    expect(() => commandLog.assertAll()).toThrow(/host scheduler/);
  } finally { rmSync(home, { recursive: true, force: true }); }
});
