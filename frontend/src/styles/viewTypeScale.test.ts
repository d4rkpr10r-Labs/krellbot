/**
 * Views take every font size from the type scale (M41 owner decision 1).
 *
 * `tokens.css` holds one type scale: `--font-size-xs` 12px for labels and
 * meta, `--font-size-sm` 14px for dense rows and secondary text,
 * `--font-size-md` 16px for body and notes, and `--font-size-lg`,
 * `--font-size-xl` and `--font-size-2xl` for titles. Nothing renders below
 * 12px. A raw `font-size: 11px` in a view's stylesheet bypasses that scale,
 * which is how the app reached 32 sizes and 233 declarations under 12px.
 *
 * This fails when a `font-size` (or a `font` shorthand) in a listed view's
 * CSS names a length of its own (px, rem, em, pt or %), a keyword size, or a
 * custom property outside the scale. Fluid titles may still `clamp()`
 * between two scale steps with a `vw` middle.
 *
 * Each view, calm or power, lists the stylesheets its screen renders.
 * Components that no view mounts are not listed.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const srcDir = join(dirname(fileURLToPath(import.meta.url)), "..");

/** Calm views: the shell chrome, the wizard, Home, Run, Strategies, Packs, Settings and Krell. */
const CALM_VIEWS: Record<string, ReadonlyArray<string>> = {
  "the shell chrome": [
    "styles/shell.css",
    "styles/signal-night.css",
    "shell/Navigation.signal.css",
    "shell/StatusStrip.signal.css",
    "shell/JobsDrawer.signal.css",
    "shell/CommandPalette.signal.css",
    "components/disclosure/DisclosureSection.signal.css",
    "features/onboarding/WorkspaceSetupTour.signal.css",
    "features/onboarding/FirstWinCelebrate.signal.css",
  ],
  "the wizard": [
    "features/onboarding/FirstRunWizard.signal.css",
    "features/onboarding/FirstRunSchedulerNote.signal.css",
    "features/ai-connect/aiConnect.css",
  ],
  Home: [
    "shell/AppHome.signal.css",
    "features/onboarding/PaperStarterChooser.signal.css",
    "features/strategies/StarterPicker.signal.css",
  ],
  "Run (Guided and Advanced)": [
    "features/run-guided/RunGuided.signal.css",
    "features/paper/StatusPanel.signal.css",
    "features/paper/StatusPanel.position.css",
    "features/paper/StatusPanel.sizePreview.css",
    "features/paper/FleetArmedList.signal.css",
    "features/paper/LastRunsPanel.signal.css",
    "features/paper/ForwardPaperLedgerPanel.signal.css",
    "features/paper/CapitalCommitmentsPanel.signal.css",
    "features/paper/ArmedRecordsList.signal.css",
    "features/paper/RehearsalPanel.signal.css",
    "features/paper/PaperPnlLedger.signal.css",
    "features/paper/PaperPnlPositionChart.signal.css",
    "features/paper/PaperStatusCsvExport.signal.css",
    "features/portfolio/PortfolioHistoryPanel.signal.css",
    "features/portfolio/AssetExposurePanel.signal.css",
    "features/diagnostics/DiagnosticReport.css",
    "features/operations/UnresolvedOrdersList.signal.css",
    "features/markets/MarketsView.css",
    "shell/WorkstationAlerts.signal.css",
    "shell/Inspector.signal.css",
  ],
  Strategies: [
    "features/strategies/Editor.signal.css",
    "features/strategies/Editor.saveKeyboard.signal.css",
    "features/strategies/OwnedStrategyForm.signal.css",
    "features/strategies/SavedStrategyLibrary.signal.css",
    "features/strategies/RevisionCompare.signal.css",
    "features/strategies/StrategyExplanation.signal.css",
    "features/strategies/StarterPicker.signal.css",
  ],
  Packs: [
    "features/packs/PacksView.signal.css",
    "features/packs/PackCatalogue.signal.css",
    "features/packs/CommunityIndex.signal.css",
    "features/packs/PackLibrary.signal.css",
    "features/packs/PackEvidencePanel.signal.css",
    "features/packs/PaidDisclosuresPanel.signal.css",
  ],
  Settings: [
    "features/settings/SettingsView.signal.css",
    "features/settings/EntitlementsCard.signal.css",
    "features/settings/UsageSection.css",
    "features/keys/KeysOnboardingPanel.signal.css",
    "features/onboarding/LiveWizardPanel.signal.css",
    "features/referral/ReferralDisclosurePanel.signal.css",
    "features/demo/DemoFixturePanel.signal.css",
    "features/packs/PaidDisclosuresPanel.signal.css",
    "features/diagnostics/DiagnosticReport.css",
    "features/ai-connect/aiConnect.css",
    "shell/AboutPanel.signal.css",
  ],
  Krell: ["features/krell/krell.css", "features/ai-connect/aiConnect.css"],
};

/**
 * Power views: Research, Studio, Operations and Deploy. Dense tables may use
 * 14px rows and 12px meta, but every size still comes from the scale.
 */
