import type { Pack } from "./client";

// V1 supports exporting in-progress text. Check the literal tokens so duplicate
// names, escaped characters and fields shadowed by JSON.parse cannot bypass it.
const local = /(?:^|[\s=,;('"<])(?:(?:~|\.{1,2}|[a-z]:)?[\\/])|file:[\\/]+|\bbearer\s+\S|-----BEGIN .*PRIVATE KEY|\bkb_live_[a-z0-9]{20,}|hooks\.slack\.com\/services\/|discord\.com\/api\/webhooks\/|api\.telegram\.org\/bot/i;
const privateText = /(?:api[_ -]?key|password|secret|token|private[_ -]?notes?)\s*[:=]|^(?:api[_ -]?key|password|secret|token|private[_ -]?notes?)$/i;
export const publicText = (text: string) => !local.test(text) && !privateText.test(text);

export function plainSpot(pack: Pack | null): boolean {
  return !!pack && [undefined, 1].includes(pack.schema_version as number | undefined)
    && !("asset_class" in pack || "execution" in pack || "event_contract" in pack);
}

export function publicDraft(text: string, pack: Pack | null): boolean {
  if (!plainSpot(pack)) return false;
  const tokens = /"(?:[^"\\]|\\.)*"/g;
  try {
    const matches = text.match(tokens) ?? [];
    return matches.length === (JSON.stringify(pack).match(tokens)?.length ?? 0)
      && matches.every(token => publicText(JSON.parse(token)));
  } catch {
    return false;
  }
}

export async function checkedDownload(revision: string): Promise<Blob> {
  if (!/^[0-9a-f]{64}$/.test(revision)) throw new Error("Expected a saved revision.");
  const result = await fetch("/api/v1/strategies/drafts/" + revision + "/download", {
    credentials: "include", cache: "no-store", redirect: "error",
  });
  if (!result.ok) throw new Error("Revision unavailable.");
  const bytes = await result.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const observed = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2,"0")).join("");
  if (observed !== revision) throw new Error("Revision changed.");
  return new Blob([bytes], { type:"application/json" });
}
