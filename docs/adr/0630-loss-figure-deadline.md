# 0630 · Withdraw a shown paper loss when its prices age out

**Context** The paper loss gate reads an observation past the age limit as stale and gives no figure. The dashboard kept showing the last loss and its status until the next read, which came only from a refresh, a run command or navigation. Positions in the same dashboard already expire by their remaining lifetime (ADR 0606).

**Options** Poll the status route, send each figure's expiry as a clock time, or send each currency's time left from the server's reading. Polling withdraws nothing between reads. A clock time compares the server's clock with the page's. A time left needs only a start point on the page.

**Decision** The status read gives each currency's time left, taken from the pass that values its marks: its oldest open mark's, null without an open holding, zero once none is left. The page starts counting when it sends the request, so the time the request takes never extends a figure. It counts by the page's clock or, when that has moved further, by the wall clock. The page's clock cannot be set back but can stop while the computer sleeps. The wall clock runs on through sleep but can be set back. Each currency's row checks at its deadline, at least every second, and when the page returns. An answer to an earlier request never replaces a later one.

**Consequences** A figure can disappear early by up to the request's duration, and early after the wall clock moves forward. The gate's decision, order, locks and reads stay as they were. Withdrawing writes nothing and never engages or releases the freeze. A report without the field shows its figures without a deadline, as before.

**Reversal** Clients may ignore the field. Without it the dashboard shows the last reading until the next read.
