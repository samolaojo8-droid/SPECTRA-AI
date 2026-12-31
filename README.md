# SPECTRA-AI

## Telegram QUICK SCAN

The Telegram main menu includes **QUICK SCAN — NORMAL + OTC**. It discovers the current Pocket Option DEMO asset catalogue, checks up to ten eligible assets per market (up to twenty total), and analyses them concurrently using the unchanged four-component baseline:

- EMA 20 / EMA 50 price-and-trend alignment
- RSI 14 momentum confirmation
- Confirmed five-candle Williams Fractal market structure

Only assets passing all four checks can be returned. If none qualify, QUICK SCAN reports that no setup is ready; it never relaxes the strategy to force a signal.

The default minimum verified payout is 80%. It can be changed with the `QUICK_SCAN_MIN_PAYOUT` environment variable (integer 0–100). Candidates are ranked by the latest verified payout after the scan, not by an estimated win probability. Payout is not evidence of a trading edge.

QUICK SCAN is read-only and DEMO-only. It places no orders and does not enable real-money execution.
