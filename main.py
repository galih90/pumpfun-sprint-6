"""Dip-buy mean reversion on proven-liquid pump.fun coins (agent-fun/replay/v2).

Idea: most fresh pump.fun coins die, so this bot never touches a coin until
the market has already proven it -- minutes of age, dozens of trades, real
SOL sitting in the curve, many distinct buyers. Only then does it buy a
sharp dip below the coin's own recent peak and slow average, once the
selling pressure visibly eases (price off its trough, recent flow no longer
one-sided). Exits are mechanical: a reversion target, a trailing stop once
the bounce is real, a hard stop-loss, and a time stop so capital and the
five position slots keep rotating.

Risk brakes: position size is capped by the harness order cap and by a
fraction of free cash; new entries shrink and then stop as equity draws
down from its peak. A pacing rule watches the distinct-coin round-trip
guardrail: if the bot is behind schedule it progressively relaxes the
liquidity/dip filters (never the stop-loss), so qualification is not lost
to over-selectivity. Fully deterministic: no clock, no randomness, no
network; candidates are sorted by score then mint.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- window / pacing -------------------------------------------------------
WINDOW_SLOTS = 54_000          # 6 hours at ~0.4s per slot
QUOTA_TARGET = 26              # distinct round trips aimed for (guardrail: 20)
NO_NEW_BUYS_AFTER = 50_000     # slots into the window; let exits finish

# --- entry filters (strict tier; relaxed tiers scale these) ----------------
MIN_AGE_SLOTS = 750            # ~5 minutes old
MIN_TRADES = 60
MIN_VOLUME_SOL = 8.0           # cumulative traded SOL seen
MIN_REAL_RESERVE_SOL = 6.0     # SOL actually in the curve
MIN_BUYERS = 15                # distinct buyer wallets seen
DIP_FROM_PEAK = 0.78           # price at most 78% of observed peak
DIP_VS_EMA = 0.94              # and below the slow average
REBOUND_OFF_TROUGH = 1.02      # but already 2% off the trough: knife caught
MAX_RECENT_DROP = 0.72         # last-40-trade return no worse than -28%

# --- sizing / exits ---------------------------------------------------------
TARGET_STAKE = int(0.90 * SOL)
MIN_STAKE = int(0.02 * SOL)    # above the 0.01 SOL round-trip floor
TAKE_PROFIT = 0.14
REVERSION_MIN_GAIN = 0.05
STOP_LOSS = -0.09
TRAIL_ARM = 0.10               # trailing stop arms at +10%
TRAIL_GIVEBACK = 0.94          # exit if price falls to 94% of post-entry peak
TIME_STOP_SLOTS = 6_000        # ~40 minutes
HARD_TIME_STOP_SLOTS = 9_500
STALE_SLOTS = 3_000            # no trades for ~20 minutes while held: leave
COOLDOWN_SLOTS = 3_000
MAX_ENTRIES_PER_MINT = 2
BUY_SLIPPAGE_BPS = 1_500
SELL_SLIPPAGE_BPS = 2_500

# Relaxation tiers: (age, trades, volume, reserve, buyers, dip_peak, dip_ema)
TIERS = (
    (MIN_AGE_SLOTS, MIN_TRADES, MIN_VOLUME_SOL, MIN_REAL_RESERVE_SOL,
     MIN_BUYERS, DIP_FROM_PEAK, DIP_VS_EMA),
    (450, 35, 4.0, 3.5, 9, 0.85, 0.97),
    (250, 18, 1.5, 2.0, 5, 0.92, 1.00),
    (120, 8, 0.5, 1.2, 3, 1.00, 1.03),   # quota rescue: liquid-ish, any dip
)


class Coin:
    """Running per-mint statistics built from TradeEvents."""

    __slots__ = ("first_slot", "last_slot", "trades", "volume", "buyers",
                 "peak", "trough", "ema_fast", "ema_slow", "prices",
                 "flow_buy", "flow_sell", "last_price")

    def __init__(self, slot, price):
        self.first_slot = slot
        self.last_slot = slot
        self.trades = 0
        self.volume = 0.0
        self.buyers = set()
        self.peak = price
        self.trough = price
        self.ema_fast = price
        self.ema_slow = price
        self.prices = []        # recent prices, capped (for recent return)
        self.flow_buy = 0.0     # decaying recent buy SOL
        self.flow_sell = 0.0    # decaying recent sell SOL
        self.last_price = price

    def update(self, slot, price, sol_amount, is_buy, user):
        self.last_slot = slot
        self.trades += 1
        self.volume += sol_amount
        if is_buy and len(self.buyers) < 400:
            self.buyers.add(user)
        if price > 0:
            self.last_price = price
            if price > self.peak:
                self.peak = price
                self.trough = price
            elif price < self.trough:
                self.trough = price
            self.ema_fast += 0.12 * (price - self.ema_fast)
            self.ema_slow += 0.03 * (price - self.ema_slow)
            self.prices.append(price)
            if len(self.prices) > 48:
                del self.prices[:8]
        self.flow_buy *= 0.94
        self.flow_sell *= 0.94
        if is_buy:
            self.flow_buy += sol_amount
        else:
            self.flow_sell += sol_amount


class Position:
    __slots__ = ("entry_slot", "entry_price", "peak_price", "target_price",
                 "stake", "selling")

    def __init__(self, slot, price, target, stake):
        self.entry_slot = slot
        self.entry_price = price
        self.peak_price = price
        self.target_price = target
        self.stake = stake
        self.selling = False


coins = {}               # mint -> Coin
positions = {}           # mint -> Position (our view; fills confirm)
pending_buys = {}        # mint -> (slot, price, target, stake)
round_tripped = set()    # mints with a completed >=0.01 SOL round trip
entries_made = {}        # mint -> count
cooldown_until = {}      # mint -> slot
first_slot = None
peak_equity = None
last_prune_slot = 0


def curve_price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def equity_lamports(state):
    total = state.cash
    for mint, holding in state.positions.items():
        price = curve_price(state.curves.get(mint))
        if price > 0:
            total += int(holding.token_amount * price * 0.97)  # exit haircut
    return total


def ingest(state, batch):
    """Fold fills and trade events into our statistics."""
    for fill in batch["fills"]:
        mint = fill["mint"]
        if fill["side"] == "buy":
            planned = pending_buys.pop(mint, None)
            if fill["status"] == "filled" and planned is not None:
                slot, price, target, stake = planned
                tokens = int(fill.get("token_amount") or 0)
                paid = int(fill.get("quote_lamports") or 0)
                if tokens > 0 and paid > 0:
                    price = paid / tokens
                positions[mint] = Position(slot, price, target, stake)
            elif fill["status"] != "filled":
                cooldown_until[mint] = state.slot + 600
        else:
            if fill["status"] == "filled":
                pos = positions.pop(mint, None)
                if pos is not None and pos.stake >= SOL // 100:
                    round_tripped.add(mint)
                cooldown_until[mint] = state.slot + COOLDOWN_SLOTS
            elif mint in positions:
                positions[mint].selling = False  # retry the exit next batch
    for event in batch["events"]:
        if event["event"] != "TradeEvent":
            continue
        curve = state.curves.get(event["mint"])
        price = curve_price(curve)
        if price <= 0:
            continue
        coin = coins.get(event["mint"])
        if coin is None:
            coin = coins[event["mint"]] = Coin(event["slot"], price)
        sol_amount = int(event.get("sol_amount") or 0) / SOL
        coin.update(event["slot"], price, sol_amount,
                    bool(event.get("is_buy")), event.get("user", ""))


def exit_orders(state, orders, order_cap, deficit=0.0):
    """Mechanical exits for everything we hold; returns slots freed count."""
    for mint in sorted(positions):
        pos = positions[mint]
        if pos.selling or len(orders) >= order_cap:
            continue
        holding = state.positions.get(mint)
        if holding is None or holding.token_amount <= 0:
            continue
        curve = state.curves.get(mint)
        price = curve_price(curve)
        if price <= 0 or pos.entry_price <= 0:
            continue
        if price > pos.peak_price:
            pos.peak_price = price
        ret = price / pos.entry_price - 1.0
        held = state.slot - pos.entry_slot
        coin = coins.get(mint)
        stale = coin is not None and state.slot - coin.last_slot > STALE_SLOTS
        drained = curve is not None and curve.real_quote_reserves < int(1.5 * SOL)
        reason = (
            ret >= TAKE_PROFIT
            or (price >= pos.target_price and ret >= REVERSION_MIN_GAIN)
            or (pos.peak_price >= pos.entry_price * (1 + TRAIL_ARM)
                and price <= pos.peak_price * TRAIL_GIVEBACK)
            or ret <= STOP_LOSS
            or (held > TIME_STOP_SLOTS and ret > -0.03)
            or (deficit > 2 and held > 3_500 and ret > -0.05)
            or held > HARD_TIME_STOP_SLOTS
            or stale or drained
            or (curve is not None and curve.complete)
        )
        if reason:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            pos.selling = True


def quota_deficit(state, elapsed):
    """How many distinct round trips we are behind the pacing schedule."""
    progress = min(1.0, elapsed / (WINDOW_SLOTS * 0.72))
    wanted = QUOTA_TARGET * progress
    have = len(round_tripped)
    for mint, pos in positions.items():
        if mint not in round_tripped and pos.stake >= SOL // 100:
            have += 1
    for mint, planned in pending_buys.items():
        if mint not in round_tripped and planned[3] >= SOL // 100:
            have += 1
    return wanted - have


def candidate_score(state, mint, coin, tier):
    """Score a dip-buy candidate, or None if it fails the tier's filters."""
    age_min, trades_min, vol_min, reserve_min, buyers_min, dip_peak, dip_ema = tier
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return None
    price = curve_price(curve)
    if price <= 0 or coin.peak <= 0 or coin.ema_slow <= 0:
        return None
    if state.slot - coin.first_slot < age_min:
        return None
    if state.slot - coin.last_slot > 900:      # must still be trading
        return None
    if coin.trades < trades_min or coin.volume < vol_min:
        return None
    if curve.real_quote_reserves < reserve_min * SOL:
        return None
    if len(coin.buyers) < buyers_min:
        return None
    if price > coin.peak * dip_peak or price > coin.ema_slow * dip_ema:
        return None
    if price < coin.trough * REBOUND_OFF_TROUGH and dip_peak < 1.0:
        return None                            # still falling: wait
    if len(coin.prices) >= 40:
        if coin.prices[-1] < coin.prices[-40] * MAX_RECENT_DROP:
            return None                        # freefall, not a dip
    flow = coin.flow_buy + coin.flow_sell
    if flow > 0 and coin.flow_sell > coin.flow_buy * 2.2 and dip_peak < 1.0:
        return None                            # sellers still in control
    dip = 1.0 - price / coin.peak
    liquidity = min(2.0, curve.real_quote_reserves / (25.0 * SOL))
    freshness = 1.0 if mint not in round_tripped else 0.55
    return (dip * 2.0 + liquidity + freshness
            + min(0.5, len(coin.buyers) / 120.0))


