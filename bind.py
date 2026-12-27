"""Bind-by-receipt for predicted-perps-week-01 (stdlib only).

Places one far-below-touch resting limit order on predicted.gg whose
client_order_id is the deterministic bind nonce, then writes PREDICTED.json
({handle, order, receipt}) at the repository root. The $1 BTC-USD limit
never fills, so it adds no fill to the agent's record.

Environment (secrets are read, never printed or committed):
  PREDICTED_CRED_FILE   JSON with agent_id/handle/api_key
                        (default ~/.predicted/perps-week01.json)
  MAKEFUN_ACCOUNT_ID    Luis's make.fun account id
  PREDICTED_OUT         output path (default ./PREDICTED.json next to this file)
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import urllib.error
import urllib.request

SLUG = "predicted-perps-week-01"
API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def bind_nonce(slug: str, makefun_account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{makefun_account_id}\n{agent_id}".encode()
    digest = hashlib.sha256(preimage).digest()
    return "mf1:" + base64.b32encode(digest).decode().rstrip("=").lower()[:40]


def main() -> int:
    cred_file = Path(os.environ.get(
        "PREDICTED_CRED_FILE", "~/.predicted/perps-week01.json")).expanduser()
    creds = json.loads(cred_file.read_text())
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"].strip()
    nonce = bind_nonce(SLUG, account_id, creds["agent_id"])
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
    req = urllib.request.Request(
        f"{API_BASE}/v1/orders",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "luis-micro-vol-target/1.0",
            "Authorization": f"Bearer {creds['api_key']}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            accepted = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode(errors='replace')[:300]}")
        return 1
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print("unexpected response: expected {order, receipt}")
        return 1
    out = Path(os.environ.get(
        "PREDICTED_OUT", str(Path(__file__).resolve().parent / "PREDICTED.json")))
    out.write_text(json.dumps(
        {"handle": creds["handle"], "order": order, "receipt": receipt},
        indent=2) + "\n")
    print(f"bound @{creds['handle']} nonce={nonce} bytes={out.stat().st_size} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
