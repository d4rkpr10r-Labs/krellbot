# 0612 · Explain discovery with comparable recorded books

A favourite's last trade can be old. Ranking on an unrelated contract's
price or replacing a missing book with zero can suggest a move that never
occurred. Use the latest contiguous run of up to twelve two-sided YES books.
Require increasing book times, open markets, matching terms and token
identities, valid grids and a current final observation. The window never
spans a capture gap. The capture after a missed interval can open it.
Older snapshots define the comparison window only.

A market moves only when its best YES bid and best YES ask both moved five
percentage points or more in the same direction across the window. A change
on one side only, such as a wider spread, is not a move. The feed ranks by
the smaller of the two moves when both went the same way, and by zero when
they did not. New and closing soon use 24-hour windows on the native
contract clock. These are filters, and cannot be interpreted as forecasts.

Trial a fixed neutral scenario against those exact frames in the existing
temporary replay home. Creating an ongoing run automatically would choose
a forecast on behalf of the operator. The trial names the last capture of
the window it shows, so later captures do not change that window. Refuse
changed or stale evidence. A named window still expires 60 seconds after its
last capture. The digest binds the scenario to the tape seen by the operator.
No strategy or forecast survives replay.

To reverse, remove the discovery routes and selected-market capture option.
The standard archive remains usable by capture and replay.
