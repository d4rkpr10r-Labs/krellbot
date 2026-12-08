/**
 * The status step's "Live trading unavailable" chip is a neutral chip: muted
 * text on a hairline `--line` border, never the selection colour (seafoam)
 * or the primary action's teal. Its "running" dot follows the text colour.
 * Neither the wizard's own stylesheet nor the signal-night theme paints it
 * in the selection colour.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const here = dirname(fileURLToPath(import.meta.url));

function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

const wizardCss = stripComments(
  readFileSync(join(here, "FirstRunWizard.signal.css"), "utf8"),
);
const themeCss = stripComments(
  readFileSync(join(here, "../../styles/signal-night.css"), "utf8"),
);

/** Every declaration block whose selector names the chip. */
function chipBlocks(css: string): string[] {
  const blocks: string[] = [];
  const rule = /([^{}]+)\{([^{}]*)\}/g;
  for (let match = rule.exec(css); match !== null; match = rule.exec(css)) {
    if (match[1]!.includes("kbot-first-run-wizard__chip")) {
      blocks.push(match[2]!);
    }
  }
  return blocks;
}

const SELECTION_OR_PRIMARY = /--seafoam|--sage|--accent|--action-primary|--focus-ring/;

describe("the wizard's live-trading chip", () => {
  it("uses muted text on a --line border", () => {
    const blocks = chipBlocks(wizardCss);
    expect(blocks.length).toBeGreaterThan(0);
    const base = blocks[0]!;
    expect(base).toMatch(/(^|;)\s*color:\s*var\(--muted\b/);
    expect(base).toMatch(/border:[^;]*var\(--line\b/);
  });

  it("never paints the chip or its dot in the selection or primary colour", () => {
    for (const block of [...chipBlocks(wizardCss), ...chipBlocks(themeCss)]) {
      expect(block).not.toMatch(SELECTION_OR_PRIMARY);
    }
  });
});
