#!/usr/bin/env python3
"""Slackwater Fade Capital — live crypto-perps bot for predicted-perps-week-01.

Strategy (built from the campaign spec; MPPM gamma=10 over UTC day splits):
  * Cross-sectional 72h mean reversion ("fade"): long the three weakest
    liquid Hyperliquid perps, short the three strongest, scored by
    -(72h return) / realised daily volatility, with a small funding tilt
    (fade crowded funding). Backtested on the trailing weeks of hourly
    candles, the fade beat trend/momentum variants, which whipsawed.
  * Gross ~1.6x equity scaled by signal conviction, inverse-vol weights,
    per-name cap 0.32x equity, orders sliced to <=0.22x equity each
    (venue cap is 0.25x). Rebalance every 6h on UTC boundaries.
  * Gamma-10 guards: flatten and sit out the UTC day at -1.2% day P&L or
    +2.5% day P&L (bank the day; variance is heavily penalised), halve
    gross after -3% / +4% total, per-name 7% adverse stop, flatten for
    good 18 minutes before the deadline. One liquidation scores -100,
    so leverage stays far from the 5x venue cap.
  * Every race order is a <BASE>-PERP.HYPERLIQUID market order with
    asset_class "crypto" tagged client_order_id mf1.<commit8>.<n>.
    No spot order is ever sent by this bot (the bind order is separate).

Runs on the entrant's machine only; the sandbox entrypoint is main.py.
Env: CT_API_KEY, RACE_COMMIT8 (required); BOT_STATE, POLL_SEC, DRY_RUN.
Stdlib only.
"""
import json, math, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
HL = "https://api.hyperliquid.xyz/info"
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "").lower()
STATE_PATH = os.environ.get("BOT_STATE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot-state.json"))
POLL = int(os.environ.get("POLL_SEC", "300"))
DRY = os.environ.get("DRY_RUN") == "1"
DEADLINE = datetime(2027, 1, 2, 23, 48, tzinfo=timezone.utc).timestamp()
FLATTEN_AT = DEADLINE - 18 * 60
# The venue lists exactly these seven crypto perps (verified via
# GET /v1/instruments?asset_class=crypto&instrument_type=perp); orders for
# anything else are refused unknown_symbol, so the universe is this list,
# re-filtered against the live instrument list at every rebalance.
UNIVERSE = ["BTC", "ETH", "SOL", "HYPE", "ZEC", "XRP", "NEAR"]
GROSS = 1.6
NAMES_PER_SIDE = 3
NAME_CAP = 0.32
SLICE = 0.22
DAY_LOSS = -0.012
DAY_GAIN = 0.025
POS_STOP = 0.07


def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(url, body=None, headers=None, timeout=25):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"content-type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def api(path, body=None):
    return http_json(API + path, body, {"authorization": f"Bearer {KEY}"})


def load_state():
    try:
        return json.load(open(STATE_PATH))
    except Exception:
        return {"seq": int(time.time()), "day": "", "day_start_equity": 0.0,
                "halted_day": "", "last_rebalance": 0, "banned": {}, "fills": 0}


def save_state(st):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE_PATH)


def hl_meta():
    meta, ctxs = http_json(HL, {"type": "metaAndAssetCtxs"})
    out = {}
    for u, c in zip(meta["universe"], ctxs):
        if u.get("isDelisted"):
            continue
        out[u["name"]] = {"price": float(c["markPx"]), "funding": float(c["funding"]),
                          "sz_decimals": int(u["szDecimals"]), "vol": float(c["dayNtlVlm"])}
    return out


def hl_candles(coin, hours=240):
    now = int(time.time() * 1000)
    d = http_json(HL, {"type": "candleSnapshot", "req": {
        "coin": coin, "interval": "1h", "startTime": now - hours * 3600000, "endTime": now}})
    return [float(x["c"]) for x in d]


