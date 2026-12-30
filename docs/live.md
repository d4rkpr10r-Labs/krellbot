# Live trading: contributor notes

This page is for engine contributors. It describes the live path, its gates
and its invariants. To trade live yourself, read
[Live trading](live-trading.md) instead.

## Reading a hold in the fleet

“The last licence check held new live buys” describes the latest recorded
tick for that market and pack. Check the licence and the installed pack
before relying on new entries. A hold can also mean the workstation could
not save proof that the pack is paid. The message does not imply a buy
was attempted or that the hold still applies. Exits and protective stops
remain available. An order refusal can appear alongside the hold.

## Independent market grants

Each grant names an exact venue and pair. The workstation stores a separate
Unix expiry for each market in version 2 of `live-authorization.json`. Reading
the file never extends a grant. The first successful change preserves the
market names and original expiry of readable version 1 grants. If a saved
grant cannot be read, check the exact market and grant it again. Expiry and
revocation do not cancel a venue order or remove another market's protection.

The Operations DELETE request must include both `venue` and `pair` in its JSON
body. Missing identifiers leave the file untouched. A busy writer can refuse
a change. Read the saved grants again before proceeding.

## Which builds allow live

* **Builds before `1.0.0-rc.1`**, including every `0.10.x` public beta, are
  paper-only (`PAPER_ONLY_RELEASE = True`). They refuse every live order send
  regardless of environment, stored keys, authorization files, or live state
  armed before an upgrade. `KRELLBOT_ENABLE_LIVE=1` and a valid
  `live-authorization.json` do not change that: the gate refuses with
  `live_disabled_paper_only_release` before it reads either. Real-venue entry,
  exit, cancel, and stop-edit methods fail closed the same way. Paper trading
  and every read-only operation (status, snapshots, key permission checks)
  keep working.
* **`1.0.0-rc.N` builds** come from the owner's release branch, which is
  `main` plus the owner's one commit setting `PAPER_ONLY_RELEASE = False`
  (M46.E9). They go only to named testers. They allow live on the qualified
  venues below, behind every gate on this page.
* **`main`**, and every public build cut from it, keeps the flag `True` until
  the owner moves the flip to `main` at the 1.0 gate (M46.E13).

