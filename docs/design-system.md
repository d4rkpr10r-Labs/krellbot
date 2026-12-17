# Krellbot design system — Signal

**Contract: `KRELL-SIGNAL-20261010` (owner-approved).** This is the portable
design contract for all Krellbot product UI work in this repository. It
supersedes the old neon-lime/cyan token rules. Every new or newly scoped UI
task must name `KRELL-SIGNAL-20261010` and follow this document.

## Where the tokens live

`frontend/src/styles/tokens.css` is the single source of the approved palette.
The HTML entry point applies `signal-night` (`frontend/src/styles/signal-night.css`)
to the workstation and the first-run wizard, and it overrides most of the
palette. The table shows what ships, with the `tokens.css` base beside it.

| Token | Ships (`signal-night`) | Base (`tokens.css`) | Use |
| --- | --- | --- | --- |
| `--navy` | `#05070A` | `#0E1C29` | page canvas |
| `--surface` | `#10171D` | `#14222E` | resting panels |
| `--panel` | `#1B2A32` | `#18354A` | raised/emphasis panels, controls |
| `--line` | `#36474E` | `#22465D` | restrained borders and dividers |
| `--text` | `#E6EDF0` | `#E9F0F5` | primary text |
| `--muted` | `#AFBEC6` | `#ABC4D8` | secondary text |
| `--seafoam` | `#5EEAD4` (aqua) | `#A8D8D1` | selection, focus ring, links, "on" state |
| `--sage` | `#2DD4BF` (teal) | `#B3DDA8` | the one primary action's fill, nothing else |
| `--coral` | `#CC9689` | `#CC9689` | caution/attention base — never success |
| `--action-primary-text` | `#04110F` | `#172A1D` | label on the primary fill |
| `--ambient-violet` | `#8B5CF6` | — | depth in the page field and page heading |
| `--ambient-lilac` | `#C4B5FD` | — | depth in the page field and page heading |
| `--radius-panel` | `14px` | `14px` | panels |

Semantic roles (`--accent`, `--focus-ring`, `--action-primary-bg`,
`--caution-*`, `--danger-*`, `--panel-bg-translucent`, `--font-ui`,
`--font-mono`, radii) are derived from those nine tokens; the layout width
`--page-column-max` sits beside them. Prefer semantic roles in component CSS.

### Compatibility aliases

`--canvas`, `--signal`, `--warn`, `--ink` still exist for older consumers:

- `--canvas` → `--navy`, `--ink` → `--text`, `--signal` → `--seafoam`.
- `--warn` means **caution** in its consumers (operations refusals, critical
  alert rows). It maps to `--caution-text`, deliberately **not** to
  `--sage`. Never recolor a caution/error consumer green.

## Website and workstation theme

The HTML entry point selects `signal-night` for the workstation and its
first-run wizard. The palette in `frontend/src/styles/signal-night.css` maps the
website's near-black surfaces, teal actions and aqua selection onto Signal's
existing roles. Violet marks depth in the page heading. Caution and danger
keep their existing semantic colors. The shared glass header, grid and short
entrance transitions run locally using CSS, including on the paper-only path.

## Typography

- **Manrope** (SIL OFL 1.1) is the primary UI/body/heading font.
- **IBM Plex Mono** (SIL OFL 1.1) is for restrained technical/numeric labels
  (ids, revisions, timestamps, the command input). The UI is not a terminal
  wall of monospace.
- Both are bundled locally from `frontend/src/assets/fonts/` via
  `frontend/src/styles/fonts.css` (license notices ship beside the binaries).
  No CDN, no runtime font fetch, no CSP change.

## Color semantics

- **Sage** (`--sage`, teal in `signal-night`) is the affirmative primary
  action (the one "go" button per view).
- **Seafoam** supports selection, focus, links, and active navigation.
- **Caution** (coral-derived `--caution-*`) and **danger** (`--danger-*`)
  stay unmistakable and distinct from both. Live activation, refusal and
  kill-switch surfaces must never render as success-colored.

## Progressive disclosure

Owner-directed composition and disclosure rules (essential / primary /
contextual / advanced), the capability→destination map, and the shared
`DisclosureSection` pattern live in
`docs/design-guide-progressive-disclosure.md`. That guide extends this
Signal contract; it does not replace palette, typography, or shell rules
here.

## First-viewport density

Measurable first-viewport goals for Workspace home, Workstation, Operations,
and Packs (1440×900 and ~390×844), plus fixture/demo honesty rules, live in
`docs/ui-density.md`. That contract extends this Signal document; composition
passes must not invent Learn, live P&L, or fabricated market performance.

