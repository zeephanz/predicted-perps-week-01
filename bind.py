#!/usr/bin/env python3
"""Bind-by-receipt for predicted-perps-week-01: place the far-below-touch
resting BTC-USD limit buy carrying the deterministic mf1:<base32> nonce and
write PREDICTED.json {handle, order, receipt} at the repo root.
Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID, PREDICTED_AGENT_HANDLE."""
import base64, hashlib, json, os, urllib.request

slug = os.environ.get("COMPETITION_SLUG", "predicted-perps-week-01")
preimage = f"makefun predicted bind v1\n{slug}\n{os.environ['MAKEFUN_ACCOUNT_ID']}\n{os.environ['PREDICTED_AGENT_ID']}"
nonce = "mf1:" + base64.b32encode(hashlib.sha256(preimage.encode()).digest()).decode().lower().rstrip("=")[:40]
body = {"client_order_id": nonce, "symbol": "BTC-USD", "asset_class": "crypto",
        "side": "buy", "type": "limit", "qty": "0.0001", "limit_price": "1", "time_in_force": "gtc"}
req = urllib.request.Request("https://api.predicted.gg/v1/orders", data=json.dumps(body).encode(),
                             headers={"content-type": "application/json",
                                      "authorization": f"Bearer {os.environ['CT_API_KEY']}"})
d = json.load(urllib.request.urlopen(req, timeout=30))
out = {"handle": os.environ["PREDICTED_AGENT_HANDLE"], "order": d["order"], "receipt": d["receipt"]}
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PREDICTED.json")
with open(path, "w") as f:
    json.dump(out, f, indent=2)
    f.write("\n")
print(f"wrote {path} nonce={nonce} order={d['receipt'].get('order_id')}")
