# Candle fixtures

- `kraken_XXBTZUSD_60_synthetic.csv`, `kraken_ETHUSD_60_synthetic.csv`, `kraken_SOLUSD_60_synthetic.csv` are synthetic, not market data: 300 hourly bars each in Kraken's OHLCVT CSV shape (time in seconds, open, high, low, close, volume, count), from 2026-01-05T00:00Z, priced by two fixed sine waves and a small drift around 50000, 2500 and 100. No randomness, so every run is identical. Journey J9 (`frontend/journeys/j9-krell-first-session.journey.ts`) imports them with `krellbot data import kraken-ohlcvt`.
