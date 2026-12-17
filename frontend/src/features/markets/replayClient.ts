import { getCsrf } from "../../session";
import type { ReplayResult } from "./ReplayReport";

export const MAX_FILE_BYTES = 2 * 1024 * 1024;

export async function requestReplay(recording: object, strategy: object, signal: AbortSignal,
  baseline?: ReplayResult | null): Promise<ReplayResult> {
  const payload = JSON.stringify({ recording, strategy });
  if (new Blob([payload]).size > MAX_FILE_BYTES) {
    throw new Error("Use a smaller recording. The recording and strategy together must fit within 2 MiB.");
  }
  const response = await fetch("/api/v1/prediction-replay", {
    method: "POST", signal, credentials: "same-origin", redirect: "error",
    headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
    body: payload,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body?.error?.message ?? "Replay could not run. Check the recording and forecast.");
  }
  const body: ReplayResult = await response.json();
  if (baseline && (body.sha256 !== baseline.sha256 || body.events.length !== baseline.events.length)) {
    throw new Error("The recording changed. Clear the baseline before comparing.");
  }
  return body;
}
