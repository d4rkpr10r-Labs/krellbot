# TradingView alerts for paper trading

**Preview only** · Pasted alerts cannot place orders or start runs.

Krellbot can validate and preview an alert supplied through an authenticated
local workstation session. In Run, open the TradingView alert panel and paste
the alert JSON. This preview leaves runs, orders, and local
trading state untouched. A separate signed delivery can arm a validated
paper revision when you turn it on.

## Alert format

Set a different rule ID for each alert rule. This example uses a TradingView
chart's exchange, ticker, and trigger time.

```json
{
  "schema_version": "1",
  "rule_id": "btc-entry",
  "ticker": "{{exchange}}:{{ticker}}",
  "signal": "entry",
  "occurred_at": "{{timenow}}"
}
```

Use `exit` for the corresponding exit rule. The local preview endpoint is
`POST /api/v1/paper/tradingview/preview`. It accepts up to 4 KiB and uses
the workstation's session, CSRF, Origin, and Host gates. It returns the
normalized paper preview and a deterministic fingerprint. Ticker spelling
is preserved for explicit market mapping. Do not put credentials, order
quantities, or addresses in alert messages.

TradingView sends webhooks to an external HTTP endpoint. A hosted TradingView
alert cannot reach the loopback preview endpoint directly. The workstation's
local network boundary stays in place.

## Arm a paper strategy from a signed entry alert

A sender on this computer can turn a signed entry alert into a paper arm of
one saved strategy revision. Hosted TradingView cannot reach this computer
or sign alerts this way, so the sender must first check where each alert
came from. A signature proves only that the sender holds the key. Krellbot
does not include a sender yet.

Choose a validated, runnable spot revision with exactly one market. Set
these environment variables for the workstation process, then restart it.

| Variable | Value |
| --- | --- |
| `KRELLBOT_TRADINGVIEW_REVISION` | The saved revision's 64-character id |
| `KRELLBOT_TRADINGVIEW_RULE` | The rule ID the alerts carry, for example `sui-start` |
| `KRELLBOT_TRADINGVIEW_BALANCE` | Starting paper cash in quote units, for example `1000` |

Keep the signing key in this computer's own keychain (macOS Keychain,
Windows Credential Manager or a Secret Service keyring on Linux), never in
a file or variable. This makes a new random key and stores it without
showing it:

```sh
python -c "import keyring, secrets; keyring.set_password('krellbot:tradingview', 'signing-key', secrets.token_hex(32))"
```

Signed alerts stay off while a variable is missing or invalid, the key is
missing or is not 64 lowercase hex digits, the keychain is another kind of
store or cannot be read, or Tailscale Serve is on. A new key applies from
the next alert. To turn alerts off, delete the key with
`python -m keyring del krellbot:tradingview signing-key`. The journal keeps
its records.

### Sender protocol

1. With an authenticated local session, read `GET /api/v1/alerts/tradingview`.
   It returns the revision, rule, starting cash, entry-freeze `generation`
   and whether entries are `frozen`. Sign for that generation. Every freeze
   and every release changes it, which voids all earlier signatures.
2. Send the alert's exact UTF-8 JSON in the format above. Only `entry` arms a
   run. The rule must match, and the ticker must be the revision's venue and
   pair in capitals, such as `KRAKEN:SUIUSD`. `occurred_at` must be at most
   60 seconds old and not in the future by this computer's clock. An alert at
   or before the newest handled alert for its rule is refused, also after a
   restart.
3. Sign the exact body bytes with the 32-byte key, spelling the starting cash
   as configured:

   ```python
   prefix = f"tradingview.paper.v1\n{revision}\n{balance}\n{generation}\n".encode()
   signature = hmac.digest(key, prefix + body, "sha256").hex()
   ```

4. `POST` the same bytes to `/api/v1/alerts/tradingview` with
   `Content-Type: application/json`, one `X-Krellbot-Signature` header, the
   session cookie, a loopback `Origin` and `X-Krellbot-CSRF`. Proxy headers
   and query strings are refused. A request may carry up to 4 KiB, and each
   workstation process takes up to 12 requests per rolling minute, accepted
   or refused.
5. `200` with code `armed` means the run is armed. The next paper tick
   decides whether to buy. Any other answer has a `code` and a plain
   `message`. A refusal before the arm consumes nothing. Once the arm has
   answered, armed or refused, the alert is spent. After an unclear outcome,
   check Paper before sending anything else.

Each arm's answer is journaled as a paper command by `tradingview`, with the
alert's fingerprint and time, the revision and the generation, never the key
or signature. `journal/tradingview-v1/` keeps the newest handled alert time
for each rule, written as pending before each arm. A record left pending
means Krellbot stopped during an arm, so check Paper. While a record cannot
be read, alerts for its rule are refused. Delete it only after freezing and
releasing new entries, which voids every earlier signature.

## Remaining implementation

1. A local sender that pairs with a workstation session and signs alerts.
2. Add an explicit mapping from each alert
   rule and TradingView ticker to a validated, paper-armed revision and
   canonical market. Signed alerts use the single mapping above.
3. Add a separate authenticated HTTPS relay that lets the workstation pull
   deliveries. Preserve the loopback boundary. Limit delivery age, data
   retention, payload size, and retries. Document how to rotate the relay
   credential and verify source authentication.
4. Carry relayed signals into the deterministic paper tick and journal path.
   Reuse paper risk controls, kill/restore fences, and stale-metadata refusal.
   Prove duplicate and out-of-order delivery handling across restarts with
   fixtures. Keep live orders outside this integration.

See [TradingView's webhook alert documentation](https://www.tradingview.com/support/solutions/43000529348-how-to-configure-webhook-alerts/).
