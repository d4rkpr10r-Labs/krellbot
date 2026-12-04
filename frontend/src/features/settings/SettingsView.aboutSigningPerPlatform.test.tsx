/**
 * Settings → About reports signing for this computer's platform only
 * (KRELL-SIGNAL-20261010).
 *
 * The engine answers `artifacts_signed` from the running platform's own
 * signing fact, so a signed macOS and Windows release still reads unsigned
 * on Linux. About says the claim is per platform and echoes the engine's
 * answer without inventing one.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { VersionClient } from "../../api/version";
import type { KeysClient } from "../keys/client";
import type { TrustClient } from "../onboarding/client";
import type { PacksClient } from "../packs/client";
import type { ReferralClient } from "../referral/client";
import { SettingsView } from "./SettingsView";

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver =
      ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

vi.mock("../../session", () => ({
  redeemBootstrap: (): Promise<void> => Promise.resolve(),
  recoverCsrf: (): Promise<boolean> => Promise.resolve(true),
  getCsrf: (): string => "test-csrf",
  issueReconnectToken: (): Promise<never> =>
    Promise.reject(new Error("not stubbed")),
  redeemReconnectToken: (): Promise<void> => Promise.resolve(),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function versionClient(artifactsSigned: boolean): VersionClient {
  return {
    getVersion: vi.fn().mockResolvedValue({
      schema_version: "1",
      version: "0.9.7",
      channel: "prerelease",
      artifacts_signed: artifactsSigned,
    }),
  };
}

function renderAbout(client: VersionClient): void {
  const keysClient = {
    getStatus: vi.fn().mockRejectedValue(new Error("not used")),
    probeAndStore: vi.fn(),
    remove: vi.fn(),
  } as unknown as KeysClient;
  const trustClient = {
    getTrust: vi.fn().mockRejectedValue(new Error("not used")),
  } as unknown as TrustClient;
  const referralClient = {
    getStatus: vi.fn().mockRejectedValue(new Error("not used")),
    attribute: vi.fn(),
  } as unknown as ReferralClient;
  const packsClient = {
    getTelemetryConsent: vi.fn().mockRejectedValue(new Error("not used")),
    setTelemetryConsent: vi.fn(),
  } as unknown as Pick<PacksClient, "getTelemetryConsent" | "setTelemetryConsent">;
  render(
    <SettingsView
      section="about"
      onSectionChange={() => {}}
      onNavigate={() => {}}
      keysClient={keysClient}
      trustClient={trustClient}
      referralClient={referralClient}
      versionClient={client}
      packsClient={packsClient}
    />,
  );
}

describe("Settings → About signing is per platform", () => {
  it("says the signing claim is for this computer's platform", async () => {
    renderAbout(versionClient(false));
    await screen.findByTestId("app-home-about-signing");
    const about = screen.getByTestId("settings-section-about");
    const note = about.querySelector(".kbot-settings__panel-note");
    expect(note?.textContent).toMatch(/signing for this computer.s platform/i);
    expect(note?.textContent).toMatch(
      /Linux, macOS and Windows are signed separately/,
    );
  });

  it("echoes this platform's unsigned answer", async () => {
    renderAbout(versionClient(false));
    expect(
      (await screen.findByTestId("app-home-about-signing")).textContent,
    ).toBe("Unsigned artifacts");
  });

  it("echoes this platform's signed answer", async () => {
    renderAbout(versionClient(true));
    expect(
      (await screen.findByTestId("app-home-about-signing")).textContent,
    ).toBe("Signed artifacts");
  });
});
