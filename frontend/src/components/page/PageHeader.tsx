import type { JSX, ReactNode } from "react";
import "./PageHeader.signal.css";

export type PageHeaderProps = {
  /** The page title: the view's one h1. */
  title: ReactNode;
  /** One line under the title. Optional. */
  subtitle?: ReactNode;
  /** The page's actions, on the right of the title at desktop width. */
  actions?: ReactNode;
  /** A status chip beside the title, such as Preview. */
  titleAside?: ReactNode;
  /** Lines under the subtitle that belong to the head, such as a read age. */
  children?: ReactNode;
  /** The h1's id, for a region labelled by the page title. */
  titleId?: string;
  /** Extra classes on the h1 (Home's title adds `app-home__title`). */
  titleClassName?: string;
  /** Extra classes on the subtitle. */
  subtitleClassName?: string;
  subtitleTestId?: string;
  /** `div` where the header already sits inside a header element. */
  as?: "header" | "div";
};

function classes(...names: Array<string | undefined>): string {
  return names.filter(Boolean).join(" ");
}

/**
 * The one page header (docs/design-system.md, "Amendment 2026-11-30":
 * Type, Gradient text and Width; KRELL-SIGNAL-20261010). Every view opens with it:
 * the title as the page's only h1, an optional one-line subtitle, and the
 * page's actions on the right. It sits on the page and paints no panel.
 *
 * It keeps the shell's page-head class names (`kbot-shell__pagehead`,
 * `kbot-shell__heading`, `kbot-shell__pagesub`), which views' own CSS
 * and tests already use.
 */
export function PageHeader({
  title,
  subtitle,
  actions,
  titleAside,
  children,
  titleId,
  titleClassName,
  subtitleClassName,
  subtitleTestId,
  as: Root = "header",
}: PageHeaderProps): JSX.Element {
  const heading = (
    <h1 className={classes("kbot-shell__heading", titleClassName)} id={titleId}>
      {title}
    </h1>
  );
  return (
    <Root className="kbot-shell__pagehead">
      <div className="kbot-shell__pagehead-copy">
        {titleAside ? (
          <div className="kbot-shell__heading-row">
            {heading}
            {titleAside}
          </div>
        ) : (
          heading
        )}
        {subtitle ? (
          <p
            className={classes("kbot-shell__pagesub", subtitleClassName)}
            data-testid={subtitleTestId}
          >
            {subtitle}
          </p>
        ) : null}
        {children}
      </div>
      {actions ? <div className="kbot-shell__pagehead-actions">{actions}</div> : null}
    </Root>
  );
}
