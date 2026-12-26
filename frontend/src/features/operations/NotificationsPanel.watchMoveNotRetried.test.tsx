/**
 * A watchlist move's chat send is never retried: Krellbot notes it as started
 * before it begins. After one fails, the Delivery panel must not promise a
 * retry for it. Other alerts, and desktop and email, which retry a move like
 * any alert, keep the retry cadence.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NotificationsPanel } from "./NotificationsPanel";
import type {
  NotificationChannelDelivery,
  NotificationChannelFailure,
  NotificationDelivery,
  NotificationSettings,
  NotificationsClient,
} from "./notificationsClient";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

// 2023-11-14 22:13:20 UTC.
const T_FAIL = 1_700_000_000;
const WATCH = "watchlist_unusual_activity";
const NOT_RETRIED = "Watchlist moves are sent once and not retried.";

function settings(): NotificationSettings {
  return {
    schema_version: "1",
    desktop_enabled: true,
    email_enabled: false,
    email_configured: false,
    email: { to: "", from_addr: "", smtp_host: "", smtp_port: 587 },
    smtp_password_env: "KRELLBOT_SMTP_PASSWORD",
    telemetry_separate: true,
  };
}

function failure(kind: string, code = "chat_delivery_failed"): NotificationChannelFailure {
  return { ts: T_FAIL, code, message: "The channel did not accept the alert.", kind };
}

function channel(over: Partial<NotificationChannelDelivery> = {}): NotificationChannelDelivery {
  return { enabled: true, last_sent_ts: null, pending: 0, last_failure: null, ...over };
}

function delivery(
  discord: NotificationChannelDelivery,
  desktop: NotificationChannelDelivery = channel({ enabled: false }),
): NotificationDelivery {
  const off = channel({ enabled: false });
  return {
    schema_version: "1",
    retry_seconds: 60,
    channels: { desktop, email: off },
    chat_channels: { telegram: off, discord, slack: off },
  };
}

async function row(name: string, body: NotificationDelivery): Promise<string> {
  const client: NotificationsClient = {
    getNotificationSettings: vi.fn().mockResolvedValue(settings()),
    updateNotificationSettings: vi.fn().mockResolvedValue(settings()),
    getNotificationDelivery: vi.fn().mockResolvedValue(body),
  };
  render(<NotificationsPanel client={client} />);
  const found = await screen.findByTestId(`ops-notifications-delivery-${name}`);
  expect(found.textContent).toContain("Not delivered");
  return found.textContent ?? "";
}

describe("NotificationsPanel after a watchlist move's send fails", () => {
  it("says a chat destination's failed move is not retried when nothing waits for it", async () => {
    const text = await row("discord", delivery(channel({ last_failure: failure(WATCH) })));
    expect(text).toContain(NOT_RETRIED);
    expect(text).not.toMatch(/retrying/i);
  });

  it("keeps the retry cadence while alerts still wait for that chat destination", async () => {
    const text = await row("discord", delivery(channel({ pending: 1, last_failure: failure(WATCH) })));
    expect(text).toMatch(/Retrying at most once a minute \(1 alert waiting\)\./);
    expect(text).not.toContain(NOT_RETRIED);
  });

  it("keeps the retry cadence after another alert's chat send fails", async () => {
    const text = await row("discord", delivery(channel({ last_failure: failure("kill_switch") })));
    expect(text).toMatch(/Retrying at most once a minute\./);
    expect(text).not.toContain(NOT_RETRIED);
  });

  it("keeps the retry cadence on desktop, which retries a move like any alert", async () => {
    const desktop = channel({ last_failure: failure(WATCH, "desktop_command_missing") });
    const text = await row("desktop", delivery(channel({ enabled: false }), desktop));
    expect(text).toMatch(/Retrying at most once a minute\./);
    expect(text).not.toContain(NOT_RETRIED);
  });
});
