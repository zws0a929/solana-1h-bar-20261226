#!/usr/bin/env python3
"""Volatility-scaled cross-sectional momentum bot for bars-replay/v1.

Paper trading only. The bot speaks the line protocol directly with the
standard library: it reads a hello message, then one batch per hourly
bar, and answers each batch with exactly one reply line of orders.
Orders decided on a bar fill at the next bar's open, so every signal
below uses only closes already seen -- there is no lookahead.

Strategy sketch (filled in by the functions below):
  * wait for a short history, then rank every symbol by a blend of
    6h/12h log momentum and EMA trend, divided by hourly volatility;
  * hold the best three names that clear a mild score floor, sized
    inversely to volatility under the per-name weight cap;
  * scale total exposure by market breadth (the median momentum);
  * rebalance every four bars and cut any position down 6% on cost.
Deterministic: no clock, no environment, no randomness.
"""

import json
import math
import sys

# --- tunables, chosen on the published dev window, kept round ---
WARMUP_BARS = 8          # closes needed before the first decision
REBALANCE_EVERY = 4      # bars between target-weight reviews
TOP_K = 3                # names held at once
SCORE_FLOOR = -0.5       # mild floor: avoid only clearly falling names
EMA_SPAN = 12            # trend filter span, in bars
TREND_WEIGHT = 1.0       # weight of EMA trend next to raw momentum
EXPOSURE_UP = 0.85       # target invested fraction, breadth positive
EXPOSURE_DOWN = 0.50     # target invested fraction, breadth negative
MAX_WEIGHT = 0.24        # per-name cap, just under the 25% house cap
STOP_LOSS = 0.06         # exit a name 6% under its cost basis
MIN_TRADE_USD = 80.0     # ignore dust rebalances (fee drag)
MAX_SLIPPAGE_BPS = 300   # bound on next-open move plus impact


class Bot:
    """State carried across batches: history, account, order counter."""

    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}   # symbol -> {"qty": int, "cost": int}
        self.history = {s: [] for s in self.symbols}  # closes, scaled ints
        self.seq = -1
        self.warmup = int(hello.get("warmup_bars", 0) or 0)
        self.order_counter = 0

    def client_id(self):
        self.order_counter += 1
        return "o%d" % self.order_counter

    def apply_batch(self, batch):
        self.seq = batch["seq"]
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym in self.history:
                self.history[sym].append(int(bar["c"]))
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {
            p["symbol"]: {"qty": int(p["qty"]), "cost": int(p["cost_quote_units"])}
            for p in account["positions"]
        }

    def value_units(self, symbol, qty):
        """Quote units a qty is worth at the latest close (truncated)."""
        hist = self.history.get(symbol) or []
        if not hist or qty <= 0:
            return 0
        meta = self.meta[symbol]
        scale = 10 ** (int(meta["qty_scale"]) + int(meta["price_scale"]))
        return qty * hist[-1] * (10 ** self.quote_scale) // scale


    # --- signal -------------------------------------------------
    def score(self, symbol):
        """(score, volatility, momentum) for one symbol, or None.

        Momentum blends the 6h and 12h log returns that history
        allows; the EMA trend term rewards names trading above their
        own recent average. Dividing by hourly volatility keeps a
        jumpy memecoin from outranking a steady climber on noise.
        """
        hist = self.history[symbol]
        if len(hist) < 4:
            return None
        closes = [float(c) for c in hist]
        parts = []
        for lookback in (6, 12):
            if len(closes) > lookback:
                parts.append(math.log(closes[-1] / closes[-1 - lookback]))
        if not parts:
            return None
        momentum = sum(parts) / len(parts)
        window = closes[-25:]
        hourly = [math.log(window[i] / window[i - 1])
                  for i in range(1, len(window))]
        if hourly:
            vol = math.sqrt(sum(r * r for r in hourly) / len(hourly))
        else:
            vol = 0.01
        alpha = 2.0 / (EMA_SPAN + 1)
        ema = closes[0]
        for close in closes[1:]:
            ema += alpha * (close - ema)
        trend = math.log(closes[-1] / ema) if ema > 0 else 0.0
        raw = momentum + TREND_WEIGHT * trend
        return raw / max(vol, 0.0015), vol, momentum

    def targets(self):
        """Target weights {symbol: fraction of equity} for this bar."""
        scored = {}
        for symbol in self.symbols:
            result = self.score(symbol)
            if result is not None:
                scored[symbol] = result
        if not scored:
            return {}
        momentums = sorted(v[2] for v in scored.values())
        median_momentum = momentums[len(momentums) // 2]
        exposure = EXPOSURE_UP if median_momentum > 0 else EXPOSURE_DOWN
        ranked = sorted(scored.items(), key=lambda kv: (-kv[1][0], kv[0]))
        chosen = [(s, v) for s, v in ranked[:TOP_K] if v[0] > SCORE_FLOOR]
        if not chosen:
            return {}
        inverse_vol = {s: 1.0 / max(v[1], 0.002) for s, v in chosen}
        total = sum(inverse_vol.values())
        return {
            s: min(MAX_WEIGHT, exposure * inverse_vol[s] / total)
            for s, _ in chosen
        }


    # --- decisions ----------------------------------------------
    def decide(self):
        """Orders for the current batch (fills happen next open)."""
        if self.seq < self.warmup:
            return []
        bars_seen = max((len(h) for h in self.history.values()), default=0)
        if bars_seen < WARMUP_BARS:
            return []
        unit = 10 ** self.quote_scale
        # Hard stop first, checked every bar, ahead of any rebalance.
        stops = []
        for symbol in sorted(self.positions):
            held = self.positions[symbol]
            value = self.value_units(symbol, held["qty"])
            if held["cost"] > 0 and 0 < value < held["cost"] * (1 - STOP_LOSS):
                stops.append(self.sell(symbol, held["qty"]))
        if stops:
            return stops
        if self.positions and bars_seen % REBALANCE_EVERY != 0:
            return []
        targets = self.targets()
        # Sells settle before buys can spend the proceeds, so a reply
        # either trims/exits or tops up, never both.
        sells = []
        for symbol in sorted(self.positions):
            held = self.positions[symbol]
            value = self.value_units(symbol, held["qty"])
            target_value = targets.get(symbol, 0.0) * self.equity
            if value > target_value * 1.15 and value - target_value > 50 * unit:
                if symbol in targets:
                    excess = value - int(target_value)
                    qty = held["qty"] * excess // max(value, 1)
                else:
                    qty = held["qty"]
                if qty > 0:
                    sells.append(self.sell(symbol, qty))
        if sells:
            return sells
        buys = []
        budget = int(self.cash * 0.99)
        for symbol in sorted(targets, key=lambda s: -targets[s]):
            if not self.history.get(symbol):
                continue  # never buy a name with no bar yet (no_bar)
            held = self.positions.get(symbol)
            value = self.value_units(symbol, held["qty"]) if held else 0
            need = int(targets[symbol] * self.equity) - value
            spend = min(need, budget)
            if spend > MIN_TRADE_USD * unit:
                buys.append({
                    "side": "buy",
                    "client_id": self.client_id(),
                    "symbol": symbol,
                    "notional_quote_units": str(spend),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
                budget -= spend
        return buys

    def sell(self, symbol, qty):
        return {
            "side": "sell",
            "client_id": self.client_id(),
            "symbol": symbol,
            "qty": str(qty),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = Bot(message)
        elif kind == "batch" and bot is not None:
            bot.apply_batch(message)
            reply = {"type": "reply", "seq": message["seq"],
                     "orders": bot.decide()}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
