# Reproducing the paper regression cases

Run `python -m pytest -q tests/test_n1_runs_sheet.py` in the repository test environment.
The spot case replays 24 synthetic Coinbase ETH-USD ticks. At index 10 a raised
paper stop leaves the simulated account flat while the historical model remains long.

The event probe engages the entry switch in an isolated home before submitting a
forecast to the authenticated local API. It reads back the stored runs and fills
after the attempt. Venue responses and clocks are fixtures. No account, keys or
public data connection are used.

The baseline at 19cf7ca admitted five simulated YES contracts at 0.50 on Kalshi
and five NO at 0.40 on Polymarket despite the switch. These are regression
observations. The required behavior under the freeze is zero new arms and zero
new fills on both providers. R-02 changes the expectations at the same time as
the guard. Existing positions must still reconcile and settle once.
