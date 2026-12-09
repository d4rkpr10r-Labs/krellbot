/**
 * A reconnect link (`?reconnect=`) from Settings → This computer opens this
 * browser on the existing session. Whoever starts the session reads the
 * token once and strips it from the address bar before redeeming it, so a
 * reload never offers a spent token again.
 */

/** Read and strip `?reconnect=` from the URL (second-browser local re-pair). */
export function consumeReconnectLink(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  const url = new URL(window.location.href);
  const token = url.searchParams.get("reconnect");
  if (token === null || !token.trim()) {
    return null;
  }
  url.searchParams.delete("reconnect");
  const next = `${url.pathname}${url.search}${url.hash}`;
  window.history.replaceState(window.history.state, "", next);
  return token.trim();
}
