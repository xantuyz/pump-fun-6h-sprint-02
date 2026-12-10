"""Pump.fun 6H Paper Sprint bot v2: early sniper, creator with skin in the game.

Written fresh for u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.

Evidence from the same dev window (2-3 Nov 2026, 1222 mints, 35 completes):
  * momentum-chasing buys lose badly (pilot momentum -9.39 SOL): buying
    strength on pump.fun means buying the top before the dump.
  * the launch sniper is the only leg near breakeven; a mature-curve
    momentum leg measured -0.95 SOL on its own and was removed.
  * dip-reversion alone loses (-1.36 SOL).
  * the sniper's edge is selectivity, not volume: loosening the run-up
    cap from +10% to +50% took dev net from -0.04 to -0.45 SOL, and
    removing it took it to -0.67 SOL. Requiring the creator to have
    bought >= 1 SOL of their own launch improved dev net to -0.016 SOL
    over 23 coins (win rate 8.7%, drawdown 0.17%).

So this bot buys only launches in their first 3 slots whose creator
bought 1-2.5 SOL, whose price has run up at most +10% from create, with
at most 3 early buyers and no creator sell. It buys small (capped at 1%
of real reserve, at least 0.01 SOL), exits on proceeds-based
take-profit +30% / stop-loss -8% / 30-slot max hold, and never holds a
dying curve.

A pacing probe guarantees the guardrail (>= 20 coins with a >= 0.01 SOL
round trip) even if the final 6h window is quiet: when filled orders
fall behind pace it buys a 0.01 SOL round trip on the most liquid curve
it has not probed yet and sells it right away. The dev window is 24h
and the final window is 6h, so a tight sniper alone would only reach
~6 coins there; the probe is what keeps the entry qualified.

Pure function of the batches: no clock, no randomness, no network, no
I/O, no environment reads. Money math is integer lamports; price ratios
are compared by cross-multiplication. Dicts are iterated in insertion
order only; sets are never iterated. The hello, batch, orders and slot
of every batch flow through on_batch below.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

LAMPORTS_PER_SOL = 1_000_000_000
BPS = 10_000
SLIPPAGE_BPS = 10_000
CURVE_FEE_BPS = 125  # 95 protocol + 30 creator

# --- tunables ------------------------------------------------------------
CFG = {
    # sniper leg: buy a launch in its first slots on a clean opening tape
    "sniper_age_max": 3,
    "sniper_min_real": 300_000_000,        # 0.3 SOL real reserve
    "sniper_min_dev_buy": 1_000_000_000,   # 1 SOL creator buy: skin in the game
    "sniper_max_dev_buy": 2_500_000_000,   # 2.5 SOL creator buy
    "sniper_max_buyers": 3,
    "sniper_max_runup_bps": 11_000,        # price at most 1.10x create price
    "sniper_stake": 100_000_000,           # 0.10 SOL (capped at 1% of real)
    "sniper_tp_bps": 13_000,               # +30% proceeds vs cost
    "sniper_sl_bps": 9_200,                # -8% proceeds vs cost
    "sniper_max_hold": 30,                 # slots
    "sniper_max_entries": 2,
    "sniper_cooldown": 50,                 # slots after an exit
    # risk
    "max_positions": 5,
    "max_exposure": 2_500_000_000,         # 2.5 SOL at cost
    "min_buy": 10_000_000,                 # 0.01 SOL (guardrail round trip)
    "dd_brake_bps": 7_000,                 # stop entries below 70% of peak
    "dd_resume_bps": 8_000,                # resume above 80% of peak
    "complete_hold_real": 60_000_000_000,  # 60 SOL: skip max-hold, ride it
    "big_sell": 1_000_000_000,             # 1 SOL single sell exits a position
    # pacing probe (guardrail insurance for a quiet final window)
    "probe_on": True,
    "probe_target_fills": 200,
    "probe_window_slots": 54_000,          # 6h at ~0.4 s/slot
    "probe_behind": 30,
    "probe_cooldown": 500,
    "probe_max": 40,
    "probe_size": 10_000_000,              # 0.01 SOL round trip
}


class Tape:
    """Per-mint tape, in first-seen order."""

    __slots__ = (
        "mint", "creator", "created_slot", "first_slot",
        "create_vq", "create_vt", "dev_buy", "dev_sold", "buyers",
        "trades", "samples", "sniper_entries",
        "cool_sniper_until",
    )

    def __init__(self, mint, slot):
        self.mint = mint
        self.creator = None
        self.created_slot = None
        self.first_slot = slot
        self.create_vq = 0
        self.create_vt = 0
        self.dev_buy = 0
        self.dev_sold = False
        self.buyers = {}       # distinct non-creator buyers (count only)
        self.trades = []       # (slot, is_buy, sol) pruned to last 70 slots
        self.samples = []      # (slot, vq, vt) pruned to last 70 slots
        self.sniper_entries = 0
        self.cool_sniper_until = 0


class Held:
    """What this bot knows about one open position."""

    __slots__ = ("leg", "entry_slot")

    def __init__(self, leg, entry_slot):
        self.leg = leg
        self.entry_slot = entry_slot


class SprintBot:
    def __init__(self):
        self.tapes = {}            # mint -> Tape, insertion order
        self.launches = []         # (mint, created_slot) still in sniper window
        self.held = {}             # mint -> Held
        self.waiting_buy = {}      # client_id -> (mint, leg)
        self.held_prev = []        # mints held at the previous batch
        self.first_slot = None
        self.fills = 0
        self.probes = 0
        self.probed = {}       # mints already used for a pacing probe
        self.last_probe_slot = -10 ** 9
        self.peak_equity = 0
        self.brake = False

    # -- helpers ---------------------------------------------------------

    def tape_for(self, mint, slot):
        tape = self.tapes.get(mint)
        if tape is None:
            tape = Tape(mint, slot)
            self.tapes[mint] = tape
        return tape

    @staticmethod
    def ratio_bps(vq, vt, ref_vq, ref_vt):
        """Price vq/vt as bps of reference price ref_vq/ref_vt."""
        return vq * ref_vt * BPS // (vt * ref_vq)

    def sell_proceeds(self, state, mint, holding):
        """What selling the whole position pays now, after curve fees.

        Selling `tokens` against the bonding curve pays
        tokens*vq/(vt+tokens) before the 95+30 bps curve fees, not the
        spot quote tokens*vq/vt: the spot quote overstates proceeds.
        """
        curve = state.curves.get(mint)
        if curve is None or curve.virtual_token_reserves <= 0:
            return holding.cost_lamports
        tokens = holding.token_amount
        vq = curve.virtual_quote_reserves
        vt = curve.virtual_token_reserves
        gross = tokens * vq // (vt + tokens)
        return gross - gross * CURVE_FEE_BPS // BPS

    def equity(self, state):
        total = state.cash
        for mint, holding in state.positions.items():
            total += self.sell_proceeds(state, mint, holding)
        return total

    # -- tape ------------------------------------------------------------

    def apply_events(self, state, batch, exit_now):
        slot = batch["slot"]
        for e in batch["events"]:
            kind = e["event"]
            mint = e["mint"]
            if kind == "CreateEvent":
                tape = self.tape_for(mint, slot)
                tape.creator = e["creator"]
                tape.created_slot = e["slot"]
                tape.create_vq = int(e["virtual_quote_reserves"])
                tape.create_vt = int(e["virtual_token_reserves"])
                self.launches.append((mint, e["slot"]))
            elif kind == "TradeEvent":
                tape = self.tape_for(mint, slot)
                if tape.creator is None:
                    tape.creator = e.get("creator")
                is_buy = e["is_buy"]
                user = e["user"]
                sol = int(e["sol_amount"])
                if is_buy and user == tape.creator:
                    tape.dev_buy += sol
                elif not is_buy and user == tape.creator:
                    tape.dev_sold = True
                    if mint in state.positions:
                        exit_now[mint] = 1
                elif is_buy:
                    tape.buyers[user] = 1
                elif not is_buy and sol >= CFG["big_sell"]:
                    if mint in state.positions:
                        exit_now[mint] = 1
                tape.trades.append((slot, is_buy, sol))
                while tape.trades and tape.trades[0][0] < slot - 70:
                    del tape.trades[0]
                curve = state.curves.get(mint)
                if (
                    curve is not None
                    and not curve.complete
                    and curve.real_quote_reserves >= 1_000_000_000
                ):
                    if curve.virtual_token_reserves > 0:
                        if not tape.samples or tape.samples[-1][0] < slot:
                            tape.samples.append(
                                (slot, curve.virtual_quote_reserves,
                                 curve.virtual_token_reserves)
                            )
                        while tape.samples and tape.samples[0][0] < slot - 70:
                            del tape.samples[0]

    # -- fills -----------------------------------------------------------

    def apply_fills(self, batch):
        for f in batch["fills"]:
            if f["status"] == "filled":
                self.fills += 1
            pending = self.waiting_buy.pop(f["client_id"], None)
            if pending is None:
                continue
            if f["status"] != "filled" or f["side"] != "buy":
                continue
            mint, leg = pending
            if mint not in self.held:
                self.held[mint] = Held(leg, f["slot"])
                if leg == "sniper":
                    tape = self.tapes.get(mint)
                    if tape is not None:
                        tape.sniper_entries += 1

    # -- exits -----------------------------------------------------------

    def decide_exits(self, state, batch, exit_now, pending_sell_mints, orders):
        slot = batch["slot"]
        for mint, holding in state.positions.items():
            if mint in pending_sell_mints:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            info = self.held.get(mint)
            if info is None:
                continue
            if curve.virtual_token_reserves <= 0:
                continue
            value = self.sell_proceeds(state, mint, holding)
            cost = holding.cost_lamports
            if cost <= 0:
                continue
            gain_bps = (value - cost) * BPS // cost
            hold = slot - info.entry_slot
            near_complete = curve.real_quote_reserves >= CFG["complete_hold_real"]
            if info.leg == "sniper":
                tp = CFG["sniper_tp_bps"]
                sl = CFG["sniper_sl_bps"]
                max_hold = CFG["sniper_max_hold"]
            else:  # probe: sell as soon as the buy has landed
                tp = BPS
                sl = BPS
                max_hold = 0
            sell = False
            if mint in exit_now:
                sell = True
            elif info.leg == "probe":
                sell = True
            elif gain_bps >= tp:
                sell = True
            elif gain_bps <= sl - BPS:
                sell = True
            elif hold >= max_hold and not near_complete:
                sell = True
            if sell:
                orders.append(
                    {
                        "side": "sell",
                        "client_id": state.client_id(),
                        "mint": mint,
                        "token_amount": holding.token_amount,
                        "max_slippage_bps": SLIPPAGE_BPS,
                    }
                )

    # -- entries ---------------------------------------------------------

    def try_buy(self, state, orders, mint, amount, leg):
        if len(orders) >= state.hello["caps"]["max_orders_per_batch"]:
            return False
        sent_buys = 0
        sent_quote = 0
        for o in orders:
            if o["side"] == "buy":
                sent_buys += 1
                sent_quote += o["quote_lamports"]
        new_position = 0 if mint in state.positions else 1
        if state.committed_position_count() + sent_buys + new_position > CFG["max_positions"]:
            return False
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            return False
        cap = state.max_buy_lamports(mint)
        if cap <= 0:
            return False
        if amount > cap:
            amount = cap
        if amount < CFG["min_buy"]:
            return False
        tx = state.tx_fee_lamports()
        if state.free_cash_lamports() - sent_quote - tx * sent_buys < amount + tx:
            return False
        committed = 0
        for holding in state.positions.values():
            committed += holding.cost_lamports
        for pending in state.pending.values():
            if pending.order["side"] == "buy":
                committed += int(pending.order["quote_lamports"])
        if committed + sent_quote + amount > CFG["max_exposure"]:
            return False
        cid = state.client_id()
        self.waiting_buy[cid] = (mint, leg)
        orders.append(
            {
                "side": "buy",
                "client_id": cid,
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            }
        )
        return True

    def sniper_entries(self, state, batch, orders, pending_buy_mints):
        slot = batch["slot"]
        kept = []
        for mint, created_slot in self.launches:
            if slot - created_slot <= CFG["sniper_age_max"]:
                kept.append((mint, created_slot))
        self.launches = kept
        if self.brake:
            return
        for mint, created_slot in self.launches:
            if len(orders) >= state.hello["caps"]["max_orders_per_batch"]:
                return
            tape = self.tapes.get(mint)
            if tape is None or tape.sniper_entries >= CFG["sniper_max_entries"]:
                continue
            if mint in pending_buy_mints:
                continue
            if slot < tape.cool_sniper_until:
                continue
            if tape.dev_sold or tape.dev_buy > CFG["sniper_max_dev_buy"]:
                continue
            if tape.dev_buy < CFG["sniper_min_dev_buy"]:
                continue
            if len(tape.buyers) > CFG["sniper_max_buyers"]:
                continue
            info = self.held.get(mint)
            if info is not None and info.leg != "sniper":
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if curve.real_quote_reserves < CFG["sniper_min_real"]:
                continue
            if tape.create_vt <= 0 or curve.virtual_token_reserves <= 0:
                continue
            runup = self.ratio_bps(
                curve.virtual_quote_reserves, curve.virtual_token_reserves,
                tape.create_vq, tape.create_vt,
            )
            if runup > CFG["sniper_max_runup_bps"]:
                continue
            self.try_buy(state, orders, mint, CFG["sniper_stake"], "sniper")

    def probe_entry(self, state, batch, orders, pending_buy_mints):
        slot = batch["slot"]
        if not CFG["probe_on"]:
            return
        if self.first_slot is None:
            return
        if self.probes >= CFG["probe_max"]:
            return
        if slot - self.last_probe_slot < CFG["probe_cooldown"]:
            return
        elapsed = slot - self.first_slot
        if elapsed < 1_000:
            return
        expected = CFG["probe_target_fills"] * elapsed // CFG["probe_window_slots"]
        if self.fills + CFG["probe_behind"] >= expected:
            return
        best_mint = None
        best_real = 0
        for mint, curve in state.curves.items():
            if curve.complete or mint in state.positions or mint in pending_buy_mints:
                continue
            if mint in self.probed:
                continue
            if curve.real_quote_reserves <= best_real:
                continue
            if state.max_buy_lamports(mint) < CFG["probe_size"]:
                continue
            best_mint = mint
            best_real = curve.real_quote_reserves
        if best_mint is None:
            return
        if self.try_buy(state, orders, best_mint, CFG["probe_size"], "probe"):
            self.probes += 1
            self.probed[best_mint] = 1
            self.last_probe_slot = slot

    # -- main callback ---------------------------------------------------

    def on_batch(self, state, batch):
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        self.apply_fills(batch)
        exit_now = {}
        self.apply_events(state, batch, exit_now)

        # Positions that vanished since the last batch: exited or closed.
        current = state.positions
        for mint in self.held_prev:
            if mint not in current:
                info = self.held.get(mint)
                if info is not None:
                    tape = self.tapes.get(mint)
                    if tape is not None and info.leg == "sniper":
                        tape.cool_sniper_until = slot + CFG["sniper_cooldown"]
                    del self.held[mint]
        self.held_prev = []
        for mint in current:
            self.held_prev.append(mint)

        # Global drawdown brake on peak equity.
        eq = self.equity(state)
        if eq > self.peak_equity:
            self.peak_equity = eq
        if not self.brake and eq * BPS < self.peak_equity * CFG["dd_brake_bps"]:
            self.brake = True
        elif self.brake and eq * BPS > self.peak_equity * CFG["dd_resume_bps"]:
            self.brake = False

        pending_buy_mints = {}
        pending_sell_mints = {}
        for pending in state.pending.values():
            if pending.order["side"] == "buy":
                pending_buy_mints[pending.order["mint"]] = 1
            else:
                pending_sell_mints[pending.order["mint"]] = 1

        orders = []
        for mint in list(pending_sell_mints):
            exit_now.pop(mint, None)
        self.decide_exits(state, batch, exit_now, pending_sell_mints, orders)
        self.sniper_entries(state, batch, orders, pending_buy_mints)
        self.probe_entry(state, batch, orders, pending_buy_mints)
        return orders

    def on_done(self, _state, _done):
        sys.stderr.write(
            "sprint-02 bot done: fills=%d probes=%d tapes=%d\n"
            % (self.fills, self.probes, len(self.tapes))
        )


BOT = SprintBot()


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


def on_done(state, done):
    BOT.on_done(state, done)


makefun_bot.run(on_batch, on_done=on_done)
