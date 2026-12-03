/**
 * Signal theme contract — KRELL-SIGNAL-20261010.
 *
 * Pins the approved named palette in tokens.css, the local font
 * declarations, and the semantic meaning of the legacy aliases:
 * --warn must stay a caution tone (never a success color), because its
 * consumers render caution/error meaning.
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const stylesDir = dirname(fileURLToPath(import.meta.url));
const tokens = readFileSync(join(stylesDir, "tokens.css"), "utf8");
const shell = readFileSync(join(stylesDir, "shell.css"), "utf8");
const fonts = readFileSync(join(stylesDir, "fonts.css"), "utf8");
const night = readFileSync(join(stylesDir, "signal-night.css"), "utf8");

/** The value a stylesheet declares for a custom property, or undefined. */
function declared(css: string, name: string): string | undefined {
  const match = css.match(new RegExp(`${name}\\s*:\\s*([^;]+);`));
  return match?.[1].trim();
}

/** Owner decision 1 (M41), recorded in docs/design-system.md. */
const OPERATE_SCALE: ReadonlyArray<[string, string]> = [
  ["--font-size-xs", "12px"],
  ["--font-size-sm", "14px"],
  ["--font-size-md", "16px"],
  ["--font-size-lg", "20px"],
  ["--font-size-xl", "28px"],
  ["--font-size-2xl", "40px"],
  ["--font-weight-body", "400"],
  ["--font-weight-title", "600"],
  ["--font-weight-label", "600"],
  ["--font-weight-action", "700"],
  ["--space-1", "4px"],
  ["--space-2", "8px"],
  ["--space-3", "12px"],
  ["--space-4", "16px"],
  ["--space-5", "24px"],
  ["--space-6", "32px"],
  ["--space-7", "48px"],
  ["--space-8", "64px"],
  ["--control-height", "44px"],
  ["--control-height-compact", "36px"],
  ["--control-font-size", "15px"],
  ["--radius-pill", "999px"],
  ["--radius-field", "7px"],
  ["--radius-panel", "14px"],
];

const APPROVED: ReadonlyArray<[string, string]> = [
  ["--navy", "#0e1c29"],
  ["--surface", "#14222e"],
  ["--panel", "#18354a"],
  ["--line", "#22465d"],
  ["--text", "#e9f0f5"],
  ["--muted", "#abc4d8"],
  ["--seafoam", "#a8d8d1"],
  ["--sage", "#b3dda8"],
  ["--coral", "#cc9689"],
];

describe("Signal tokens (KRELL-SIGNAL-20261010)", () => {
  it("declares the nine approved named palette tokens", () => {
    for (const [name, value] of APPROVED) {
      expect(tokens).toMatch(
        new RegExp(`${name}\\s*:\\s*${value.replace("#", "#?")}\\s*;`, "i"),
      );
    }
  });

  it("retires the legacy neon-lime/cyan literals", () => {
    for (const legacy of ["#07090d", "#5ce1ff", "#c6ff3d"]) {
      expect(tokens.toLowerCase()).not.toContain(legacy);
      expect(shell.toLowerCase()).not.toContain(legacy);
    }
  });

  it("keeps legacy aliases but maps --warn to a caution tone, not success", () => {
    // Aliases still exist for existing consumers.
    expect(tokens).toMatch(/--canvas\s*:\s*var\(--navy\)/);
    expect(tokens).toMatch(/--signal\s*:\s*var\(--seafoam\)/);
    expect(tokens).toMatch(/--ink\s*:\s*var\(--text\)/);
    // --warn means caution: it must not resolve to sage/success.
    expect(tokens).toMatch(/--warn\s*:\s*var\(--caution-text\)/);
    expect(tokens).not.toMatch(/--warn\s*:\s*var\(--sage\)/);
    expect(tokens).not.toMatch(/--warn\s*:\s*var\(--seafoam\)/);
  });

  it("bundles Manrope + IBM Plex Mono locally with no remote source", () => {
    expect(fonts).toMatch(/font-family:\s*"Manrope"/);
    expect(fonts).toMatch(/font-family:\s*"IBM Plex Mono"/);
    expect(fonts).not.toMatch(/https?:\/\//);
    expect(fonts).toMatch(/\.\.\/assets\/fonts\//);
  });

  it("styles the shell with the UI font, not a monospace wall", () => {
    expect(shell).toMatch(/font-family:\s*var\(--font-ui\)/);
    // Monospace is allowed only through the token, for technical labels.
    expect(shell).toMatch(/var\(--font-mono\)/);
    expect(shell).not.toMatch(/font-family:\s*ui-monospace/);
  });

  it("declares intentional motion duration and easing tokens", () => {
    expect(tokens).toMatch(/--motion-duration-fast\s*:\s*120ms/);
    expect(tokens).toMatch(/--motion-duration-enter\s*:\s*180ms/);
    expect(tokens).toMatch(
      /--motion-ease-standard\s*:\s*cubic-bezier\(0\.2,\s*0,\s*0,\s*1\)/,
    );
  });

  it("declares the Operate type, spacing, control and radius scales", () => {
    for (const [name, value] of OPERATE_SCALE) {
      expect(declared(tokens, name), name).toBe(value);
    }
  });

  it("sets no type size below 12px", () => {
    const sizes = [...tokens.matchAll(/--font-size-[\w-]+\s*:\s*(\d+(?:\.\d+)?)px/g)];
    expect(sizes.length).toBeGreaterThanOrEqual(6);
    for (const [, px] of sizes) expect(Number(px)).toBeGreaterThanOrEqual(12);
  });

  it("keeps the existing spacing and radius names as aliases onto the scale", () => {
    expect(declared(tokens, "--space-tight")).toBe("var(--space-2)");
    expect(declared(tokens, "--space-stack")).toBe("var(--space-3)");
    expect(declared(tokens, "--space-section")).toBe("var(--space-4)");
    expect(declared(tokens, "--radius-control")).toBe("var(--radius-field)");
  });

  it("ships the same scale under signal-night", () => {
    for (const [name, value] of OPERATE_SCALE) {
      const override = declared(night, name);
      if (override !== undefined) expect(override, name).toBe(value);
    }
  });
});
