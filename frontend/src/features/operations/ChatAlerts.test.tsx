import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { NotificationsPanel } from "./NotificationsPanel";
import { adaptNotificationSettings } from "./notificationsClient";

afterEach(cleanup);

it("saves only selected event types for each destination", async () => {
  const settings = adaptNotificationSettings({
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
      chat_events: { telegram: ["watchlist_unusual_activity"], discord: [], slack: [] },
    }),
  ));
});
