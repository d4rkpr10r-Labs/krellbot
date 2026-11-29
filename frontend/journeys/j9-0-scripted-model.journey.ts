/**
 * J9.0 (M39.18) The scripted model works end to end: Krell connects to it
 * through the real connect wizard, the person sends one message, Krell's
 * scripted reply renders, and the model recorded exactly one turn request
 * carrying Krell's system prompt and tools. No request carried a key.
 *
 * The engine is the real guarded workstation; the model is the loopback
 * scripted server (e2e/journey-harness/scripted-model.ts). J9 builds on it.
 */
import { test, expect } from "../e2e/journey-harness/journey-harness";
import { startScriptedModel, viewRequest } from "../e2e/journey-harness/scripted-model";
import { connectScriptedModel } from "./helpers/scripted-model-steps";

const QUESTION = "What is a paper run?";
const REPLY = "A paper run trades simulated funds on real prices, so you can try a strategy with nothing at risk.";

test.beforeEach(async ({ journey }) => {
  await journey.page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(journey.page);
});

test("J9.0 Krell connects to the scripted model through the connect wizard, and the model's scripted reply renders", async ({
  journey,
}) => {
  const model = await startScriptedModel([
    {
      name: "answer the first message",
      expect: { lastUserIncludes: QUESTION, toolsInclude: ["set_profile", "highlight"] },
      reply: { text: REPLY, usage: { promptTokens: 2400, completionTokens: 22 } },
    },
  ]);
  try {
    const page = journey.page;
    await connectScriptedModel(page, model);

    const view = page.getByTestId("krell-view");
    await expect(view.getByTestId("krell-disclosure")).toContainText("(127.0.0.1)");
    await view.getByTestId("krell-input").fill(QUESTION);
    await view.getByTestId("krell-send").click();
    await expect(view.getByTestId("krell-message-user").filter({ hasText: QUESTION })).toBeVisible();
    // The turn ends with the reply, or with an error when the model refused the
    // request; assertScriptDone then names the step and the reason.
    const reply = view.getByTestId("krell-message-krell").filter({ hasText: REPLY });
    await expect(reply.or(view.getByTestId("krell-item-error")).first()).toBeVisible();
    model.assertScriptDone();
    await expect(reply).toBeVisible();

    const recorded = model.requests();
    expect(recorded.filter((r) => r.kind === "probe")).toHaveLength(1);
    const turns = recorded.filter((r) => r.kind === "chat");
    expect(turns).toHaveLength(1);
    expect(turns[0].body).toMatchObject({ model: model.modelId, stream: true, stream_options: { include_usage: true } });
    const turn = viewRequest(turns[0].body as Record<string, unknown>);
    expect(turn.system).toContain("Krell");
    expect(turn.toolNames.length).toBeGreaterThan(2);
    expect(turn.lastUserText).toBe(QUESTION);
    expect(recorded.some((r) => r.authorization)).toBe(false);
    journey.assertGuards();
  } finally {
    await test.info().attach("scripted-model-requests", {
      body: JSON.stringify(model.requests(), null, 2),
      contentType: "application/json",
    });
    await model.close();
  }
});
