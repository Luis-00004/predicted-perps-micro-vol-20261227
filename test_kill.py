"""Kill-test: synthetic checks that the micro sizing cannot blow up.

Run: python3 test_kill.py
Exits non-zero if any invariant breaks. Prints the numbers it checked.
"""

from __future__ import annotations

import math

import bot


def closes_from_returns(start: float, rets: list[float]) -> list[float]:
    out = [start]
    for r in rets:
        out.append(out[-1] * math.exp(r))
    return out


def main() -> int:
    failures = []

    def check(name: str, ok: bool, detail: str) -> None:
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
        if not ok:
            failures.append(name)

    # 1. Weak / flat market -> flat book.
    flat = closes_from_returns(100.0, [0.0001, -0.0001] * 36)
    sig, vol = bot.signal_from_closes(flat)
    w = bot.target_weight(sig, vol)
    check("weak-signal-flat", w == 0.0, f"signal={sig:+.3f} vol={vol:.4%} weight={w:+.4%}")

    # 2. Strong calm uptrend -> long but capped at 3% for the symbol.
    calm_up = closes_from_returns(100.0, [0.002] * 72)
    sig, vol = bot.signal_from_closes(calm_up)
    w = bot.target_weight(sig, vol)
    check("calm-uptrend-capped", 0 < w <= bot.MAX_PER_SYMBOL,
          f"signal={sig:+.3f} vol={vol:.4%} weight={w:+.4%} (cap {bot.MAX_PER_SYMBOL:.0%})")

    # 3. Violent chop with upward drift -> vol scaling cuts size hard.
    wild = closes_from_returns(100.0, [0.03, -0.025] * 36)
    sig_w, vol_w = bot.signal_from_closes(wild)
    w_wild = bot.target_weight(sig_w, vol_w)
    check("high-vol-scaled-down", abs(w_wild) <= bot.MAX_PER_SYMBOL * 0.30,
          f"signal={sig_w:+.3f} vol={vol_w:.4%} weight={w_wild:+.4%}")

    # 4. Gross cap across all three symbols.
    capped = bot.cap_gross({"BTC": 0.03, "ETH": 0.03, "SOL": -0.03})
    gross = sum(abs(v) for v in capped.values())
    check("gross-cap", gross <= bot.MAX_GROSS + 1e-12,
          f"gross={gross:.4%} (cap {bot.MAX_GROSS:.0%}) weights={capped}")

    # 5. Worst-case one-day shock: -30% on every long at max gross.
    equity = 100_000.0
    shock_loss = bot.MAX_GROSS * equity * 0.30
    check("shock-survivable", shock_loss / equity < 0.02,
          f"-30% shock at max gross loses ${shock_loss:,.0f} = {shock_loss/equity:.2%} of equity")

    # 6. Drawdown guard trips at -1.5% and not before.
    check("dd-guard", bot.drawdown_halt(100_000, 98_500) and not bot.drawdown_halt(100_000, 98_501),
          "halt at 98,500 (-1.50%), no halt at 98,501")

    # 7. Rebalance band: tiny delta -> no order; material delta -> one order
    #    inside the single-order cap; closing a position always allowed.
    prices = {"BTC": 100_000.0, "ETH": 3_000.0, "SOL": 150.0}
    none = bot.plan_orders(equity, {"BTC": 0.001}, {"BTC": 90.0}, prices)
    check("rebalance-band", none == [], f"delta $10 on $100k equity -> {len(none)} orders")
    some = bot.plan_orders(equity, {"BTC": 0.03, "ETH": -0.03, "SOL": 0.0},
                           {"BTC": 0.0, "ETH": 0.0, "SOL": 500.0}, prices)
    ok = (len(some) == 3
          and all(abs(o["delta_notional"]) <= bot.MAX_ORDER_FRAC * equity for o in some)
          and any(o["base"] == "SOL" and o["side"] == "sell" for o in some))
    check("order-plan", ok,
          "; ".join(f"{o['side']} {o['symbol']} ${o['delta_notional']:+,.0f}" for o in some))

    # 8. Idempotence: already at target -> zero orders on re-run.
    at_target = bot.plan_orders(equity, {"BTC": 0.02}, {"BTC": 0.02 * equity}, prices)
    check("idempotent-at-target", at_target == [], f"{len(at_target)} orders at target")

    print("KILL-TEST", "FAILED: " + ",".join(failures) if failures else "ALL PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
