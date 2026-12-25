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
which the new bar only sells, and one in which it may also buy. Under the entry-freeze lock it
checks the receipt again and saves the selling candidate. Under the same lock it replaces it
with the buying candidate only if entries are allowed with that bar's sales counted: the
freeze generation is unchanged since a snapshot taken at or before the bar opened, entries
were not frozen at that snapshot, the bar is still the latest closed bar, every paper loss
limit is clear, and the bar closed within the price age of any limit in the account's
currency. A close request stops buying, and each holding sells from the first bar that opens
after the request.

A bar's buys rest from its open, so the generation the previous step saw is not enough: that
step can be saved almost a bar after the new bar opened, after a freeze came and went. The
account records a snapshot, the time and the generation (none while entries are frozen), when
it starts and at every step. A bar relies on the newest snapshot taken at or before its open,
and with none it only sells. Bars only move forward, so the account keeps that snapshot for the
next bar and every later one, drops repeats, and never records a snapshot before an earlier one
when the clock is set back. A user who sends every bar a minute late still buys: each bar
relies on the step sent a minute after the previous bar opened. After a release, buying
resumes from the first bar that opens after the next step. The rule trusts the computer's
clock, and a clock running behind weakens it by as much. No change to the freeze itself was
needed.

The account is one file, `run/forward-v1/<revision_id>.json`. Its first line is a small head:
the account's pool for paper risk, the size and SHA-256 of the second line, and its own digest,
which is the receipt. The second line holds the plan, the bars, the bars that could not buy,
the close time, the freeze snapshots and the digest of the fills. A step writes its candidates
beside the account first and renames them into place under the lock. Commands check the whole
file and refuse one that fails any check. Paper risk reads the head alone and checks it
against the file's size: an unreadable head reads as unknown, while damage behind an intact
head shows only when a command refuses the file, and until then paper risk shows the pool the
head records. Nothing is ever repaired or reset.

**Consequences.** Paper risk lists each account as its own pool, read from the head alone,
including a loss realized before a close. Each account is valued at its own last closed bar
under the same age rule as the shared marks. Its bars never enter the shared marks, and its
gains never offset another pool's loss. A home with no account reads exactly as before. An
unreadable head makes every loss limit unknown, so while a limit is set it freezes new entries
until the file is fixed or removed and the freeze is released. The account has no delete
action yet. The guide says how to retire one by hand and what that loses.

Because an account is valued only at its last bar, a holding account with a loss limit in its
currency goes stale once that bar is older than the limit's price age, 300 seconds by default
against a shortest bar of one hour. The next loss check then freezes every entry, live ones
included, until the next bar and a release. A price age longer than one bar plus the user's
delay avoids this, but it lets every other paper price count as current for as long.

The loss check after a saved step runs once the lock is released, as the paper engine's own
check after a tick does. Every entry's admission checks the limits again under the lock, so a
crash or a failure in that check only delays the freeze: it never admits an entry, and the
step stays saved and answered. A step that buys can still breach a limit, and the check after
it then freezes entries.

The engine refuses more than 100,000 bars, 1,000,000 book rows or 100,000 fills. Within 1% of
any of these an account closes itself, and past them it refuses new bars. An account that
cannot advance keeps its holding, valued until its last bar goes stale. Every step replays the
whole account: on a shared four-core machine, about 0.3 seconds at 3,000 bars and up to 12
seconds at the largest book history, roughly twice that when the new bar buys. The lock was
held for 2 to 8 milliseconds in these runs, with a loss limit set and no other paper activity.
That includes the one paper risk projection a step that may buy runs under the lock, which
takes longer as the paper journal grows. The check after the step runs one more under its own
hold. A build that replays the old bars differently is refused rather than trusted. Digests
catch damage and stale requests, not deliberate local edits. Steps happen only when the user
sends a bar: there is no timer, venue, key or order.

**Reversal.** Refuse new starts. Keep accepting bars until every account is flat, keep the
files for paper risk and history, then remove the route. The one-shot replay does not depend
on any of this.