## Shell composition

The local application shell is **compact, horizontal and product-led**
(`frontend/src/shell/WorkstationShell.tsx` + `frontend/src/styles/shell.css`):

1. Sticky brand bar: the supplied outlined wordmark, inline view navigation
   (active tab underlined in seafoam), a persistent Prediction markets
   shortcut, status context (mode + truthful availability), Jobs, Ask Krell
   and the command palette. The market shortcut stays visible on phones
   while the primary tabs scroll. More also lists Markets for existing users.
2. Workspace home (`AppHome`) is one hero panel, plus the starter chooser
   when it is open. Crypto strategies and Prediction markets share the
   hero, divided by a hairline in a centred column (`--page-column-max`) that Settings
   shares, for orientation only — never fabricated portfolio equity or
   sample bots. With the chooser closed, the hero sits at the optical
   centre of the height under the brand bar (a little above the middle),
   never pinned to the top over an empty viewport; the chooser stacks
   from the top.
3. Real content panels below: readable `--panel-bg-translucent` panels with
   `--line` borders and a consistent radius. Paper workstation may use a
   main + aside split so the inspector sits as a rail, not a marketing
   sidebar of invented health metrics.

### Surfaces

A surface is an element that paints its own background, a visible border
and a radius.

- Any section has at most two surface levels: the page and one panel.
- Inside a panel, group with spacing, headings and hairline `--line`
  dividers, never with another bordered and backgrounded box. Callouts
  inside a panel use a coloured rule on the left, not a box.
- Status chips and pills are not surfaces. Controls (buttons, fields,
  read-only code fields) keep their own chrome inside the panel.
- The page gradient runs the full viewport behind content. It is the
  shell's fixed `::before` layer under all content, not a
  `background-attachment: fixed` background, so scrolling stays on the
  compositor and iOS shows the same field. The shell root is at least one
  viewport tall.
- Panels may be translucent over the gradient. They must not be opaque
  matte slabs that cut it off. A view's own wrapper is page, not panel.
- Sibling panels share one surface. No panel gets a background its
  siblings lack.

`frontend/e2e/flat-surfaces.spec.ts` pins this for Workspace home and every
Settings section at 1440×900 and 390×844, along with the home hero's
balance and, on the phone, ≥44px controls on home.

Rules:

- **No big mascot marketing hero in the cockpit.** Krell character artwork is
  for onboarding, help and purposeful empty states — never covering controls
  or data.
- Panels stay operational: explicit empty/loading/unavailable/error states
  bound to real data. Never invent balances, positions, returns, latency,
  health or license status.
- Dense tables and canvases scroll internally instead of widening the page.
- Narrow layouts (≤640px) keep all controls reachable with ≥44px targets.

## Controls

The 2026-11-30 amendment below sets the target for buttons. M41.6 moves the
shared button rule onto it. Until then, buttons ship as follows:

- Buttons: `--panel`-tinted background, `--line` border, 7px radius, ≥34px
  height (≥44px on touch). `aria-pressed`/active states use seafoam.
- Inputs/selects/textareas: `--navy` field on `--surface` panel, `--line`
  border, same radius. Textareas (rule JSON) use the mono font.
- Focus: 2px seafoam `--focus-ring` outline with 2px offset, everywhere,
  keyboard-visible only.

## Amendment 2026-11-30: the app matches the site

M41 owner decision 1 ("match the site") amends `KRELL-SIGNAL-20261010`.
krellbot.dev measures body 16px, a lede of about 19.5px, and pill buttons
48–49px tall with 15.2px/740 labels. The app adopts a calmer Operate version
of that scale. The tokens live in `frontend/src/styles/tokens.css`, and
`frontend/src/styles/signal-theme.test.ts` pins them. M41.5 added the
tokens. The tasks after it move feature CSS onto them.

### Type

| Token | Size | Use |
| --- | --- | --- |
| `--font-size-xs` | 12px | meta and labels only, never body |
| `--font-size-sm` | 14px | secondary text, dense rows |
| `--font-size-md` | 16px | body |
| `--font-size-lg` | 20px | section titles, ledes |
| `--font-size-xl` | 28px | large titles |
| `--font-size-2xl` | 40px | page titles |

- The names avoid `--text-*`, which already names colours.
- Weights: `--font-weight-body` 400, `--font-weight-title` and
  `--font-weight-label` 600, `--font-weight-action` 700 (primary buttons).
