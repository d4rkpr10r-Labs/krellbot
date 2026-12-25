# 1310 · A pair needs quoted opposing asks before it reads as the same bet

**Context** The shortlist called an approved pair equivalent once both captures were current. A current capture can still have no quoted ask on a side: no asks at all, a malformed or crossed book, or a minimum order that breaks the venue's own step. So a pair could read as the same bet with no price for the pair in either direction. The study and the shortlist already refuse a capture that does not settle in its own venue's cash (ADR 1304, ADR 1307).

**Options** Keep equivalence to the review and the captures, add missing asks to the blocked fields, or require quoted opposing asks for equivalence and leave the review as it is.

**Decision** A candidate is equivalent only when its exact terms are approved, both captures are current and one direction has a quoted ask on each venue: Kalshi YES with Polymarket NO, or Kalshi NO with Polymarket YES. An outcome with the status `no_depth`, `invalid_depth`, `crossed` or `quantity_rule` has no quoted ask, whatever asks its book records. Any other outcome has a quoted ask, and an ask counts whatever its size and fee status. The shortlist never uses recorded size, and missing, unversioned or expired fee terms leave the cost unknown, not the price. So a quoted ask is a price only. A study of the pair can still match nothing, for example when fee terms are missing or the size is below one step.

The label is tied to the book because each candidate carries it next to its quotes, as a statement about what was recorded at the reference time. ADR 1307 already withholds it from a pair without a current capture on each venue. When neither direction has a quoted ask on both venues, the pair has no price at that time, and a same-bet label beside the quotes would suggest one.

This changes nothing about who decides the bet. Under ADR 1303 only a local explicit review of the pair digest establishes equivalence. This rule only withholds the label and never grants it, and the approval itself is unchanged. Quoted asks are not a blocked field, so their absence never stops an approval and never revokes one. Orientation stays same only for an equivalent pair.

The panel works out the same rule from the quotes and shows nothing from an answer that breaks it. An approved pair without quoted opposing asks reads as not shown to be the same bet, and says why. The panel then says **No quoted opposing asks**, and still offers the study for an approved pair with both captures current. The study shows what each leg would fill, if anything, and what would stay unmatched.

**Consequences** Fewer pairs read as the same bet, and the label can change from one capture to the next as asks come and go. No review is deleted. Nothing places an order or saves a result.

**Reversal** Remove the ask condition from `scan` and from the panel: the shortlist check in `readCandidates`, the `opposing` check in `sameBet`, the ask reason in `hold` and the **No quoted opposing asks** caution. Then `canStudy` equals `sameBet` again and can be folded back into it. Reviews, captures and saved runs need no change.
