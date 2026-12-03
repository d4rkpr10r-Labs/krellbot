# Public REST observations

These are reduced observations of Kalshi public REST data retrieved on 2026-12-03. The earlier M43 proposal described a 2026-11-30 observation. Its raw responses were unavailable in this checkout.

- `series-public.json` keeps the identity, category, fee, and settlement-source fields of [the KXHIGHNY series](https://external-api.kalshi.com/trade-api/v2/series/KXHIGHNY).
- `combination-public.json` keeps the identity, quote grid, lifecycle, and leg fields of a combination returned by [the markets feed](https://api.elections.kalshi.com/trade-api/v2/markets?limit=1). The response has been wrapped as a single market and secondary boilerplate removed. Discovery uses this fixture to exercise the combination exclusion.

The ordinary binary market and order books in the fake transport tests are synthetic. All dates and prices are fixture values.
