import { getCsrf } from "../../session";

const MIB = 1024 * 1024;
export const MAX_IMPORT_BYTES = 256 * MIB - 65536;

function slices(recording: File, header?: string) {
  const parts: BlobPart[] = header ? [header + "\n"] : [];
  for (let pos = 0; pos < recording.size; pos += MIB) parts.push(recording.slice(pos, pos + MIB));
  return new Blob(parts);
}

/** The recording alone, as its replay would send it, for the workstation to check without running it. */
export function previewRequest(recording: string | File, signal: AbortSignal) {
  return fetch("/api/v1/prediction-replay/preview", {
    method: "POST", signal, credentials: "same-origin", redirect: "error",
    headers: {"Content-Type":"application/octet-stream", "X-Krellbot-CSRF":getCsrf()},
    body: typeof recording === "string" ? recording : slices(recording),
  });
}

export function replayRequest(recording: string | File, options: string, signal: AbortSignal, remember = false) {
  const large = typeof recording !== "string";
  return fetch("/api/v1/prediction-replay" + (remember ? "/history" : large ? "/import" : ""), {
    method: "POST", signal, credentials: "same-origin", redirect: "error",
    headers: {"Content-Type":large || remember ? "application/octet-stream" : "application/json", "X-Krellbot-CSRF":getCsrf()},
    body: large ? slices(recording, options) : remember ? options + "\n" + recording : '{"recording":' + recording + "," + options.slice(1),
  });
}
