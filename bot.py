"""Luis Micro Vol Target — live paper-trading bot for predicted-perps-week-01.

Strategy in one paragraph: MPPM at gamma=10 punishes return variance hard, so
this bot trades *micro* exposure only. It holds at most 3% of equity per
symbol and 6% gross across BTC/ETH/SOL Hyperliquid perpetuals, scaled down
further when realized hourly volatility is high, and goes flat when the
24h momentum signal is weak. A daily drawdown guard flattens everything and
stops opening new risk for the rest of the UTC day if equity falls 1.5% from
the day's first observed equity. The goal is a small, steady positive drift
that beats the cash-par (MPPM > 0), not a directional lottery ticket:
liquidation would score -100, and with <=6% gross exposure that is
structurally out of reach.

Paper trading only, via the predicted.gg API. No real money, no deposits,
no wallet funding anywhere in this code.

Environment:
  PREDICTED_API_KEY / CT_API_KEY   agent API key (never committed), or
  PREDICTED_CRED_FILE              JSON file with {"api_key": ...}
                                   (default ~/.predicted/perps-week01.json)
  RACE_COMMIT8                     first 8 chars of the submitted commit SHA;
                                   every race order is tagged
                                   client_order_id = mf1.<commit8>.<n>
  PREDICTED_STATE_FILE             counter/day state JSON, outside the repo
                                   (default ~/.predicted/perps-state.json)
  DRY_RUN=1                        compute and print the plan, send no orders
  ONCE=1                           single pass (default: loop every 6h)
  INTERVAL_SEC                     loop interval seconds (default 21600)

Safety properties:
  - positions are read before any order; orders only move the book toward
    the target weights (idempotent re-runs do not double up)
  - rebalance only when the delta notional is material
  - the order counter is persisted *before* posting, so a crash can burn a
    sequence number but never reuse one (client_order_id is the venue's
    idempotency key)
  - only BTC/ETH/SOL <BASE>-PERP.HYPERLIQUID, asset_class crypto, market,
    tif gtc; a single order is capped at 10% of equity (race cap is 25%)
  - live mode refuses to run unless RACE_COMMIT8 is 8 hex chars
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import statistics
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
HL_INFO = "https://api.hyperliquid.xyz/info"
USER_AGENT = "luis-micro-vol-target/1.0"

BASES = ("BTC", "ETH", "SOL")
MAX_PER_SYMBOL = 0.03        # 3% of equity per symbol, hard cap
MAX_GROSS = 0.06             # 6% gross exposure, hard cap
TARGET_HOURLY_VOL = 0.004    # 0.40% hourly vol target; scale down above it
MIN_VOL_SCALE = 0.25
WEAK_SIGNAL = 0.15           # |signal| below this -> flat
DAILY_DD_LIMIT = 0.015       # flatten + halt for the UTC day at -1.5%
MIN_DELTA_USD = 25.0
MIN_DELTA_FRAC = 0.004       # rebalance only if delta >= 0.4% of equity
MAX_ORDER_FRAC = 0.10        # single-order cap, well under the 25% race cap


# --------------------------------------------------------------------------
# pure strategy math (unit-tested by test_kill.py with synthetic data)
# --------------------------------------------------------------------------

def signal_from_closes(closes: list[float]) -> tuple[float, float]:
    """Return (signal in [-1, 1], realized hourly vol) from hourly closes.

    Signal is 24h log momentum normalized by its own volatility, squashed
    with tanh so extreme moves cannot demand extreme size.
    """
    if len(closes) < 26 or any(c <= 0 for c in closes):
        return 0.0, 0.0
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    hourly_vol = statistics.pstdev(rets[-48:]) if len(rets) >= 2 else 0.0
    momentum_24h = math.log(closes[-1] / closes[-25])
    denom = max(hourly_vol * math.sqrt(24), 1e-9)
    return math.tanh(momentum_24h / denom), hourly_vol


def target_weight(signal: float, hourly_vol: float) -> float:
    """Volatility-targeted micro weight for one symbol, signed."""
    if abs(signal) < WEAK_SIGNAL:
        return 0.0
    if hourly_vol > 0:
        vol_scale = min(1.0, max(MIN_VOL_SCALE, TARGET_HOURLY_VOL / hourly_vol))
    else:
        vol_scale = 1.0
    return MAX_PER_SYMBOL * signal * vol_scale


def cap_gross(weights: dict[str, float]) -> dict[str, float]:
    gross = sum(abs(w) for w in weights.values())
    if gross <= MAX_GROSS or gross == 0:
        return dict(weights)
    scale = MAX_GROSS / gross
    return {k: w * scale for k, w in weights.items()}


def drawdown_halt(day_start_equity: float, equity: float) -> bool:
    return day_start_equity > 0 and equity <= day_start_equity * (1.0 - DAILY_DD_LIMIT)


def plan_orders(
    equity: float,
    targets: dict[str, float],
    current_notional: dict[str, float],
    prices: dict[str, float],
) -> list[dict]:
    """Orders that move current signed notionals toward target weights."""
    orders = []
    for base in BASES:
        price = prices.get(base, 0.0)
        if price <= 0:
            continue
        target_notional = targets.get(base, 0.0) * equity
        delta = target_notional - current_notional.get(base, 0.0)
        threshold = max(MIN_DELTA_USD, MIN_DELTA_FRAC * equity)
        closing = targets.get(base, 0.0) == 0.0 and current_notional.get(base, 0.0) != 0.0
        if abs(delta) < threshold and not (closing and abs(delta) >= 10.0):
            continue
        capped = max(-MAX_ORDER_FRAC * equity, min(MAX_ORDER_FRAC * equity, delta))
        qty = abs(capped) / price
        orders.append(
            {
                "base": base,
                "symbol": f"{base}-PERP.HYPERLIQUID",
                "side": "buy" if capped > 0 else "sell",
                "qty": qty,
                "delta_notional": capped,
                "target_notional": target_notional,
                "current_notional": current_notional.get(base, 0.0),
                "price": price,
            }
        )
    return orders


# --------------------------------------------------------------------------
# IO helpers
# --------------------------------------------------------------------------

def http_json(url: str, payload: dict | None = None, api_key: str | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {url}: {body[:300]}") from exc


def load_api_key() -> str:
    for name in ("PREDICTED_API_KEY", "CT_API_KEY"):
        if os.environ.get(name, "").strip():
            return os.environ[name].strip()
    cred_file = Path(os.environ.get(
        "PREDICTED_CRED_FILE", "~/.predicted/perps-week01.json")).expanduser()
    if cred_file.is_file():
        key = json.loads(cred_file.read_text()).get("api_key", "")
        if key:
            return key
    raise RuntimeError("no API key: set PREDICTED_API_KEY or PREDICTED_CRED_FILE")


def state_path() -> Path:
    return Path(os.environ.get(
        "PREDICTED_STATE_FILE", "~/.predicted/perps-state.json")).expanduser()


def load_state() -> dict:
    p = state_path()
    if p.is_file():
        try:
            return json.loads(p.read_text())
        except json.JSONDecodeError:
            pass
    return {"counter": 0}


def save_state(state: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def hl_prices_and_closes() -> tuple[dict[str, float], dict[str, list[float]]]:
    mids = http_json(HL_INFO, {"type": "allMids"})
    prices = {b: float(mids[b]) for b in BASES if b in mids}
    closes: dict[str, list[float]] = {}
    now_ms = int(time.time() * 1000)
    for base in BASES:
        candles = http_json(HL_INFO, {
            "type": "candleSnapshot",
            "req": {"coin": base, "interval": "1h",
                    "startTime": now_ms - 72 * 3600 * 1000, "endTime": now_ms},
        })
        closes[base] = [float(c["c"]) for c in candles]
        if closes[base] and base not in prices:
            prices[base] = closes[base][-1]
    return prices, closes


def fmt_qty(qty: float) -> str:
    s = f"{qty:.6f}".rstrip("0").rstrip(".")
    return s if s and s != "0" else "0.000001"


# --------------------------------------------------------------------------
# one trading pass
# --------------------------------------------------------------------------

def run_once(dry_run: bool) -> dict:
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}", commit8):
        if dry_run:
            commit8 = "00000000"
            print("WARN RACE_COMMIT8 unset/invalid; dry-run tags use 00000000")
        else:
            raise RuntimeError("RACE_COMMIT8 must be 8 hex chars in live mode")
    api_key = load_api_key()
    state = load_state()

    account = http_json(f"{API_BASE}/v1/account", api_key=api_key)
    equity = float(account["equity"])
    positions = http_json(f"{API_BASE}/v1/positions", api_key=api_key).get("items", [])
    current: dict[str, float] = {}
    for pos in positions:
        symbol = pos.get("symbol", "")
        for base in BASES:
            if symbol == f"{base}-PERP.HYPERLIQUID":
                if pos.get("market_value") is not None:
                    current[base] = float(pos["market_value"])
                else:
                    current[base] = float(pos.get("qty", 0)) * float(pos.get("avg_cost", 0))
    print(f"equity={equity:.2f} cash={float(account.get('cash', 0)):.2f} "
          f"positions={ {k: round(v, 2) for k, v in current.items()} }")

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if state.get("day") != today:
        state["day"] = today
        state["day_start_equity"] = equity
        state["halted"] = False
    halted = bool(state.get("halted")) or drawdown_halt(
        float(state.get("day_start_equity", equity)), equity)
    if halted:
        state["halted"] = True
        print(f"DRAWDOWN GUARD: equity {equity:.2f} vs day start "
              f"{state.get('day_start_equity')} -> flatten, no new risk today (UTC)")

    prices, closes = hl_prices_and_closes()
    targets: dict[str, float] = {}
    for base in BASES:
        sig, vol = signal_from_closes(closes.get(base, []))
        w = 0.0 if halted else target_weight(sig, vol)
        targets[base] = w
        print(f"{base} price={prices.get(base)} signal={sig:+.3f} "
              f"hourly_vol={vol:.4%} target_weight={w:+.4%}")
    targets = cap_gross(targets)
    print(f"gross_target={sum(abs(w) for w in targets.values()):.4%} "
          f"(cap {MAX_GROSS:.0%})")

    orders = plan_orders(equity, targets, current, prices)
    if not orders:
        print("no orders: book already inside rebalance band")
    sent = []
    for order in orders:
        n = int(state.get("counter", 0)) + 1
        tag = f"mf1.{commit8}.{n}"
        payload = {
            "client_order_id": tag,
            "symbol": order["symbol"],
            "asset_class": "crypto",
            "side": order["side"],
            "type": "market",
            "qty": fmt_qty(order["qty"]),
            "time_in_force": "gtc",
        }
        print(f"plan {tag} {payload['side']} {payload['qty']} {payload['symbol']} "
              f"delta_notional={order['delta_notional']:+.2f} "
              f"(current {order['current_notional']:+.2f} -> "
              f"target {order['target_notional']:+.2f})")
        if dry_run:
            print(f"DRY_RUN: not sending {tag}")
            sent.append({"tag": tag, "dry_run": True, **payload})
            continue
        state["counter"] = n
        save_state(state)  # persist before posting: never reuse a tag
        accepted = http_json(f"{API_BASE}/v1/orders", payload, api_key=api_key)
        status = accepted.get("order", {}).get("status")
        print(f"sent {tag} status={status}")
        sent.append({"tag": tag, "status": status, **payload})
    save_state(state)
    return {"equity": equity, "targets": targets, "orders": sent, "halted": halted}


def main() -> int:
    dry_run = os.environ.get("DRY_RUN", "") == "1"
    once = os.environ.get("ONCE", "") == "1"
    interval = int(os.environ.get("INTERVAL_SEC", "21600"))
    while True:
        try:
            run_once(dry_run)
        except Exception as exc:  # keep the loop alive across transient errors
            print(f"ERROR {exc}")
            if once:
                return 1
        if once:
            return 0
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main())
