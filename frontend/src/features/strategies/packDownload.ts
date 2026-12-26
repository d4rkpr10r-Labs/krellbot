import { blobSha256 } from "../markets/sha256";

const NO_ANSWER =
  "The workstation did not answer, so nothing was downloaded. Check that it is running, then try again.";
const MISMATCH = "The bytes received do not match this saved revision, so nothing was downloaded. Try again.";
const UNREADABLE = "The workstation could not send this saved revision, so nothing was downloaded.";

/**
 * One saved revision's exact stored bytes (`GET /api/v1/strategies/drafts/{id}/download`, ADR 1010), returned only
 * once their SHA-256 is the revision id. Anything else throws an Error whose message is plain words for the person:
 * the workstation's own fixed refusal, or what went wrong on the way.
 */
export async function downloadSavedRevision(revisionId: string): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(`/api/v1/strategies/drafts/${encodeURIComponent(revisionId)}/download`, {
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
    });
  } catch {
    throw new Error(NO_ANSWER);
  }
  if (!response.ok) {
    throw new Error(await refusal(response));
  }
  let blob: Blob;
  try {
    blob = await response.blob();
  } catch {
    throw new Error(NO_ANSWER);
  }
  if ((await blobSha256(blob, new AbortController().signal)) !== revisionId) {
    throw new Error(MISMATCH);
  }
  return blob;
}

async function refusal(response: Response): Promise<string> {
  try {
    const message: unknown = ((await response.json()) as { message?: unknown } | null)?.message;
    return typeof message === "string" && message.trim() !== "" ? message : UNREADABLE;
  } catch {
    return UNREADABLE;
  }
}
