"""Working orders: W3's HELD LEVELS, and nothing at any broker.

A working order on this desk is a level the trader set that the spread
has not reached yet. Nothing rests anywhere - there is no broker order
to rest - so every one of them is watched HERE, and when the EXECUTABLE
spread reaches it:

- an ENTRY level RECORDS the trade, both legs at the touch, through the
  same `Recorder.market_entry` a click takes, and raises an ALERT that
  spells out what to place in TT;
- a CLOSING level (a reducing click, Close @ Limit) RECORDS the close of
  its position by ticket and raises an alert to close it in TT.

The trigger reads the executable side for the order's own direction - a
BUY is reached when the spread can be BOUGHT at or under its level, a
SELL when it can be SOLD at or over it - the side the ladder drew the
level on.

What W3's quoter also did - rest a real pending on one leg, re-peg it,
hedge the other leg when it filled - is gone with the orders.
"""

import logging

from .book import close_failure
from .models import OrderState, OrderType, SpreadSide
from .recorder import slippage
from .spread import compute_spread


class QuoteGroup:
    """One (pair, side, level[, position]) and the clicks behind it."""

    def __init__(self, pair_key, side, level, leg=None, position_id=None):
        self.pair_key = pair_key
        #: Set when this level CLOSES a position.
        self.position_id = position_id
        self.side = SpreadSide(side)
        self.level = float(level)
        self.leg = 'both'
        #: Kept for W3's shape: nothing is ever at a broker.
        self.ticket = None
        self.price = None
        self.volume = 0.0
        self.repegs = 0
        self.reason = None
        self.orders = []
        self.close_attempts = 0
        #: Spreads to OPEN once this close has been recorded, when the
        #: click that armed it was bigger than the position it covered.
        self.open_after = 0.0
        self.escalated = False
        self.held = True
        self.rechecks_missed = 0

    @property
    def quantity(self):
        return sum(o.remaining for o in self.orders if o.is_working)

    @property
    def closing(self):
        return self.position_id is not None

    def to_dict(self):
        return {'pair_key': self.pair_key, 'side': self.side.value,
                'level': self.level, 'leg': 'BOTH', 'held': True,
                'rechecks_missed': self.rechecks_missed,
                'position_id': self.position_id,
                'intent': 'CLOSE' if self.closing else 'OPEN',
                'ticket': None, 'price': None, 'volume': 0.0, 'repegs': 0,
                'quantity': self.quantity, 'reason': self.reason,
                'open_after': self.open_after,
                'escalated': self.escalated,
                'orders': [o.order_id for o in self.orders]}


def quoting_leg(pair):
    """W3 named the leg a quote rested on. Nothing rests here."""
    return 'both'


def closing_trigger_reached(side, level, md):
    """Has the market come to a held level? A price nobody has NEVER
    triggers: None is unknown, not "reached"."""
    if not md or level is None:
        return False
    side = SpreadSide(getattr(side, 'value', side))
    if side is SpreadSide.BUY:
        offer = md.get('long_spread')
        return offer is not None and offer <= level + 1e-9
    bid = md.get('short_spread')
    return bid is not None and bid >= level - 1e-9


