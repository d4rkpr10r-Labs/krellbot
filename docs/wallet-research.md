# Researching a public Polymarket wallet

Use a public proxy address, a lowercase `0x` prefix and forty hexadecimal characters. Never paste a seed phrase, signature or private key. The authenticated workstation stores an address only after you choose to track it. Removing that address also removes the local history for that address.

Refresh sends the selected address to [Polymarket's public trade history](https://docs.polymarket.com/api-reference/core/get-trades-for-a-user-or-markets). The public request uses the buyer and seller trade feed with `takerOnly=false`. No wallet connection, cookie, signature or trading permission is required. Offline mode blocks this public request. There is no background polling.

Read the latest successful refresh time and the number received before interpreting a history. A refresh can read 100 trades. Krellbot retains up to 500 distinct observations per address. Matching rows across refreshes keep the earliest time Krellbot saw them. Several legs in one transaction remain separate when any normalized term differs. Identical legs collapse. Missing trades, transfers and deposits cannot be inferred from this feed. It cannot establish a wallet's holdings, profit or skill.

The local API uses `GET /api/v1/prediction-wallets` and authenticated, CSRF-protected POST requests to the same path. Each change has an `action` of `track`, `refresh` or `remove` and one `address`. No action places orders. A failed read leaves the previous snapshot intact.
