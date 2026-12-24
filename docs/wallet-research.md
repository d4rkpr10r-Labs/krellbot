# Researching a public Polymarket wallet

Use a public proxy address: `0x` and 40 hexadecimal characters. Mixed case is accepted and saved in lowercase. Krellbot does not check the mixed-case checksum, so check the address before you track it. Never paste a seed phrase, signature or private key. Krellbot saves an address only after you choose to track it. Removing an address also removes its local history.

## What a history shows

A history is partial. It holds public trades only, and they can reach the public feed late. Read the time of the last refresh and the number of trades received before you use it. One refresh reads up to 100 trades. Krellbot keeps up to 500 distinct trades per address, newest first. A trade seen again keeps the time Krellbot first saw it. Legs of one transaction stay separate when any saved term differs. Identical legs collapse into one. Transfers, deposits and trades the feed leaves out are missing. A history cannot show a wallet's holdings, profit or skill. It is not market performance.

## Refresh

Refresh sends the address to [Polymarket's public trade history](https://docs.polymarket.com/api-reference/core/get-trades-for-a-user-or-markets) at `data-api.polymarket.com`. It asks for both sides of each trade with `takerOnly=false`. It needs no wallet connection, cookie, signature or trading permission.

A refresh uses the same public transport as market reads: HTTPS to that one host, no redirects, at most 4 MiB, and 5 seconds for each network wait. It takes a slot in the observation worker's Polymarket request window, at the default of 10 requests a second. It waits out the worker's pause after provider failures. A rate limit, provider error or network failure on a refresh extends that pause. Nothing reads in the background. Reading the saved panel never contacts Polymarket. Offline sample mode refuses a refresh before any read.

Wait 15 seconds between refreshes of one address. A refused or failed refresh leaves the saved history as it was.

## Local API

`GET /api/v1/prediction-wallets` returns the saved panel. A CSRF-protected POST to the same path changes it. The body holds one `action`, which is `track`, `refresh` or `remove`, and one `address`. It is at most 1,024 bytes. No action places orders.

A refusal names a code and a short message:

- 400 `invalid_wallet_request` or `invalid_wallet_address`: an unknown field or action, or a malformed address.
- 403 `prediction_offline`: offline sample mode is on. Nothing was read.
- 409 `wallet_not_tracked`, `wallet_limit` (eight addresses), `wallet_busy`, `wallet_refresh_too_soon` (with `Retry-After`) or `wallet_clock_error`.
- 429 `prediction_rate_limited`, `provider_backoff` or `local_read_budget`: Polymarket or the shared request window asked Krellbot to wait.
- 502 `wallet_bad_response`, `prediction_bad_response` or `prediction_upstream_error`: the reply could not be used. Nothing was saved.
- 503 `prediction_unavailable`: Polymarket could not be reached. `wallet_history_unreadable` or `wallet_write_error`: a local file could not be read or written.

## The local file

The history is `markets/polymarket-wallets-v1.json` in the Krellbot home. It carries a checksum. On macOS and Linux only the owner can read it, as with the watchlist. Each change replaces the whole file at once. A damaged file, or a link to a file that is gone, is refused and never replaced by an empty history. To start over, move the file out of the Krellbot home. A link to a working file is read, then replaced by a regular file at the next change. Home backups, exports and restores carry the file, as they carry the watchlist.

A trade dated after this computer's clock, or a clock earlier than the last refresh, refuses the refresh as `wallet_clock_error`. If the clock ran ahead during a refresh and was then corrected, refreshes stay refused until that time passes. Remove and track the address again to start a new history.
