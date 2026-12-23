"""Bind-by-receipt helper for predicted-stocks-week-01 (stdlib only).

Places one far-below-touch resting limit buy on BTC-USD (never fills, works
24/7 outside NYSE hours) carrying the deterministic mf1:<base32> nonce, then
writes PREDICTED.json {handle, order, receipt} at the repository root.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE; optional PREDICTED_OUT, COMPETITION_SLUG.
Keys come from the environment and are never committed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
USER_AGENT = "bonney-stocks-trend/1.0 (+https://make.fun/bounty/predicted-stocks-week-01)"


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    digest = hashlib.sha256(preimage).digest()
    return "mf1:" + base64.b32encode(digest).decode().rstrip("=").lower()[:40]


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"missing env {name}")
    return value


def main() -> int:
    slug = os.environ.get("COMPETITION_SLUG", "predicted-stocks-week-01")
    handle = required("PREDICTED_AGENT_HANDLE")
    nonce = bind_nonce(slug, required("MAKEFUN_ACCOUNT_ID"), required("PREDICTED_AGENT_ID"))
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = Request(
        API_BASE + "/v1/orders",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "Authorization": f"Bearer {required('CT_API_KEY')}",
        },
    )
    try:
        with urlopen(req, timeout=30) as resp:
            accepted = json.loads(resp.read().decode())
    except HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode(errors='replace')[:400]}", file=sys.stderr)
        return 1
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print(f"unexpected response shape: {list(accepted)}", file=sys.stderr)
        return 1
    out = Path(os.environ.get("PREDICTED_OUT", "../PREDICTED.json")).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"handle": handle, "order": order, "receipt": receipt}, indent=2) + "\n")
    print(f"bound @{handle} nonce={nonce} order={receipt.get('order_id')} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
