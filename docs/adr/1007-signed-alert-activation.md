# 1007 · Signed local alert activation

**Context** The alert preview leaves runs untouched. A hosted TradingView
webhook cannot reach the workstation, which listens on loopback only.
[ADR 0027](0027-tradingview-inbound.md) requires loopback, HMAC-signed,
opt-in, rate-limited, journaled, paper-only intake.

**Options** Expose a callback, treat an alert as an order, or let a sender
on this computer that holds a signing key arm one chosen paper revision.

**Decision** `/api/v1/alerts/tradingview` runs the workstation's Host,
Origin, session and CSRF gates first, then its own checks: a loopback peer
with no proxy headers or query, at most 12 requests per rolling minute per
process (accepted or refused), exactly one `X-Krellbot-Signature` of 64
lowercase hex digits, `Content-Type: application/json` and at most 4 KiB.
It exists only while Tailscale Serve is off. File and keychain work runs off
the event loop. Every answer is `no-store`, and every refusal has a stable
code and a fixed sentence.

The revision, rule and starting cash come from environment variables. The
key comes only from a native OS keychain (service `krellbot:tradingview`,
user `signing-key`) as 64 lowercase hex digits, 32 bytes. It is read per
request: missing, malformed or held in another kind of store means off, and
a new key applies from the next request. It never reaches a file, log,
journal or answer.

The signature is HMAC-SHA256 over `tradingview.paper.v1`, the revision, the
starting cash as configured and the current entry-freeze generation, each
followed by a newline, then the exact body bytes. It is compared in constant
time before the body is parsed. The alert must then be an entry for the
configured rule and market, at most 60 seconds old and not in the future by
the workstation clock.

Under a home lock, a per-rule record keeps the newest handled alert time.
An alert at or before it is refused, across restarts and processes. The
record is written as pending before the arm and completed with its answer.
The arm goes through `PaperService.arm`, as a person's arm does, on an
immutable copy of the verified revision and bound to the signed generation.
Freeze, loss limits, policy, restore fences, reservations and paid-pack
checks apply unchanged. Its answer, armed or refused, is journaled by
`tradingview` with the alert's fingerprint and time.

**Consequences** An entry alert can only arm the one configured paper
revision. It never places an order, changes an existing arm or balance,
skips the tick or touches live. A freeze or release voids every earlier
signature. Refusals before the arm consume nothing; once the arm has
answered, the alert is spent. After a crash before the pending record,
nothing happened and the alert can be sent again while fresh. After a crash
past it, the alert is spent, the arm stands only if it was saved, the record
stays pending and the receipt may be missing, so check Paper. A wrong
workstation clock refuses fresh alerts as stale or future; setting it back
never lets an alert through twice, because the record compares alert times.
The rate limit is kept in memory: a restart clears it, and the record still
refuses replays.
The key authenticates only the local sender. Its owner must authenticate
upstream messages. Hosted TradingView still cannot deliver directly.

**Reversal** Delete the keychain entry, or unset the variables and restart.
The journal and the per-rule records remain. Current paper runs stay under
normal supervision.
