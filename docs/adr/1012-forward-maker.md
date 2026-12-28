# 1012 · Forward maker accounts on recorded books

**Context.** The quote replay ([ADR 1008](1008-maker-quotes.md)) rests one bid and one offer on
a window of up to 64 recorded books and cancels whatever still rests at the last one. A paper
market maker that keeps its quotes from one recorded book to the next, and across restarts, needs
its quotes, cash, units, reservations and the book size it has already taken saved between
books. It must also be admitted, frozen, limited and valued like every other forward paper
account ([ADR 1011](1011-forward-paper.md)).

**Options.** Keep every book since the start and replay them all on each step, which grows
without bound and still needs a store of its own. Keep a separate maker store with its own
lock, receipts and freeze checks, which copies the forward account's code. Or save the quote
replay's own state after each book as one more kind of forward paper account, and read each new
book through the same code as the replay.

**Decision.** The third. A Coinbase or Kraken pair can open one maker account:
`run/forward-v1/<account_id>.json`, where the id is the SHA-256 of the venue and the pair, with
a Kraken legacy key read as its short name by a rule fixed in the maker module, so XBTUSD and
XXBTZUSD reach the same account and a start under the other spelling is refused as existing. The
pair must be one the recorder supports and the engine reads as one base and quote; a Kraken
symbol that reads two ways (SHIBUSD, XRPRLUSD) cannot start. The account stores the base and
quote it was read as at the start, keeps the pair it was started with and reads only the books
recorded under it, whichever spelling a command uses. It has the forward account's head,
receipt, freeze snapshots, candidate files, commit under the entry-freeze lock, loss check and
paper risk pool. Its body holds the fill model's id and version, the settings, the quoter's
state (`market_maker.Quoter`) after the last book, the units held as lots, oldest first, and
every book, event, fill and balance read so far. An intact file saved under another fill model
version is refused with `maker_fill_model_changed`, never read on. The replay and the account
read books through the same quoter, so the replay's answers and digests are unchanged.

The account starts flat on a book recorded in the last 30 seconds, while entries are not frozen,
and that book places nothing. A step takes no book from the caller. It reads the newest book the
local recorder holds under the account's pair, once. The book follows the last one only if it is
the next recorded row, carries no gap mark, comes under 30 seconds later, has a rising exchange
sequence where the venue sends one, repeats no reply of the last 63 books (one replay window),
across a gap too, and the row the last book came from still holds that book. Otherwise both
quotes are cancelled before the book is read (`gap`). The step prepares two candidates, as a
forward step does. In the first the bid is withdrawn before the book is read and no bid is
placed. In the second it is kept. Under the lock the first is saved, and the second replaces it
only if entries are still allowed with the first's sales counted: the book is still under 30
seconds old, the freeze generation is the one a snapshot taken at or before the book saw with
entries open, no close was requested, every paper loss limit is clear, and the book is within
the price age of any limit in the account's currency. A close cancels both quotes at once. Each
later book sells what is held into the bids it shows, best first, at their own prices, only size
not already taken, and buys nothing.

Paper risk values the account at the best bid of the last book read, under the shared age rule,
and names the source as the held bid. Open cost is what the units still held cost, oldest first,
without fees. A closed account has no position, and its realized result still counts in the loss
limits, where one account's gain never offsets another pool's loss. The draft revision routes
never read a maker file. An account reads at most 10,000 books: within 1% of that it closes
itself (`history_limit`), and at the bound a step is refused with `forward_history_full`.

**Consequences.** Nothing moves unless the operator steps, and every recorded book needs its own
step: a book missed between steps cancels both quotes, which in continuous operation might have
filled. Only size shown in a recorded book can fill a quote, and the place in line and the size
really available stay unknown. From the start until the first gap or close, the account's books,
events, fills and balances are exactly the replay's over the same books, with the books that
could not bid as `frozen`, apart from the replay's `end_of_window` cancels. After a gap the
account carries on where the replay would refuse the window, still counting taken size as spent
while its price is shown. Each step rewrites the whole file, and a step that may bid stages two
complete candidates. Measured over 300 random recorded books, the file holds about 1,069 bytes a
book; at 9,800 books a step that may bid wrote two files of 10,254,491 and 10,254,493 bytes
(20.5 MB in all). From the 9,900th book the account is closing and a step writes one. With a
paper loss limit in the account's currency, an account that holds units goes stale once its last
book is older than the limit's price age (300 seconds by default). Books arrive every 15 seconds
but nothing steps the account, so the next loss check then freezes every new entry in the home,
live ones included: while it holds units, step it at least once per price age, or close it and
step it until it reads `closed` first. The id never depends on the shared pair reader
(`research_portfolio.read_market`), and the base and quote are read through it once, at the
start, so a version that reads a pair differently still finds, steps, closes and values an open
account as it started; only accounts it opens get its reading. A pair read wrongly at the start
keeps that reading for the account's life, so its loss counts under that quote. Spellings other
than a Kraken legacy key and its short name are separate accounts. An account whose spelling the
recorder stops recording reads no new book and cannot sell what it holds. The settings cannot be
changed: a new configuration needs the old account retired by hand. A version without maker
accounts cannot read a maker head, so paper risk then reports forward accounts unavailable and
every loss limit unknown. There is no live account, no timer and no screen in this change.

**Reversal.** Stop new starts and bids first, but keep reading the maker kind so paper risk
still values open accounts. Until every account is retired, a version must keep the id rule, the
stored base and quote, the recorder's pattern for the stored pairs and the replay's limits for
the stored settings; a changed fill model is refused plainly rather than read on. Close each
account and step it until it reads `closed`, then retire its file by hand and remove the kind
and the route. The replay never depends on an account and keeps its answers and digests.
