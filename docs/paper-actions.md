# Choosing a paper control

| Action | Scope | New buys | What continues |
| --- | --- | --- | --- |
| Pause new buys | One run | Held until resumed | Position checks, protective exits and event settlement |
| Resume new buys | One paused run | Fresh decisions only, subject to all risk checks | Position checks, protective exits and settlement |
| Stop a run | One run | Ended for this run | A held spot position keeps an exit manager. Event positions continue to settlement. |
| Freeze new entries | All spot, Kalshi and Polymarket runs in the home | Blocks arm, resume and purchase | Pause, stop, recording, research, reconciliation, exits, manual close and settlement |
| Release the freeze | Whole home | Only otherwise eligible runs can buy | Local holds and stopped states remain |

Stopping a run leaves its holdings in place. To sell a paper spot position immediately use the separate close action. Closing also holds new buys. Resuming clears that hold. A stopped run cannot resume. A new run has a separate identity. Repeating an event arm with the same ID and pack returns its existing state.

A local pause or stop that saves before a buy commits prevents it. A purchase that already committed stays on the ledger. Scheduled buys follow the same rule. A scheduled buy held by a pause, stop or freeze is skipped, and a later resume or release does not make it up. If a buy or another change to your runs is still being saved after 5 seconds, a spot pause or stop is refused. An event run's pause or stop is refused at once while a check is running. A refused pause or stop changes nothing. Try again. A spot buy that cannot read its prices, or is still waiting for another change after 5 seconds, skips that bar. The next check does not try that bar again, and the journal gives no reason. A scheduled buy skipped this way shows as `not_filled`. Krell confirmations and opted-in MCP actions obey the same spot controls as workstation commands. The CLI command `disarm` stops a run. The CLI command `stop` changes its protective price.
