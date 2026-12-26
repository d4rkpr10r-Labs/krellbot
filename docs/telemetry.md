# Telemetry

Telemetry is **opt-in** (default off) until the operator opts in. Paid
catalogue surfaces point here from [paid-disclosures.md](paid-disclosures.md).
`krellbot telemetry enable` prints one example payload and waits for `y`.
Anything other than `y` leaves it off.

In the workstation, the switch "Share anonymous opt-in usage telemetry"
under Settings → **Privacy & telemetry** writes the same
`$KRELLBOT_HOME/telemetry.json` flag via `PUT /api/v1/telemetry`. Until
that flag is true, Krellbot sends no telemetry record. Requests that are
not telemetry, such as the scheduled tick's public candle reads, do not
depend on it: [Every host Krellbot contacts](#every-host-krellbot-contacts)
lists them.

```
krellbot telemetry enable
krellbot telemetry disable
```

`enable` and `disable` write the flag and print the new state. Neither
command sends a payload by itself. The Settings switch behaves the same
way: consent is recorded; no event is posted by the switch alone.

## What the fill payload carries

A fill telemetry record carries only these keys:

| Key | Meaning |
| --- | --- |
| `install_id` | A random per-install UUID. Not a key, not a license. |
| `pack_id` | The slug of the armed pack. |
| `pack_version` | The version recorded at arm time. |
| `venue` | The exchange the pack is armed on. |
| `pair` | The market the pack trades. |
| `side` | `buy` or `sell`. |
| `bar_ts` | The candle close time the engine acted on. |
| `modeled_px` | The price the pack's signal produced. |
| `fill_px` | The fill price the simulator or venue reported. |
| `qty_bucket` | The floor of log2 of the USD notional. Not the raw quantity. |
| `fee_bps` | The venue's fee in basis points. |

## Checkout funnel events (opt-in)

When telemetry is enabled, the workstation may also post closed funnel
events for the paid catalogue path:

| `event` | When |
| --- | --- |
| `view` | Signed catalogue successfully loaded |
| `checkout_start` | Checkout started for a catalogue SKU |
| `checkout_success` | Checkout paid / entitlement granted |
| `checkout_fail` | Checkout refused, failed, or unreachable |
| `install` | Catalogue pack installed into the local library |
| `arm` | Pack armed (paper or live) |

A funnel record carries only:

| Key | Meaning |
| --- | --- |
| `install_id` | Same per-install UUID as fill telemetry |
| `kind` | Always `funnel` |
| `event` | One of the events above |
| `sku` | Catalogue SKU / pack id stem (never a path or source blob) |

## The backup event

The engine has one more event, `backup_completed`, for a finished backup of
the operational store (`notify_backup` in `src/krellbot/storage/backup.py`).
It is posted only while telemetry is on, and always to
`https://krellbot.dev/api/telemetry`. No command or screen in this build calls
it, so today no backup event is sent at all.

A backup record carries only:

| Key | Meaning |
| --- | --- |
| `event` | Always `backup_completed` |
| `install_id` | Same per-install UUID as fill telemetry |

It names no file or folder: not the store, not the backup, not your home
folder or user name.

## What payloads do NOT carry

No telemetry record (fill, funnel or backup) sends:

- a balance,
- an API key or secret,
- a license value,
- a session id or claim-cache token,
- an IP address,
- the raw quantity,
- strategy source or pack bytes,
- a file or folder path from this computer, or a user name,
- anything from a Krell conversation, or an AI provider key.

Fill and funnel records go to the `url` saved in
`$KRELLBOT_HOME/telemetry.json`. Turning telemetry on saves
`https://krellbot.dev/api/telemetry` there when no `url` is saved yet, and
nothing in Krellbot writes a different one. `krellbot telemetry show` prints
what that file holds (the on/off flag, the install id and the `url`) and sends
nothing.

## AI providers

AI traffic is not telemetry and does not depend on the telemetry flag. It
goes from your computer straight to the provider you chose. Even before you
connect, requesting free models through `GET /api/v1/ai/openrouter/free-models`
reads OpenRouter's public list and provider details for up to three models.
This sends no key or conversation.

What is sent to the provider:

- your conversation with Krell: your messages, her replies, and her
  instructions;
- the Krellbot data Krell reads through her tools while answering you (for
  example a strategy draft, a backtest result or your paper status);
- when you connect or re-check a model, a request for the provider's model
  list and one short test message that offers a `ping` tool.

Exchange keys, your license and session tokens are never sent. Nothing about
your AI use is sent to **krellbot.dev**: no conversation, no key, no model
name, and no count.

Each connection carries this sentence, which Settings shows and Krell repeats
at the start of a conversation:

> Your conversation with Krell and the Krellbot data she reads are sent to
> {provider} ({host}). Nothing is sent to krellbot.dev.

Keys live in the OS keychain under service `krellbot-ai:<connection id>`,
username `credential`, apart from exchange keys.
`$KRELLBOT_HOME/ai/connections.json` (mode 0600) records the provider, label,
endpoint, model, sign-in kind, probe result and the active connection, never
a key. The loopback API never returns a key, and removing a connection deletes
its keychain entry.

Endpoints must use `https://`. Plain `http://` is accepted only for a model on
this computer (`127.0.0.1`, `::1` or `localhost`, for example Ollama or LM
Studio), and requests to this computer never go through a proxy. An endpoint
with a user name, password, query, parameters or fragment is refused, and a
provider redirect is never followed, so the key is not re-sent to another
host.

## Public candle history

Fetching public candles is not telemetry and does not depend on the telemetry
flag. The scheduled tick reads public candles for each armed pack from its
venue's public market-data host. The Research view can also fetch public
candle history into a dataset, but only when you start it, and only from the
hosts the tick already uses for the venues research accepts:

| Venue | Host | What is asked |
| --- | --- | --- |
| `kraken` | `api.kraken.com` | `GET /0/public/OHLC` with the pair and the interval: the same request the tick sends. Kraken serves only its latest 720 bars. |
| `coinbase` | `api.coinbase.com` | `GET /api/v3/brokerage/market/products/{product}/candles` with the granularity and the window's start and end, at most 300 bars a request. |

The tick reads public candles from more venues than these two: the table in
[Every host Krellbot contacts](#every-host-krellbot-contacts) lists them all.
The history fetch offers only these two.

A fetch sends only the pair, the interval, the window and (for Coinbase) a
`limit` of bars per request, with a `krellbot/0.1` user agent. It reads no
exchange key, sends no account, license, session or telemetry id, and sends
nothing to **krellbot.dev**. Krellbot builds requests only to the hosts in the
table. If one of those hosts answers with a redirect, the fetch follows it, as
the scheduled tick's requests do, and a system proxy setting applies to both
in the same way. The closed candles are stored under
`$KRELLBOT_HOME/datasets/imported/` and named in
`$KRELLBOT_HOME/datasets.json`, so research can run them by dataset id.

## Every host Krellbot contacts

These tables list every host written in Krellbot's code that it can
contact, grouped by what starts the contact. Only the rows that say so are
telemetry. Hosts you type in yourself are not in the code: see
[Hosts you choose](#hosts-you-choose).

A test (`tests/test_telemetry_doc_lists_every_egress_host.py`) compares the
tables with the code. It fails when a table leaves out a host the code can
reach, or names one no code reaches. It compares which hosts the tables
name, not which row names them, and it reads only a table column whose
heading contains "host". It also fails on a host written in `src/krellbot`,
outside docstrings, that it cannot trace to a request the code makes,
unless it is a loopback name, an address cited in the Kalshi fee model's
`SOURCES` tuple while no code reads that tuple (see below), or the test
itself names it, as a host never contacted or as a string that only looks
like a host. It finds a written
host in three ways: in a string, inside an address whose scheme is a
lower-case `http://` or `https://`; as a string that is a host name on its
own, in a top-level domain it knows; and as the host of an address the
code builds with an f-string, `+`, `.format` or `%` that starts with a
literal `http://` or `https://`, from literal text and the module's own
string constants. Such an address built around a host the code holds only
while it runs fails the test unless the test names where that host comes
from. A host written any other way escapes it: in a bytes literal; after a
scheme that is not all lower case, in a plain string; with the scheme split
across two strings; as a bare name in a top-level domain it does not know,
or with a port; as a bare name that is also the dotted name of a module in
`src/krellbot`, such as `krellbot.ai`; as a bare IP address; read from a
file; cited in that `SOURCES` tuple, when code reaches the tuple without
writing its name, as the next paragraph explains; or put
together while the code runs, from parts it holds only then, by
`urlunsplit`, `urljoin` or anything else that does not start with a
literal `http://` or `https://`.

The test skips the addresses cited in that `SOURCES` tuple
(`src/krellbot/predictions/fees.py`), so a citation can be reworded without
changing the test, but only while no code in `src/krellbot` reads the tuple
by name: the name `SOURCES` used in that file other than to assign the
tuple; an import of `SOURCES`, or of everything with `*`, from that module;
or, anywhere, a `.SOURCES` attribute, a `SOURCES=` match pattern or a
string other than a docstring that holds the word `SOURCES`, as `getattr`
would need. Once one of these appears, the test checks the cited addresses
like any other. Code that reaches the tuple another way, through the
module's namespace (`vars`, `globals`, `__dict__`, `inspect.getmembers` and
the like) or by a name put together while it runs, is not seen.

Unless a row says otherwise, a request follows a redirect its host answers
with, to whatever host the redirect names. A POST is sent on as a GET
without its body, except after a 307 or 308, where it stops.

### Without you asking: the scheduled tick

Once the scheduler is installed, it runs `krellbot tick` every hour, whether
or not the workstation is open.

For each exchange where a strategy is paper-armed, the tick reads that
exchange's public candles and, when the copy it saved is missing or a day
old, its public instrument rules (lot size, price step and minimum order).
These requests carry at most the market and, for candles, the interval and
the range of bars wanted, with no key and no account.

| Exchange | Candles host | Instrument rules host |
| --- | --- | --- |
| `kraken` | `api.kraken.com` | `api.kraken.com` |
| `coinbase` | `api.coinbase.com` | `api.coinbase.com` |
| `binance` | `data-api.binance.vision` | `api.binance.com` |
| `binanceus` | `api.binance.us` | `api.binance.us` |
| `mexc` | `api.mexc.com` | `api.mexc.com` |
| `okx` | `www.okx.com` | `www.okx.com` |
| `bybit` | `api.bybit.com` | `api.bybit.com` |
| `gate` | `api.gateio.ws` | `api.gateio.ws` |
| `kucoin` | `api.kucoin.com` | `api.kucoin.com` |
| `bitget` | `api.bitget.com` | `api.bitget.com` |
| `htx` | `api.htx.com` | `api.htx.com` |
| `cryptocom` | `api.crypto.com` | `api.crypto.com` |
| `lbank` | `api.lbank.info` | `api.lbank.info` |
| `phemex` | `api.phemex.com` | `api.phemex.com` |
| `bingx` | `open-api.bingx.com` | `open-api.bingx.com` |
| `coinex` | `api.coinex.com` | `api.coinex.com` |
| `bitmart` | `api-cloud.bitmart.com` | `api-cloud.bitmart.com` |
| `weex` | `api-spot.weex.com` | `api-spot.weex.com` |
| `pionex` | none | `api.pionex.com` |
| `ourbit` | none | `api.ourbit.com` |
| `toobit` | none | `api.toobit.com` |
| `xt` | none | `sapi.xt.com` |
| `deepcoin` | none | `api.deepcoin.com` |
| `btcc` | none | `www.btcc.com` |

The tick has no candle feed for the last six. On a paper run there it reads
the instrument rules as above, then stops at the candle fetch.

The tick can also contact:

| What | Host | When |
| --- | --- | --- |
| Prediction paper runs | `external-api.kalshi.com`, `gamma-api.polymarket.com`, `clob.polymarket.com` | Once you have armed a prediction paper run, each tick checks up to two of your prediction runs against the public markets. No key, no account, and no redirect is followed. |
| Fill telemetry | `krellbot.dev` | Only while telemetry is on: one record for each paper order the tick sends that fills during that tick. |
| Email and chat alerts | the SMTP server you set, `api.telegram.org`, `discord.com`, `hooks.slack.com` | After the tick, for each new alert: an email, only once you turn email alerts on, and the event's label with a prompt to check Operations to each Telegram, Discord or Slack destination you enabled for that event. See [Operations chat alerts](#operations-chat-alerts). |

A scheduler installed from the workstation also runs
`krellbot service heartbeat` every 15 minutes, to check that the tick still
runs. The heartbeat can send email through your SMTP server if email alerts
are on. Even with email off, it can send a failed or overdue check alert
(`tick_failure` or `scheduler_stale`) to each Telegram, Discord or Slack
destination you enabled for that event. See [Operations chat alerts](#operations-chat-alerts).

A live run would send requests signed with its exchange key to
`api.kraken.com` or `api.coinbase.com`. This release is paper-only: the tick
refuses a live run before it reads a key or contacts the exchange.

### When you ask, in the workstation

| What you do | Host | What is sent |
| --- | --- | --- |
| Read a public spot order book, or choose Record due books | `api.exchange.coinbase.com` (Coinbase), `api.kraken.com` (Kraken) | The market and book depth or level. No account credentials are sent and redirects are refused. |
| Research → Fetch public candles | `api.kraken.com`, `api.coinbase.com` | See [Public candle history](#public-candle-history). |
| Confirm Krell's card to load price data (`load_candles`) | `api.hollaex.com`, `api.hyperliquid.xyz`, and every candles host in the first table | The market, the interval and the range of bars wanted. No key, no account. |
| Ask Krell about a Kalshi or Polymarket market (`prediction_markets`, `prediction_market`) | `external-api.kalshi.com`, `gamma-api.polymarket.com` | Requests for a page of public markets or for one market's details. Krell reads them without a card to confirm. No key, no account, and no redirect is followed. |
| Close position on a paper run | that exchange's hosts in the first table | The public requests the tick sends for that run: its candles and, when the saved copy is missing or a day old, its instrument rules. No key, no account. |
| Open the Exchange step (Settings → Exchange keys, or the Exchange step of the live-ready path) | `api.kraken.com`, `api.coinbase.com` | Each time it opens, if the keychain holds a key for that exchange: requests signed with that key for the account's balances, open orders and recent trades. The key is not checked first: see [SECURITY.md](../SECURITY.md#trade-only-and-withdraw-capable-keys-refused). |
| Save a key in the Exchange step | `api.kraken.com`, `api.coinbase.com` | A request signed with the key you typed, asking what the key may do. The key is stored only if it can trade and cannot withdraw. |
| Live preflight | `api.kraken.com`, `api.coinbase.com` | A request signed with the key Krellbot reads for that exchange (see [SECURITY.md](../SECURITY.md#where-a-key-is-read-from)), asking what the key may do, then, if it can trade and cannot withdraw, the account's balances, open orders and recent trades. For a selected revision it can also POST a signed check of the proposed buy and stop to Kraken (`AddOrder` with `validate=true`) or a signed preview of the initial buy to Coinbase. Neither places an order. |
| Markets | `external-api.kalshi.com`, `gamma-api.polymarket.com`, `clob.polymarket.com` | Requests for public market lists, prices, order books and history, and the reads a prediction paper run makes when you check it there. No key, no account, and no redirect is followed. Only production data is read: no demo host is contacted. |
| Markets → watchlist → Start continuous capture | `external-api.kalshi.com`, `gamma-api.polymarket.com`, `clob.polymarket.com` | While the page stays open and until you stop it, one pass at a time, the next a second after the last one ends: for each provider, the details and, while it trades, the fee terms and order book of one due market on your watchlist. No key, no account, and no redirect is followed. No more than 10 requests to each provider start in any one second. It checks no paper run and reads no spot book. |
| Refresh a tracked Polymarket wallet | `data-api.polymarket.com` | A request for recent public trades sends the wallet address you chose, the page size and `takerOnly=false`. No private key or login is sent. |
| Keep the workstation open: it reads its alert list every few seconds | the SMTP server you set, `api.telegram.org`, `discord.com`, `hooks.slack.com` | For each new alert: an email, only once you turn email alerts on, and the event's label with a prompt to check Operations to each Telegram, Discord or Slack destination you enabled for that event. See [Operations chat alerts](#operations-chat-alerts). |
| Add a license key, open the pack catalogue, check out a pack or ask for a refund | `krellbot.dev` | Your license key when you add it, and the checkout and refund requests for a pack. Opening the catalogue sends no key. Never an exchange key. |
| Choose Buy subscription in a development build with an injected test store | `checkout.stripe.com` | The browser opens the test session URL. The engine sends the installation nonce only to the fake store. Default builds offer no checkout. |
| Settings → Trust & billing → Record disclosed referral attribution | `krellbot.dev` | A referral record: its kind (an exchange sign-up), the exchange you chose, the time, a random receipt id, a schema version and a fixed disclosure label. It names no pack, key or balance. It is sent whether or not telemetry is on. |
| Packs: community packs | `raw.githubusercontent.com` | Requests for the community pack index and pack files, only under the community packs repository. |
| Telemetry funnel events | `krellbot.dev` | Only while telemetry is on. |
| Connect or use a model for Krell | the provider's host, in the next table | See [AI providers](#ai-providers). |

Krell contacts these providers directly and refuses redirects. Choosing
OpenRouter's free models reads the public list even without a connection.

| Provider | Host |
| --- | --- |
| Ollama (local preset) | `127.0.0.1` |
| Anthropic | `api.anthropic.com` |
| OpenAI | `api.openai.com` |
| OpenAI, Sign in with ChatGPT | `auth.openai.com`, `api.openai.com` |
| Google Gemini | `generativelanguage.googleapis.com` |
| xAI | `api.x.ai` |
| Mistral | `api.mistral.ai` |
| DeepSeek | `api.deepseek.com` |
| Z.ai (GLM) | `api.z.ai` |
| Moonshot AI (Kimi) | `api.moonshot.ai` |
| OpenRouter, and its sign-in | `openrouter.ai` |
| A custom OpenAI- or Anthropic-compatible endpoint | the endpoint you type |

In a release that allows live trading, the workstation's live arm and the
close of a live position would also send requests signed with the exchange
key to `api.kraken.com` or `api.coinbase.com`. This release refuses both
before it reads a key.

### From the command line only

| Command | Host | What is sent |
| --- | --- | --- |
| `krellbot tick` | the scheduled tick's hosts above | As above. |
| `krellbot backtest` | `api.kraken.com`, `api.coinbase.com` | Public candles, when no `--data` file is given and none are cached. |
| `krellbot doctor` | `api.kraken.com` | `GET /0/public/Time`, to check this computer's clock. No key. |
| `krellbot keys check <venue>` | `api.kraken.com`, `api.coinbase.com` | For Kraken or Coinbase, a request signed with the key Krellbot reads for that exchange, asking what the key may do. For any other exchange, nothing is sent. |
| `krellbot setup <license key>` | `krellbot.dev` | The license key, to check it and download the catalogue. |
| `krellbot list`, `show`, `search` and `run`, when an older install saved a license key in `~/.krellbot/state.json` | `krellbot.dev`, then `krellbot.pages.dev` if `krellbot.dev` gives no answer the check can use (see [Hosts you choose](#hosts-you-choose)) | The license key, to check it. |
| `krellbot run <pack>` for a catalogue pack, when `~/.krellbot/state.json` still holds a Kraken key | `demo-futures.kraken.com` | One public `GET /derivatives/api/v3/tickers`, with no key. No order is sent and no redirect is followed. |
| `krellbot community install <id>` | `raw.githubusercontent.com` | As for community packs above. `krellbot community list` reads only this computer. |
| `krellbot mcp`, when a local MCP client calls Krell's tools | `api.hollaex.com`, `api.hyperliquid.xyz`, every candles host in the first table, `external-api.kalshi.com`, `gamma-api.polymarket.com` | The same requests as `load_candles`, `prediction_markets` and `prediction_market` in the workstation, with no card to confirm from Krellbot: the MCP client decides whether to ask you first. No key, no account. The Kalshi and Polymarket requests follow no redirect. |
| `python -m krellbot.application.observation_scheduler`, the observation scheduler in a terminal (Markets' continuous capture runs its captures from the workstation: see the table above) | `external-api.kalshi.com`, `gamma-api.polymarket.com`, `clob.polymarket.com`, `api.telegram.org`, `discord.com`, `hooks.slack.com`, and only with a spot budget above 0, `api.exchange.coinbase.com`, `api.kraken.com` | On every pass, one second apart until you stop it (a single pass with `--once`): the public reads that check up to two of your due prediction paper runs for each provider, and, for each provider, the details and, while it trades, the fee terms and order book of one due market on your watchlist. No key, no account, and no redirect is followed. No more than 10 requests to each provider start in any one second, unless you change `--kalshi-reads` or `--polymarket-reads`. With `--spot-budget N` (0 to 10, default 0, which reads no spot book), each exchange also gets its own passes, one second apart, each reading up to N due order books from the spot pairs you watch, at least a second apart: the market and book depth or level, with no account credentials and no redirect. After a pass records a watchlist move, on a thread of its own: the event's label with a prompt to check Operations to each Telegram, Discord or Slack destination you enabled for that event and set in the scheduler's environment. See [Operations chat alerts](#operations-chat-alerts). |

### Hosts you choose

These hosts are not written in the code. Krellbot contacts one only after you
set it:

- In the workstation and in `krellbot setup`, a `KRELLBOT_API` that starts
  with `https://` takes the place of `krellbot.dev` for the license,
  catalogue, checkout, refund and referral requests. Any other value is
  ignored there.
- The older license check of `krellbot list`, `show`, `search` and `run`
  tries the HTTPS origin in `KRELLBOT_API` first. It accepts a trailing
  `/api` for compatibility and ignores plain HTTP overrides. Next it tries
  the address saved in `~/.krellbot/api-base` as written, then `krellbot.dev`, then
  `krellbot.pages.dev`. It sends the license key to each in turn until one
  answers with JSON, or with an error whose JSON body gives a `status`.
  After any other error, an answer that is not JSON, or no answer at all, it
  sends the key to the next. If none answers that way, the command prints
  "License check failed" and stops.
- A custom OpenAI- or Anthropic-compatible endpoint, or a model on this
  computer, for Krell.
- The SMTP server you set for email alerts. Once email alerts are on, the
  hourly tick, the 15-minute heartbeat and the open workstation send them
  through it.
- A `url` you write into `$KRELLBOT_HOME/telemetry.json` yourself.

### Never

- The workstation page loads nothing from another host: its fonts, scripts
  and styles are served from this computer. A link you choose, such as a
  provider's sign-in page or a checkout page, opens in your browser.
- The engine does not check for updates.
- The installers in a release archive contact no host. The install command on
  the website fetches its script from `krellbot.dev`; that script is not in
  this repository.

## Operations chat alerts

All destinations start off. In **Operations → Notifications**, expand a destination,
choose individual event types and save. Clear its selections and save to stop.
Set the destination in the environment of each workstation or scheduler that
should send, then restart that process. A configured destination means its
address passed local validation. Check **Delivery** for provider acceptance.

| Destination | Environment variables | HTTPS host |
| --- | --- | --- |
| Telegram | `KRELLBOT_TELEGRAM_BOT_TOKEN` and `KRELLBOT_TELEGRAM_CHAT_ID` | `api.telegram.org` |
| Discord | `KRELLBOT_DISCORD_WEBHOOK` | `discord.com` |
| Slack | `KRELLBOT_SLACK_WEBHOOK` | `hooks.slack.com` |

Treat the entire webhook URL as a secret. Telegram uses its Bot API sendMessage
endpoint. Discord and Slack use their incoming webhook URLs. Krellbot sends the
selected event label and a fixed prompt to check Operations. Market IDs, private
notes, positions and account details stay local. There are no redirects or
inbound commands. Delivery is independent of telemetry. A failed channel can
retry on a later pass after 60 seconds. A transport failure after acceptance
can produce duplicates.

The watchlist event compares two successive observations for the same watched
contract. A change of at least ten percentage points in the YES bid/ask midpoint
qualifies. Empty or crossed books supply no evidence. Operations lists the
latest qualifying move per contract for 24 hours. Enabling a notification
does not start data collection.

Each saved capture of a watched market, by the observation scheduler or by a
capture or Discovery scan in the workstation, compares its newest two readings
only when Discovery would compare them: public data on the same terms,
condition and token pair, captured one interval apart while the market trades,
both books two-sided and neither crossed nor stale, and both taken after you
saved the market. A first capture after you save it, a missed interval, a
failed read and a closed or settled market compare nothing. As in Discovery, a
market that a sealed forecast split withholds records no move until the split
is revealed, and no market records one while the split cannot be read. See
[ADR 0829](adr/0829-replay-withheld-markets.md). A capture writes its move
under the watchlist's lock, so saving or removing a market at that instant
answers 409 `watchlist_busy` ("Watchlist busy."), and the watchlist shows
"Watchlist unavailable. Reopen it to check what was saved." Try again.

A move is delivered like any other alert: to desktop and email when you turn
them on, and to each chat destination that chose the event. A desktop
notification or an email names the provider and the market ID, as for any
alert that names a market. Chat gets only the label. Krellbot notes beside the
move each destination it was sent to, and never sends it there again. A chat
send is noted before it begins and never retried, so a send that fails, times
out or is cut off by a crash or restart is lost rather than repeated, and its
failure does not hold that destination back for the usual minute. When no
other alert waits for that destination, **Delivery** then says that watchlist
moves are sent once and not retried. Desktop and email are noted once a send
succeeds. Like any alert, a failed desktop or email send is retried, and holds
that channel back for a minute, for every alert kind and in every process. So
does a failed chat send from a process that does not have that destination
set, which contacts no host.

Krellbot checks the move again before each send. It is not sent once you
acknowledge it, while the file of acknowledgements or the note of destinations
beside the move cannot be read, once a later move of the same market replaces
it, or once you remove the market from the watchlist, which also removes the
move and its notes. A removal or an acknowledgement in the instant before a
send starts does not stop that send. While a sealed forecast split withholds
the market, or an event the move's readings named, Operations lists no move
for it and nothing sends it, even one recorded before the split was sealed.
Those events are read from a second note, written with the move, which matters
only while a split is sealed: then a move whose note of events is missing or
cannot be read is held back too. While the split cannot be read, no move is
listed or sent. Once the split is revealed, a move still within its 24 hours
is listed again and sent to each destination that does not have it.

The observation scheduler sends the moves its passes record on a thread of its
own, to the chat destinations set in its environment, so a slow or failing
chat host delays no capture or paper check. While another process is sending
alerts, it tries again each second for five seconds. Ctrl+C stops the
scheduler once that thread has finished. A chat request there gives up when
its host is silent for 4 seconds, and the thread stops waiting for another
process after five seconds. A capture or scan in the workstation contacts only
the provider, and the workstation's alert read sends its moves. A move left
waiting, because no running process has the destination set, another process
kept sending, or a failure in the last 60 seconds holds the channel back, goes
with the next workstation alert read, tick or scheduler pass that records a
move, from a process that has the destination set. A move not sent within its
24 hours in Operations is never sent.

A desktop or email edit leaves chat subscriptions unchanged. When editing chat
from multiple windows, refresh before retrying a refused save and review the
current selections. Krellbot never retries a subscription change for you.

For local API clients, `GET /api/v1/notifications` returns `chat_revision`.
Include that integer with a replacement `chat_events` in the PUT request.
Omit both fields when changing other settings. If the revision is missing
or stale, or another writer holds the settings lock, the response is 409 and
none of the patch is saved.
