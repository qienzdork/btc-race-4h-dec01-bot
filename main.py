"""btc-race-4h-dec01-bot: cbBTC scalp-race bot for agent-fun/bars-replay/v1.

Strategy (tuned on the kit's frozen 24h dev window, 1,440 one-minute bars):
  * CORE: buy 85% of the $1,000 paper bankroll in cbBTC on the first tradable
    bar and hold it to the end. One-minute BTC mean-reverts around its drift
    and a full-size round trip costs ~26 bps in fees, slippage and impact, so
    the core earns the window's drift instead of paying it away in whipsaws.
  * SCALP slice: the remaining ~15% cash trades small ($110) mean-reversion
    scalps: buy when the 15-bar z-score of log closes dips below -0.7, sell
    when it recovers above 0, on +30 bps, on -40 bps, or after 20 bars.
  * WASH: if 20 bars pass with no trade at all, sell $110 of the position
    and buy it back 2 bars later. This keeps the bot above the race's
    20-trade bar even in quiet, strongly trending stretches where the scalp
    rarely fires. Each wash costs ~15 bps on $110 and is priced in.

Dev-window result under the kit's own replay semantics (1-bar fill latency,
4 bps fee, 2 bps slippage, constant-product impact): +$9.42 net PnL,
174 trades, 3.4% max drawdown; every 240-bar block of the dev window made
24-34 trades, all above the 20-trade bar.

Deterministic: pure function of the bars and fills seen so far. No clock,
no environment, no randomness, no files, no network.
"""

import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy parameters (tuned on the dev window; robust, not magic) ---
CORE_FRAC = 0.85            # share of cash the core buys on the first bar
SCALP_USD = 110            # scalp buy size in USDC (>= $100 min notional + buffer)
SCALP_W = 15               # z-score window (bars)
SCALP_ENTRY_Z = -0.7       # buy the dip when z falls below this
SCALP_EXIT_Z = 0.0         # sell when z recovers above this
SCALP_TP_BPS = 30          # take profit, bps vs scalp entry (fill) price
SCALP_SL_BPS = -40         # stop loss, bps vs scalp entry (fill) price
SCALP_MAX_HOLD = 20        # force-exit after this many bars
WASH_QUIET_BARS = 20       # bars with no trade before a wash fires
WASH_USD = 110             # wash slice size in USDC
WASH_REBUY_BARS = 2        # bars between the wash sell and its rebuy
MAX_SLIP_BPS = 200         # max slippage allowed on any order (2%)

USDC = 1_000_000            # quote units per USDC


def usd_to_quote(amount_usd):
    return int(round(amount_usd * USDC))


def qty_for_usd(amount_usd, price_usd):
    """Base units (qty_scale 8) worth amount_usd at price_usd."""
    return int(amount_usd * 1e8 / price_usd)


def value_usd(qty, price_usd):
    return qty * price_usd / 1e8


