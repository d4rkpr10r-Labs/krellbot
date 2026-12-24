# Subscription refunds and cancellation

The initial **$39 a month** subscription purchase has a **14-day refund
window**. Stripe processes refunds. A full refund revokes the associated
entitlement. Your statutory consumer rights still apply.

Use Stripe’s billing portal to cancel or manage payments. Cancellation
keeps access through the end of the paid period. The older checkout form
cannot cancel or refund a subscription.

## Existing individual pack purchases

For a pack bought through Checkout, open **Settings → Trust & billing**
and enter the pack ID in the refund form. The following steps apply only
to those individual purchases.

1. The workstation POSTs the catalogue SKU to
   ``/api/v1/checkout/refund`` (session + CSRF + loopback Origin).
2. An injectable payment transport asks the cloud processor to refund.
   Tests use a fake processor only — no real processor keys ship in the
   repo.
3. On success the local SKU entitlement is **revoked** (removed from
   ``catalog/sku-entitlements.json``), the purchased catalog row is
   dropped, the checkout claim cache is cleared, and a journal audit
   row is appended:

   - ``kind``: ``entitlement``
   - ``detail.event``: ``entitlement_revoked``
   - ``detail.source``: ``refund``

4. On transport failure the entitlement, license cache, armed config,
   and export paths are left untouched. Billing failure must not block
   exits or historical export (`docs/product-direction.md`).

See [paid disclosures](paid-disclosures.md) for the subscription terms.
