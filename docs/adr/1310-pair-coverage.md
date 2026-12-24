# 1310 · A pair needs opposing asks before it reads as the same bet

**Context** The shortlist called an approved pair equivalent once both captures were current. A current capture can still have a book with no asks, so a pair could read as the same bet with no price in either direction. The study and the shortlist already refuse a capture that does not settle in its own venue's cash (ADR 1304, ADR 1307).

**Options** Keep equivalence to the review and the captures, add missing asks to the blocked fields, or require opposing asks for equivalence and leave the review as it is.

**Decision** A candidate is equivalent only when its exact terms are approved, both captures are current and one direction has an ask on each venue: Kalshi YES with Polymarket NO, or Kalshi NO with Polymarket YES. An ask counts whatever its fee status, because missing, unversioned or expired fee terms leave the cost unknown, not the price. Orientation stays same only for an equivalent pair. Missing asks are not a blocked field, so they never stop an approval and never revoke one. The panel says **No opposing asks** and still offers the study for an approved pair with both captures current. The study then shows what the leg that fills would leave exposed. The panel works out the same rule from the quotes and shows nothing from an answer that breaks it.

**Consequences** Fewer pairs read as the same bet, and a thin book can change that from one capture to the next. No review is deleted. Nothing places an order or saves a result.

**Reversal** Remove the ask condition from `scan` and from the panel's shortlist check. Reviews, captures and saved runs need no change.