For a simulated run, follow the [paper trading guide](https://krellbot.dev/docs/paper).

## Qualified live venues (distribution)

The distribution product path qualifies **two** live venues behind the same
gates and paper-only rail. They are the 1.0 live venues (M46 decision D16):

| Venue id   | Wave pair spelling | Notes |
|------------|--------------------|-------|
| `kraken`   | e.g. `XXBTZUSD`    | First live venue |
| `coinbase` | `BTC-USD`          | Second distribution venue (Coinbase Advanced) |

`binance` is paper-only breadth (M14). The same applies to `gate`, `pionex`,
`okx`, `bybit`, `kucoin`, `ourbit`, `toobit`, `xt`, `mexc`, `deepcoin`, `lbank`, `bitget`, `htx`, `btcc`, `cryptocom`,
`binanceus`, `phemex`, `bingx`, `coinex`, `bitmart`, and `weex` (`PAPER_ONLY_VENUES` in
`application/distribution_venues.py`).
Live preflight and Ops live authorization offer only the two qualified ids.
The workstation's live arm (`live.arm`) takes Kraken only
(`WEB_LIVE_ARM_VENUES` in `application/live_gate.py`).

`binance` is the third-venue candidate (M27.4). Its adapter has fake-only
qualification coverage in `tests/test_binance_live_qualification_fakes.py`:
- **Keys:** a key must grant exactly read and spot trading. Withdrawal,
  internal-transfer and universal-transfer rights are refused as
  withdraw-capable, and any other enabled permission fails closed.
- **Partial fills:** an entry protects only the quantity that filled.
- **Protective stops:** a stop rejected, or with an unknown outcome, after
  a fill is audited for reconcile.
- **Restarts:** an entry sent by an earlier process is found by client
  order id and never resent.

It stays out of the qualified registry until the owner reviews the evidence
(M27.5). It joins the 1.0 live venues only if M27.5 and M32.1 pass before
M46's Live Test A freeze (D16); otherwise it stays paper.
Store a trade-only key with `krellbot keys add <venue> --file <key-file>`
(or the workstation Keys panel) for the venue you grant.

## Arm gate

```
# Prefer the workstation: grant LIVE authorization, then live.arm.
# CLI arm --mode live refuses without that path (no Type LIVE stdin prompt).
KRELLBOT_ENABLE_LIVE=1 krellbot arm tests/fixtures/packs/sma_cross.json \
    --venue kraken \
    --mode live
# Second venue (exact Coinbase product id):
#   --venue coinbase   # pack market pair BTC-USD
```

Live arm refuses when:

* `PAPER_ONLY_RELEASE` is active (every build before `1.0.0-rc.1`): honest
  paper-only refusal.
* `KRELLBOT_ENABLE_LIVE` is not `1`.
* No operator live grant names the exact venue+pair (workstation grant).
* No key is stored for the venue. Store one first with
  `krellbot keys add kraken --file <key-file>` or
  `krellbot keys add coinbase --file <key-file>`.
* `check_key` reports `can_withdraw=True`. Krellbot only accepts
  trade-only keys.
* `check_key` reports `can_trade=False`.
* The pack has no `risk.stop` or `risk.max_account_pct` ≤ 0.
* The caller is the CLI without the web `skip_confirm` seam — CLI prints
  an honest “use the workstation grant” message instead of prompting.

## Tick

A live tick sends only when `KRELLBOT_ENABLE_LIVE=1`, an operator grant
covers the venue+pair, and the stored key is trade-only. Typed `LIVE` is
collected at grant time in the workstation, not again on every tick or on
CLI arm. A withdraw-capable key is refused with that reason. It is not
reported as the env gate. Paper ticks stay on this machine. If a Kraken key
is stored, paper ticks still use public data and simulate orders locally.
The signed Kraken validate-only check is a separate diagnostic.

## Kill switch

The kill switch stops new entries. It does not sell or disarm. While it is
engaged, a live tick behaves like a paper tick:

* No new entry is sent. The tick record carries `kill_switch: true`.
* Exits on the pack's exit signal are sent.
* A missing protective stop is re-placed through `place_stop`.
* `raise_stop` still raises the resting stop.
* Unresolved orders are reconciled from the venue's record, and nothing is
  resubmitted.

A tick or a manual reconciliation uses evidence only for orders of the
same mode on that venue. If Krellbot cannot verify the adapter's mode
or it conflicts with the runs, it leaves those orders unresolved without
reading a snapshot. Check the adapter and run selection before reconciling.

The tick still needs `KRELLBOT_ENABLE_LIVE=1`, an operator grant for the
venue+pair and a trade-only key. Without them it sends nothing.
`check_live_tick` gates the tick in the scheduler's venue setup and in
`run.tick`, and the tick reads the kill switch again before each entry.

These stay refused with `kill_switch_engaged`:

* live arm and web `live.arm`;
* promotion;
* live preflight;
* paper arm.

The restore fence is stricter. A home restore pauses every live arm's
entries and engages the kill switch with a `home restored` reason. While
that kill switch is engaged, nothing is sent and the scheduler does not
build the live venue. A later operator kill does not lift the fence, and
neither does clearing the entries pause. Only releasing the kill switch
does.

A restored run with an unreadable timestamp can still belong to a live
venue. Restore holds that venue for comparison even if the run only
becomes readable after repair. If the venue is unknown, the hold covers
each supported live venue. A record explicitly marked paper does not
create a live hold.

After that release, a kill switch whose reason starts with `home restored`
brings the fence back. Any other kill switch stops new entries only, as in
a home never restored, unless an arm whose entries the restore still
pauses cannot show the release: its venue has no restore hold, the hold
cannot be read, or the freeze record cannot be read or does not keep the
generations of the restore's kill switch and of the release. Then the
fence comes back. A home backup leaves both generations out of the freeze
record, so after an older build restores one, any later kill switch brings
the fence back for an arm whose entries are still paused. Confirming a
venue in Operations clears the restore's pause on its live arms, so there
any other later kill switch stops new entries only. While a restore hold
stands, it keeps holding the arm's exits and stops until the venue agrees
with the restored records, and its entries until the person confirms.

A paper-only build refuses every live tick with
`live_disabled_paper_only_release` before the kill switch is read.

## Close position

`positions.close` (`POST /api/v1/commands`, the pair typed back as
`confirmation`) sells a live arm's position now, without waiting for a bar.
Pause new buys
(`paper.pause_entries`) refuses a live arm; the kill switch is the only way
to stop a live arm's entries.
It runs the tick's exit under the venue's tick lock:

* It cancels the stops resting on the pair and reads the account again. If a
  stop still rests, it refuses with `stop_cancel_failed` and sells nothing.
* It sells exactly the strategy-owned quantity, computed as the tick
  computes it. Base the account lost while the stop was cancelled comes off
  that quantity, so external units are never sold.
* The exit is an Outbox intent of kind `exit` under a fresh coid. It is
  marked for reconcile before the send and is never resent. The close
  journals `exit_qty` 0 (reason `close`). The next tick's reconcile journals
  what `order_outcome` says executed, once, by `resolved_coid`. A residual
  stays the strategy's and is re-protected. A documented venue refusal is
  journaled and resolves the exit as not executed.
* It holds new entries with the arm's `closed_by_operator_at`, not with
  `entries_paused`. The restore fence reads only `entries_paused`, so a
  close under the kill switch leaves the venue's next tick, its exits, stops
  and reconcile running. A live arm's entries come back only when it is
  disarmed and armed again: the workstation's resume is paper-only.

It runs under the kill switch. It is refused, writing nothing, with
`restore_fence` behind the restore fence, with the live gate's code
otherwise refused (`live_disabled_paper_only_release` in a paper-only build),
and with `tick_running`, `obligations_unavailable`, `obligation_open` (a
repeat close before its outcome is settled included), `ownership_ambiguous`
or `nothing_to_close`.

## Live-only invariants

* The engine never sells more base than this pack's journal says it
  filled. Extra coins the user holds on the venue are not touched.
* A `tick` record is journaled for every pack/bar the engine processes,
  including refusals and entries blocked by a lapsed license.
* The coid is the first 18 hex chars of
  `sha256(f"{pack_id}|{version}|{venue}|{pair}|{bar_ts}|{intent}")`.
  The same coid on retry is a no-op at the venue; the engine does not
  double-order after a crash.
* Money is `decimal.Decimal`. Order size and price are quantized to the
  venue's lot and price decimals with `ROUND_DOWN` before they leave
  the process.

## Per-venue lock

`krellbot tick` acquires `<home>/run/<venue>.lock` (`fcntl` on POSIX,
`msvcrt` on Windows). The lock is non-blocking. If another tick is
running on the same venue, tick prints `another tick running` and exits
0 — no journal entry is written, no order is sent.

## Disarm

```
krellbot disarm --venue kraken --pair SUIUSD
```

Disarm removes the armed record. The venue state is left untouched.

## What this phase does NOT do

* Does not run `krellbot tick --venue kraken` over the public network
  with `KRELLBOT_ENABLE_LIVE=1` unless you really mean to. Live arm
  confirmation is the workstation grant, not a CLI stdin prompt.
* Does not call `CancelAllOrdersAfter`. The source is grepped for the
  string and the guardrail test enforces that.
* Does not lower a stop. `raise_stop` only replaces the resting stop if
  the new stop is strictly above it.
* Does not sell more base than the pack's journal says it filled.
* Does not put a real secret, key, or order body in the journal,
  fixtures, or exception text. Sanitize with `***`.
