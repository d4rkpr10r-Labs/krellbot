# TradingView alerts for paper trading

**Preview only** · Pasted alerts cannot place orders or start runs.

Krellbot can validate and preview an alert supplied through an authenticated
local workstation session. In Run, open the TradingView alert panel and paste
the alert JSON. This preview leaves runs, orders, and local
trading state untouched. A separate signed delivery can arm a validated
paper revision when the operator enables it.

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

Use a trusted local sender paired to an authenticated workstation session.
TradingView's hosted service cannot deliver to localhost or authenticate this
protocol by itself. Keep the listener private. Authenticate the source before
passing any alert to the sender. A signature here proves only that the local
sender signed the message.

Choose a validated, runnable spot draft with exactly one market. Set these
environment variables for the workstation process, then restart it.

| Variable | Required value |
| --- | --- |
| `KRELLBOT_TRADINGVIEW_REVISION` | The saved revision's 64-character SHA-256 identifier |
| `KRELLBOT_TRADINGVIEW_RULE` | The exact rule ID, for example `sui-start` |
| `KRELLBOT_TRADINGVIEW_BALANCE` | Starting paper balance in quote units, such as `1000` |
| `KRELLBOT_TRADINGVIEW_SECRET` | 32 random bytes encoded as 64 lowercase hex digits, shared only with the trusted local sender |

Missing or invalid configuration disables delivery. To disable it, unset the
variables and restart. To rotate, replace the secret at both ends and restart.
Keep secrets out of packs, alerts, logs and URLs. Use a new key per workstation.
Leave Tailscale Serve disabled for signed intake.

### Pair the included sender

1. Start the workstation with the four variables above. In a second terminal
   with the same configuration, run `krellbot tradingview-send`.
2. In **Settings → Reconnect another browser → Show reconnect code**, copy
   the private reconnect URL. Paste it directly into the sender's hidden
   prompt. Never include the URL in an alert, shell argument or script.
3. Wait for **Paired for paper only**. Paste an entry alert on one line or
   connect a trusted JSON Lines source to standard input while retaining an
   interactive terminal for pairing. Send only new events that occurred after
   pairing. The sender strips the line ending, signs the original message and
   reports the arm result. Stop with end of input.
4. A refusal, freeze or uncertain response stops delivery. Check Paper
   status and the journal, clear buffered messages and pair again. Never
   replay an earlier trigger. The session stays in process memory only.

The sender accepts only the workstation's exact loopback URL. It cannot
listen for external webhooks. It signs trusted input, so restrict who can
feed it messages and authenticate hosted alerts upstream.

### Local sender protocol

1. With an existing paired session, read `GET /api/v1/alerts/tradingview`.
   Check the rule, revision, balance and freeze status against your local
   policy. Bind each fresh event to that generation. Discard pending events on
   a freeze. Never re-sign an older alert with a new generation.
2. Use the exact UTF-8 JSON body from the preview format. Only `entry`
   activates a run. For a Kraken SUIUSD revision use `KRAKEN:SUIUSD`.
   The UTC trigger must be at most 60 seconds old. Future events, repeated
   seconds and older events for a rule are refused, including after restart.
3. Sign the raw bytes as follows. Keep the balance spelling as configured.

```python
import hmac

prefix = f"tradingview.paper.v1\n{revision}\n{balance}\n{generation}\n".encode()
signature = hmac.digest(bytes.fromhex(secret), prefix + body, "sha256").hex()
```

4. Send the exact bytes to `POST /api/v1/alerts/tradingview` with
   `Content-Type: application/json`, `X-Krellbot-Signature`, the established
   session cookie, loopback Origin and `X-Krellbot-CSRF`. The endpoint accepts
   4 KiB and 12 authenticated attempts per rolling minute per process.
   Proxied deliveries and query parameters are refused.
5. On `armed`, check the new run and journal. The ordinary paper tick decides
   whether to trade. No fill is implied. In case of a refused, interrupted or
   uncertain delivery, check paper status before doing anything else.
   The previously accepted trigger is consumed even if the arm was refused.

The local journal keeps the alert fingerprint, revision, trigger time and
paper decision. A per-rule cursor in `journal/tradingview-v1` is written
before arming. A pending cursor means the outcome needs reconciliation.
Avoid deleting these records while a sender is enabled.

See [TradingView's webhook alert documentation](https://www.tradingview.com/support/solutions/43000529348-how-to-configure-webhook-alerts/).
