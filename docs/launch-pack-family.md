# The DCA launch fixture and the catalogue subscription

Krellbot’s maintained catalogue costs **$39 a month**. Enter a subscription
key in **Settings → Trust & billing → Redeem activation key** and select
**Redeem**. Free starters, community packs and packs you write stay free.

The initial subscription purchase has a 14-day refund window. Stripe
processes refunds. A full refund revokes the entitlement. Cancellation
through Stripe’s billing portal keeps access through the paid period.
Statutory consumer rights still apply. See [paid disclosures](paid-disclosures.md).

## What the DCA example demonstrates

The earlier single-pack checkout design used `paid-launch-dca` as its
example. Only tests supply that fixture. It is neither shipped nor offered
for individual purchase. The built-in `mode-dca` remains available.

The example uses the same long-only teaching strategy as the built-in
mode. It buys once while flat, sizes that position using `risk.max_account_pct`
of equity and holds it until its stop. The passage of another bar alone
does not add to an open position. See [trading modes](trading-modes.md).

## What the tests verify

`krellbot.packs.launch_family` and `tests/test_launch_pack_family_honesty.py`
check that the fixture makes no returns promises, labels backtest and
fixture results, and describes packs as tools, not personalized
advice. The signed catalogue entry’s `pack_sha256` must match the bytes
installed by the test. These checks use no payment processor or live orders.

## Catalogue metadata

Closed entry shape (additive honesty fields beyond the M5 free/paid wire
cache):

| Field | Meaning |
| --- | --- |
| `id` | `paid-launch-dca` |
| `tier` | `paid` |
| `description` | Honesty paragraph (not advice; fixture/backtest; no returns) |
| `pack_sha256` | Hex sha256 of canonical pack bytes |
| `disclosures.not_personalized_advice` | must be `true` |
| `disclosures.no_returns_promises` | must be `true` |
| `disclosures.fixture_backtest_labeled` | must be `true` |

Fixture used by tests: `tests/fixtures/catalogue/launch_pack_family.json`.
