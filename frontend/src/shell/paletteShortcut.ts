/**
 * The command palette's key hint (M41.3): ⌘K on Apple platforms, where the
 * Command key opens it, and Ctrl K on every other platform. Both keys work
 * everywhere (aria-keyshortcuts names both); the hint shows the one a person
 * on this platform reaches for.
 *
 * The platform comes from `navigator.userAgentData.platform`, else
 * `navigator.platform`, which every browser still reports. With neither
 * (a test DOM), the hint keeps the ⌘K it has always shown.
 */

type PlatformNavigator = {
  platform?: string;
  userAgentData?: { platform?: string } | null;
};

const APPLE = /mac|iphone|ipad|ipod|ios/i;

/** True, false, or null when the platform is not reported. */
export function isApplePlatform(nav?: PlatformNavigator | null): boolean | null {
  const source =
    nav ?? (typeof navigator === "undefined" ? null : (navigator as PlatformNavigator));
  const platform = source?.userAgentData?.platform || source?.platform || "";
  if (!platform.trim()) {
    return null;
  }
  return APPLE.test(platform);
}

export function paletteShortcutLabel(nav?: PlatformNavigator | null): string {
  return isApplePlatform(nav) === false ? "Ctrl K" : "⌘K";
}
