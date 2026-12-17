# Researching a public Polymarket wallet

Use a public proxy address, a lowercase `0x` prefix and forty hexadecimal characters. Never paste a seed phrase, signature or private key. The authenticated workstation stores an address only after you choose to track it. Removing that address also removes the local history for that address.

Refresh sends the selected address to [Polymarket's public trade history](https://docs.polymarket.com/api-reference/core/get-trades-for-a-user-or-markets). The public request uses the buyer and seller trade feed with `takerOnly=false`. No wallet connection, cookie, signature or trading permission is required. Offline mode blocks this public request. There is no background polling.

Read the latest successful refresh time and the number received before interpreting a history. A refresh can read 100 trades. Krellbot retains up to 500 distinct observations per address. Matching rows across refreshes keep the earliest time Krellbot saw them. Several legs in one transaction remain separate when any normalized term differs. Identical legs collapse. Missing trades, transfers and deposits cannot be inferred from this feed. It cannot establish a wallet's holdings, profit or skill.

The local API uses `GET /api/v1/prediction-wallets` and authenticated, CSRF-protected POST requests to the same path. Each change has an `action` of `track`, `refresh` or `remove` and one `address`. No action places orders. A failed read leaves the previous snapshot intact.

## Paper copy experiments

Use the numeric ID of one Polymarket contract with a local watchlist or discovery recording. The authenticated `POST /api/v1/prediction-wallets/copy` accepts the selected address, its current `history_sha256`, that `market_id` and these controls.

| Setting | Meaning |
| --- | --- |
| `timing` | `observed` waits for the first local read and end of the trade second. `historical` assumes the trade was known at the end of that second. |
| `capital` | 1 to 1,000,000 paper pUSD in a new isolated account. |
| `fraction_percent` | 1 to 100 percent of each source trade. The contract step rounds the quantity down. |
| `delay_seconds` | Additional delay from 0 to 3,600 seconds. |
| `limit_cents` | 0 to 25 cents of adverse movement per contract before fees. |

Each experiment reads up to 500 recent local captures for that contract. The first later book must have a current quote and an adjacent earlier observation. A missing, ambiguous or unsuitable observation produces a skip with a trade fingerprint. Changed rules, mismatched tokens and insufficient owned inventory also produce skips. The ledger charges recorded fees, tracks consumed liquidity and reports partial fills. Open positions have no implied sale value or settlement. The result, recording and wallet history each have a digest. New evidence can change the result.

The simulation cannot arm a strategy or place a real order. It makes no public requests and cannot change operational balances, even during an entry freeze.

When several intents reach the same later book, earlier buys reserve their full maximum debit and earlier sales reserve their requested inventory. Their proceeds and new positions cannot fund another intent until the recorded capture arrives. A dependent intent gets a pending-fill skip. Independent intents still share the available depth.

## Using Markets

Choose **Open wallet research** in Markets. Enter a public proxy address and choose **Track locally**. Only **Refresh public trades** contacts Polymarket. Read **Observed trades** to compare public trade times with first local visibility and inspect token, condition and transaction identifiers.

Use **Run paper copy** with the numeric market ID from a Polymarket recording. Opening a Polymarket contract supplies its ID. Review each receipt alongside the entered settings. UTC times include milliseconds so you can distinguish the first eligible moment from the later fill. Changing the settings clears the old result. Expand **Evidence fingerprints** to compare histories, books and results across reruns. Removing history requires a separate confirmation.
