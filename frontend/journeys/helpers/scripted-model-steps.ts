/**
 * Connect Krell to the scripted model (M39.18) the way a person does: the
 * connect wizard (M39.11) on the Krell tab, a custom OpenAI-compatible
 * endpoint at the server's loopback base URL, the scripted model picked from
 * the list the engine reads from the server's `GET /v1/models` (or typed
 * when the server lists none), then the test screen, which runs the engine's
 * connection test against the scripted model, and Finish.
 *
 * No API key is entered. A key goes to the keychain, and the journey engine
 * runs on the test FakeKeyring (spawn-layer.ts), which the AI connection
 * store refuses unless the tests-only opt-in is set
 * (`ConnectionStore._store_secret` → `keychain_is_safe(...,
 * allow_injected_fake_backend=s.keys_allow_fake_backend)` in
 * src/krellbot/ai/connections.py; `_AppState.keys_allow_fake_backend` is
 * False in a spawned workstation, and only in-process pytest apps set it).
 * A keyless custom endpoint is stored as `auth: "none"` and never touches
 * the keychain, so the scripted model never sees any key.
 */
import type { Page } from "@playwright/test";
import { expect } from "@playwright/test";
import type { ScriptedModelServer } from "../../e2e/journey-harness/scripted-model";
import { clickNav } from "./journey-steps";

const CUSTOM_OPENAI = "Custom OpenAI-compatible endpoint";

export async function connectScriptedModel(
  page: Page,
  server: Pick<ScriptedModelServer, "baseUrl" | "modelId" | "requests">,
): Promise<void> {
  await clickNav(page, "Krell");
  const wizard = page.getByTestId("ai-connect-wizard");
  await expect(wizard).toBeVisible();
  await wizard.getByRole("button", { name: "Next", exact: true }).click();

  const form = wizard.getByTestId("ai-connect-form");
  await form.getByRole("radio", { name: CUSTOM_OPENAI, exact: true }).check();
  await form.getByLabel("Base URL", { exact: true }).fill(server.baseUrl);
  await expect(form.getByLabel("API key (optional)", { exact: true })).toHaveValue("");
  const before = server.requests().length;
  await form.getByRole("button", { name: "Next", exact: true }).click();

  // The model: from the server's list, or typed when it lists none.
  const listed = wizard.getByRole("radio", { name: server.modelId, exact: true });
  const typed = wizard.getByLabel("Model ID", { exact: true });
  const listProblem = wizard.locator('[role="alert"]');
  await expect(listed.or(typed).or(listProblem).first()).toBeVisible();
  if (await listProblem.isVisible()) {
    throw new Error(`Listing the scripted model's models failed: ${await listProblem.innerText()}`);
  }
  if (await listed.isVisible()) await listed.check();
  else await typed.fill(server.modelId);
  await wizard.getByRole("button", { name: "Next", exact: true }).click();

  // The test screen: a usable model offers Finish; a refusal or a failed
  // check stays on the screen. Wait for either, and name a failure.
  const finish = wizard.getByRole("button", { name: "Finish", exact: true });
  const problem = wizard.locator(
    '[role="alert"], [data-testid="ai-capability-failed"], [data-testid="ai-capability-unprobed"]',
  );
  await expect(finish.or(problem).first()).toBeVisible();
  if (!(await finish.isVisible())) {
    const seen = server.requests().slice(before).map((r) => `${r.method} ${r.path}: ${r.error ?? "answered"}`);
    throw new Error(
      `Connecting the scripted model failed: ${await problem.first().innerText()} (model requests: ${JSON.stringify(seen)})`,
    );
  }
  await finish.click();

  // Finish makes it Krell's active model: the conversation replaces the wizard.
  const composer = page.getByTestId("krell-view").getByTestId("krell-input");
  await expect(composer).toBeVisible();
  await expect(wizard).toHaveCount(0);

  // The connection test reached the scripted model and was answered.
  const tested = server
    .requests()
    .slice(before)
    .some((r) => r.method === "POST" && r.path === "/v1/chat/completions" && r.error === null);
  expect(tested, "the connection test reached the scripted model").toBe(true);
}
