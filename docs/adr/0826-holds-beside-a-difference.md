# 0826 · Keep each hold readable beside the difference that decides its bar

**Context** A paged comparison already marks every hold a paper tick or
the replay recorded, and lists it, even on a bar where the two runs
read different signals or held different positions (ADR 0810). The
selected bar's **Journal** evidence showed only the bar's gate, and a
bar that a different signal or position decides has none, so opening
such a block showed the difference and not the hold. The bar's
`gate.journaled` also carried the tick's recorded value as it was: text
an older, newer or damaged record held where a code belongs reached
both the paged answer and the newest-1,000 view, while its marker and
block already read `unknown`. The `invalid_nonce` sentence told the
reader to check the computer clock, a cause the record cannot show:
only Kraken's refusal records the code, and a home's request numbers
only rise.

**Options** Add a second hold field to each bar; repeat the gate's
words for every hold; or read the holds the bar's refusal markers
already carry. For the gate code: leave it raw, drop it, or name it
only when its field can record it.

**Decision** The **Journal** evidence lists each refusal marker on the
bar as "Paper hold" or "Replay hold", its reason in words and its rule,
in place of the gate line, which says the same and shows only when a
bar has no such marker. `gate.journaled` names the code only when the
gate's field can record it in this build (`FIELD_CODES`) and reads
`unknown` otherwise, on every read. The classification still compares
the recorded value, so an unknown code never agrees with the replay's
rule. `invalid_nonce` says the venue rejected the request number and
that the record does not show why.

**Consequences** One bar reads one set of holds in its markers, its
block and its evidence. The newest-1,000 view now changes for such a
code, which ADR 0810 kept byte for byte; nothing else in it changes.
The work stays one lookup per bar. The comparison still reads one gate
per decision, the first in its fixed order (the kill switch first), so
a bar shows at most one paper hold and one replay hold. Paper evidence and the replay are simulated on this machine,
never live results or market performance.

**Reversal** Show the gate line alone again, publish the recorded value
in `gate.journaled`, and restore the earlier `invalid_nonce` sentence.
Nothing is written, so no recorded history changes.
