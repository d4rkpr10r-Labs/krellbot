# 1011 · Forward paper accounts for execution plans

**Context.** A one-shot replay cannot show a grid position that carries on from bar to bar. A
shared spot wallet cannot keep each level's lots, stops and reserved cash apart from other
strategies' holdings.

**Options.** Fold the holdings into a shared paper wallet, run a throwaway replay on every
bar, or keep one separate account per plan revision and replay the existing deterministic
grid engine over its committed bars.

**Decision.** A validated grid revision can open one local forward paper account. It starts
flat on 2 to 2,048 recent closed bars, and none of them buys. Each step sends exactly the next
closed bar and the receipt of the last step. The step replays the account from its first bar
with no lock held and must reproduce every earlier fill. It prepares two candidates: one in
which the new bar may buy, and one in which it may only sell. Under the entry-freeze lock it
checks the receipt again and picks the buying candidate only if the freeze generation is
unchanged, the bar is still the latest closed bar, and every paper loss limit stays clear
with that bar's sales counted. Otherwise it keeps the selling candidate. A close request stops
buying, and each holding sells from the first bar that opens after the request.

The account is one file, `run/forward-v1/<revision_id>.json`. Its first line is a small head:
the account's pool for paper risk, the size and SHA-256 of the second line, and its own digest,
which is the receipt. The second line holds the plan, the bars, the bars that could not buy,
the close time, the start time, the freeze generation and the digest of the fills. A step
writes its candidates beside the account first and renames one into place under the lock. A
file that fails any check is never repaired or reset: commands refuse it and paper risk
reports it as unknown.

**Consequences.** Paper risk lists each account as its own pool, read from the head alone,
including a loss realized before a close. Each account is valued at its own last closed bar
under the same age rule as the shared marks. Its bars never enter the shared marks, and its
gains never offset another pool's loss. A home with no account reads exactly as before. An
unreadable account makes every loss limit unknown, so while a limit is set it freezes new
entries until the file is fixed or removed and the freeze is released. The account has no
delete action yet.

The engine refuses more than 100,000 bars, 1,000,000 book rows or 100,000 fills. Within 1% of
any of these an account closes itself, and past them it refuses new bars. An account that
cannot advance keeps its holding, valued until its last bar goes stale. Every step replays the
whole account: on a shared four-core machine, about 0.3 seconds at 3,000 bars and up to 12
seconds at the largest book history, roughly twice that when the new bar buys. The lock is
held for about 10 milliseconds. A build that replays the old bars differently is
refused rather than trusted. Digests catch damage and stale requests, not deliberate local
edits. Steps happen only when the user sends a bar: there is no timer, venue, key or order.

**Reversal.** Refuse new starts. Keep accepting bars until every account is flat, keep the
files for paper risk and history, then remove the route. The one-shot replay does not depend
on any of this.
