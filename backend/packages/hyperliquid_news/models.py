from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

ZERO = Decimal('0')


def number(value: Any) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f'Invalid numeric field: {value!r}') from exc
    if not result.is_finite():
        raise ValueError('Non-finite numeric field')
    return result


@dataclass(frozen=True)
class Rules:
    # Approved scene thresholds; unapproved directions retain experiment defaults.
    large_position: Decimal = Decimal('10000000')
    oi_share: Decimal = Decimal('0.10')
    market_cap_share: Decimal = Decimal('0.10')
    major_pnl: Decimal = Decimal('5000000')
    other_pnl: Decimal = Decimal('2000000')
    large_pnl_major: Decimal = Decimal('10000000')
    large_pnl_other: Decimal = Decimal('5000000')
    large_pnl_major_ratio: Decimal = Decimal('0.25')
    large_pnl_other_ratio: Decimal = Decimal('0.33')
    action: Decimal = Decimal('3000000')
    account_profit_action: Decimal = Decimal('5000000')
    win_rate_action: Decimal = Decimal('1000000')
    win_rate: Decimal = Decimal('0.70')
    asset_profit: Decimal = Decimal('3000000')
    other_asset_profit: Decimal = Decimal('1000000')
    asset_profit_action: Decimal = Decimal('2000000')
    account_profit: Decimal = Decimal('20000000')
    historical_loss: Decimal = Decimal('20000000')
    min_rounds: int = 5
    liquidation_distance: Decimal = Decimal('0.20')
    giveback_fraction: Decimal = Decimal('0.40')
    giveback_major_pnl: Decimal = Decimal('6000000')
    giveback_other_pnl: Decimal = Decimal('3000000')
    escalation: Decimal = Decimal('2')
    new_address_window_ms: int = 3600000

    def __post_init__(self) -> None:
        for key in ('large_position', 'major_pnl', 'other_pnl', 'large_pnl_major', 'large_pnl_other',
                    'action', 'account_profit_action', 'asset_profit',
                    'other_asset_profit', 'asset_profit_action', 'account_profit',
                    'historical_loss', 'win_rate_action', 'giveback_major_pnl', 'giveback_other_pnl'):
            if number(getattr(self, key)) <= 0:
                raise ValueError(f'{key} must be positive')
        for key in ('oi_share', 'market_cap_share', 'win_rate', 'liquidation_distance',
                    'giveback_fraction', 'large_pnl_major_ratio', 'large_pnl_other_ratio'):
            if not ZERO < number(getattr(self, key)) <= 1:
                raise ValueError(f'{key} must be in (0, 1]')
        if self.escalation <= 1 or min(self.min_rounds, self.new_address_window_ms) < 1:
            raise ValueError('Invalid escalation or sample/window rule')

    def pnl_line(self, coin: str) -> Decimal:
        # Namespaced assets retain their identity, even if their ticker is BTC.
        return self.major_pnl if coin in ('BTC', 'ETH') else self.other_pnl

    def large_pnl_line(self, coin: str) -> Decimal:
        # Namespaced assets retain their identity, even if their ticker is BTC.
        return self.large_pnl_major if coin in ('BTC', 'ETH') else self.large_pnl_other

    def large_pnl_ratio(self, coin: str) -> Decimal:
        # Namespaced assets retain their identity, even if their ticker is BTC.
        return self.large_pnl_major_ratio if coin in ('BTC', 'ETH') else self.large_pnl_other_ratio

    def giveback_pnl_line(self, coin: str) -> Decimal:
        return self.giveback_major_pnl if coin in ('BTC', 'ETH') else self.giveback_other_pnl

    def asset_profit_line(self, coin: str) -> Decimal:
        # Namespaced assets retain their identity, even if their ticker is BTC.
        return self.asset_profit if coin in ('BTC', 'ETH') else self.other_asset_profit


def large_pnl_thresholds(threshold_rules: dict[str, Any] | None, coin: str) -> tuple[Decimal, Decimal]:
    """Resolve (amount_threshold, ratio_threshold) for large floating PnL events, preserving legacy snapshots."""
    defaults = Rules()
    rules = threshold_rules or {}
    is_major = coin in ('BTC', 'ETH')
    amount_key = 'large_pnl_major' if is_major else 'large_pnl_other'
    ratio_key = 'large_pnl_major_ratio' if is_major else 'large_pnl_other_ratio'
    legacy_key = 'major_pnl' if is_major else 'other_pnl'
    if amount_key in rules:
        return number(rules[amount_key]), number(rules.get(ratio_key, ZERO))
    if legacy_key in rules:
        return number(rules[legacy_key]), ZERO
    return defaults.large_pnl_line(coin), defaults.large_pnl_ratio(coin)


@dataclass(frozen=True)
class Position:
    coin: str
    size: Decimal
    notional: Decimal
    mark: Decimal
    unrealized_pnl: Decimal
    liquidation: Decimal | None

    @classmethod
    def from_payload(cls, raw: dict[str, Any]) -> Position:
        size = number(raw['szi'])
        notional = abs(number(raw['positionValue']))
        if size == 0 or notional <= 0:
            raise ValueError('Position must have nonzero size and value')
        coin = str(raw['coin'])
        return cls(coin, size, notional, notional / abs(size), number(raw['unrealizedPnl']),
                   number(raw['liquidationPx']) if raw.get('liquidationPx') is not None else None)

    def facts(self) -> dict[str, Any]:
        return {key: str(value) if isinstance(value, Decimal) else value
                for key, value in vars(self).items()}

    @classmethod
    def restore(cls, raw: dict[str, Any]) -> Position:
        return cls(raw['coin'], number(raw['size']), number(raw['notional']), number(raw['mark']),
                   number(raw['unrealized_pnl']), number(raw['liquidation']) if raw['liquidation'] is not None else None)


@dataclass(frozen=True)
class Candidate:
    key: str
    observed_ms: int
    addresses: tuple[str, ...]
    coin: str
    kinds: tuple[str, ...]
    evidence: dict[str, Any] = field(default_factory=dict)