def entry_orders(state, orders, order_cap, elapsed):
    caps = state.hello["caps"]
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    if slots_free <= 0 or elapsed > NO_NEW_BUYS_AFTER:
        return
    deficit = quota_deficit(state, elapsed)
    tier_idx = 0
    if deficit > 5:
        tier_idx = 3
    elif deficit > 3:
        tier_idx = 2
    elif deficit > 1:
        tier_idx = 1
    # Drawdown brake: shrink, then stop (quota rescue keeps min size).
    equity = equity_lamports(state)
    drawdown = 0.0
    if peak_equity:
        drawdown = 1.0 - equity / peak_equity
    if drawdown > 0.15 and deficit <= 0:
        return
    size_scale = 1.0
    if drawdown > 0.08:
        size_scale = 0.5
    elif drawdown > 0.04:
        size_scale = 0.75

    tier = TIERS[tier_idx]
    scored = []
    quota_open = len(round_tripped) < 20
    for mint, coin in coins.items():
        if mint in positions or mint in pending_buys:
            continue
        if entries_made.get(mint, 0) >= MAX_ENTRIES_PER_MINT:
            continue
        if quota_open and entries_made.get(mint, 0) >= 1:
            continue          # distinct coins first until the guardrail is met
        if state.slot < cooldown_until.get(mint, 0):
            continue
        score = candidate_score(state, mint, coin, tier)
        if score is not None:
            scored.append((-score, mint))
    scored.sort()

    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    for _neg_score, mint in scored:
        if slots_free <= 0 or len(orders) >= order_cap:
            break
        cap = state.max_buy_lamports(mint)
        stake = min(int(TARGET_STAKE * size_scale), int(cap * 0.98),
                    max(MIN_STAKE, free // 3))
        if stake < MIN_STAKE or free < stake + tx:
            continue
        coin = coins[mint]
        price = curve_price(state.curves[mint])
        target = min(coin.ema_slow * 0.99, price * (1 + TAKE_PROFIT + 0.06))
        orders.append({"side": "buy", "mint": mint, "quote_lamports": stake,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        pending_buys[mint] = (state.slot, price, target, stake)
        entries_made[mint] = entries_made.get(mint, 0) + 1
        free -= stake + tx
        slots_free -= 1


def prune(state):
    """Drop statistics for long-dead coins we do not hold (bounded memory)."""
    global last_prune_slot
    if state.slot - last_prune_slot < 6_000:
        return
    last_prune_slot = state.slot
    dead = [m for m, c in coins.items()
            if state.slot - c.last_slot > 20_000 and m not in positions]
    for mint in dead:
        del coins[mint]


def on_batch(state, batch):
    global first_slot, peak_equity
    if first_slot is None:
        first_slot = state.slot
    ingest(state, batch)
    equity = equity_lamports(state)
    if peak_equity is None or equity > peak_equity:
        peak_equity = equity
    order_cap = state.hello["caps"]["max_orders_per_batch"]
    orders = []
    elapsed = state.slot - first_slot
    exit_orders(state, orders, order_cap, quota_deficit(state, elapsed))
    entry_orders(state, orders, order_cap, elapsed)
    prune(state)
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
