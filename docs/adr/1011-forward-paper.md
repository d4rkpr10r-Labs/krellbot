# 1011 · Forward paper accounts for execution plans

**Context.** A one-shot replay cannot show a grid, basket or margin position that carries on
from bar to bar. A shared spot wallet cannot keep each level's lots, stops and reserved cash, or
a basket's one cash balance across its markets, apart from other strategies' holdings.

**Options.** Fold the holdings into a shared paper wallet, run a throwaway replay on every
bar, or keep one separate account per plan revision and replay the existing deterministic
grid, basket or margin engine over its committed bars.

**Decision.** A validated grid, basket or margin revision can open one local forward paper
account. It starts flat on 2 to 2,048 recent closed bars, and none of them buys. Each step sends
exactly the next closed bar and the receipt of the last step. The step replays the account from
its first bar with no lock held and must reproduce every earlier fill. It prepares two
candidates: one in which the new bar only sells, and one in which it may also buy. Under the
entry-freeze lock it checks the receipt again and saves the selling candidate. Under the same
lock it replaces it with the buying candidate only if entries are allowed with that bar's sales
counted: the freeze generation is unchanged since a snapshot taken at or before the bar opened,
entries were not frozen at that snapshot, the bar is still the latest closed bar, every paper
loss limit is clear, and the bar closed within the price age of any limit in the account's
currency. A close request stops buying, and each holding sells from the first bar that opens
after the request.

A basket account has one cash balance for all its markets, as the one-shot basket replay does.
Each step sends exactly the next bar of every market, at one time. Anything else, a missing,
extra or repeated market, two bars or bars at different times, changes nothing. The bars that
could not buy are part of the basket's recording (`frozen_ms`), so until a close sells, the
account's result is byte for byte the one-shot replay of its bars and those frozen bars under
`basket_next_open`, apart from `mode`, and the selling candidate needs its own replay. A close
sells every holding at the first open after the request: a holding that opens at or below its
stop sells as a stop, and every other as a manual exit. A bar whose amounts need more digits
than the exact ledger holds is refused as an observation. A basket that lint accepts but the
engine refuses whatever its bars, for markets, targets and account cap that do not fit
together, is refused as a plan when it starts.

A margin account replays the isolated margin engine ([ADR 1006](1006-margin-replay.md)) over its
trade bars, mark bars and carry rates, with its contract terms fixed at the start. Each step
sends exactly the next trade bar, its mark bar and the funding or borrow rate due at its open,
if one is due. A missing, early, late, repeated or extra mark or rate changes nothing, so each
carry time is charged once. The bars that could not open a position are part of its recording,
so until a close the account's result is byte for byte the one-shot margin replay of its bars
with those frozen bars, apart from `mode`, and the reducing candidate needs its own replay. Only
a new short or long is an entry. Buying a short back reduces it, so the side of a fill decides
nothing, and carry, liquidation at the mark, the stop, the exit and a close run on every bar,
frozen, late or closing. A close settles any carry due at the first open after the request, then
closes the position at the trade open as a manual exit, unless the opening mark liquidates it or
the open passes its stop first. A liquidated account stays open, as the engine's strategy does,
and a later signal may open a position again under the same entry rules. A bar whose amounts
need more digits than the exact ledger holds is refused as an observation.

A bar's buys rest from its open, so the generation the previous step saw is not enough: that
step can be saved almost a bar after the new bar opened, after a freeze came and went. The
account records a snapshot, the time and the generation (none while entries are frozen), when
it starts and at every step. A bar relies on the newest snapshot taken at or before its open,
and with none it only sells. Bars only move forward, so the account keeps that snapshot for the
next bar and every later one, drops repeats, and never records a snapshot before an earlier one
when the clock is set back. A user who sends every bar a minute late still buys: each bar
relies on the step sent a minute after the previous bar opened. After a release, buying
resumes from the first bar that opens after the next step. A freeze engaged and released
within one bar can stop the buys of three bars: the bar whose step saw it engaged, the next,
whose snapshot predates the new generation, and the one after, whose snapshot saw it engaged.
A start in the first millisecond of the bar then open records its snapshot at that bar's open,
so that bar can buy. The rule trusts the computer's clock, and a clock running behind weakens
it by as much. A clock set ahead records snapshots at the time it shows, so once corrected the
account only sells until real time passes the last one it recorded. No change to the freeze
itself was needed.

