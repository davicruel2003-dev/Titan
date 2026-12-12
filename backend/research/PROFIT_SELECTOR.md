# Profit selector

The policy list was fixed before the post-21:45 window was scored. Development uses only bars before the old holdout. The old holdout and the already inspected stretch through 11 Dec 2026 21:45 BRT were not used to train or to choose.

Fresh window after 21:45 BRT: 18 minutes, 2026-12-11T21:46:00-03:00 to 2026-12-11T22:03:00-03:00.

## Selector

For each asset, when no paper trade is open, score expiries 1, 5, 15 and 30 minutes. Predicted EV per $1 uses a calibrated P(up): buy if that EV is higher, otherwise sell. Take the expiry with the largest predicted EV, and skip when none clears the margin. Stake stays $1.

Profit-max choice on development: **skip** (PnL $0). Every active policy has negative total PnL. The least-bad active policy, logistic Platt with a $0.05 EV margin across all four expiries, still loses $194.20 over 2,479 trades (mean EV80 −0.078).

### Development by expiry (logistic + Platt, trade when predicted EV > 0)

| Expiry | Trades | Win rate | Wilson 95% | EV 80% | EV 85% | EV 92% |
|---|---:|---:|---|---:|---:|---:|
| 1m | 3575 | 50.38% | 48.73% to 52.04% | -0.091 | -0.067 | -0.032 |
| 5m | 3544 | 51.27% | 49.61% to 52.92% | -0.076 | -0.051 | -0.015 |
| 15m | 3511 | 49.73% | 48.07% to 51.38% | -0.105 | -0.080 | -0.045 |
| 30m | 4111 | 50.16% | 48.63% to 51.69% | -0.097 | -0.072 | -0.037 |

### Least-bad active policy (not selected; it still loses)

- Development win rate 51.19%, Wilson 49.22% to 53.16%.
- Development bootstrap 95% CI on mean EV at 80%: -0.113 to -0.044.
- $20 path on development, fixed $1: final 0.60, min 0.60, max drawdown 25.00, reached $120: False.
- Bootstrap order of those trades: P(reach $120) 0.00%, P(ruin) 100.00%.
- Fresh window: 0 trades, win rate —, Wilson —, EV80 —, bootstrap CI — to —.

### Fresh window by expiry, same single-expiry rules

| Expiry | Trades | Win rate | Wilson 95% | EV 80% |
|---|---:|---:|---|---:|
| 1m | 0 | — | — | — |
| 5m | 0 | — | — | — |
| 15m | 0 | — | — | — |
| 30m | 0 | — | — | — |

PBO on development blocks: 0.500 over 70 combinations. Deflated Sharpe of the fresh trades, with 19 development trial Sharpes: 0.000.

## Verdict

Do not put a selector in the app. Every pre-registered policy loses money on development, so the profit-maximizing choice is to skip. The least-bad active policy was select_logit_platt_m0.05: 2479 trades, win rate 51.19%, EV80 -0.078 per $1, total PnL -194.2. The fresh window is 18 minutes, under the 360-minute bar set before looking, so it cannot confirm a profit.

## If we keep collecting

Keep the service awake and append one row per decision, forward only: time, asset, calibrated P(up) at 1m/5m/15m/30m, chosen expiry or skip, entry price, and the settled win/loss. Do not refit on that log until the week is closed. A true win rate of 58% (EV about +$0.04 at an 80% payout) needs about 1582 decisive trades before the Wilson lower bound can clear break-even; 60% needs about 471. At the development trade rate, log settled outcomes until that count, then run one confirmation. The current post-21:45 window is too short for that test.

No martingale, Kelly, or stake increase. The live app was not changed.
