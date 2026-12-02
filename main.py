"""stocks-race-24h-20261202-0400: a 60-bar momentum bot for tokenised stocks.

Strategy (chosen from ~150 configurations tested on the dev window; every
baseline the kit ships loses there — buy-and-hold +$1.96, momentum -$22.42,
ema-cross -$64.03, rsi-bollinger -$31.80 — and 1-minute Donchian breakouts
lose $26-$65 to whipsaw):

  Signal: ret60, the 60-bar return of the close, per symbol, against absolute
  thresholds — NVDAX & TSLAX enter at +1.0% / +1.3% / +1.8%, QQQX at +0.55% /
  +0.70% / +0.90%. SPYX is never traded: its best 60-bar return on the dev
  window (0.53%) is below a round trip's ~0.42% toll, so it cannot pay.
  A full-size round trip costs ~42 bps (10 bps fee + 5 bps slippage + price
  impact each way), so a trade has to catch a move larger than that.

  Sizing: three tranches per symbol, 20% / 15% / 15% of equity (at most 50%
  of equity in one symbol, the weight room measured off the position's
  current value). Each tranche is bought only while its threshold holds, so
  entry and exit thresholds give hysteresis: tranche 3 exits when ret60
  falls below +0.5%, tranche 2 below +0.2%, tranche 1 — and with it the
  whole position — below -0.2%. A trailing stop sells the whole position
  when its value/cost ratio falls 150 bps below the best ratio reached
  since the position opened.

  Regime filter for the additional tranches (T2/T3): ret240 must be >= -0.5%
  (once 240 bars of history exist; before that the filter is neutral and
  the tranches are allowed). Tranche 1 is never filtered.

  Orders cap slippage at 200 bps past the close they were decided on.

Determinism: integer arithmetic only (every return comparison is a
cross-multiplication, no floats anywhere), no clock, no environment, no
files, no network, no randomness, fixed iteration order. The same bars
always give the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL_ORDER = ("NVDAX", "TSLAX", "QQQX")  # SPYX is never traded (see above).

# Entry thresholds on ret60, in bps, per tranche (T1 / T2 / T3).
ENTER_BPS = {
    "NVDAX": (100, 130, 180),
    "TSLAX": (100, 130, 180),
    "QQQX": (55, 70, 90),
}
# Tranche sizes, in bps of equity.
TRANCHE_BPS = (2000, 1500, 1500)
# Exit thresholds on ret60, in bps: T1 (whole position) below -20,
# T2 below +20, T3 below +50.
EXIT_BPS = (-20, 20, 50)
# Regime filter for the additional tranches (T2/T3): ret240 >= -50 bps.
REGIME_BPS = -50
# Trailing stop, in bps below the peak value/cost ratio of the position.
TRAIL_BPS = 150
MAX_SLIPPAGE_BPS = 200


def ret_at_least(close, ref, bps):
    """True when close/ref - 1 >= bps/10000, in integers (bps may be < 0)."""
    return close * 10000 >= ref * (10000 + bps)


def ret_below(close, ref, bps):
    """True when close/ref - 1 < bps/10000, in integers."""
    return close * 10000 < ref * (10000 + bps)


class Series:
    """Per-symbol state: close history and the three tranches."""

    def __init__(self):
        self.closes = []                     # closes, oldest first
        self.tranche_qty = [None, None, None]  # filled qty per tranche
        self.selling = [False, False, False]   # sell sent, fill pending
        self.peak_bps = 0                    # best value/cost ratio, in bps

    def push(self, close):
        self.closes.append(close)


SERIES = {}
# client_id -> (symbol, tranche index, "buy" | "sell"), orders awaiting a fill.
PENDING = {}


def _sell_order(series, sym, idx, qty, seq):
    cid = "s%d-%s-t%d" % (seq, sym, idx)
    PENDING[cid] = (sym, idx, "sell")
    series.selling[idx] = True
    return {
        "side": "sell",
        "symbol": sym,
        "client_id": cid,
        "qty": qty,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def on_batch(state, batch):
    if state.warming_up:
        # Warm-up bars seed the history; orders on them would be rejected.
        for bar in batch["bars"]:
            SERIES.setdefault(bar["symbol"], Series()).push(int(bar["c"]))
        return []

    # 1. Fold the fills of the orders sent on the previous batch.
    for fill in batch.get("fills", []):
        info = PENDING.pop(fill.get("client_id"), None)
        if info is None:
            continue
        sym, idx, kind = info
        series = SERIES.get(sym)
        if series is None:
            continue
        if kind == "buy":
            if fill.get("status") == "filled":
                series.tranche_qty[idx] = int(fill["qty"])
        else:
            series.selling[idx] = False
            if fill.get("status") == "filled":
                series.tranche_qty[idx] = None
                if all(q is None for q in series.tranche_qty):
                    series.peak_bps = 0

    fresh = set()
    for bar in batch["bars"]:
        fresh.add(bar["symbol"])
        SERIES.setdefault(bar["symbol"], Series()).push(int(bar["c"]))

    orders = []
    cash_left = state.cash
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])

    for sym in SYMBOL_ORDER:
        if sym not in fresh:
            continue
        series = SERIES[sym]
        closes = series.closes
        k = len(closes)
        if k < 61:
            continue
        close = closes[-1]
        c60 = closes[-61]
        held = state.positions.get(sym)
        held_qty = held.qty if held is not None else 0

        # Adopt an untracked position as tranche 1 (defensive; the fill
        # tracking above should already know every tranche's quantity).
        if held_qty > 0 and all(q is None for q in series.tranche_qty):
            series.tranche_qty[0] = held_qty

        # 2. Exits.
        full_exit = False
        if held is not None and held_qty > 0 and any(
            q is not None for q in series.tranche_qty
        ):
            value = state.value(sym, held_qty)
            if held.cost > 0:
                ratio_bps = value * 10000 // held.cost
                if ratio_bps > series.peak_bps:
                    series.peak_bps = ratio_bps
                if series.peak_bps > 0 and ratio_bps <= series.peak_bps - TRAIL_BPS:
                    full_exit = True
            if not full_exit:
                # Tranche 3, then tranche 2, exit as the 60-bar momentum fades.
                if (
                    ret_below(close, c60, EXIT_BPS[2])
                    and series.tranche_qty[2] is not None
                    and not series.selling[2]
                ):
                    qty = series.tranche_qty[2]
                    if qty > held_qty:
                        qty = held_qty
                    orders.append(_sell_order(series, sym, 2, qty, state.seq))
                if (
                    ret_below(close, c60, EXIT_BPS[1])
                    and series.tranche_qty[1] is not None
                    and not series.selling[1]
                ):
                    qty = series.tranche_qty[1]
                    if qty > held_qty:
                        qty = held_qty
                    orders.append(_sell_order(series, sym, 1, qty, state.seq))
                # Tranche 1's exit sells the whole position.
                if ret_below(close, c60, EXIT_BPS[0]):
                    full_exit = True
            if full_exit:
                for i in range(3):
                    if series.tranche_qty[i] is not None and not series.selling[i]:
                        qty = series.tranche_qty[i]
                        if qty > held_qty:
                            qty = held_qty
                        if qty > 0:
                            orders.append(_sell_order(series, sym, i, qty, state.seq))
                # No re-entry on the bar the position was sold.
                continue

        # 3. Entries. The regime filter gates the additional tranches only.
        regime_ok = True
        if k >= 241:
            regime_ok = ret_at_least(close, closes[-241], REGIME_BPS)
        room = state.weight_room(sym)
        decided_room = 0
        for i in range(3):
            if series.tranche_qty[i] is not None or series.selling[i]:
                continue
            if i > 0 and not regime_ok:
                continue
            if not ret_at_least(close, c60, ENTER_BPS[sym][i]):
                continue
            want = TRANCHE_BPS[i] * state.equity // 10000
            notional = want
            if room - decided_room < notional:
                notional = room - decided_room
            if cash_left < notional:
                notional = cash_left
            if notional < min_notional:
                continue
            cid = "b%d-%s-t%d" % (state.seq, sym, i)
            PENDING[cid] = (sym, i, "buy")
            orders.append(
                {
                    "side": "buy",
                    "symbol": sym,
                    "client_id": cid,
                    "notional_quote_units": notional,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
            decided_room += notional
            cash_left -= notional

    return orders


makefun_bars.run(on_batch)
