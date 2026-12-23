import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { NotificationsPanel } from "./NotificationsPanel";
import { adaptNotificationSettings } from "./notificationsClient";

afterEach(cleanup);

it("saves only selected event types for each destination", async () => {
  const settings = adaptNotificationSettings({
    chat_revision: 7,
    chat_events: { telegram: [], discord: [], slack: [] },
    chat_configured: { telegram: true },
    chat_event_labels: { watchlist_unusual_activity: "Watchlist unusual activity" },
  });
  const client = {
    getNotificationSettings: vi.fn().mockResolvedValue(settings),
    updateNotificationSettings: vi.fn().mockResolvedValue(settings),
  };
  render(<NotificationsPanel client={client} />);
  fireEvent.click(await screen.findByLabelText("Telegram · Watchlist unusual activity"));
  fireEvent.click(screen.getByTestId("ops-notifications-save"));
  await waitFor(() => expect(client.updateNotificationSettings).toHaveBeenCalledWith(
    expect.objectContaining({
      chat_revision: 7,
      chat_events: { telegram: ["watchlist_unusual_activity"], discord: [], slack: [] },
    }),
  ));
});

it("omits an untouched chat snapshot when a different panel has since opted out", async () => {
  const old = adaptNotificationSettings({
    chat_revision: 7,
    chat_events: { telegram: ["watchlist_unusual_activity", "kill_switch"] },
    chat_event_labels: { watchlist_unusual_activity: "Watchlist unusual activity", kill_switch: "Freeze" },
  });
  const cleared = adaptNotificationSettings({ ...old, chat_revision: 8, chat_events: {} });
  const client = {
    getNotificationSettings: vi.fn().mockResolvedValue(old),
    updateNotificationSettings: vi.fn().mockResolvedValue(cleared),
  };
  render(<NotificationsPanel client={client} />);
  const watch = await screen.findByLabelText("Telegram · Watchlist unusual activity") as HTMLInputElement;
  expect(watch.checked).toBe(true);
  // An edit undone before Save must also count as unchanged, even if order changed.
  fireEvent.click(watch);
  fireEvent.click(watch);
  fireEvent.click(screen.getByTestId("ops-notifications-desktop"));
  fireEvent.click(screen.getByTestId("ops-notifications-save"));
  await waitFor(() => expect(client.updateNotificationSettings).toHaveBeenCalledTimes(1));
  const patch = client.updateNotificationSettings.mock.calls[0][0];
  expect(patch.desktop_enabled).toBe(true);
  expect(patch).not.toHaveProperty("chat_events");
  expect(patch).not.toHaveProperty("chat_revision");
  await waitFor(() => expect(watch.checked).toBe(false));
});