const POWER_VIEWS: Record<string, ReadonlyArray<string>> = {
  Research: [
    "features/research/ResearchView.signal.css",
    "features/research/ResearchView.batch.signal.css",
    "features/research/ResearchView.local-preview.signal.css",
    "features/research/ResearchView.portfolio.signal.css",
    "features/research/ResearchView.resultLabel.signal.css",
    "features/research/ResearchView.sweep.signal.css",
    "features/research/ResearchView.walkForward.signal.css",
    "components/disclosure/DisclosureSection.signal.css",
    "shell/PreviewChip.signal.css",
  ],
  Studio: [
    "features/studio/ModePackPicker.signal.css",
    "features/studio/GraphCanvas.signal.css",
    "features/studio/StudioNode.signal.css",
    "features/studio/StudioNodeInspector.signal.css",
    "shell/StudioGraphAuthoring.signal.css",
    "shell/PreviewChip.signal.css",
  ],
  Operations: [
    "features/operations/OperationsView.signal.css",
    "features/operations/AgentActivity.signal.css",
    "features/operations/DeploymentHistory.signal.css",
    "features/operations/HomeExportPanel.signal.css",
    "features/operations/HomeRestorePanel.signal.css",
    "features/operations/JournalBrowsePanel.signal.css",
    "features/operations/LiveAuthorizationPanel.signal.css",
    "features/operations/NotificationsPanel.signal.css",
    "features/operations/SchedulerPanel.signal.css",
    "features/operations/UnresolvedOrdersList.signal.css",
    "features/paper/StatusPanel.signal.css",
    "features/paper/StatusPanel.position.css",
    "features/paper/StatusPanel.sizePreview.css",
    "features/paper/ArmedRecordsList.signal.css",
    "features/paper/RehearsalPanel.signal.css",
    "features/paper/PaperPnlLedger.signal.css",
    "features/paper/PaperPnlPositionChart.signal.css",
    "features/paper/PaperStatusCsvExport.signal.css",
    "features/strategies/RevisionCompare.signal.css",
    "features/diagnostics/DiagnosticReport.css",
    "components/disclosure/DisclosureSection.signal.css",
    "components/format/NameDetails.signal.css",
    "release/LiveRiskDisclosure.signal.css",
  ],
  Deploy: [
    "features/deployments/LivePreflight.signal.css",
    "features/deployments/LiveGuardrails.signal.css",
    "features/deployments/LiveArmConfirm.signal.css",
    "features/deployments/DeployLiveSection.signal.css",
    "release/LiveRiskDisclosure.signal.css",
    "components/disclosure/DisclosureSection.signal.css",
  ],
};

/** Drop comments but keep their line breaks, so line numbers still match. */
function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, (comment) => comment.replace(/[^\n]/g, ""));
}

const SCALE_TOKEN = /var\(\s*--(?:font-size-(?:xs|sm|md|lg|xl|2xl)|control-font-size)\s*\)/g;
const OWN_LENGTH = /\d(?:\.\d+)?(?:px|r?em|pt|%)(?![\w-])/;
const KEYWORD_SIZE = /(?<![\w-])(?:xx?-small|smaller|small|medium|larger|large|xx?-large|xxx-large)(?![\w-])/;

/** Why a `font-size` or `font` value leaves the type scale, or null when it stays on it. */
function offScale(value: string): string | null {
  const rest = value.replace(SCALE_TOKEN, "");
  if (OWN_LENGTH.test(rest)) return "a raw length";
  if (/var\(/.test(rest)) return "a custom property outside the scale";
  if (KEYWORD_SIZE.test(rest)) return "a keyword size";
  return null;
}

/**
 * Every `font-size` and `font` declaration in a stylesheet that leaves the
 * scale, read across line breaks so a value on the next line still counts.
 */
function offScaleSizes(css: string, file: string): string[] {
  const text = stripComments(css);
  const found: string[] = [];
  for (const match of text.matchAll(/(?<![\w-])(font-size|font)\s*:\s*([^;}]+)/g)) {
    const value = match[2].replace(/\s+/g, " ").trim();
    const reason = offScale(value);
    if (reason !== null) {
      const line = text.slice(0, match.index).split("\n").length;
      found.push(`${file}:${line} ${match[1]}: ${value} (${reason})`);
    }
  }
  return found;
}

describe("calm views' type", () => {
  it.each(Object.entries(CALM_VIEWS))(
    "%s takes every font size from the type scale",
    (_view, files) => {
      const offenders = files.flatMap((file) =>
        offScaleSizes(readFileSync(join(srcDir, file), "utf8"), file),
      );
      expect(offenders).toEqual([]);
    },
  );

  it("would catch a raw size, a size of its own, a local size token and a value on its own line", () => {
    const css = [
      ".a { font-size: 11px; }",
      ".b { font-size: 0.85rem; }",
      ".c { font: 600 12px/1.4 var(--font-ui); }",
      ".d { font-size: var(--local-size); }",
      ".e { font-size: small; }",
      ".f { font-size: var(--font-size-sm); }",
      ".g { font-size: clamp(var(--font-size-xl), 2.6vw, var(--font-size-2xl)); }",
      ".h { font: inherit; }",
      ".i { --font-size-local: 11px; }",
      ".j {\n  font-size:\n    10.5px;\n}",
    ].join("\n");
    expect(offScaleSizes(css, "sample.css").map((line) => line.split(" ")[0])).toEqual([
      "sample.css:1",
      "sample.css:2",
      "sample.css:3",
      "sample.css:4",
      "sample.css:5",
      "sample.css:11",
    ]);
  });
});

describe("power views' type", () => {
  it.each(Object.entries(POWER_VIEWS))(
    "%s takes every font size from the type scale",
    (_view, files) => {
      const offenders = files.flatMap((file) =>
        offScaleSizes(readFileSync(join(srcDir, file), "utf8"), file),
      );
      expect(offenders).toEqual([]);
    },
  );
});
