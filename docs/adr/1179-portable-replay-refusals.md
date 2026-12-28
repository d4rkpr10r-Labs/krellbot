# 1179. Carry fixed replay refusal reasons across workstations

A valid prediction replay may refuse a missing recorded book or a standing
limit that no longer fits the price grid. The draft must retain that exact
decision without giving step codes a channel for private text.

The original branch added `no_recorded_book`, `off_grid_limit` and
`no_conservative_price_limit` to an existing draft enumeration. Current main
accepts any manifest-shaped step code. The refreshed patch restricts draft
status, reason and intent to the codes the engines can produce, including the
three refusal codes and the current spot and prediction outcomes. It rejects
historical drafts containing unrecognized codes. The original experiment can
still be verified locally with its inputs because the private manifest schema
retains its original code format.

Both draft directions use the same enumeration. A draft carries neither the
original book, pack text nor provider identifiers. Verifying it requires the
local inputs. Older enumerated readers may refuse a newly supported reason.
Removing the draft enumeration restores the previous behavior of accepting
any manifest-shaped code without changing private manifest bytes.
