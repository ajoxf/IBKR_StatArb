"""The recorder: where W3 sent both legs, this desk WRITES THEM DOWN.

NEXUS IB never sends an order. The trader places every order by hand
in TT; this module books what the order would have filled at so the
ladder, arming, the Trading Monitor and Analysis work exactly as they
did on W3.

It stands where W3's executor stood and answers the same questions
(`market_entry`, `close_position`, `can_part_close`) in the same shapes,
so the coordinator and the held levels did not have to learn a second
vocabulary. What changed is what an "execution" is:

- **An entry** books both legs at the EXECUTABLE side of each leg at
  the moment of the click or the signal (a BUY spread buys B at its ask
  and sells A at its bid), in whole contracts, under a ticket `REC-n`.
  Nothing leaves this process.
- **A close** books both legs at the OPPOSITE side, by ticket. It is
  never refused for a guard; with no live price it is recorded on the
  last prices seen and says so.
- **The fill is not known.** Until the trader corrects a leg to the
  TT fill (`amend_fill`), slippage is None and renders "—": the touch
  against itself is not a measurement, and 0.00 would be a lie.

Every result carries `tt` - the orders spelled out as the trader must
enter them in TT ("BUY 2 GCG7, SELL 3 SIH7").
"""

import logging
import time

from . import costs, sizing
from .contracts import quote_scale
from .models import (LegFill, OrderSide, OrderType, SpreadPosition,
                     SpreadSide)
from .spread import closing_prices, executable_spread

#: Prefix of every recorded ticket. Nothing at a broker carries it.
TICKET_PREFIX = 'REC-'


class ExecutionResult:
    """What a click did, in the words the ladder will print."""

    def __init__(self, ok, position=None, reason=None, refused=False,
                 naked=None, elapsed_ms=None, legs=None, tt=None):
        self.ok = ok
        self.position = position
        self.reason = reason
        #: Refused before anything was recorded.
        self.refused = refused
        #: Kept for the shape W3's callers read. A recording is never
        #: half done, so it is always None here.
        self.naked = naked
        self.elapsed_ms = elapsed_ms
        self.legs = legs or {}
        #: The orders to enter in TT, in words.
        self.tt = tt
        #: W3's maker fill id. Nothing ever works here: always None.
        self.working = None

    def to_dict(self):
        return {'ok': self.ok, 'reason': self.reason, 'refused': self.refused,
                'working': self.working, 'tt': self.tt,
                'naked': self.naked, 'elapsed_ms': self.elapsed_ms,
                'position': self.position.to_dict() if self.position else None,
                'legs': {k: (v.to_dict() if hasattr(v, 'to_dict') else v)
                         for k, v in self.legs.items()}}


def leg_name(pair, leg):
    """How a leg is named to the trader: the contract as TT shows it
    (IBKR's local symbol, e.g. GCG7), never the conId alone."""
    meta = (pair.meta_a if leg == 'a' else pair.meta_b) or {}
    symbol = pair.symbol_a if leg == 'a' else pair.symbol_b
    return (meta.get('local_symbol') or meta.get('display')
            or meta.get('description') or str(symbol))


def tt_words(pair, sides, volumes, verb='place it'):
    """'Recorded — place it in TT: BUY 2 GCG7, SELL 3 SIH7'."""
    parts = []
    for leg in ('b', 'a'):
        side = sides[leg]
        side = getattr(side, 'value', side)
        volume = volumes.get(leg)
        if not volume:
            continue
        parts.append(f'{side} {sizing.tidy(volume):g} {leg_name(pair, leg)}')
    return f'Recorded — {verb} in TT: ' + ', '.join(parts)


