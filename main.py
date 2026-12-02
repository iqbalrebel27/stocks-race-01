"""Dip-ladder + efficiency-ratio gate trading bot for tokenized stocks.

Strategy (causal, per asset, per minute)
-----------------------------------------
The bot harvests pullbacks instead of chasing direction.  For each of the
four symbols it keeps the closes seen so far and:

* Entry -- a ladder into a deep dip.  When the latest close has fallen a
  set amount below the recent 30-bar high, the bot buys a first tranche;
  if the dip deepens it adds further tranches, each only after a pacer
  delay has passed since the previous entry on that asset.  An entry is
  allowed only once the dip has stopped deepening (the close is above
  its own six-bar low) and only when the move looks choppy rather than a
  directional plunge (Kaufman efficiency ratio over 20 bars below a
  ceiling): dips that are still making fresh lows keep falling, while
  dips that have bottomed out revert.
* Exit -- each position waits patiently for its rebound: it is sold in
  full once it has recovered a fixed step above its average cost, cut on
  a wide stop loss, or closed by a long time stop.  No profit is banked
  below the step, because a round trip costs about 30 bps and smaller
  gains do not survive it.
* Risk -- small tranches, a per-asset value cap, a total-exposure cap, a
  per-position weight cap from the harness, and an internal drawdown
  guard that pauses new entries well before the race's 25% bar.

Everything is a pure function of the bars seen so far: no clock, no
network, no files, no unseeded randomness.  Two runs on the same data
therefore produce byte-identical replies.

Costs: a full round trip pays about 30 bps in fee plus slippage (plus a
little price impact, which is tiny at these sizes), so every threshold
above is set comfortably wider than that.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- tunables (all in basis points unless noted) ---------------------------
HIGH_BARS = 30          # dip measured against the high of the last N bars
ER_BARS = 20            # Kaufman efficiency-ratio window
DIP_BPS = (45, 60, 80)  # ladder rungs: dip vs 30-bar high that buys tranche 0/1/2
TRANCHE_USD = (80, 80, 100)  # notional per ladder rung, in USDC
ER_MAX = 0.45           # maximum efficiency ratio for an entry (choppy, not plunging)
CONFIRM_BARS = 6        # entry needs the close above its low of the last N bars
PACER_BARS = 8          # minimum bars between entries on the same asset
TARGET_BPS = 60         # gain vs average cost that liquidates the position
STOP_BPS = -300         # loss vs average cost that liquidates the position
TIME_STOP_BARS = 240    # bars after the first entry that liquidate the position
PER_ASSET_CAP_USD = 300  # maximum position value per symbol
TOTAL_EXPOSURE_BPS = 8500  # maximum total position value, share of equity
DD_GUARD_BPS = 300      # pause entries once equity is this far below its peak
LAST_ENTRY_SEQ = 1410   # no new entries in the final bars of the window
MAX_SLIPPAGE_BPS = 100  # allowed move from the latest close for any fill
USD = 1_000_000         # quote units per USDC


def _er(closes, n):
    """Kaufman efficiency ratio over the last n closes (0 when flat)."""
    if len(closes) <= n:
        return 0.0
    move = abs(closes[-1] - closes[-1 - n])
    wiggle = 0
    for i in range(len(closes) - n, len(closes)):
        wiggle += abs(closes[i] - closes[i - 1])
    return move / wiggle if wiggle > 0 else 0.0


def _avg_cost_price(state, symbol):
    """Average entry price of the held position, in raw price units (int)."""
    holding = state.positions.get(symbol)
    if holding is None or holding.qty <= 0:
        return None
    spec = state.symbols[symbol]
    quote_scale = state.hello["capital"]["quote_scale"]
    num = holding.cost * 10 ** (spec["qty_scale"] + spec["price_scale"])
    den = holding.qty * 10 ** quote_scale
    return num // den if den > 0 else None


class _Asset:
    """Per-symbol rolling state, all derived from bars seen so far."""

    __slots__ = (
        "closes",
        "last_entry_bar",
        "ladder_step",
        "position_open_bar",
    )

    def __init__(self):
        self.closes = deque(maxlen=300)
        self.last_entry_bar = -10 ** 9
        self.ladder_step = 0
        self.position_open_bar = None

    def reset_position(self):
        self.ladder_step = 0
        self.position_open_bar = None


class Bot:
    def __init__(self, state):
        self.state = state
        self.assets = {s: _Asset() for s in state.symbols}
        self.peak_equity = state.equity

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        for bar in batch["bars"]:
            asset = self.assets.get(bar["symbol"])
            if asset is not None:
                asset.closes.append(int(bar["c"]))
        if state.equity > self.peak_equity:
            self.peak_equity = state.equity

        orders = []
        spent = 0  # quote units committed to buys in this reply
        # Reconcile fills first: confirmed buys advance the ladder.
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                continue
            symbol = fill.get("symbol")
            asset = self.assets.get(symbol)
            if asset is None:
                continue
            if fill.get("side") == "buy":
                asset.ladder_step += 1
                # The fill is reported in the batch of the bar it filled
                # at, so the current seq is its bar.  (fill_bar carries
                # a millisecond timestamp, not a bar index -- do not use
                # it for bar arithmetic.)
                asset.last_entry_bar = state.seq
                if asset.position_open_bar is None:
                    asset.position_open_bar = state.seq
            elif fill.get("side") == "sell":
                # A sell that empties the position resets the ladder.
                if symbol not in state.positions:
                    asset.reset_position()

        for symbol in state.symbols:
            asset = self.assets[symbol]
            holding = state.positions.get(symbol)
            close = state.close(symbol)
            if close is None:
                continue
            if holding is None:
                # No position: the ladder is free for a first entry.
                asset.reset_position()
            else:
                orders.extend(self._exits(state, symbol, asset, holding, close))
                # An exit this bar takes precedence over a new entry.
                if any(o["symbol"] == symbol for o in orders):
                    continue
            if len(orders) >= 16:
                break
            buy = self._entry(state, symbol, asset, holding, close, spent)
            if buy is not None:
                orders.append(buy)
                spent += int(buy["notional_quote_units"])

        return orders[:16]

    def _exits(self, state, symbol, asset, holding, close):
        """Fixed-target, stop and time-stop exits for one held position."""
        avg = _avg_cost_price(state, symbol)
        if avg is None or avg <= 0:
            return []
        gain_bps = (close - avg) * 10_000 // avg
        qty = holding.qty
        if gain_bps <= STOP_BPS:
            return [self._sell(symbol, qty, "stop")]
        if asset.position_open_bar is not None and (
            state.seq - asset.position_open_bar >= TIME_STOP_BARS
        ):
            return [self._sell(symbol, qty, "time")]
        if gain_bps >= TARGET_BPS:
            return [self._sell(symbol, qty, "target")]
        return []

    def _entry(self, state, symbol, asset, holding, close, spent):
        """One ladder buy for a symbol, or None."""
        if state.seq >= LAST_ENTRY_SEQ:
            return None
        if asset.ladder_step >= len(DIP_BPS):
            return None
        if len(asset.closes) <= HIGH_BARS:
            return None
        if state.seq - asset.last_entry_bar < PACER_BARS:
            return None
        # Internal drawdown guard: pause entries while equity is off its peak.
        if state.equity * 10_000 < self.peak_equity * (10_000 - DD_GUARD_BPS):
            return None
        closes = asset.closes
        high = max(list(closes)[-HIGH_BARS:])
        dip_bps = (high - close) * 10_000 // high if high > 0 else 0
        if dip_bps < DIP_BPS[asset.ladder_step]:
            return None
        # The dip must have stopped deepening: the close sits above its
        # own low of the last CONFIRM_BARS bars.
        if close <= min(list(closes)[-CONFIRM_BARS:]):
            return None
        # Choppy dips revert; directional plunges keep falling.
        if _er(closes, ER_BARS) > ER_MAX:
            return None
        # Size the tranche inside every cap.
        notional = TRANCHE_USD[asset.ladder_step] * USD
        room = state.weight_room(symbol)
        if room < notional:
            notional = room
        held_value = state.value(symbol, holding.qty) if holding is not None else 0
        asset_cap = PER_ASSET_CAP_USD * USD - held_value
        if asset_cap < notional:
            notional = asset_cap
        total_cap = (
            state.equity * TOTAL_EXPOSURE_BPS // 10_000
            - sum(state.value(s, h.qty) for s, h in state.positions.items())
        )
        if total_cap < notional:
            notional = total_cap
        cash_left = state.cash - spent
        if cash_left < notional:
            notional = cash_left
        if notional < USD:
            return None
        return {
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": int(notional),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    @staticmethod
    def _sell(symbol, qty, _why):
        return {
            "side": "sell",
            "symbol": symbol,
            "qty": int(qty),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }


def main():
    holder = {}

    def on_hello(state):
        holder["bot"] = Bot(state)

    def on_batch(state, batch):
        return holder["bot"].on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