The account is one file, `run/forward-v1/<revision_id>.json`. Its first line is a small head:
the account's pool for paper risk, the size and SHA-256 of the second line, and its own digest,
which is the receipt. The second line holds the plan, the bars, the bars that could not buy,
the close time, the freeze snapshots and the digest of the fills. A step writes its candidates
beside the account first and renames them into place under the lock. Commands check the whole
file and refuse one that fails any check. Paper risk reads the head alone and checks it
against the file's size: an unreadable head reads as unknown, while damage behind an intact
head shows only when a command refuses the file, and until then paper risk shows the pool the
head records. Nothing is ever repaired or reset. On Windows a reader that holds the file open
when the buying candidate replaces the selling one leaves the step saved without its buys, and
a read-only file answers busy to every step until the attribute is cleared.

**Consequences.** Paper risk lists each account as its own pool, read from the head alone,
including a loss realized before a close. A basket's pool has one position for each asset it
holds, its open cost taken oldest units first, and every position marked at its own market's
last close. Those closes share one time, so they go stale together, and a pool with any stale or
unknown position has no value at all: a gain in one asset is never counted without the others. A
margin account's pool has at most one position: its size, never negative, with its side, such as
`BTC short`, its open cost the margin it posted, and its value the isolated collateral at its
last mark, which is what a close there returns before fees. Its cash excludes that collateral,
so a short's borrowed proceeds are never cash, and its paper result is its equity less its
starting cash. A loss beyond the collateral shows only in the account's result, as `uncovered`,
and never in paper risk: it is outside cash, open value and the paper result, as in the one-shot
replay. Each account is valued at its own last closed bar under the same age rule as the shared
marks. Its bars never enter the shared marks, and its gains never offset another pool's loss. A
home with no account reads exactly as before. An unreadable head makes every loss limit unknown,
so while a limit is set it freezes new entries until the file is fixed or removed and the freeze
is released. The account has no delete action yet. The guide says how to retire one by hand and
what that loses.

Because an account is valued only at its last bar, a holding account with a loss limit in its
currency goes stale once that bar is older than the limit's price age, 300 seconds by default
against a shortest bar of one hour. The next loss check then freezes every entry, live ones
included, until the next bar and a release. A price age longer than one bar plus the user's
delay avoids this, but it lets every other paper price count as current for as long.

The loss check after a saved step runs once the lock is released, as the paper engine's own
check after a tick does. Every paper entry's admission checks the limits again under the lock,
so a crash or a failure in that check only delays the freeze: it never admits an entry, and the
step stays saved and answered. Both failures are logged with their traceback. A step that buys
can still breach a limit, and the check after it then freezes entries.

The engines refuse more than 100,000 bars of any market, 1,000,000 book rows or 100,000 fills.
Within 1% of any of these an account closes itself, and past them it refuses new bars. An
account that cannot advance keeps its holding, valued until its last bar goes stale. Every step
replays the whole account: on a shared four-core machine, about 0.3 seconds at 3,000 bars and up
to 12 seconds at the largest book history, roughly twice that when the new bar buys. The lock
was held for 2 to 8 milliseconds in these runs, with a loss limit set and no other paper
activity. That includes the one paper risk projection a step that may buy runs under the lock,
which takes longer as the paper journal grows. The check after the step runs one more under its
own hold. A basket of four markets with 100,000 bars each is a 62 MB file. On the same machine
its step took about 10 seconds when the bar could not buy and 20 seconds when it could, peaking
near 0.9 GB of memory. With 24,500 bars of each market and 96,756 fills, near the fills bound,
the file was 15 MB and a step that could buy took 14 seconds and 375 MB. At 3,000 bars of each
market a step took 0.4 seconds. The lock was held for 3 to 20 milliseconds in these runs. A
margin account of 98,990 bars, with a carry rate on every bar, is a 22 MB file. Its step took
about 8 seconds when the bar could not open a position and 15 seconds when it could, peaking
near 750 MB. With 49,000 bars and 97,994 fills, near the fills bound, the file was 10 MB and a
step that could open took 9 seconds and 500 MB. At 3,000 bars a step took 0.4 seconds. The lock
was held for 2 to 37 milliseconds in these runs. A build that replays the old bars differently
is refused rather than trusted. Digests catch damage and stale requests, not deliberate local
edits. Steps happen only when the user sends a bar: there is no timer, venue, key or order.

**Reversal.** Refuse new starts. Keep accepting bars until every account is flat, keep the files
for paper risk and history, then remove the route. The one-shot replay does not depend on any of
this. A version from before baskets reads a basket account's head as unreadable, and one from
before margin accounts a margin account's: its paper risk then shows the forward accounts as
unavailable, and while a loss limit is set that freezes entries.
