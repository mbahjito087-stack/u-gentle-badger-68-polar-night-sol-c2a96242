#!/usr/bin/env python3
"""Polar Night Range-and-Breakout — hourly Solana bars bot (bars-replay/v1).

Original strategy, deterministic, standard library only, self-contained wire
protocol (no vendored SDK). Two sleeves share one conservative book:

1. Range mean-reversion: in a sideways regime (short averages close together,
   low efficiency ratio) an asset that is stretched well below its rolling
   mean (z-score) and prints a green reclaim bar earns a modest dip score.
   The deeper the stretch, the larger the score, but it is capped so a
   falling knife never dominates the book.
2. Confirmed breakout: an asset closing near the top of its rolling range
   with its fast average above its slow average and positive multi-hour
   momentum earns a trend score. Overextended assets (very high z-score)
   are penalised instead of chased.

Total exposure is scaled by market breadth (share of assets rising over the
last hours) and by a drawdown brake, so the book leans in when most of the
universe rises and mostly sits in cash when it falls — the posture needed to
beat an equal-weight buy-and-hold baseline in either direction. Rebalancing
uses a hysteresis band to keep fees (10 bps + 5 bps slippage per side) from
eating the edge, positions are capped below the 25% weight limit, and a
per-position loss cut trims anything that breaks down after entry.
"""

import json
import math
import sys