def compute_targets(meta):
    """Return {coin: weight} target weights (fraction of equity, signed)."""
    try:
        listed = {i["symbol"].split("-")[0] for i in
                  api("/v1/instruments?asset_class=crypto&instrument_type=perp&limit=200").get("items", [])}
    except Exception:
        listed = set(UNIVERSE)
    scored = []
    for coin in UNIVERSE:
        if coin not in listed:
            continue
        if coin not in meta or meta[coin]["vol"] < 2_000_000:
            continue
        try:
            closes = hl_candles(coin)
        except Exception as e:
            log(f"candles {coin} failed: {e}")
            continue
        if len(closes) < 100:
            continue
        r72 = closes[-1] / closes[-73] - 1
        r24 = closes[-1] / closes[-25] - 1
        rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - 72, len(closes))]
        dvol = math.sqrt(sum(x * x for x in rets) / len(rets)) * math.sqrt(24)
        dvol = max(dvol, 0.008)
        # Fade the 72h move (primary), fade the 24h stretch lightly, fade crowded funding.
        score = -(0.75 * r72 + 0.25 * r24) / dvol - (meta[coin]["funding"] - 0.0000125) * 24 * 1.5 / dvol
        scored.append({"coin": coin, "score": score, "dvol": dvol, "r72": r72})
    scored.sort(key=lambda s: -s["score"])
    # Always both sides (cross-sectional, as backtested): long the three
    # weakest, short the three strongest, middle name excluded. A sign
    # filter left a one-sided book whenever the whole venue trended.
    longs = scored[:NAMES_PER_SIDE]
    shorts = scored[-NAMES_PER_SIDE:]
    picked = longs + shorts
    if not picked:
        return {}, scored
    conviction = min(1.0, max(0.55, sum(abs(s["score"]) for s in picked) / len(picked) / 1.2))
    gross = GROSS * conviction
    weights = {}
    for side, group in ((1, longs), (-1, shorts)):
        if not group:
            continue
        inv = {s["coin"]: 1.0 / s["dvol"] for s in group}
        tot = sum(inv.values())
        for s in group:
            weights[s["coin"]] = side * min(NAME_CAP, (gross / 2) * inv[s["coin"]] / tot)
    log("scores " + " ".join(f"{s['coin']}:{s['score']:+.2f}(72h{s['r72']*100:+.1f}%)" for s in scored[:4] + scored[-4:]))
    log(f"targets conviction={conviction:.2f} gross={sum(abs(w) for w in weights.values()):.2f} " +
        " ".join(f"{c}:{w:+.3f}" for c, w in sorted(weights.items())))
    return weights, scored


def positions():
    d = api("/v1/positions")
    out = {}
    for p in d.get("items", []):
        out[p["symbol"]] = {"qty": float(p["qty"]), "qty_text": str(p["qty"]),
                            "avg_cost": float(p.get("avg_cost") or 0),
                            "value": float(p.get("market_value") or 0)}
    return out


def place(st, symbol, side, qty_text):
    st["seq"] += 1
    cid = f"mf1.{COMMIT8}.{st['seq']}"
    body = {"client_order_id": cid, "symbol": symbol, "asset_class": "crypto",
            "side": side, "type": "market", "qty": qty_text, "time_in_force": "gtc"}
    if DRY:
        log(f"DRY {side} {qty_text} {symbol} id={cid}")
        return True
    try:
        d = api("/v1/orders", body)
        order = d.get("order", {})
        log(f"{side} {qty_text} {symbol} id={cid} status={order.get('status')} order={d.get('receipt', {}).get('order_id')}")
        st["fills"] = st.get("fills", 0) + 1
        return True
    except urllib.error.HTTPError as e:
        log(f"order refused {side} {qty_text} {symbol}: HTTP {e.code} {e.read()[:300]!r}")
        return False
    except Exception as e:
        log(f"order error {side} {qty_text} {symbol}: {e}")
        return False


def fmt_qty(qty, decimals):
    q = math.floor(qty * 10 ** decimals) / 10 ** decimals
    return f"{q:.{decimals}f}" if decimals else str(int(q))


