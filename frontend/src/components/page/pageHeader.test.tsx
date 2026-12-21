/**
 * One page header for every view (docs/design-system.md, "Amendment
 * 2026-11-30": Type, Gradient text and Width).
 *
 * PageHeader is the only place a view's h1 comes from: the title at
 * `--font-size-2xl` in `--text`, an optional one-line subtitle under it and
 * the page's actions on the right. It sits on the page and paints no panel.
 * Gradient text belongs to Home's title alone (and the first-run wizard).
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { PageHeader } from "./PageHeader";

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = join(here, "..", "..");

afterEach(() => {
  cleanup();
});

/** Drop comments so a rule's prose cannot satisfy or fail a match. */
function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

/** The declarations of every rule whose selector list is exactly `selector`. */
function declarationsOf(css: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const rules = [...stripComments(css).matchAll(new RegExp(`(?:^|})\\s*${escaped}\\s*\\{([^}]*)\\}`, "g"))];
  return rules.map((rule) => rule[1]).join(";");
}

function sourceFiles(dir: string, extension: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourceFiles(path, extension);
    return path.endsWith(extension) ? [path] : [];
  });
}

/** Every rule in `css` (inside at-rules too), as its selector list and its declarations. */
function rulesOf(css: string): Array<{ selectors: string; declarations: string }> {
  return [...stripComments(css).matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((rule) => ({
    selectors: rule[1].replace(/\s+/g, " ").trim(),
    declarations: rule[2],
  }));
}

/** The repo-relative path, with forward slashes on every platform. */
function srcPath(file: string): string {
  return relative(srcDir, file).split("\\").join("/");
}

describe("PageHeader", () => {
  it("renders the title as the page's one h1, first in the header", () => {
    render(<PageHeader title="Strategies" subtitle="Start with a crypto strategy." />);
    const header = screen.getByRole("heading", { level: 1, name: "Strategies" }).closest(
      ".kbot-shell__pagehead",
    ) as HTMLElement;
    expect(header).not.toBeNull();
    expect(header.querySelectorAll("h1")).toHaveLength(1);
    expect(header.querySelector("h1, h2, h3, h4, h5, h6")?.textContent).toBe("Strategies");
  });

  it("shows the subtitle under the title, and leaves no empty line without one", () => {
    const { rerender } = render(
      <PageHeader title="Packs" subtitle="Add ready-made strategies to your library." />,
    );
    const subtitle = screen.getByText("Add ready-made strategies to your library.");
    expect(subtitle.tagName).toBe("P");
    expect(subtitle.classList.contains("kbot-shell__pagesub")).toBe(true);

    rerender(<PageHeader title="Packs" />);
    expect(document.querySelector(".kbot-shell__pagesub")).toBeNull();
    expect(document.querySelectorAll(".kbot-shell__pagehead p")).toHaveLength(0);
  });

  it("puts page actions in their own slot after the title, and no slot without them", () => {
    const { rerender } = render(
      <PageHeader
        title="Operations"
        actions={
          <button type="button" data-testid="ops-refresh">
            Refresh
          </button>
        }
      />,
    );
    const actions = document.querySelector(".kbot-shell__pagehead-actions") as HTMLElement;
    expect(actions).not.toBeNull();
    expect(within(actions).getByRole("button", { name: "Refresh" })).toBe(
      screen.getByTestId("ops-refresh"),
    );
    const copy = document.querySelector(".kbot-shell__pagehead-copy") as HTMLElement;
    expect(copy.compareDocumentPosition(actions) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    rerender(<PageHeader title="Operations" />);
    expect(document.querySelector(".kbot-shell__pagehead-actions")).toBeNull();
  });

  it("keeps the title's id, a chip beside it, extra lines and its own classes", () => {
    render(
      <PageHeader
        as="div"
        title="Krell"
        titleId="krell-title"
        titleClassName="app-home__title"
        titleAside={<span data-testid="preview-chip">Preview</span>}
        subtitle="Ask about a crypto strategy."
        subtitleClassName="kbot-ops__pagesub"
        subtitleTestId="run-page-subtitle"
      >
        <p data-testid="ops-last-read-age">Last read: just now</p>
      </PageHeader>,
    );
    const title = screen.getByRole("heading", { level: 1, name: "Krell" });
    const root = title.closest(".kbot-shell__pagehead") as HTMLElement;
    expect(root.tagName).toBe("DIV");
    expect(title.id).toBe("krell-title");
    expect(title.classList.contains("kbot-shell__heading")).toBe(true);
    expect(title.classList.contains("app-home__title")).toBe(true);
    expect(title.parentElement?.contains(screen.getByTestId("preview-chip"))).toBe(true);
    const subtitle = screen.getByTestId("run-page-subtitle");
    expect(subtitle.classList.contains("kbot-shell__pagesub")).toBe(true);
    expect(subtitle.classList.contains("kbot-ops__pagesub")).toBe(true);
    expect(
      subtitle.compareDocumentPosition(screen.getByTestId("ops-last-read-age")) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("renders a header element by default", () => {
    render(<PageHeader title="Research" />);
    expect(screen.getByRole("heading", { level: 1 }).closest(".kbot-shell__pagehead")?.tagName).toBe(
      "HEADER",
    );
  });
});

describe("PageHeader's look", () => {
  const css = readFileSync(join(here, "PageHeader.signal.css"), "utf8");

  it("sits on the page with no panel surface: no fill, border or radius", () => {
    const head = declarationsOf(css, ".kbot-shell__pagehead");
    expect(head).not.toBe("");
    expect(head).toMatch(/background:\s*none/);
    expect(head).toMatch(/border:\s*0/);
    expect(head).toMatch(/border-radius:\s*0/);
    expect(head).toMatch(/padding:\s*0/);
    expect(head).not.toMatch(/background-(?:color|image):/);
  });

  it("gets no panel back from any stylesheet or media query: no fill, border, shadow or padding", () => {
    // The shell and the theme painted the old header as a gradient grid
    // panel; no rule anywhere may paint the header itself again.
    const stylesheets = sourceFiles(srcDir, ".css");
    expect(stylesheets.map(srcPath)).toEqual(
      expect.arrayContaining([
        "components/page/PageHeader.signal.css",
        "styles/shell.css",
        "styles/signal-night.css",
      ]),
    );
    const panelPaint: string[] = [];
    for (const file of stylesheets) {
      for (const rule of rulesOf(readFileSync(file, "utf8"))) {
        if (!/\.kbot-shell__pagehead(?![\w-])/.test(rule.selectors)) continue;
        for (const declaration of rule.declarations.split(";")) {
          const [property = "", value = ""] = declaration.split(":").map((part) => part.trim());
          if (!/^(?:background|border|box-shadow|padding|outline)(?:-|$)/.test(property)) continue;
          if (/^(?:none|0|0px|transparent)$/.test(value)) continue;
          panelPaint.push(`${srcPath(file)}: ${rule.selectors} { ${property}: ${value} }`);
        }
      }
    }
    expect(panelPaint).toEqual([]);
  });

  it("sets the title at --font-size-2xl in --text, never as gradient text", () => {
    const title = declarationsOf(css, ".kbot-shell__heading");
    expect(title).toMatch(/font-size:\s*var\(--font-size-2xl\)/);
    expect(title).toMatch(/color:\s*var\(--text\)/);
    expect(title).toMatch(/font-weight:\s*var\(--font-weight-title\)/);
    expect(stripComments(css)).not.toMatch(/background-clip|text-fill-color/);
  });

  it("keeps the subtitle on the body scale in muted text", () => {
    const subtitle = declarationsOf(css, ".kbot-shell__pagesub");
    expect(subtitle).toMatch(/font-size:\s*var\(--font-size-md\)/);
    expect(subtitle).toMatch(/color:\s*var\(--muted\)/);
  });
});

describe("every view's page header", () => {
  const tsx = sourceFiles(srcDir, ".tsx").filter((file) => !/\.test\.tsx$/.test(file));

  it("comes from PageHeader: no view writes an h1 of its own", () => {
    // The first-run wizard is a full-screen dialog of its own, not a view.
    const own = new Set(["components/page/PageHeader.tsx", "features/onboarding/FirstRunWizard.tsx"]);
    const writers = tsx
      .filter((file) => /<h1[\s>]/.test(readFileSync(file, "utf8")))
      .map((file) => relative(srcDir, file).split("\\").join("/"))
      .filter((file) => !own.has(file));
    expect(writers).toEqual([]);
  });

  it("never paints a page title with gradient text, except Home's title", () => {
    // Each selector of a gradient-text rule is Home's title exactly, or sits
    // inside the first-run wizard. A selector list that adds any other title
    // (`:is(.app-home__title, .kbot-settings h1)`, say) fails.
    const homeTitle = /^(?:\[data-theme="signal-night"\] )?\.app-home__title$/;
    const wizard = /^\.kbot-first-run-wizard(?![\w-])/;
    const gradientSelectors = sourceFiles(srcDir, ".css").flatMap((file) =>
      rulesOf(readFileSync(file, "utf8"))
        .filter((rule) => /background-clip:\s*text/.test(rule.declarations))
        .flatMap((rule) => rule.selectors.split(",").map((selector) => selector.trim()))
        .map((selector) => ({ file: srcPath(file), selector })),
    );
    expect(gradientSelectors).toContainEqual({
      file: "styles/signal-night.css",
      selector: '[data-theme="signal-night"] .app-home__title',
    });
    const others = gradientSelectors.filter(
      ({ selector }) => !homeTitle.test(selector) && !wizard.test(selector),
    );
    expect(others).toEqual([]);
  });
});
