# Edge search after the frozen holdout

The candidate list was fixed in `edge_search.py` before any fresh-window win rate was computed. Development is every real 1-minute bar before the existing holdout. That holdout was not used to train, to choose, or to confirm. Confirmation is only candles after 11 Dec 2026 15:02 BRT.

Tick history is not on the public candles endpoint, so there is no microstructure from the live socket.

Fresh window: 2026-12-11T15:03:00-03:00 to 2026-12-11T21:45:00-03:00 (403 minutes).

## What was tried

Rules: fade the last bar, follow the last bar, streaks of 2/3/4/5, a 3-streak with a 5-minute expiry, position in the 20-bar range, fade only wide bars, and a both-down / both-up cross-asset reversal versus BTC (ETH for BTC).
Models, walk-forward, labels purged by the expiry: L2 logistic and a small gradient booster on multi-timeframe returns, volatility, range position, wick/body, São Paulo hour and weekday, streak, and the leader's last 1- and 5-minute return. A logistic with three interactions. Expiries 1, 2, 3, 5 and 15 minutes. A trade is taken only when predicted P(up) is outside 0.52, 0.55 or 0.58.
34 specs. Choice rule, fixed beforehand: highest Wilson lower bound on development, with at least 200 decisive trades.

## Best candidate

**hgb_h15_t0.52**

- Development: 184922 decisive trades, win rate 50.29%, Wilson 95% 50.06% to 50.51%, EV at 80% payout -0.0944 US$ per trade.
- Fresh window: 0 decisive trades, win rate —, Wilson 95% — (no trades), EV at 80% payout None.
- PBO on development blocks: 0.9016393442622951. Deflated Sharpe of the fresh result, using the 34 development Sharpes as the trial set: 0.000.

The development win rate is 50.29%. That is the highest Wilson lower bound in the list only because the sample is large. It is about five points under the 55.56% break-even, and the EV is negative. PBO is 0.90: the spec that looks best inside a development block usually falls below the median on the blocks left out.

On the fresh window the fitted models mostly stayed inside the 0.52 band and did not trade. The rules did trade. The strongest of those readings, which was not the pre-chosen winner and was below 50% in development, is a 4-bar streak: 420 trades, win rate 53.81%, Wilson 49.03% to 58.52%, EV −$0.031. A 3-bar streak held for 5 minutes: 899 trades, 53.39%, Wilson 50.12% to 56.63%, EV −$0.039. Every one of those lower bounds is under 55.56%, and every EV is negative.

## Verdict

Nothing clears break-even. The development winner was hgb_h15_t0.52. On the fresh window its Wilson interval is — (no trades) on 0 trades. No pre-registered spec has a fresh Wilson lower bound above 55.56% with at least 200 trades.

## How much data a real edge would need

Wilson lower bound above 55.56%, if the true win rate were exactly the value below and the observed rate matched it:

- True win rate 56.00%: about 47985 decisive trades.
- True win rate 57.00%: about 4529 decisive trades.
- True win rate 58.00%: about 1582 decisive trades.
- True win rate 60.00%: about 471 decisive trades.
- True win rate 62.00%: about 225 decisive trades.

This fresh window can produce at most about 4028 one-minute decisions across 10 assets. That is enough to notice a win rate near 60%, and too short to certify a 56% edge.

No stake increase, martingale, or Kelly. Nothing here was applied to the live app.