- Nothing renders below 12px.

### Spacing

`--space-1` … `--space-8` are 4, 8, 12, 16, 24, 32, 48 and 64px. The
existing names stay as aliases: `--space-tight` is `--space-2`,
`--space-stack` is `--space-3` and `--space-section` is `--space-4`.
`--space-page-x` keeps its shipped 22px, which is not a scale step.

### Controls

- The primary action is a filled pill (`--radius-pill`, 999px),
  `--control-height` (44px) tall, with a `--control-font-size` (15px)
  label at `--font-weight-action` (700). A view has one.
- Secondary actions are ghost pills of the same height.
- Compact pills, `--control-height-compact` (36px) tall, are allowed only
  inside tables and toolbars on Research, Studio, Operations and Deploy.
- Inputs, selects and textareas keep `--radius-field` (7px).
  `--radius-control` stays as its alias. Text-style actions are links.
- Panels use `--radius-panel` (14px).

### Colour

The teal fill (`--sage` in `signal-night`) marks the one primary action on a
screen. Tabs, links, chips and selection use teal for text, underline,
border or ring, never as a fill. This makes the one-go-button rule visible
without new hues.

### Gradient text

Gradient text appears only on the wizard and on Home's title, the way the
site uses it once in its hero. Other page titles use `--text`.

### Width

- Calm views (Home, Run, Strategies, Packs, Settings, Krell) share one
  content column, `--page-column-max`.
- Power views (Research, Studio, Operations, Deploy) may use the full width.
- Every view uses the same page header.
- From 1260px, the seven primary navigation buttons share spare space
  as horizontal padding. This keeps Search under the pointer as the
  bundled fonts and paper status arrive. Warnings and venue grants
  can still wrap. See [ADR 0628](adr/0628-header-font-swap.md).

## Motion

Intentional motion is sparse and shell-scoped. Durations and easing live in
`frontend/src/styles/tokens.css` and are consumed by
`frontend/src/styles/shell.css` plus primary journey surfaces. The M39.16
values were measured on krellbot.dev (`/site-refresh/home.css`, fetched
2026-11-28) and recorded there with their source: the site's easing is
`cubic-bezier(.2, .7, .2, 1)` (`--motion-ease-site`), its buttons ease
background and border over 250ms (`--motion-duration-site-color`) and
transform over 350ms (`--motion-duration-site-lift`). The site has no press
state, tab underline or view change, so those use the chosen durations
`--motion-duration-press` (100ms), `--motion-duration-tab` (250ms) and
`--motion-duration-view` (160ms). Earlier shell enters keep
`--motion-duration-fast`, `--motion-duration-enter` and
`--motion-ease-standard`.

1. **Command palette enter** — scrim fade + panel rise (`kbot-shell-fade-in`,
   `kbot-shell-palette-enter`).
2. **Jobs drawer enter** — scrim fade + panel slide from the trailing edge
   (`kbot-shell-jobs-enter`).
3. **Home orientation** — App Home hero fade-in on first paint
   (`kbot-shell-home-enter`).
4. **Buttons** — hover eases colour and border, and a filled primary also lifts 1px; a press scales
   the button to 0.97 and dims it (`filter: brightness(.92)`, fill kept), in `--motion-duration-press`.
5. **Active-tab underline** — one seafoam bar under the nav strip slides
   between tabs (`transform` only, no jump). On phone width, where the strip
   scrolls sideways, the tab keeps a static underline instead.
6. **View cross-fade** — the new view's root fades in
   (`kbot-shell-view-fade`, opacity only, at most 200ms).

Only `transform` and `opacity` animate, never layout. Every animation and
transition above is disabled under `prefers-reduced-motion: reduce`; the
press still dims the button, with no scale. Do not add looping chrome
motion, parallax, or decorative particle effects in the cockpit.

## Brand assets

Selected supplied vector assets live in `frontend/src/assets/brand/` with
hashes and provenance in `PROVENANCE.md` there. The mounted consumer is
`frontend/src/components/brand/` (`Wordmark`, `BrandMark`), which renders the
supplied vector paths unchanged. Do not regenerate, repaint, mirror, or
substitute the artwork; do not ship the whole reference library.

## Fonts licensing

Manrope and IBM Plex Mono are released under the SIL Open Font License 1.1;
the notices (`manrope-OFL.txt`, `ibmplexmono-OFL.txt`) are committed next to
the font binaries in `frontend/src/assets/fonts/`.
