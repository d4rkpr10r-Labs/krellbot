# 0411 · Bring contract discovery into the first viewport

**Context**  Markets opened with Prediction paper runs, Wallet research, Discovery feed, Watchlist and both forecast panels above the contract browser. In a fresh home the search box sat below the first screen at both 390 × 844 and 1440 × 900, and an open contract or an invalid link appeared below the same panels. An open panel or a saved list makes the page longer still.

**Options**  Hide the other tools behind a new tab, load the watchlist on arrival, add single-key shortcuts, or keep the tools mounted and offer buttons that move focus to them.

**Decision**  After the page header and its Provider select, show a row of jump buttons, then the search, the open contract or the invalid-link message, then the panels in their previous order. The buttons are Paper runs, Wallets, Feed and Watchlist, in page order, styled as the shared secondary pill and laid out two by two on a phone. Each one does what Operations' alerts button does: it moves focus with `preventScroll` and then scrolls the target to the top of the view. The shell's scroll margin keeps the target clear of the sticky header, and its focus ring shows only when focus is visible. Focus lands on the panel or the heading that panel already focuses, never on one of its commands, so a held Enter presses nothing. The watchlist has no such target, so it takes focus for the jump only and gives it up on blur; a later click on its text leaves focus on the page body, where the other panels' focus rules expect it. A jump opens no panel, sends no read, leaves the search and filters alone and does not change the URL. No key is bound, so nothing fires while typing or competes with the browser, a screen reader or Ctrl+K.

**Consequences**  Search and local tool state survive a jump. Opening a tool or reading its data stays a separate choice. The page can still be long when several tools are open. Historical trades and candles and Cross-venue research keep their places at the end and have no jump.

**Reversal**  Remove the jump row and move the panels back above the contract browser. Browser history, stored watches and every request are unchanged.
