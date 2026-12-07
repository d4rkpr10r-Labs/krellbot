/**
 * The palette hint names the key this platform uses (M41.3): ⌘K on Apple
 * platforms, Ctrl K elsewhere, and the existing ⌘K when no platform is
 * reported.
 */
import { describe, expect, it } from "vitest";
import { isApplePlatform, paletteShortcutLabel } from "./paletteShortcut";

describe("the palette hint follows the platform", () => {
  it.each([
    [{ platform: "MacIntel" }, "⌘K"],
    [{ platform: "iPhone" }, "⌘K"],
    [{ platform: "iPad" }, "⌘K"],
    [{ userAgentData: { platform: "macOS" }, platform: "" }, "⌘K"],
    [{ platform: "Win32" }, "Ctrl K"],
    [{ platform: "Linux x86_64" }, "Ctrl K"],
    [{ userAgentData: { platform: "Windows" }, platform: "MacIntel" }, "Ctrl K"],
    [{ userAgentData: { platform: "Chrome OS" } }, "Ctrl K"],
    [{ userAgentData: { platform: "Android" }, platform: "Linux armv8l" }, "Ctrl K"],
  ])("%j shows %s", (nav, label) => {
    expect(paletteShortcutLabel(nav)).toBe(label);
  });

  it("keeps ⌘K when the platform is not reported", () => {
    expect(isApplePlatform({ platform: "" })).toBeNull();
    expect(paletteShortcutLabel({ platform: "", userAgentData: null })).toBe("⌘K");
  });
});
