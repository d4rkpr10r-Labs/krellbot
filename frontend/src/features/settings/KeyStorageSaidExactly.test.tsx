import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReferralDisclosurePanel } from "../referral/ReferralDisclosurePanel";
import { SettingsView } from "./SettingsView";

function checkDisclosure(panel: HTMLElement) {
  const copy = panel.textContent?.replace(/\s+/g, " ") ?? "";
  expect(copy).toContain("Exchange keys go only to their exchange.");
  expect(copy).toContain("Krellbot uses the OS keychain by default.");
  expect(copy).toContain("Developer environment variables take precedence.");
  expect(copy).toContain("A configured plaintext key file is used only if the keychain has no entry.");
  expect(copy).not.toMatch(/never leave|never transmitted/i);
}

describe("Exchange key storage and destination", () => {
  it("explains the developer overrides even before referral status loads", () => {
    const client = { getStatus: vi.fn(), attribute: vi.fn() };
    render(<ReferralDisclosurePanel enabled={false} client={client} />);
    checkDisclosure(screen.getByTestId("referral-disclosure-panel"));
    expect(client.getStatus).not.toHaveBeenCalled();
  });

  it("keeps the telemetry exclusion separate from exchange authentication", () => {
    render(
      <SettingsView
        section="privacy"
        sessionPending
        onSectionChange={vi.fn()}
        onNavigate={vi.fn()}
      />,
    );
    const privacy = screen.getByTestId("settings-section-privacy");
    checkDisclosure(privacy);
    expect(privacy.textContent).toMatch(/Usage reports exclude exchange keys, order journals and balances/);
  });
});