def trade_to(st, targets, meta, equity):
    """Move positions toward target weights; targets {} flattens everything."""
    pos = positions()
    coins = set(UNIVERSE) | {s.split("-")[0] for s in pos}
    for coin in sorted(coins):
        symbol = f"{coin}-PERP.HYPERLIQUID"
        price = meta.get(coin, {}).get("price")
        cur = pos.get(symbol, {"qty": 0.0, "qty_text": "0", "value": 0.0})
        cur_notional = cur["qty"] * price if price else cur["value"]
        tgt_notional = targets.get(coin, 0.0) * equity
        delta = tgt_notional - cur_notional
        if abs(delta) < max(700.0, equity * 0.006):
            continue
        if not price:
            log(f"no price for {coin}, skip")
            continue
        dec = meta.get(coin, {}).get("sz_decimals", 3)
        remaining = delta
        guard = 0
        while abs(remaining) >= max(700.0, equity * 0.006) and guard < 6:
            guard += 1
            chunk = max(-SLICE * equity, min(SLICE * equity, remaining))
            # Closing fully: send the exact held quantity.
            if targets.get(coin, 0.0) == 0.0 and abs(chunk) >= abs(cur_notional) - 1:
                side = "sell" if cur["qty"] > 0 else "buy"
                qty_text = fmt_qty(abs(cur["qty"]), max(dec, 8)).rstrip("0").rstrip(".") or "0"
                if float(qty_text) <= 0:
                    break
                if not place(st, symbol, side, qty_text):
                    break
                remaining = 0.0
                break
            side = "buy" if chunk > 0 else "sell"
            qty_text = fmt_qty(abs(chunk) / price, dec)
            if float(qty_text) <= 0:
                break
            if not place(st, symbol, side, qty_text):
                break
            remaining -= chunk
            time.sleep(1)


def cycle(st):
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    acct = api("/v1/account")
    equity = float(acct["equity"])
    if st["day"] != today:
        st["day"] = today
        st["day_start_equity"] = equity
        log(f"new UTC day {today} start equity {equity:.2f}")
    day_pnl = equity / st["day_start_equity"] - 1 if st["day_start_equity"] else 0.0
    meta = hl_meta()
    pos = positions()
    gross_now = sum(abs(p["value"]) for p in pos.values()) / equity if equity else 0
    log(f"equity {equity:.2f} day {day_pnl*100:+.2f}% gross {gross_now:.2f} pos " +
        " ".join(f"{s.split('-')[0]}:{p['value']:+.0f}" for s, p in sorted(pos.items()) if p["qty"]))

    if time.time() >= FLATTEN_AT:
        if pos:
            log("pre-deadline flatten")
            trade_to(st, {}, meta, equity)
        return
    if st["halted_day"] == today:
        if pos:
            trade_to(st, {}, meta, equity)
        return
    if day_pnl <= DAY_LOSS or day_pnl >= DAY_GAIN:
        log(f"daily guard hit ({day_pnl*100:+.2f}%), flatten + halt for {today}")
        st["halted_day"] = today
        trade_to(st, {}, meta, equity)
        return
    # Per-name adverse stop.
    for symbol, p in list(pos.items()):
        coin = symbol.split("-")[0]
        price = meta.get(coin, {}).get("price")
        if price and p["avg_cost"] and p["qty"]:
            adverse = (p["avg_cost"] - price) / p["avg_cost"] if p["qty"] > 0 else (price - p["avg_cost"]) / p["avg_cost"]
            if adverse >= POS_STOP:
                log(f"stop {symbol} adverse {adverse*100:.1f}%")
                trade_to(st, {c: (pos[f"{c}-PERP.HYPERLIQUID"]["value"] / equity if f"{c}-PERP.HYPERLIQUID" in pos else 0)
                                for c in UNIVERSE if c != coin}, meta, equity)
                st["banned"][coin] = time.time() + 6 * 3600
    # Rebalance on 6h UTC boundaries (and immediately on first cycle).
    slot = int(now.timestamp()) // (6 * 3600)
    if st.get("last_slot") != slot:
        targets, _ = compute_targets(meta)
        for coin in list(targets):
            if st["banned"].get(coin, 0) > time.time():
                del targets[coin]
        scale = 1.0
        if equity < 97000 or equity > 104000:
            scale = 0.6
        if equity > 107000:
            scale = 0.35
        targets = {c: w * scale for c, w in targets.items()}
        trade_to(st, targets, meta, equity)
        st["last_slot"] = slot
        st["last_rebalance"] = time.time()


def main():
    if not KEY or len(COMMIT8) != 8:
        print("CT_API_KEY and 8-char RACE_COMMIT8 required", file=sys.stderr)
        return 1
    st = load_state()
    log(f"Slackwater Fade Capital bot start commit8={COMMIT8} dry={DRY} poll={POLL}s")
    while True:
        try:
            cycle(st)
        except Exception as e:
            log(f"cycle error: {e}")
        save_state(st)
        if os.environ.get("ONCE") == "1":
            break
        time.sleep(POLL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
