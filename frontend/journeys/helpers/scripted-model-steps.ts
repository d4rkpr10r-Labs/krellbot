/**
 * Connect Krell to the scripted model (M39.18) the way a person does: the
 * connect form on the Krell tab, a custom OpenAI-compatible endpoint at the
 * server's loopback base URL, the scripted model id, then Connect, which
 * runs the engine's connection test against the scripted model.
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
  const form = page.getByTestId("ai-connect-form");
  await expect(form).toBeVisible();

  await form.getByLabel("Provider", { exact: true }).selectOption({ label: CUSTOM_OPENAI });
  await expect(form.getByLabel("Format", { exact: true })).toHaveValue("custom_openai");
  await form.getByLabel("Base URL", { exact: true }).fill(server.baseUrl);
  await expect(form.getByLabel("API key (optional)", { exact: true })).toHaveValue("");
  await form.getByLabel("Model", { exact: true }).fill(server.modelId);

  const before = server.requests().length;
  await form.getByRole("button", { name: "Connect", exact: true }).click();

  // A usable model replaces the form with the conversation; a refusal or a
  // failed check stays on the form. Wait for either, and name a failure.
  const composer = page.getByTestId("krell-view").getByTestId("krell-input");
  const problem = form.locator(
    '[role="alert"], [data-testid="ai-capability-failed"], [data-testid="ai-capability-unprobed"]',
  );
  await expect(composer.or(problem).first()).toBeVisible();
  if (!(await composer.isVisible())) {
    const seen = server.requests().slice(before).map((r) => `${r.method} ${r.path}: ${r.error ?? "answered"}`);
    throw new Error(
      `Connecting the scripted model failed: ${await problem.first().innerText()} (model requests: ${JSON.stringify(seen)})`,
    );
  }
  await expect(form).toHaveCount(0);

  // The connection test reached the scripted model and was answered.
  const tested = server
    .requests()
    .slice(before)
    .some((r) => r.method === "POST" && r.path === "/v1/chat/completions" && r.error === null);
  expect(tested, "the connection test reached the scripted model").toBe(true);
}
