from __future__ import annotations

from dataclasses import asdict
from decimal import Decimal
from typing import Any

from .models import (
    AggregationGroup, AssetState, BroadcastState, Direction, PendingCandidate, PriceLock, Tier, Window,
)


AGGREGATION_SECONDS = 180
FOLLOWUP_SECONDS = 1800
PRICE_LOCK_SECONDS = 6 * 3600
ONE_HOUR_RECOVERY_SECONDS = 3600
RESUME_GATE_SECONDS = 24 * 3600
PRICE_STEP_PERCENT = Decimal("5")


def directional(value: Decimal, direction: Direction) -> Decimal:
    return value if direction == "up" else -value


def qualifying_changes(changes: dict[Window, Decimal], direction: Direction) -> dict[Window, Decimal]:
    return {window: change for window, change in changes.items() if directional(change, direction) >= 5}


def tier_for(changes: dict[Window, Decimal], direction: Direction) -> Tier | None:
    magnitude = max((directional(change, direction) for change in changes.values()), default=Decimal(0))
    return "live" if magnitude >= 10 else "backend" if magnitude >= 5 else None


def baseline_lock(price: Decimal, changes: dict[Window, Decimal], direction: Direction, now: int) -> PriceLock:
    # Observing a historical rolling move is not a publication in this session.
    return PriceLock(price, price, now, None, None)


def update_untriggered_crossing(
    lock: PriceLock,
    *,
    previous: dict[Window, Decimal],
    current: dict[Window, Decimal],
    direction: Direction,
) -> None:
    """Remember a qualifying threshold crossing while another gate still blocks entry."""
    if lock.tier is not None:
        lock.crossed_tier = None
        return
    comparable = {window: change for window, change in current.items() if window in previous}
    current_tier = tier_for(comparable, direction)
    if current_tier is None:
        lock.crossed_tier = None
        return
    if lock.crossed_tier == "live" and current_tier == "backend":
        lock.crossed_tier = "backend"
    for window, change in comparable.items():
        prev_val = directional(previous[window], direction)
        curr_val = directional(change, direction)
        if prev_val < 10 <= curr_val:
            lock.crossed_tier = "live"
        elif prev_val < 5 <= curr_val and lock.crossed_tier is None:
            lock.crossed_tier = "backend"


def can_repeat(lock: PriceLock, *, price: Decimal, tier: Tier, direction: Direction) -> bool:
    if price_step_reached(lock.anchor_price, price, direction):
        return True
    return (
        lock.tier == "backend" and tier == "live"
        and directional(price - lock.extreme_price, direction) > 0
    )


def price_step_reached(anchor: Decimal, price: Decimal, direction: Direction) -> bool:
    return directional(price - anchor, direction) * 100 >= anchor * PRICE_STEP_PERCENT


def candidate_allowed(
    lock: PriceLock, *, previous: dict[Window, Decimal], current: dict[Window, Decimal],
    price: Decimal, direction: Direction, tier_limit: Tier | None = None,
) -> bool:
    # A newly available window first establishes its own silent baseline.
    comparable = {window: change for window, change in current.items() if window in previous}
    tier = tier_for(comparable, direction)
    if tier is None:
        return False
    if tier_limit == "backend":
        tier = "backend"
    if lock.tier is not None:
        return can_repeat(lock, price=price, tier=tier, direction=direction)
    return (
        price_step_reached(lock.anchor_price, price, direction)
        or lock.crossed_tier is not None
        or any(
            directional(previous[window], direction) < threshold <= directional(change, direction)
            for window, change in comparable.items() for threshold in (5, 10)
        )
    )


def state_to_dict(state: BroadcastState) -> dict[str, Any]:
    return asdict(state)


def state_from_dict(data: dict[str, Any]) -> BroadcastState:
    return BroadcastState(
        assets={symbol: AssetState(
            observed_at=int(asset["observed_at"]),
            resume_price=Decimal(asset["resume_price"]) if asset.get("resume_price") is not None else None,
            resumed_at=asset.get("resumed_at"),
            changes={window: Decimal(value) for window, value in asset["changes"].items()},
            locks={direction: PriceLock(
                anchor_price=Decimal(lock["anchor_price"]),
                extreme_price=Decimal(lock["extreme_price"]),
                locked_at=int(lock["locked_at"]), tier=lock["tier"],
                crossed_tier=lock.get("crossed_tier"),
            ) for direction, lock in asset["locks"].items()},
        ) for symbol, asset in data.get("assets", {}).items()},
        groups={key: AggregationGroup(
            market=group["market"], direction=group["direction"], due_at=group["due_at"],
            next_at=group["next_at"], pending={symbol: PendingCandidate(
                first_at=pending["first_at"],
                upgrade_floor=Decimal(pending["upgrade_floor"]) if pending["upgrade_floor"] is not None else None,
            ) for symbol, pending in group["pending"].items()},
        ) for key, group in data.get("groups", {}).items()},
    )
