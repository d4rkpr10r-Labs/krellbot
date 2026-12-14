# 1179. Carry fixed replay refusal reasons across workstations

A valid prediction replay can refuse a missing recorded book. A standing
limit can also become invalid when the next observation uses a different
price grid. These decisions pass local manifest verification but the
detached draft validator rejects their reason codes.

Keep the reviewed enumeration in the v1 transfer schema. Add only
`no_recorded_book`, `off_grid_limit` and `no_conservative_price_limit`.
Free-form messages could carry private data. Replacing a refusal with a
generic code would change the ordered decision digest and lose evidence.

Both directions check the same codes. The draft retains no original book,
pack text or provider identifiers. Verifying it still requires the local
inputs. Earlier readers can reject these drafts. Removing the three codes
restores that behavior without any change to local manifest bytes.
