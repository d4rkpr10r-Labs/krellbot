/**
 * Every CSS custom property a stylesheet reads is defined (M41.4).
 *
 * A `var(--name, fallback)` whose token is never defined silently renders
 * its fallback. Several fallbacks were light-theme values, which put
 * near-invisible text on the dark shell (Studio's "When each tends to
 * struggle" titles measured 1.25:1). This fails when a `var(--name)` in
 * `frontend/src/**\/*.css` names a token that `tokens.css` and
 * `signal-night.css` never define. A component-local variable that the
 * same stylesheet declares (`--settings-cols: …`) counts as defined.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const stylesDir = dirname(fileURLToPath(import.meta.url));
const srcDir = join(stylesDir, "..");

function cssFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      out.push(...cssFiles(path));
    } else if (name.endsWith(".css")) {
      out.push(path);
    }
  }
  return out;
}

/** Drop comments but keep their line breaks, so line numbers still match. */
function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, (comment) => comment.replace(/[^\n]/g, ""));
}

function declared(css: string): Set<string> {
  return new Set(Array.from(stripComments(css).matchAll(/(--[\w-]+)\s*:/g), (m) => m[1]));
}

const TOKENS = new Set([
  ...declared(readFileSync(join(stylesDir, "tokens.css"), "utf8")),
  ...declared(readFileSync(join(stylesDir, "signal-night.css"), "utf8")),
]);

describe("CSS custom properties", () => {
  it("reads only tokens that tokens.css or signal-night.css define, or that its own stylesheet declares", () => {
    const undefinedUses: string[] = [];
    for (const file of cssFiles(srcDir)) {
      const css = readFileSync(file, "utf8");
      const local = declared(css);
      const lines = stripComments(css).split("\n");
      lines.forEach((line, index) => {
        for (const match of line.matchAll(/var\(\s*(--[\w-]+)/g)) {
          const name = match[1];
          if (!TOKENS.has(name) && !local.has(name)) {
            undefinedUses.push(`${relative(srcDir, file)}:${index + 1} ${name}`);
          }
        }
      });
    }
    expect(undefinedUses).toEqual([]);
  });

  it("would catch a token nobody defines", () => {
    const css = ".x { color: var(--kbot-ink, #1a2229); }";
    const names = Array.from(css.matchAll(/var\(\s*(--[\w-]+)/g), (m) => m[1]);
    expect(names.filter((name) => !TOKENS.has(name) && !declared(css).has(name))).toEqual([
      "--kbot-ink",
    ]);
  });
});
