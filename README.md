# SPECTRA-AI

## Telegram QUICK SCAN

The Telegram main menu includes **QUICK SCAN — NORMAL + OTC**. It discovers the current Pocket Option DEMO asset catalogue, checks up to ten eligible assets per market (up to twenty total), and analyses them concurrently using the unchanged four-component baseline:

- EMA 20 / EMA 50 price-and-trend alignment
- RSI 14 momentum confirmation
- Confirmed five-candle Williams Fractal market structure

Only assets passing all four checks can be returned. If none qualify, QUICK SCAN reports that no setup is ready; it never relaxes the strategy to force a signal.

The default minimum verified payout is 70%. It can be changed with the `QUICK_SCAN_MIN_PAYOUT` environment variable (integer 0–100). Candidates are ranked by the latest verified payout after the scan, not by an estimated win probability. Payout is not evidence of a trading edge.

QUICK SCAN is read-only and DEMO-only. It places no orders and does not enable real-money execution.


### Price and candle synchronization

Before QUICK SCAN publishes a directional signal, it requests a separate live
price tick from the Pocket Option DEMO stream for the exact NORMAL or OTC
asset. The tick must match the requested provider symbol and be no more than
3 seconds old when verified. If no fresh matching tick is received, the
candidate is skipped and no directional signal is issued.

The signal displays both the live Pocket Option tick and the last completed
candle close, including the tick age. The live tick is a point-in-time
reference, not a guaranteed entry fill: prices can move between quote
verification, Telegram delivery, and the next candle open. The user must
confirm that the Pocket Option chart still matches the quoted price and skip
the signal if the price has moved materially or the entry time has passed.
Candle timestamp/open-close alignment and end-to-end entry latency still
require live DEMO verification; passing unit tests does not prove them.
