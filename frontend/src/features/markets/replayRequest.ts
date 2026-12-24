import { getCsrf } from "../../session";

const MIB = 1024 * 1024;
export const MAX_IMPORT_BYTES = 256 * MIB - 65536;

export function replayRequest(recording: string | File, options: string, signal: AbortSignal) {
  const large = typeof recording !== "string";
  const parts: BlobPart[] = [options + "\n"];
  if (large) {
    for (let pos = 0; pos < recording.size; pos += MIB) parts.push(recording.slice(pos, pos + MIB));
  }
  return fetch("/api/v1/prediction-replay" + (large ? "/import" : ""), {
    method: "POST", signal, credentials: "same-origin", redirect: "error",
    headers: {"Content-Type":large ? "application/octet-stream" : "application/json", "X-Krellbot-CSRF":getCsrf()},
    body: large ? new Blob(parts) : '{"recording":' + recording + "," + options.slice(1),
  });
}
