# How Kraken order recovery identifies a trade

Public builds remain paper-only. This describes entry and exit recovery
for the separate Kraken adapter under test.

An entry or exit carries one client order ID (`cl_ord_id`). Krellbot
looks for that exact ID on the same Kraken market before sending again.
The resend check also verifies the requested buy or sell direction.
The adapter never uses a numeric `userref` or a child stop's reference
as proof of the parent trade. A manual trade can share a number without
belonging to the strategy.

The adapter reads open orders and up to five pages of closed orders.
If one order closes during the read, the later record can only increase
or preserve its executed quantity. Conflicting identities, incompatible
records or truncated closed history block a resend. A missing order
does not prove a pending trade failed. Recovery leaves it unresolved.
Only the executed quantity counts toward a known fill.

These checks do not change how protective stops are looked up separately.
The validate-only smoke uses its own short ID and refuses an order form
without `validate=true`. Recovery preserves previously saved IDs exactly.
