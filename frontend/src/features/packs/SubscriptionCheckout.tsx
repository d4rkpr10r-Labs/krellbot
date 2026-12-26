import { useEffect, useRef, useState } from "react";
import type { PacksClient } from "./client";

export function SubscriptionCheckout({ client }: { client: PacksClient }) {
  const [available, setAvailable] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [url, setUrl] = useState("");
  const active = useRef<PacksClient | null>(null);

  useEffect(() => {
    let disposed = false;
    active.current = client;
    setAvailable(false);
    setBusy(false);
    setFailed(false);
    setUrl("");
    client.subscriptionAvailable?.().then(
      (enabled) => { if (!disposed) setAvailable(enabled); },
      () => { /* No offer when availability cannot be confirmed. */ },
    );
    return () => {
      disposed = true;
      active.current = null;
    };
  }, [client]);

  if (!available || !client.startSubscription) return null;

  async function buy() {
    if (busy || !client.startSubscription) return;
    setBusy(true);
    setFailed(false);
    try {
      const session = await client.startSubscription();
      if (active.current !== client) return;
      const { status, session_id, url } = session;
      if (
        status !== "pending" ||
        typeof session_id !== "string" ||
        !/^cs_test_[a-zA-Z0-9]{1,200}$/.test(session_id) ||
        typeof url !== "string" || url.length > 8192 ||
        /[^!-~]/.test(url) || url.includes("\\") ||
        url.split("#", 1)[0] !== "https://checkout.stripe.com/c/pay/" + session_id
      ) {
        throw new Error("Invalid checkout session");
      }
      // Keep the same link available if the browser blocks the new tab.
      setUrl(url);
      window.open(url, "_blank", "noopener,noreferrer");
    } catch {
      if (active.current === client) setFailed(true);
    } finally {
      if (active.current === client) setBusy(false);
    }
  }

  if (url) {
    return (
      <p role="status">
        Finish paying in your browser. Come back here when you're done.{" "}
        <a href={url} target="_blank" rel="noopener noreferrer">Open test checkout</a>
      </p>
    );
  }
  return (
    <div>
      <button type="button" disabled={busy} onClick={buy}>
        {busy ? "Opening test checkout…" : "Buy subscription (test only)"}
      </button>
      {failed && <p role="alert">Could not open checkout. Try again.</p>}
    </div>
  );
}
