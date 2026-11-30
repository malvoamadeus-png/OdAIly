"""Pre-event trade facts for address attribution and editorial context."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from .actions import snapshot_net_change
from .episodes import advance_episode
from .history import _ordered_by_position
from .models import ZERO, number

DAY_MS = 86_400_000
DIRECTIONAL_PROFIT_LINE = Decimal('10000000')


def directional_profit_story(store, address: str, coin: str, asset: dict) -> dict | None:
    """Attribute realized profit to a side only when the ledger reconciles."""
    start, end = asset.get('first_observed_fill_ms'), asset.get('last_observed_fill_ms')
    total = asset.get('closed_pnl_less_fees')
    if (start is None or end is None or total is None or asset.get('unsupported_fee_currency')
            or number(total) < DIRECTIONAL_PROFIT_LINE):
        return None
    start, end = int(start), int(end)
    boundary, archived = store.archived_episodes(address, coin, start, end)
    episodes = list(archived)
    if boundary is None or boundary < end:
        carry = episodes.pop() if episodes and episodes[-1]['end_ms'] is None and episodes[-1]['continuous'] else None
        raw_start = max(start, boundary + 1) if boundary is not None else start
        fills = store.fills(address, raw_start, end, coin=coin)
        if store.compact_boundary(address) != boundary:
            return None
        if carry and fills:
            # Use the archived terminal position to order the first raw timestamp.
            first = int(fills[0]['time'])
            anchor = {'time': first - 1, 'startPosition': str(number(carry['position']) - 1),
                      'sz': '1', 'side': 'B'}
            fills = _ordered_by_position([anchor, *fills])[1:]
        else:
            fills = _ordered_by_position(fills)
        for fill in fills:
            if fill.get('_ambiguous_order'):
                return None
            carry, completed = advance_episode(carry, fill)
            episodes.extend(completed)
        if carry:
            episodes.append(carry)

    sides: dict[str, list[dict]] = defaultdict(list)
    for episode in episodes:
        if episode['last_fill_ms'] < start or episode['start_ms'] > end:
            continue
        if (episode['start_ms'] < start or episode['last_fill_ms'] > end
                or not episode['continuous'] or episode['unsupported_fee_currency']):
            return None
        sides[episode['direction']].append(episode)

    def net(items: list[dict]) -> Decimal:
        return sum((number(e['closed_pnl']) - number(e['fees_usd']) for e in items), ZERO)

    by_side = {side: net(items) for side, items in sides.items()}
    if abs(sum(by_side.values(), ZERO) - number(total)) > Decimal('0.01'):
        return None
    winners = [side for side, pnl in by_side.items() if pnl >= DIRECTIONAL_PROFIT_LINE]
    if len(winners) != 1:
        return None
    side = winners[0]
    positions = sides[side]
    closed_qty = sum((number(e['closing_quantity']) for e in positions), ZERO)
    if not closed_qty:
        return None
    close_notional = sum((number(e['closing_notional']) for e in positions), ZERO)
    gross = sum((number(e['closed_pnl']) for e in positions), ZERO)
    entry_cost = (close_notional + gross if side == 'short' else close_notional - gross) / closed_qty
    story = {'coin': coin, 'side': side, 'net_profit_usd': str(by_side[side]), 'start_ms': start, 'end_ms': end,
             'closed_quantity': str(closed_qty), 'close_average_usd': str(close_notional / closed_qty),
             'closed_quantity_entry_cost_usd': str(entry_cost)}
    if len(positions) == 1:
        position = positions[0]
        story['remaining_quantity'] = str(abs(number(position['position'])))
        if position['complete_start']:
            story['first_open_ms'] = position['start_ms']
            story['opened_and_added_notional_usd'] = position['opening_notional']
            if position['end_ms'] is not None:
                story['holding_duration_minutes'] = (position['end_ms'] - position['start_ms']) // 60_000
        else:
            prior = _earlier_snapshot(store, address, coin, start, side, entry_cost)
            if prior:
                story['earlier_position_snapshot'] = prior
    return story


def _earlier_snapshot(store, address: str, coin: str, before: int, side: str, cost: Decimal) -> dict | None:
    events = store.candidates_for_address(address, coin=coin, since_ms=max(0, before - 45 * DAY_MS),
                                          before_ms=before, limit=50)
    snapshots = []
    for event in events:
        evidence = event.get('evidence', {})
        for key, stamp in (('position', event.get('observed_ms')),
                           ('previous_position', evidence.get('previous_snapshot_ms'))):
            pos = evidence.get(key) or {}
            if not stamp or not pos or any(pos.get(k) is None for k in ('size', 'mark', 'notional', 'unrealized_pnl')):
                continue
            size = number(pos['size'])
            if size == 0 or (size < 0) != (side == 'short'):
                continue
            known_cost = number(pos['mark']) - number(pos['unrealized_pnl']) / size
            if abs(known_cost - cost) <= cost * Decimal('0.005'):
                snapshots.append({'observed_ms': stamp, 'quantity': str(abs(size)),
                                  'position_value_usd': pos['notional'], 'entry_cost_usd': str(known_cost)})
    return min(snapshots, key=lambda item: item['observed_ms']) if snapshots else None


def with_recent_trade_story(store, event: dict[str, Any]) -> dict[str, Any]:
    addresses = event.get('addresses', [])
    if len(addresses) != 1:
        return event
    evidence = event['evidence']
    cutoff = ((evidence.get('actions') or {}).get('first_fill_ms')
              or evidence.get('previous_snapshot_ms')
              or (evidence.get('news_change') or {}).get('previous_observed_ms')
              or event['observed_ms'])
    candidates = store.candidates_for_address(addresses[0], coin=event['coin'], since_ms=max(0, cutoff - 7 * DAY_MS),
                                               before_ms=event['observed_ms'], limit=50)
    recent = _recent_actions(candidates, int(cutoff))
    if not recent:
        return event
    story: dict[str, Any] = {'actions': recent}
    current = snapshot_net_change(evidence)
    latest = recent[-1]
    previous = latest['net_change']
    if (current and current['direction'] == previous['direction'] == '减少'
            and current['side'] == previous['side']
            and not current['closed'] and not previous['closed']
            and int(cutoff) - latest['last_fill_ms'] <= 36 * 60 * 60 * 1000):
        story['previous_same_side_reduction'] = {
            'last_fill_ms': latest['last_fill_ms'], 'side': previous['side'],
            'reduction_value_usd': previous['estimated_value'],
        }
    losses = {}
    for action in recent:
        closing = action.get('closing_result')
        change = action['net_change']
        if closing and (change['closed'] or change['direction'] == '反手'):
            pnl = number(closing['pnl_usd'])
            side = closing['side']
            if pnl < 0 and (side not in losses or pnl < number(losses[side]['closing_result']['pnl_usd'])):
                losses[side] = action
    if len(losses) == 2:
        ordered_losses = sorted(losses.values(), key=lambda action: action['last_fill_ms'])
        story['opposite_side_closing_losses'] = {
            'combined_pnl_usd': str(sum(number(action['closing_result']['pnl_usd']) for action in losses.values())),
            'closes': [{**action['closing_result'], 'last_fill_ms': action['closing_result'].get('last_close_ms', action['last_fill_ms']),
                        'previous_position_value_usd': action['previous_position_value_usd'],
                        'execution_order': action.get('execution_order')}
                       for action in ordered_losses],
        }
    return {**event, 'evidence': {**evidence, 'recent_trade_story': story}}


def _recent_actions(candidates: list[dict], cutoff: int) -> list[dict]:
    scored = []
    for candidate in candidates:
        evidence = candidate.get('evidence', {})
        actions = evidence.get('actions') or {}
        start, end = actions.get('first_fill_ms'), actions.get('last_fill_ms')
        if start is None or end is None or int(end) >= cutoff or number(actions.get('liquidated_notional', 0)):
            continue
        closing_sides = [side for side in ('long', 'short') if number(actions.get(f'close_{side}_quantity', 0)) > 0]
        fills = set(actions.get('fill_keys') or [])
        change = snapshot_net_change(evidence)
        if not change or number(change['estimated_value']) <= 0:
            continue
        path = actions.get('execution_sequence') or []
        fact = {'first_fill_ms': int(start), 'last_fill_ms': int(end), 'net_change': change,
                'previous_position_value_usd': (evidence.get('previous_position') or {}).get('notional'),
                'position_after_value_usd': (evidence.get('position') or {}).get('notional')}
        if len(closing_sides) == 1 and actions.get('ordinary_closed_pnl') is not None:
            side = closing_sides[0]
            fact['closing_result'] = {'side': side, 'pnl_usd': actions['ordinary_closed_pnl'],
                                      'quantity': actions[f'close_{side}_quantity']}
            close_stamps = [int(leg['last_fill_ms']) for leg in path
                            if leg['action'] == f'close_{side}' and leg.get('last_fill_ms') is not None]
            if close_stamps:
                fact['closing_result']['last_close_ms'] = max(close_stamps)
        if len(path) >= 2:
            fact['execution_order'] = [leg['action'] for leg in path[:8]]
        scored.append((len(closing_sides) == 1, len(fills), fills, fact))
    chosen = []
    used_fills: set[str] = set()
    for _, _, fills, fact in sorted(scored, key=lambda item: item[:2], reverse=True):
        if fills & used_fills or any(
            other['first_fill_ms'] <= fact['last_fill_ms'] and fact['first_fill_ms'] <= other['last_fill_ms']
            for other in chosen
        ):
            continue
        used_fills.update(fills)
        chosen.append(fact)
    # Keep both the last few actions and the most consequential realized results.
    recent = sorted(chosen, key=lambda item: item['last_fill_ms'], reverse=True)[:5]
    material_results = sorted(chosen, key=lambda item: abs(number(item.get('closing_result', {}).get('pnl_usd', 0))),
                              reverse=True)[:4]
    return sorted(recent + [fact for fact in material_results if fact not in recent],
                  key=lambda item: item['last_fill_ms'])
