# Researching a public Polymarket wallet

Use a public proxy address: `0x` and 40 hexadecimal characters. Mixed case is accepted and saved in lowercase. Krellbot does not check the mixed-case checksum, so check the address before you track it. Never paste a seed phrase, signature or private key. Krellbot saves an address only after you choose to track it. Removing an address also removes its local history.

## What a history shows

A history is partial. It holds public trades only, and they can reach the public feed late. Read the time of the last refresh and the number of trades received before you use it. One refresh reads up to 100 trades. Krellbot keeps up to 500 distinct trades per address, newest first. A trade seen again keeps the time Krellbot first saw it. Each trade shows two times, each as its own clock read it: Polymarket's trade time and the time this computer first saw the trade. When the clocks differ slightly, the trade time can be up to a minute later than the first-seen time. Legs of one transaction stay separate when any saved term differs. Identical legs collapse into one. Transfers, deposits and trades the feed leaves out are missing. A history cannot show a wallet's holdings, profit or skill. It is not market performance.

## Refresh

Refresh sends the address to [Polymarket's public trade history](https://docs.polymarket.com/api-reference/core/get-trades-for-a-user-or-markets) at `data-api.polymarket.com`. It asks for both sides of each trade with `takerOnly=false`. It needs no wallet connection, cookie, signature or trading permission.

A refresh uses the same public transport as market reads: HTTPS to that one host, no redirects, at most 4 MiB, and 5 seconds for each network wait. It takes a slot in the observation worker's Polymarket request window, at the default of 10 requests a second.

A rate limit, provider error or network failure on a refresh pauses later refreshes. The first failure pauses them for one second. Each further failure in a row doubles the pause, up to 64 seconds. After a rate limit the pause also lasts at least Polymarket's Retry-After, read up to 60 seconds. A successful refresh ends the run of failures. A refresh waits for a pause that ends within two seconds. A longer pause refuses it at once as `provider_backoff`. This pause covers the trades host only. It never shortens or extends the worker's pause after failures of the market hosts, and the worker's pause never holds back a refresh.

Nothing reads in the background. Reading the saved panel never contacts Polymarket. Offline sample mode refuses a refresh before any read.

Wait 15 seconds between refreshes of one address. A refused or failed refresh leaves the saved history as it was.

## Local API

`GET /api/v1/prediction-wallets` returns the saved panel. A CSRF-protected POST to the same path changes it. The body holds one `action`, which is `track`, `refresh` or `remove`, and one `address`. It is at most 1,024 bytes. No action places orders.

A refusal names a code and a short message:

- 400 `invalid_request`: the body is not a JSON object with unique keys.
- 400 `invalid_wallet_request` or `invalid_wallet_address`: an unknown field or action, or a malformed address.
- 403 `prediction_offline`: offline sample mode is on. Nothing was read.
- 409 `wallet_not_tracked`, `wallet_limit` (eight addresses), `wallet_busy`, `wallet_refresh_too_soon` (with `Retry-After`) or `wallet_clock_error`.
- 413 `payload_too_large`: the body is over 1,024 bytes.
- 429 `prediction_rate_limited`, `provider_backoff` or `local_read_budget`: Polymarket or the shared request window asked Krellbot to wait.
- 502 `wallet_bad_response`, `prediction_bad_response` or `prediction_upstream_error`: the reply could not be used. Nothing was saved.
- 503 `prediction_unavailable`: Polymarket could not be reached. `wallet_history_unreadable` or `wallet_write_error`: a local file could not be read or written.

## The local file

The history is `markets/polymarket-wallets-v1.json` in the Krellbot home. It carries a checksum. On macOS and Linux only the owner can read it, as with the watchlist. Each change replaces the whole file at once. A damaged file, or a link to a file that is gone, is refused and never replaced by an empty history. To start over, move the file out of the Krellbot home. A link to a working file is read, then replaced by a regular file at the next change. Home backups, exports and restores carry the file, as they carry the watchlist.

## Trade times and this computer's clock

A trade time up to a minute after this computer's clock is normal skew, and the trade is saved. A trade more than a minute but at most a day ahead means this computer's clock is behind. The refresh is refused as `wallet_clock_error` and nothing is saved. A trade more than a day ahead, or dated before 2020, is a bad reply: `wallet_bad_response`. A clock that reads earlier than 2020, or earlier than the address's last refresh, refuses the refresh as `wallet_clock_error` before any read.

To clear `wallet_clock_error`, set this computer to the correct time, preferably with automatic time setting, then refresh. Do not set the clock ahead of the correct time. Each refresh saves the time it ran, and once the clock is corrected, that address refuses refreshes until the correct time passes its last refresh. If that has happened, wait for that time, or remove the address and track it again to start a new history.

## Paper copy experiments

A copy experiment asks what a separate paper account would have done if it had copied a tracked wallet's saved trades at books Krellbot recorded later. The result is simulated. It is not market performance, and it is not advice. No experiment places, suggests or signs a real order.

Choose a tracked address, its current `history_sha256` and the numeric ID of one Polymarket contract that Krellbot captures, from the watchlist or the discovery feed. Then send a CSRF-protected POST to `/api/v1/prediction-wallets/copy` with these settings. The body is at most 1,024 bytes.

| Setting | Meaning |
| --- | --- |
| `timing` | `observed` waits until the trade's second has ended and this computer has first seen the trade, whichever is later. `historical` assumes each trade was known when its second ended. No local read supports that, so the result shows `visibility` as `assumed_end_of_source_second`. |
| `capital` | 1 to 1,000,000 paper pUSD in a new, separate account. |
| `fraction_percent` | 1 to 100 percent of each source trade. The quantity is rounded down to the contract step. |
| `delay_seconds` | An added delay of 0 to 3,600 seconds. |
| `limit_cents` | 0 to 25 cents of worse price per contract, before fees. The limit is rounded toward the source price. |

Each saved trade gets one receipt: filled, partial or skipped with a reason.

- A trade on another contract is skipped as `different_condition`. Trades on one contract in the same second are skipped as `ambiguous_sequence`, because their order is unknown.
- The experiment reads up to 500 of the contract's captures, the newest at or before the request time. A capture stamped later is left out.
- Only the first capture after a trade becomes eligible is tried. It must directly follow an earlier capture taken less than 30 seconds before, with no gap and the same rules. Its book must be newer than the trade's eligible time. The book and the market data must be at most 60 seconds old when captured. A later capture is never searched for a better price.
- The market must be open, with known fees and a book for the traded YES or NO token itself. A closed, disputed or resolved market is skipped.
- The trade's eligible time, the market data and the capture must each fall at or after the opening time and before the closing time. The book is newer than the eligible time, so it falls inside them too. A trade eligible before opening is skipped as `market_unavailable`, even when the next book is after opening. So is a capture whose payoff is not in pUSD. Both timings use the same eligible time. See [ADR 1167](adr/1167-discovery-trading-hours.md).
- The paper ledger charges the recorded fee. Depth that an earlier copy used is not used again, in the same book or a later one. The ledger refuses an unaffordable order, a sale of contracts the experiment does not hold, a trade in one token while it holds the other, and an off-grid level it would trade.
- A trade can become eligible before the book of an earlier copy arrives. Then the earlier buy holds its largest possible cost, and an earlier sale holds its contracts. Neither can fund the trade, which is skipped as `pending_fill`.

The skip reasons are `no_history`, `no_later_book`, `gap`, `rule_change`, `different_condition`, `unknown_token`, `ambiguous_sequence`, `market_unavailable`, `fees_unknown`, `missing_depth`, `stale_book`, `invalid_book`, `below_minimum`, `limit_exceeded`, `pending_fill`, `depth_exhausted`, `insufficient_available_cash`, `insufficient_owned_contracts`, `other_leg_held` and `off_grid_depth`. A partial fill names `insufficient_depth`.

The result holds the settings, a `label`, the `visibility`, every receipt, the final paper cash and fees, and the open position. An open position has no assumed sale value or settlement. The wallet history, the captures used and the result each have a SHA-256 digest. New evidence can change the result.

The experiment reads only the saved history and the capture archive. It reads nothing from the network, so offline sample mode does not change it. It runs in a temporary ledger that is deleted afterwards. It cannot arm a strategy, and it changes no workstation balance, run, limit or freeze, even during an entry freeze. An experiment with hundreds of fills can take several seconds.

A refusal names a code and a short message:

- 400 `invalid_request`, `invalid_copy_request` or `invalid_wallet_address`: the body or a setting is malformed.
- 409 `wallet_not_tracked`, `wallet_history_changed`, `wallet_history_empty` or `wallet_clock_error`.
- 409 `wallet_copy_busy`: another copy experiment is still running. Only one runs at a time.
- 413 `payload_too_large`: the body is over 1,024 bytes.
- 503 `wallet_history_unreadable`, `capture_unavailable` or `wallet_copy_unavailable`: a local file or the temporary ledger failed.

## Using Markets

Choose **Open wallet research** in Markets. It reads only what this computer saved and sends nothing to Polymarket. **Reload saved wallets** reads the saved list again.

Enter a public proxy address and choose **Track locally**. The page sends the address only in the body of a request to the local API, never in a link, and stores nothing in the browser. Only **Refresh public trades** contacts Polymarket. **Remove address** asks you to confirm, then removes the address and its saved trades.

Each address shows its last refresh by this computer's clock, how many trades that refresh received out of 100 and how many are kept out of 500, and says when either limit was reached. **Observed trades** lists each trade with its time by Polymarket's clock, its first-seen time by this computer's clock, and its token, condition and transaction identifiers. Amounts are shown exactly as saved. Polymarket's times are whole seconds. Times by this computer's clock include milliseconds. So does each receipt's eligible time, which counts a trade's second as ending at its last millisecond, so it stays distinct from a book captured just after it.

**Paper copy experiment** runs the experiment above for one address. Opening a Polymarket contract fills in its ID when the field is empty or still holds the ID filled in last. An ID you typed stays, and opening anything other than a Polymarket contract fills in nothing. By default **Trade visibility** counts each trade from the later of the end of its second, by Polymarket's clock, and the moment this computer first saw it, by this computer's clock. The other choice assumes each trade was known when its second ended, so its eligible time is on Polymarket's clock alone, and it is marked as an assumption. Either way the added delay comes after. **Replay paper copy** shows the result as simulated, with every receipt: a fill or partial fill with its book's capture time and each fill, or a skip with its reason. A skip is never shown as a fill of zero. The open contracts have no assumed value. Changing a setting, a newly filled-in contract ID or a new saved history clears the result, and an answer that arrives after that is ignored. A new saved history keeps the settings you typed. Expand **Evidence fingerprints** to compare the wallet history, the captures used and the result across reruns.

A refusal shows the workstation's message for it. An answer the page cannot use is not shown.
