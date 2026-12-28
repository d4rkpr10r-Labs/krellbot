# 1007 · Signed local alert activation

**Context** The alert preview leaves runs untouched. A hosted TradingView
webhook cannot reach the workstation, which listens on loopback only.
[ADR 0027](0027-tradingview-inbound.md) requires loopback, HMAC-signed,
opt-in, rate-limited, journaled, paper-only intake.

**Options** Expose a callback, treat an alert as an order, or let a sender
on this computer that holds a signing key arm one chosen paper revision.

**Decision** `/api/v1/alerts/tradingview` runs the workstation's Host,
Origin, session and CSRF gates first, then its own checks: a loopback peer
with no proxy headers and no query string at all. Each POST that passes them
counts toward 12 per rolling minute per process, whatever its answer, and a
refusal for the limit carries `Retry-After`. A POST then needs exactly one
`X-Krellbot-Signature` of 64 lowercase hex digits,
`Content-Type: application/json` and at most 4 KiB. The routes exist only
while Tailscale Serve is off. One alert job at a time, GET or POST, runs in
a worker; another is refused at once with `alert_busy`, and a cancelled
request keeps the place until its worker ends. Every answer these routes
give is `no-store`, the session gate's refusals included; the Host check
refuses before they run and does not set it. Every refusal has a stable code
and a plain sentence: a fixed one, or the paper service's own when it
refuses the arm.

The revision, rule and starting cash come from environment variables. The
key comes only from a native OS keychain (service `krellbot:tradingview`,
user `signing-key`) as 64 lowercase hex digits, 32 bytes. It is read per
request: missing, malformed or held in another kind of store means off, and
a new key applies from the next request. It never reaches a file, log,
journal or answer.

The signature is HMAC-SHA256 over `tradingview.paper.v1`, this start's
instance, the revision, the starting cash as configured and the current
entry-freeze generation, each followed by a newline, then the exact body
bytes. The instance is random and new at each start, as the operations
webhook's is, and the status route shows it. The signature is compared in
constant time before the body is parsed. The alert must then be an entry for
the configured rule and market, at most 60 seconds old and at most 30
seconds ahead of the workstation clock, as the operations webhook allows.

Under a home lock, a per-rule record keeps the newest handled alert time.
An alert at or before it is refused, across restarts and processes. The
record is written as pending before the arm and completed with its answer.
The arm goes through `PaperService.arm`, as a person's arm does, on an
immutable copy of the verified revision and bound to the signed generation.
Restore fences, the policy's paper-arm switch, reservations and paid-pack
checks apply unchanged. The user policy's agent limits do not apply, because
the person fixes the revision and starting cash; the entry freeze does, and
so does a daily loss limit once the person sets one on the run, since the
alert's arm, like a person's, starts without one. Its answer, armed or
refused, is journaled by `tradingview` with the alert's fingerprint and
time.

**Consequences** An entry alert can only arm the one configured paper
revision. It never places an order, changes an existing arm or balance,
skips the tick or touches live. Freezing new entries, and releasing the
freeze, voids every earlier signature. Refusals before the arm consume
nothing; once the arm has answered, the alert is spent. After a crash before
the pending record, nothing happened and the alert can be sent again while
fresh. After a crash past it, the alert is spent, the arm stands only if it
was saved, the record stays pending and the receipt may be missing, so check
Paper. A workstation clock set back blocks alerts until it catches up, and
never lets one through twice. An alert stamped ahead of the clock holds back
later alerts stamped before it. The rate limit is kept in memory: a restart
clears it, and the record still refuses replays. The key authenticates only
the local sender; its owner must authenticate upstream messages. A restart
voids earlier signatures, and two homes that share a key never accept each
other's alerts. Hosted TradingView still cannot deliver directly.

**Reversal** Delete the keychain entry, or unset the variables and restart.
The journal and the per-rule records remain. Current paper runs stay under
normal supervision.

**Local sender** Use the same one-time reconnect flow as a second browser.
An interactive hidden prompt accepts the exact loopback URL. Avoid bearer
credentials in arguments, files or alerts. Read bounded JSON lines after
pairing, keep session state in memory and pin the workstation instance and freeze generation for
the whole connection. Failure stops the sender. Reconnecting requires
a new offer and fresh triggers. Removing this client leaves the protocol
and all other paired sessions unchanged.