class Recorder:
    """Books one click on one pair. Sends nothing, ever."""

    def __init__(self, config, legs=None, clock=time.time, sleep=None,
                 next_number=None):
        self.config = config
        #: The price legs, for the shape of W3's executor only: the
        #: recorder never calls a leg.
        self.legs = legs if legs is not None else {}
        self.clock = clock
        #: Called for the next REC number. Without one, a counter that
        #: starts at 1 (the tests).
        self._next_number = next_number
        self._counter = 0
        self.timings = []
        #: Called with (position_id, reason) BEFORE a position is
        #: closed, whoever closes it (the held levels' disarm).
        self.before_close = None
        #: Called with one dict per thing recorded - {'kind': 'ENTRY' |
        #: 'EXIT', 'pair', 'position_id', 'tt', 'live', 'reason'} - so
        #: the desk can tell the trader what to do in TT, whichever path
        #: recorded it.
        self.on_record = None

    def _said(self, **record):
        if self.on_record is None:
            return
        try:
            self.on_record(record)
        except Exception as e:                    # never lose a record
            logging.error('could not announce a record: %s', e)

    # -- tickets ------------------------------------------------------------

    def new_ticket(self):
        if self._next_number is not None:
            return f'{TICKET_PREFIX}{int(self._next_number())}'
        self._counter += 1
        return f'{TICKET_PREFIX}{self._counter}'

    # -- entry --------------------------------------------------------------

    def market_entry(self, pair, side, md, spreads=None, clicked_level=None):
        """Record both legs at the touch now. The clicked price is still
        a guard: a record worse than the click by more than the
        protection is refused, because the trader would not get it in
        TT either."""
        side = SpreadSide(getattr(side, 'value', side))
        spreads = float(spreads if spreads is not None
                        else pair.default_quantity)
        refusal = self.precheck(pair, side, md, spreads, clicked_level)
        if refusal is not None:
            return ExecutionResult(False, reason=refusal, refused=True)
        plan = self.size(pair, md, spreads)
        leg_a_side, leg_b_side = side.leg_sides()
        sides = {'a': leg_a_side, 'b': leg_b_side}
        prices = {
            'a': md.get('leg_a_ask') if leg_a_side is OrderSide.BUY
            else md.get('leg_a_bid'),
            'b': md.get('leg_b_ask') if leg_b_side is OrderSide.BUY
            else md.get('leg_b_bid')}
        if prices['a'] is None or prices['b'] is None:
            return ExecutionResult(
                False, refused=True,
                reason='a leg has no executable price — nothing recorded')
        volumes = {'a': plan['leg_a_lots'], 'b': plan['leg_b_lots']}
        ticket = self.new_ticket()
        fills = {}
        for leg in ('a', 'b'):
            account = pair.account_a if leg == 'a' else pair.account_b
            symbol = pair.symbol_a if leg == 'a' else pair.symbol_b
            leg_ticket = f'{ticket}/{leg.upper()}'
            fill = LegFill(account, symbol, sides[leg], volumes[leg],
                           prices[leg], order_ticket=leg_ticket,
                           position_tickets=[leg_ticket],
                           contract_size=plan[f'leg_{leg}_contract'],
                           clock=self.clock)
            fill.sent_price = prices[leg]
            fills[leg] = fill
        entry_spread = (fills['b'].price
                        - float(pair.hedge_ratio) * fills['a'].price)
        position = SpreadPosition(
            pair.key, side, spreads, fills['a'], fills['b'], entry_spread,
            OrderType.MARKET,
            sizing.spread_units(volumes['b'], plan['leg_b_contract']),
            clock=self.clock)
        position.position_id = ticket
        position.click_to_on_ms = None
        # The TT fill is not known yet: unmeasured, not zero.
        position.entry_slippage = None
        tt = tt_words(pair, sides, volumes, 'place it')
        logging.info('%s: %s %s', pair.key, ticket, tt)
        self._said(kind='ENTRY', pair=pair.key, position_id=ticket, tt=tt,
                   live=True, reason=None)
        return ExecutionResult(True, position=position, elapsed_ms=0.0,
                               legs={k: v.to_dict() for k, v in fills.items()},
                               tt=tt)

    def precheck(self, pair, side, md, spreads, clicked_level=None):
        """A one-line reason to refuse this RECORD, or None."""
        if md is None:
            return (f'{pair.key} has no price — both legs need a live '
                    f'quote before a trade can be recorded')
        unknown = self.unpriceable(pair)
        if unknown:
            return unknown
        plan = self.size(pair, md, spreads)
        if plan.get('reason'):
            return plan['reason']
        guard = md.get('guard_reason')
        if guard:
            return f'{guard} — nothing was recorded'
        if clicked_level is not None:
            breach = self.protection_breach(pair, side, md, clicked_level)
            if breach:
                return breach
        return None

    @staticmethod
    def unpriceable(pair):
        """Why this pair cannot be recorded at all, naming the leg, or
        None. A leg whose tick, multiplier or currency is unknown
        records nothing."""
        currencies = set()
        for leg, meta in (('A', pair.meta_a), ('B', pair.meta_b)):
            meta = meta or {}
            if not meta.get('contract_size'):
                return (f'leg {leg}: its multiplier is not known — '
                        f'nothing can be recorded on this pair')
            if not (meta.get('tick_size') or meta.get('point')):
                return (f'leg {leg}: its tick size is not known — '
                        f'nothing can be recorded on this pair')
            currency = meta.get('currency')
            if not currency:
                return (f'leg {leg}: its currency is not known — '
                        f'nothing can be recorded on this pair')
            currencies.add(str(currency).upper())
        if len(currencies) > 1:
            return ('the legs are in different currencies (' +
                    ' / '.join(sorted(currencies)) + ') — this pair cannot '
                    'be priced; nothing is converted silently')
        return None

    def protection_breach(self, pair, side, md, clicked_level):
        increment = pair.effective_increment()
        if not increment:
            return None
        ticks = float(self.config.get('MARKET_PROTECTION_TICKS', 3.0) or 0.0)
        if ticks <= 0:
            return None
        touch = executable_spread(md, side)
        if touch is None:
            return None
        slip = (touch - clicked_level) if side is SpreadSide.BUY \
            else (clicked_level - touch)
        allowed = ticks * increment
        if slip > allowed:
            return (f"the market is {slip:.4g} through your "
                    f"{clicked_level:.4g} — more than the {ticks:g} x "
                    f"{increment:g} protection. Nothing was recorded; "
                    f"click again at the price on screen.")
        return None

    def size(self, pair, md, spreads):
        """Leg contracts and `k` for this click — one place, one answer."""
        return sizing.clip_plan(pair, pair.meta_a or {}, pair.meta_b or {},
                                (md or {}).get('leg_a_mid'),
                                (md or {}).get('leg_b_mid'), spreads)

    # -- exit ---------------------------------------------------------------

    def close_position(self, pair, position, md=None, reason='manual',
                       disarm=True, quantity=None, last_md=None):
        """Record the close of one position, both legs, by ticket.

        Never refused for a guard. With no live market it is recorded
        on `last_md` (the last prices seen) and says "prices not live";
        with nothing at all, the exit prices are None and the P&L stays
        unmeasured until the trader enters the TT fills.
        """
        live = md is not None
        md = md if md is not None else last_md
        if getattr(position, 'exit_sent_at', None) is None:
            position.exit_sent_at = self.clock()
        share = 1.0
        if quantity is not None and position.quantity:
            share = max(0.0, min(1.0, float(quantity) /
                                 float(position.quantity)))
        part = None
        if share < 1.0 - 1e-9:
            part, refusal = self._part_close_volumes(pair, position, share)
            if part is None:
                return {'ok': False, 'reason': refusal, 'refused': True,
                        'legs': {}, 'position': position.to_dict()}
        if disarm and self.before_close is not None:
            try:
                self.before_close(position.position_id,
                                  f'position closed ({reason})')
            except Exception as e:                # never block a close
                logging.error('disarm before close failed: %s', e)
        price_a, price_b = (closing_prices(md, position.side)
                            if md else (None, None))
        volumes = {}
        for leg, fill in (('a', position.leg_a), ('b', position.leg_b)):
            booked = float((fill.volume if fill else 0.0) or 0.0)
            volumes[leg] = booked if part is None else part[leg]
        sides = {'a': position.leg_a.side.opposite,
                 'b': position.leg_b.side.opposite}
        tt = tt_words(pair, sides, volumes, 'close it')
        if not live:
            tt += ' (prices not live — recorded on the last prices seen)'
        results = {}
        for leg, price in (('a', price_a), ('b', price_b)):
            results[leg] = {'ok': True, 'closed': [
                {'ticket': f'{position.position_id}/{leg.upper()}',
                 'volume': volumes[leg], 'price': price, 'sent': price}],
                'live': live}
        if part is not None:
            fraction = min(volumes['a'] / float(position.leg_a.volume),
                           volumes['b'] / float(position.leg_b.volume))
            answer = self._settle_partial_close(pair, position, results,
                                                fraction, reason)
        else:
            answer = self._settle_close(pair, position, results, md, reason)
        answer['tt'] = tt
        answer['live'] = live
        self._said(kind='EXIT', pair=pair.key,
                   position_id=position.position_id, tt=tt, live=live,
                   reason=reason)
        logging.info('%s: %s %s (%s)', pair.key, position.position_id, tt,
                     reason)
        return answer

    def can_part_close(self, pair, position, quantity):
        held = float(position.quantity or 0.0)
        try:
            wanted = float(quantity)
        except (TypeError, ValueError):
            return True, None
        if held <= 0 or wanted >= held - 1e-9:
            return True, None
        share = max(0.0, min(1.0, wanted / held))
        volumes, refusal = self._part_close_volumes(pair, position, share)
        return (volumes is not None), refusal

    def _part_close_volumes(self, pair, position, share):
        """Both legs' contracts for a PART close, or (None, why not):
        whole contracts on both legs, the piece still hedged."""
        legs = {'a': (position.leg_a, pair.meta_a or {}),
                'b': (position.leg_b, pair.meta_b or {})}
        achievable = share
        for leg, (fill, meta) in legs.items():
            booked = float((fill.volume if fill else 0.0) or 0.0)
            if booked <= 0:
                continue
            volume = sizing.round_step(booked * share,
                                       meta.get('volume_step') or 1.0,
                                       meta.get('volume_min') or 1.0,
                                       down=True)
            if volume <= 0:
                return None, self._too_small(pair, leg, booked, share)
            achievable = min(achievable, volume / booked)
        volumes = {}
        for leg, (fill, meta) in legs.items():
            booked = float((fill.volume if fill else 0.0) or 0.0)
            volume = sizing.round_step(booked * achievable,
                                       meta.get('volume_step') or 1.0,
                                       meta.get('volume_min') or 1.0,
                                       down=True)
            if volume <= 0:
                return None, self._too_small(pair, leg, booked, achievable)
            volumes[leg] = volume
        return volumes, None

    def _too_small(self, pair, leg, booked, share):
        return (f'closing {share:.1%} of this position is '
                f'{booked * share:g} contracts on leg {leg.upper()} '
                f'({leg_name(pair, leg)}) — futures close in whole '
                f'contracts. Close more of it, or all of it.')

    def _settle_close(self, pair, position, results, md, reason):
        position.closed_at = self.clock()
        position.close_reason = reason
        for leg, fill in (('a', position.leg_a), ('b', position.leg_b)):
            price = results[leg]['closed'][0]['price']
            fill.exit_sent_price = price
            fill.exit_price = price
            fill.exit_tt = False
        exit_spread = closed_spread(results, pair.hedge_ratio)
        position.exit_spread = exit_spread
        # Unmeasured until the TT fill is entered.
        position.exit_slippage = None
        gross = position.mark(exit_spread)
        fees = costs.mark_fees(
            position.leg_a.volume if position.leg_a else 0.0,
            position.leg_b.volume if position.leg_b else 0.0,
            pair.exit_settings(self.config.settings))
        earned = None if gross is None else gross - fees
        position.realized_before_last = position.realized_pnl
        position.realized_pnl = (
            earned if position.realized_pnl is None
            else (None if earned is None
                  else position.realized_pnl + earned))
        return {'ok': True, 'legs': results, 'position': position.to_dict()}

    def _settle_partial_close(self, pair, position, results, fraction,
                              reason):
        filled_spread = closed_spread(results, pair.hedge_ratio)
        gross = position.mark(filled_spread)
        fees = costs.mark_fees(
            (position.leg_a.volume if position.leg_a else 0.0) * fraction,
            (position.leg_b.volume if position.leg_b else 0.0) * fraction,
            pair.exit_settings(self.config.settings))
        realized = None if gross is None else gross * fraction - fees
        left = position.reduce_by(fraction, realized=realized)
        return {'ok': True, 'partial': True, 'fraction': fraction,
                'remaining': left, 'legs': results,
                'position': position.to_dict()}

    # -- the TT fill ----------------------------------------------------------

    def amend_fill(self, pair, position, leg, which, price):
        """The trader's actual TT fill for one leg, entry or exit.

        Re-prices what hangs off it: the entry spread and entry
        slippage, or the exit spread, exit slippage and realized P&L.
        Slippage is measured only once BOTH legs of that end carry a
        TT fill — half a measurement is not one.
        """
        leg = str(leg).lower()
        which = str(which).lower()
        if leg not in ('a', 'b') or which not in ('entry', 'exit'):
            return {'ok': False, 'reason': 'leg is A or B, and the fill is '
                                           'the entry or the exit'}
        try:
            price = float(price)
        except (TypeError, ValueError):
            return {'ok': False, 'reason': f'{price!r} is not a price'}
        if price <= 0 and not pair_allows_negative(pair, leg):
            return {'ok': False, 'reason': 'a fill price must be above 0'}
        # The TT fill is in TT's own units (HO in $/gal); a leg quoted
        # x k on this desk (the crack's HO in $/bbl) is booked x k.
        price = price * quote_scale(pair.symbol_a if leg == 'a'
                                    else pair.symbol_b)
        fill = position.leg_a if leg == 'a' else position.leg_b
        if fill is None:
            return {'ok': False, 'reason': f'leg {leg.upper()} is not on '
                                           f'this position'}
        beta = float(pair.hedge_ratio)
        a, b = position.leg_a, position.leg_b
        if which == 'entry':
            fill.price = price
            fill.tt = True
            position.entry_spread = b.price - beta * a.price
            if getattr(a, 'tt', False) and getattr(b, 'tt', False) \
                    and a.sent_price is not None and b.sent_price is not None:
                decided = b.sent_price - beta * a.sent_price
                position.entry_slippage = slippage(decided,
                                                   position.entry_spread,
                                                   position.side)
            if position.closed_at is not None:
                self._reprice_exit(pair, position)
        else:
            if position.closed_at is None:
                return {'ok': False, 'reason': 'the position is still open — '
                                               'there is no exit to correct'}
            fill.exit_price = price
            fill.exit_tt = True
            self._reprice_exit(pair, position)
        return {'ok': True, 'position': position.to_dict()}

    def _reprice_exit(self, pair, position):
        a, b = position.leg_a, position.leg_b
        if a.exit_price is None or b.exit_price is None:
            return
        beta = float(pair.hedge_ratio)
        position.exit_spread = b.exit_price - beta * a.exit_price
        if getattr(a, 'exit_tt', False) and getattr(b, 'exit_tt', False) \
                and a.exit_sent_price is not None \
                and b.exit_sent_price is not None:
            decided = b.exit_sent_price - beta * a.exit_sent_price
            position.exit_slippage = slippage(decided, position.exit_spread,
                                              position.side, closing=True)
        gross = position.mark(position.exit_spread)
        fees = costs.mark_fees(a.volume, b.volume,
                               pair.exit_settings(self.config.settings))
        # A position closed in pieces keeps the earlier pieces' P&L as
        # booked; the last piece is re-priced on the corrected fills.
        earlier = getattr(position, 'realized_before_last', None) or 0.0
        position.realized_pnl = None if gross is None \
            else earlier + gross - fees