class Quoter:
    """Holds every working level and works them each poll."""

    def __init__(self, config, legs, executor, book):
        self.config = config
        self.legs = legs
        #: The recorder (named for the shape W3's callers read).
        self.executor = executor
        self.book = book
        self.groups = {}
        self.hedge_times = []
        self._markets = {}
        #: Called with (pair key, reason, side, level) when a level that
        #: was reached could not be recorded.
        self.on_refusal = None
        #: Called with a position whenever THIS module changes it.
        self.on_change = None
        #: Called with an alert dict when a level records a trade: the
        #: trader must now place or close it in TT.
        self.on_alert = None

    # -- the ladder's side of it -------------------------------------------

    def key_for(self, order):
        return (order.pair_key, order.side.value, round(order.level, 10),
                order.position_id)

    def key_for_group(self, group):
        return (group.pair_key, group.side.value, round(group.level, 10),
                group.position_id)

    def group_for(self, pair, order):
        key = self.key_for(order)
        group = self.groups.get(key)
        if group is None:
            group = QuoteGroup(order.pair_key, order.side, order.level,
                               position_id=order.position_id)
            self.groups[key] = group
        if order not in group.orders:
            group.orders.append(order)
        return group

    def cancel(self, order):
        self.book.cancel(order.order_id)
        return self.groups.get(self.key_for(order))

    def triggers(self, pair=None):
        """Every entry is held and recorded at its level."""
        return True

    # -- the loop ----------------------------------------------------------

    def work(self, pair, md):
        events = []
        self._markets[pair.key] = md
        for key, group in list(self.groups.items()):
            if group.pair_key != pair.key:
                continue
            if group.closing:
                event = self._work_closing(pair, md, group)
            else:
                event = self._work_trigger(pair, md, group)
            if event:
                events.append(event)
        return events

    def watch_dark(self, pair, reason):
        """This pair has NO PRICE: nothing is reached on nothing. The
        levels stay, each saying why it is waiting."""
        for group in self.groups.values():
            if group.pair_key == pair.key:
                group.reason = reason
        return []

    def _alert(self, pair, kind, text, position=None, level=None, side=None):
        if self.on_alert is None:
            return
        try:
            self.on_alert({'pair': pair.key, 'kind': kind, 'text': text,
                           'position_id': getattr(position, 'position_id',
                                                  None),
                           'level': level, 'side': side})
        except Exception as e:                    # never lose the pass
            logging.error('could not raise the alert: %s', e)

    def _work_trigger(self, pair, md, group):
        """One pass over a held ENTRY level."""
        key = self.key_for_group(group)
        if not group.quantity:
            self.groups.pop(key, None)
            return None
        if not md or md.get('guard_reason'):
            group.reason = (f"{(md or {}).get('guard_reason') or 'no price'}"
                            f" — holding the level, nothing recorded")
            return None
        if not closing_trigger_reached(group.side, group.level, md):
            group.reason = None
            return None
        if self.config.get('RECHECK_BEFORE_SEND', True):
            fresh, why = self._fresh_market(pair, md)
            if fresh is None:
                group.reason = (f'could not re-read the prices ({why}) — '
                                f'nothing recorded')
                return None
            if not closing_trigger_reached(group.side, group.level, fresh):
                group.rechecks_missed += 1
                group.reason = None
                return {'group': key, 'action': 'recheck_missed',
                        'level': group.level}
            md = fresh
        quantity = group.quantity
        try:
            result = self.executor.market_entry(
                pair, group.side, md, quantity, clicked_level=group.level)
            reason = result.reason
        except Exception as e:
            result, reason = None, f'the recording raised: {e}'
        if result is not None and result.ok and result.position:
            position = result.position
            position.order_type = OrderType.LIMIT
            position = self.book.add_position(position)
            self._settle_orders(group, position.quantity or quantity)
            if not group.quantity:
                self.groups.pop(key, None)
            self._remember(position)
            self._alert(pair, 'LEVEL_ENTRY',
                        f'{group.side.value} {quantity:g} reached '
                        f'{group.level:g} — {result.tt}', position,
                        group.level, group.side.value)
            return {'group': key, 'action': 'triggered', 'ok': True,
                    'position': position.position_id, 'level': group.level,
                    'entry_spread': position.entry_spread, 'tt': result.tt}
        reason = (f'reached {group.level:g} but was not recorded: '
                  f'{reason or "no reason given"}')
        logging.warning('%s: %s %g - %s', pair.key, group.side.value,
                        quantity, reason)
        for order in group.orders:
            if order.is_working:
                order.state = OrderState.REJECTED
                order.reason = reason
        self.groups.pop(key, None)
        if self.on_refusal is not None:
            try:
                self.on_refusal(pair.key, reason, group.side.value,
                                group.level)
            except Exception as e:
                logging.error('could not record the refusal: %s', e)
        return {'group': key, 'action': 'rejected', 'ok': False,
                'reason': reason}

    def _fresh_market(self, pair, md):
        """Both legs' prices read NOW, as the poll's market data."""
        ticks = {}
        for name, account, symbol in (('A', pair.account_a, pair.symbol_a),
                                      ('B', pair.account_b, pair.symbol_b)):
            leg = self.legs.get(account)
            try:
                tick = leg.tick(symbol) if leg is not None else None
            except Exception as e:
                tick, error = None, str(e)
            else:
                error = 'no tick'
            if not tick:
                return None, f'leg {name} {symbol}: {error}'
            ticks[name] = tick
        try:
            fresh = compute_spread(pair, ticks['A'], ticks['B'],
                                   pair.hedge_ratio,
                                   clock=self.executor.clock)
        except Exception as e:
            return None, f'the prices did not make a spread: {e}'
        return dict(md, **fresh), None

    def _work_closing(self, pair, md, group):
        """One pass over a held CLOSE level."""
        key = self.key_for_group(group)
        position = self.book.position(group.position_id)
        if position is None or not position.is_open:
            if group.open_after > 0:
                logging.info(
                    '%s: %s was closed elsewhere, so the %g spread(s) that '
                    'click would have opened are dropped', pair.key,
                    group.position_id, group.open_after)
            self.groups.pop(key, None)
            return None
        if not group.quantity:
            self.groups.pop(key, None)
            return None
        if not md or md.get('guard_reason'):
            group.reason = (f"{(md or {}).get('guard_reason') or 'no price'}"
                            f" — the close level is held")
            return None
        if not closing_trigger_reached(group.side, group.level, md):
            group.close_attempts = 0
            group.escalated = False
            group.reason = None
            return None
        if group.escalated:
            return None
        group.reason = None
        held = float(position.quantity or 0.0)
        wanted = group.quantity
        part = None if wanted >= held - 1e-9 else wanted
        quantity = position.quantity
        try:
            answer = self.executor.close_position(
                pair, position, md, reason=self._close_reason(group),
                quantity=part, disarm=False)
        except Exception as e:
            self._close_got_nowhere(pair, group,
                                    f'the recording raised: {e}')
            return {'group': key, 'action': 'close_failed',
                    'position': position.position_id, 'ok': False,
                    'escalated': group.escalated, 'reason': group.reason}
        if not answer.get('ok'):
            self._close_got_nowhere(pair, group,
                                    close_failure(answer, position))
            self._remember(position)
            return {'group': key, 'action': 'close_failed',
                    'position': position.position_id, 'ok': False,
                    'escalated': group.escalated, 'reason': group.reason}
        group.close_attempts = 0
        self._alert(pair, 'LEVEL_EXIT',
                    f'{position.position_id} reached {group.level:g} — '
                    f'{answer.get("tt")}', position, group.level,
                    group.side.value)
        if answer.get('partial'):
            self._settle_orders(group, quantity * answer.get('fraction', 0.0))
            self._remember(position)
            return {'group': key, 'action': 'closed_part_at_level',
                    'position': position.position_id, 'level': group.level,
                    'remaining': answer.get('remaining'), 'ok': True,
                    'tt': answer.get('tt')}
        self.groups.pop(key, None)
        for order in group.orders:
            if order.is_working:
                order.filled_quantity = order.quantity
                order.state = OrderState.FILLED
        self._remember(position)
        event = {'group': key, 'action': 'closed_at_level',
                 'position': position.position_id, 'level': group.level,
                 'ok': True, 'tt': answer.get('tt')}
        if group.open_after > 0:
            opened = self.book.add_order(pair, group.side, group.level,
                                         group.open_after)
            self.group_for(pair, opened)
            event['opened_remainder'] = group.open_after
        return event

    def _close_got_nowhere(self, pair, group, reason):
        group.close_attempts += 1
        attempts = int(self.config.get('CLOSE_ATTEMPTS', 3) or 3)
        group.reason = reason
        if group.close_attempts < attempts:
            logging.error('%s: a close level at %s was not recorded: %s',
                          pair.key, group.level, reason)
            return
        group.escalated = True
        group.reason = (f'CLOSE IT BY HAND — {reason} '
                        f'(after {group.close_attempts} attempts)')
        logging.critical('%s: %s', pair.key, group.reason)

    def _close_reason(self, group):
        if any(getattr(o, 'auto_armed', False) for o in group.orders):
            return 'auto take-profit'
        return 'closed by the trader'

    def arm(self, pair, position, level, quantity=None, auto=False):
        """Hold a level to CLOSE `position` - the trader's own, from a
        reducing click or Close @ Limit."""
        if level is None:
            return None
        existing = self.book.orders_for_position(position.position_id)
        if auto:
            if existing:
                return existing[0]
        else:
            agreed = [o for o in existing
                      if getattr(o, 'auto_armed', False)
                      and abs(o.level - level) < 1e-9]
            if agreed:
                return agreed[0]
        order = self.book.add_order(
            pair, position.side.opposite, level,
            quantity if quantity is not None else position.quantity,
            order_type=OrderType.LIMIT,
            position_id=position.position_id, auto_armed=auto)
        self.group_for(pair, order)
        logging.info('%s: the trader set a level to close %s at %s',
                     pair.key, position.position_id, level)
        return order

    def carry_remainder(self, order, quantity):
        group = self.groups.get(self.key_for(order))
        if group is None:
            return False
        group.open_after = float(quantity or 0.0)
        return True

    def disarm(self, position_id, reason='its position is gone'):
        """Drop every closing level armed against one position."""
        pulled = []
        for order in self.book.orders_for_position(position_id):
            self.book.cancel(order.order_id, reason)
            pulled.append(order)
        for key, group in list(self.groups.items()):
            if group.position_id == position_id:
                if group.open_after > 0:
                    logging.info(
                        '%s: %s — the %g spread(s) that click would have '
                        'opened afterwards are dropped with it',
                        group.pair_key, reason, group.open_after)
                self.groups.pop(key, None)
        return pulled

    def disarm_auto(self, position_id, reason):
        pulled = []
        for order in self.book.auto_armed_for(position_id):
            self.book.cancel(order.order_id, reason)
            pulled.append(order)
            for key, group in list(self.groups.items()):
                if group.position_id == position_id and any(
                        o.order_id == order.order_id for o in group.orders):
                    self.groups.pop(key, None)
        return pulled

    def _remember(self, position):
        if self.on_change is not None and position is not None:
            try:
                self.on_change(position)
            except Exception as e:
                logging.critical('could not persist %s: %s',
                                 position.position_id, e)
        return position

    def _settle_orders(self, group, filled_spreads):
        remaining = filled_spreads
        for order in sorted((o for o in group.orders if o.is_working),
                            key=lambda o: o.created_at):
            if remaining <= 1e-9:
                break
            take = min(order.remaining, remaining)
            order.filled_quantity += take
            remaining -= take
            if order.remaining <= 1e-9:
                order.state = OrderState.FILLED

    def snapshot(self, pair_key=None):
        return [group.to_dict() for group in self.groups.values()
                if pair_key is None or group.pair_key == pair_key]


__all__ = ['Quoter', 'QuoteGroup', 'closing_trigger_reached', 'quoting_leg',
           'slippage']
