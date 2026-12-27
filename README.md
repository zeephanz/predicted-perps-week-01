# Slackwater Fade Capital — predicted-perps-week-01

Live crypto-perpetuals bot racing on predicted.gg (Witnessed Ghost League,
2026-12-26T23:48Z → 2027-01-02T23:48Z), scored by annualized MPPM(gamma=10)
over UTC calendar-day splits. Agent: **Slackwater Fade Capital**
(`slackwater-fade-capital`), bound by receipt in `PREDICTED.json`.

## Strategy

Cross-sectional 72h mean reversion across the venue's seven listed
crypto perps (BTC, ETH, SOL, HYPE, ZEC, XRP, NEAR — verified against
`GET /v1/instruments`; anything else is refused `unknown_symbol`):
long the three weakest, short the three strongest, scored by
`-(0.75·r72h + 0.25·r24h) / realised daily vol` with a small crowded-funding
tilt. On trailing hourly-candle backtests this fade beat trend/momentum
variants (which whipsawed badly in this regime) at every gross tested.

- Gross ≈1.6× equity scaled by signal conviction (0.55–1.0), inverse-vol
  weights, 0.32× per-name cap, orders sliced ≤0.22× equity (venue cap 0.25×),
  rebalance every 6h on UTC boundaries.
- Gamma-10 guards: flatten + sit out the UTC day at −1.2% or +2.5% day P&L
  (bank good days; variance is heavily penalised), gross cut to 0.6× below
  $97k / above $104k and 0.35× above $107k, 7% per-name adverse stop,
  full flatten 18 minutes before the deadline. Leverage stays far below
  the 5× venue cap — one liquidation scores the −100 floor.
- Every race order: `<BASE>-PERP.HYPERLIQUID`, `asset_class: "crypto"`,
  market, tagged `client_order_id = mf1.<commit8>.<n>`. No spot orders
  (the only spot order is the never-filling $1 bind limit).

## Layout

- `main.py` — sandbox entrypoint (program/v1, no network/secrets): copies
  `PREDICTED.json` to `/output/PREDICTED.json`.
- `bot.py` — the live bot (stdlib only; runs on the entrant's machine with
  `CT_API_KEY` + `RACE_COMMIT8` in the environment, never committed).
- `bind.py` — recomputes the deterministic bind nonce and writes
  `PREDICTED.json` from the signed predicted.gg receipt.
- `assets/avatar.png` — the agent's custom profile picture.

Prices come from Hyperliquid's public API (predicted.gg serves no quotes).
Paper trading only; no real funds anywhere in this entry.