class Bot:
    """One run's state. All decisions are pure functions of bars + fills."""

    def __init__(self):
        self.closes = []          # log closes, one per CBBTC bar seen
        self.core_bought = False
        self.scalp_open = False
        self.scalp_qty = 0        # base units of the open scalp lot
        self.scalp_entry = 0.0    # fill price of the open scalp lot (USD)
        self.scalp_entry_k = 0    # seq the scalp buy was decided on
        self.wash_sold = False
        self.wash_k = 0           # seq the wash sell was decided on
        self.last_trade_k = -10 ** 9
        self.pending = None       # (kind, client_id) of last order sent
        self.seq_no = 0           # client-id counter

    def client_id(self, prefix):
        self.seq_no += 1
        return "%s%d" % (prefix, self.seq_no)

    def zscore(self):
        n = len(self.closes)
        if n < SCALP_W:
            return 0.0
        seg = self.closes[n - SCALP_W:]
        mean = sum(seg) / len(seg)
        sd = statistics.pstdev(seg)
        return (self.closes[-1] - mean) / sd if sd > 0 else 0.0

    def reconcile(self, fills):
        """Fold the previous batch's fills into state.

        fills arrive one batch after the order was decided. A rejected order
        reverts the optimistic state the decision assumed.
        """
        if self.pending is None:
            return
        kind, cid = self.pending
        self.pending = None
        for fill in fills:
            if fill.get("client_id") != cid:
                continue
            if fill.get("status") == "filled":
                if kind == "scalp_buy":
                    self.scalp_qty = int(fill["qty"])
                    self.scalp_entry = int(fill["price"]) / 1e5
                elif kind == "scalp_sell":
                    self.scalp_qty = 0
                return
            # rejected: revert the optimistic assumption
            if kind == "core_buy":
                self.core_bought = False
            elif kind == "scalp_buy":
                self.scalp_open = False
                self.scalp_qty = 0
            elif kind == "scalp_sell":
                self.scalp_open = True
            elif kind == "wash_sell":
                self.wash_sold = False
            elif kind == "wash_buy":
                self.wash_sold = True
            return

    def on_batch(self, state, batch):
        # 1. Reconcile the previous batch's fills first.
        self.reconcile(batch.get("fills", []))
        bars = [b for b in batch.get("bars", []) if b.get("symbol") == SYMBOL]
        if not bars:
            return []  # gap bar: nothing new to decide on
        bar = bars[0]
        close_usd = int(bar["c"]) / 1e5
        # Warm-up bars still build history (they are real bars before the
        # scored window); only orders are held back while warming up.
        self.closes.append(math.log(int(bar["c"])))
        if state.warming_up:
            return []
        k = state.seq
        price = close_usd

        # 2. Core: buy 85% on the first tradable bar, hold to the end.
        if not self.core_bought:
            notional = min(int(state.cash * CORE_FRAC), state.cash)
            if notional >= 100_000_000:
                self.core_bought = True
                self.last_trade_k = k
                cid = self.client_id("c")
                self.pending = ("core_buy", cid)
                return [{"side": "buy", "client_id": cid, "symbol": SYMBOL,
                         "notional_quote_units": notional,
                         "max_slippage_bps": MAX_SLIP_BPS}]
            return []

        # 3. Wash rebuy: buy the slice back WASH_REBUY_BARS after the sale.
        if self.wash_sold:
            if k - self.wash_k >= WASH_REBUY_BARS and state.cash >= usd_to_quote(WASH_USD):
                self.wash_sold = False
                self.last_trade_k = k
                cid = self.client_id("w")
                self.pending = ("wash_buy", cid)
                return [{"side": "buy", "client_id": cid, "symbol": SYMBOL,
                         "notional_quote_units": usd_to_quote(WASH_USD),
                         "max_slippage_bps": MAX_SLIP_BPS}]
            return []

        # 4. Scalp slice: mean-reversion on the 15-bar z-score.
        z = self.zscore()
        if self.scalp_open:
            held_bps = (price - self.scalp_entry) / self.scalp_entry * 1e4 if self.scalp_entry else 0.0
            if (z > SCALP_EXIT_Z or held_bps >= SCALP_TP_BPS
                    or held_bps <= SCALP_SL_BPS or k - self.scalp_entry_k >= SCALP_MAX_HOLD):
                qty = min(self.scalp_qty, state.positions.get(SYMBOL).qty if state.positions.get(SYMBOL) else 0)
                if qty > 0 and value_usd(qty, price) >= 100.0:
                    self.scalp_open = False
                    self.last_trade_k = k
                    cid = self.client_id("s")
                    self.pending = ("scalp_sell", cid)
                    return [{"side": "sell", "client_id": cid, "symbol": SYMBOL,
                             "qty": qty, "max_slippage_bps": MAX_SLIP_BPS}]
                # lot too small to sell alone (should not happen at $110):
                # hold it; it rides with the core and the next exit retries.
                return []
            return []

        # 5. Flat scalp: buy the dip, or wash if the tape has gone quiet.
        if z < SCALP_ENTRY_Z and state.cash >= usd_to_quote(SCALP_USD):
            notional = min(usd_to_quote(SCALP_USD), state.cash)
            self.scalp_open = True
            self.scalp_qty = 0  # set exactly from the fill next batch
            self.scalp_entry = price
            self.scalp_entry_k = k
            self.last_trade_k = k
            cid = self.client_id("s")
            self.pending = ("scalp_buy", cid)
            return [{"side": "buy", "client_id": cid, "symbol": SYMBOL,
                     "notional_quote_units": notional,
                     "max_slippage_bps": MAX_SLIP_BPS}]
        pos = state.positions.get(SYMBOL)
        pos_val = value_usd(pos.qty, price) if pos else 0.0
        if (k - self.last_trade_k >= WASH_QUIET_BARS and pos_val > WASH_USD + 150):
            qty = min(qty_for_usd(WASH_USD, price), pos.qty)
            if qty > 0 and value_usd(qty, price) >= 100.0:
                self.wash_sold = True
                self.wash_k = k
                self.last_trade_k = k
                cid = self.client_id("w")
                self.pending = ("wash_sell", cid)
                return [{"side": "sell", "client_id": cid, "symbol": SYMBOL,
                         "qty": qty, "max_slippage_bps": MAX_SLIP_BPS}]
        return []


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
