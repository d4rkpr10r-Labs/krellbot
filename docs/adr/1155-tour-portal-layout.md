# 1155 · Reserve setup tour space only for the tour's own portal

## Context and options

The workstation portals the setup tour straight into `<body>`. From
1200 px wide, one rule in `WorkspaceSetupTour.signal.css` narrows the
page so the floating card never covers it. The rule began with
`body:has(.kbot-setup-tour)`, which matches a tour element at any depth.
Two things follow. A tour-classed element inside a view, which is not
the tour, also takes 384 px from the page. And because the match can
change whenever any node in the page is added or removed, a browser may
have to re-check styles from `<body>` down on each such change. The
Research bar explorer adds and removes rows and detail text on every
scroll and selection, with the tour open or closed.

Options considered: keep the descendant match; add a "tour open" class
to the shell and keep it in step with the tour's state; or match only a
direct child of `<body>`.

## Decision

Match only the portal: `body:has(> .kbot-setup-tour)`. It needs no
second flag to keep in step with the setup flow. While the portal is
open the wide layout still reserves 384 px, except while Krell is
docked. Narrow screens keep the bottom sheet.

## Consequences and reversal

`frontend/e2e/tour-portal-layout.spec.ts` checks each case in Chromium:
no tour, a tour-classed node inside a view, the open portal, Krell
docked, a 390 px screen and the closed portal. If the portal moves,
change this selector and that spec together. This decision makes no
speed claim. The 100,000-bar navigation p95 is still measured with
`bench.navigation` on named hardware. To reverse, restore the
descendant selector.
