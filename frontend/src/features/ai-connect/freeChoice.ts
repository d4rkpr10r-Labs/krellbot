import { changeConnectionModel, probeConnection, type FreeChoice } from "../settings/aiClient";

export function eligibleChoices(models: FreeChoice[]): FreeChoice[] {
  return models.filter(({ id, providers }, index) =>
    /^[A-Za-z0-9][A-Za-z0-9._-]*\/[A-Za-z0-9][A-Za-z0-9._-]*:free$/.test(id)
    && !id.toLowerCase().startsWith("openrouter/")
    && providers.length > 0
    && models.findIndex((model) => model.id === id) === index,
  ).slice(0, 3);
}

/** Sign-in already stored the first candidate. Each model change includes its own check. */
export async function checkFreeChoice(
  id: string,
  models: FreeChoice[],
  current: () => boolean,
): ReturnType<typeof probeConnection> {
  const stopped = { ok: false as const, code: "choice_changed", message: "Check your connection and try again." };
  const choices = eligibleChoices(models);
  for (const [index, candidate] of choices.entries()) {
    if (!current()) return stopped;
    const result = index === 0 ? await probeConnection(id) : await changeConnectionModel(id, candidate.id);
    if (!result.ok) return result;
    const { connection, probe } = result;
    if (connection.model !== candidate.id || connection.id !== id || connection.preset !== "openrouter" || connection.active) {
      return stopped;
    }
    const retry = probe.capability === "chat_only" || (probe.capability === "failed"
      && (probe.error === "provider_model_busy" || probe.error === "provider_upstream_busy"));
    if (!retry || index === choices.length - 1) return result;
  }
  return stopped;
}
