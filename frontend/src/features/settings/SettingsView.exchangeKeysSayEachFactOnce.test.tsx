/**
 * Settings → Exchange keys says each fact once. That paper trading needs no
 * exchange key, and that storing one does not enable live trading in this
 * release, is said once for the section, from the release's own copy, not
 * once more in each venue's panel. Each panel says "no key stored" once.
 * The ways to try Krellbot without a key stay. Fake clients only.
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { VersionClient } from "../../api/version";
import { releaseCopy } from "../../release/releaseCopy";
import type { KeysClient, KeysStatus, KeysVenue } from "../keys/client";
import type { LiveWizardHonesty, TrustClient } from "../onboarding/client";
import type { PacksClient } from "../packs/client";
import type { ReferralClient } from "../referral/client";
import { SettingsView } from "./SettingsView";

vi.mock("../../session", () => ({
  redeemBootstrap: (): Promise<void> => Promise.resolve(),
  recoverCsrf: (): Promise<boolean> => Promise.resolve(true),
  getCsrf: (): string => "test-csrf",
  issueReconnectToken: (): Promise<never> => Promise.reject(new Error("not stubbed")),
  redeemReconnectToken: (): Promise<void> => Promise.resolve(),
}));

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

function absent(venue: KeysVenue): KeysStatus {
  return {
    schema_version: "1",
    venue,
    present: false,
    corrupt: false,
    message: "no key stored",
    backend_label: null,
    balances: null,
    balances_available: false,
  };
}

const TRUST: LiveWizardHonesty = {
  schema_version: "1",
  trust: {
    home: "/tmp/krellbot-home",
    home_mode: "0o700",
    home_mode_ok: true,
    keychain_backend: "FakeKeyring",
    keychain_ok: false,
    posture_ok: false,
    posture_warning: "keychain backend is FakeKeyring (not persistent)",
    bind: "127.0.0.1",
    live_arm_ui_allowed: false,
    trade_only_required: true,
  },
  paper_only_release: true,
  release_policy: "paper_only",
  release_policy_code: "live_disabled_paper_only_release",
  release_policy_message: "paper-only release",
  live_grant_active: false,
  live_grant: { active: false, expires_at: null, grants: [] },
  live_ready: false,
  live_arm_ui_allowed: false,
  trade_only_required: true,
  license_required_for_exchange: false,
  keys_leave_machine: false,
};

function renderKeys(onNavigate = vi.fn()): void {
  const keys: KeysClient = {
    getStatus: vi.fn().mockImplementation(async (venue: KeysVenue) => absent(venue)),
    probeAndStore: vi.fn(),
    remove: vi.fn(),
  };
  const trust: TrustClient = { getTrust: vi.fn().mockResolvedValue(TRUST) };
  const referral: ReferralClient = {
    getStatus: vi.fn().mockResolvedValue({
      schema_version: "1",
      headline: "Exchange fee share / referral",
      body: "Exchange referral disclosure.",
      packs_body: "Packs referral disclosure.",
      earn_rule: "Disclosed attribution.",
      source: "local",
      receipt_count: 0,
      receipts: [],
    }),
    attribute: vi.fn(),
  };
  const version: VersionClient = {
    getVersion: vi.fn().mockResolvedValue({
      schema_version: "1",
      version: "0.9.7",
      channel: "prerelease",
      artifacts_signed: false,
    }),
  };
  const packs: Pick<PacksClient, "getTelemetryConsent" | "setTelemetryConsent"> = {
    getTelemetryConsent: vi.fn().mockResolvedValue({
      schema_version: "1",
      enabled: false,
      default_off: true,
      funnel_events: [],
      disclosure: "Telemetry is opt-in and off by default.",
    }),
    setTelemetryConsent: vi.fn(),
  };
  render(
    <SettingsView
      section="keys"
      onSectionChange={() => {}}
      onNavigate={onNavigate}
      keysClient={keys}
      trustClient={trust}
      referralClient={referral}
      versionClient={version}
      packsClient={packs}
    />,
  );
}

function count(text: string, pattern: RegExp): number {
  return (text.match(pattern) ?? []).length;
}

describe("Settings → Exchange keys says each fact once", () => {
  it("says paper trading needs no exchange key once, with the release's key note, for both panels", async () => {
    renderKeys();
    await screen.findByTestId("keys-status-kraken");
    await screen.findByTestId("keys-status-coinbase");
    const section = screen.getByTestId("settings-section-keys");
    const text = section.textContent ?? "";
    expect(count(text, /needs no exchange key|no exchange key is needed/gi)).toBe(1);
    // The live-refused fact is still said, once, where the section says the rest.
    expect(screen.getByTestId("settings-keys-paper-only").textContent).toBe(releaseCopy(true).keysNote);
    expect(count(text, /does not enable live trading/gi)).toBe(1);
    expect(screen.queryByTestId("keys-paper-only-kraken")).toBeNull();
    expect(screen.queryByTestId("keys-paper-only-coinbase")).toBeNull();
  });

  it("says no key is stored once in each venue's panel", async () => {
    renderKeys();
    for (const venue of ["kraken", "coinbase"] as const) {
      expect((await screen.findByTestId(`keys-status-${venue}`)).textContent).toMatch(/no key stored/i);
      const panel = screen.getByTestId(`keys-onboarding-${venue}`);
      expect(count(panel.textContent ?? "", /no key stored|key is stored/gi)).toBe(1);
    }
  });

  it("keeps the ways to try Krellbot without a key", async () => {
    const onNavigate = vi.fn();
    renderKeys(onNavigate);
    await screen.findByTestId("keys-status-kraken");
    const section = screen.getByTestId("settings-section-keys");
    within(section).getByRole("button", { name: "Try a crypto strategy" }).click();
    within(section).getByRole("button", { name: "Browse prediction markets" }).click();
    expect(onNavigate.mock.calls).toEqual([["workstation"], ["markets"]]);
  });
});