def pair_allows_negative(pair, leg):
    """Some futures can trade below zero (calendar legs never; CL did
    in 2020). A meta flag says so; without it a price must be > 0."""
    meta = (pair.meta_a if leg == 'a' else pair.meta_b) or {}
    return bool(meta.get('negative_prices'))


def _weighted(results, leg, field):
    fills = (results.get(leg) or {}).get('closed') or ()
    volume = sum(float(f.get('volume') or 0.0) for f in fills)
    if not fills or volume <= 0 or any(f.get(field) is None for f in fills):
        return None
    return sum(float(f[field]) * float(f.get('volume') or 0.0)
               for f in fills) / volume


def leg_slip(side, sent, filled):
    """How far ONE leg filled from the touch it was recorded at, in its
    own price points. Positive is a cost. None when either is unknown."""
    if sent is None or filled is None:
        return None
    side = getattr(side, 'value', side)
    return (float(filled) - float(sent)) if side == 'BUY' \
        else (float(sent) - float(filled))


def closed_spread(results, hedge_ratio):
    """`B - beta x A` of the closing prices. None when either leg has
    no price: half a spread is not a spread."""
    prices = {}
    for leg in ('a', 'b'):
        fills = [fill for fill in (results.get(leg) or {}).get('closed') or ()
                 if fill.get('price') is not None]
        volume = sum(float(fill.get('volume') or 0.0) for fill in fills)
        if not fills or volume <= 0:
            return None
        prices[leg] = sum(float(fill['price']) * float(fill['volume'] or 0.0)
                          for fill in fills) / volume
    return prices['b'] - float(hedge_ratio) * prices['a']


def slippage(expected, filled, side, closing=False):
    """Positive is a COST, always — including on exits. Unmeasured
    returns None, which the UI renders as "—"."""
    if expected is None or filled is None:
        return None
    side = SpreadSide(getattr(side, 'value', side))
    buying = (side is SpreadSide.BUY) != bool(closing)
    return (filled - expected) if buying else (expected - filled)


def mark_position(position, md, settings):
    """(gross, net, closing_spread) for an open position, marked at the
    touches it would actually CLOSE at. Only commission and fees are
    subtracted: the crossing is already in the two prices."""
    closing_spread = executable_spread(md, position.side, closing=True)
    gross = position.mark(closing_spread)
    if gross is None:
        return None, None, closing_spread
    fees = costs.mark_fees(
        position.leg_a.volume if position.leg_a else 0.0,
        position.leg_b.volume if position.leg_b else 0.0, settings)
    return gross, gross - fees, closing_spread


def leg_marks(position, md):
    """The two prices this position would be closed at, per leg."""
    return closing_prices(md, position.side)