MAX_SLIP_BPS = 300
WEIGHT_CAP = 0.23          # stay safely under the 25% harness cap
REBALANCE_BAND = 0.06      # ignore target drift smaller than 6% of equity
TOP_N = 3


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def stdev(xs):
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def pct(a, b):
    return a / b - 1.0 if b > 0 else 0.0


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.max_orders = int(hello["caps"]["max_orders_per_bar"])
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {s: [] for s in self.symbols}
        self.opens = {s: [] for s in self.symbols}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}          # symbol -> (qty, cost_quote_units)
        self.peak_equity = self.equity
        self.filled = 0
        self.counter = 0

    # -- account helpers -------------------------------------------------
    def price(self, symbol):
        hist = self.closes[symbol]
        return hist[-1] if hist else None

    def value_units(self, symbol, qty):
        p = self.price(symbol)
        if p is None or qty <= 0:
            return 0.0
        return qty * p * (10 ** self.quote_scale) / (10 ** self.meta[symbol]["qty_scale"])

    def apply_batch(self, batch):
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym not in self.meta:
                continue
            scale = 10 ** self.meta[sym]["price_scale"]
            self.closes[sym].append(int(bar["c"]) / scale)
            self.opens[sym].append(int(bar["o"]) / scale)
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.filled += 1
        acct = batch["account"]
        self.cash = int(acct["cash_quote_units"])
        self.equity = int(acct["equity_quote_units"])
        self.positions = {
            p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
            for p in acct["positions"]
        }
        self.peak_equity = max(self.peak_equity, self.equity)

    # -- signal ----------------------------------------------------------
    def asset_score(self, symbol):
        hist = self.closes[symbol]
        n = len(hist)
        if n < 4:
            return None
        last = hist[-1]
        win = hist[-24:]
        m = mean(win)
        sd = stdev(win)
        z = (last - m) / sd if sd > 0 else 0.0
        fast = mean(hist[-6:])
        slow = mean(hist[-18:]) if n >= 8 else mean(hist)
        trend_gap = pct(fast, slow)
        mom6 = pct(last, hist[-7]) if n >= 7 else pct(last, hist[0])
        mom3 = pct(last, hist[-4])
        hi, lo = max(win), min(win)
        range_pos = (last - lo) / (hi - lo) if hi > lo else 0.5
        # Efficiency ratio: net move vs path length over the window.
        path = sum(abs(win[i] - win[i - 1]) for i in range(1, len(win)))
        eff = abs(win[-1] - win[0]) / path if path > 0 else 0.0
        hourly = [pct(hist[i], hist[i - 1]) for i in range(max(1, n - 12), n)]
        vol = stdev(hourly)
        green = last > self.opens[symbol][-1]
        last_ret = pct(last, hist[-2])

        score = 0.0
        # Sleeve 1: range mean-reversion (only when not trending hard down).
        if eff < 0.35 and z < -1.4 and green and last_ret > 0.001 and mom3 > -0.012:
            score += min(1.2, 0.45 * (-z - 0.8))
            if range_pos < 0.25:
                score += 0.25
        # Sleeve 2: confirmed breakout near the range top.
        if range_pos > 0.82 and trend_gap > 0 and mom6 > 0:
            score += 0.9 + min(1.1, 18.0 * mom6) + min(0.6, 25.0 * trend_gap)
        elif trend_gap > 0.004 and mom3 > 0:
            score += 0.45 + min(0.7, 22.0 * trend_gap)
        # Penalties: overextension, hard downtrend, extreme volatility.
        if z > 1.9:
            score -= 0.55 * (z - 1.9)
        if trend_gap < -0.01 and mom6 < -0.02:
            score -= 1.2
        if vol > 0.02:
            score -= min(0.8, 18.0 * (vol - 0.02))
        return score, mom6

    def targets(self):
        scored = []
        moms = []
        for sym in self.symbols:
            out = self.asset_score(sym)
            if out is None:
                continue
            score, mom6 = out
            scored.append((sym, score))
            moms.append(mom6)
        if not scored or not moms:
            return {}
        breadth = sum(1 for m in moms if m > 0) / len(moms)
        med = sorted(moms)[len(moms) // 2]
        # Exposure ladder from breadth + median momentum.
        if breadth >= 0.7 and med > 0.005:
            exposure = 0.88
        elif breadth >= 0.55:
            exposure = 0.68
        elif breadth >= 0.4:
            exposure = 0.46
        elif breadth >= 0.25:
            exposure = 0.28
        else:
            exposure = 0.15
        if med < -0.03:
            exposure = min(exposure, 0.15)
        # Drawdown brake.
        dd = 1.0 - self.equity / self.peak_equity if self.peak_equity > 0 else 0.0
        if dd > 0.12:
            exposure *= 0.35
        elif dd > 0.08:
            exposure *= 0.55
        elif dd > 0.05:
            exposure *= 0.8

        ranked = sorted(scored, key=lambda kv: (-kv[1], kv[0]))
        chosen = [(s, sc) for s, sc in ranked[:TOP_N] if sc > 0.35]
        if not chosen:
            return {}
        total = sum(sc for _, sc in chosen)
        out = {}
        for sym, sc in chosen:
            out[sym] = min(WEIGHT_CAP, exposure * sc / total)
        # Rescale if caps left exposure unused but a chosen name has room.
        return out

    # -- orders ----------------------------------------------------------
    def decide(self, seq):
        if seq < self.warmup:
            return []
        if len(self.closes[self.symbols[0]]) < 4 and all(
            len(self.closes[s]) < 4 for s in self.symbols
        ):
            return []
        # Rebalance every sixth bar (fees punish churn); breakdown exits
        # are still checked on every bar.
        tgt = self.targets() if seq % 6 == 0 else None
        orders = []

        def add(order):
            if len(orders) < self.max_orders:
                self.counter += 1
                order["client_id"] = "pn%d" % self.counter
                orders.append(order)

        equity = float(self.equity)
        if equity <= 0:
            return []
        # Sells first: breakdown cut, or trim to target.
        for sym in sorted(self.positions):
            qty, cost = self.positions[sym]
            if qty <= 0:
                continue
            val = self.value_units(sym, qty)
            weight = val / equity
            loss = val / cost - 1.0 if cost > 0 else 0.0
            sell_frac = 0.0
            if loss < -0.055:
                sell_frac = 1.0
            elif tgt is not None:
                want = tgt.get(sym, 0.0)
                if weight - want > REBALANCE_BAND:
                    sell_frac = min(1.0, (weight - want) / weight) if weight > 0 else 0.0
            if sell_frac > 0:
                sell_qty = int(qty * sell_frac)
                if sell_qty > 0 and self.value_units(sym, sell_qty) >= self.min_notional:
                    add({
                        "side": "sell", "symbol": sym, "qty": str(sell_qty),
                        "max_slippage_bps": MAX_SLIP_BPS,
                    })
        if tgt is None:
            return orders
        # Buys with cash on hand only (sell proceeds land next bar).
        cash = float(self.cash)
        for sym in sorted(tgt, key=lambda s: (-tgt[s], s)):
            qty = self.positions.get(sym, (0, 0))[0]
            weight = self.value_units(sym, qty) / equity
            gap = tgt[sym] - weight
            if gap <= REBALANCE_BAND:
                continue
            spend = min(gap * equity, cash * 0.98,
                        (WEIGHT_CAP - weight) * equity)
            if spend < max(self.min_notional, 0.04 * equity):
                continue
            cash -= spend
            add({
                "side": "buy", "symbol": sym,
                "notional_quote_units": str(int(spend)),
                "max_slippage_bps": MAX_SLIP_BPS,
            })
        return orders


def main():
    hello = None
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            hello = msg
            bot = Bot(hello)
        elif kind == "batch" and bot is not None:
            bot.apply_batch(msg)
            orders = bot.decide(int(msg["seq"]))
            out.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":"),
            ) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
