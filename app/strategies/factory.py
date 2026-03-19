"""Strategy factory and registry."""

from __future__ import annotations

from typing import TypeAlias

from app.config import AppSettings
from app.strategies.base import BaseStrategy, StrategyDefinition, StrategyId
from app.strategies.earnings_momentum import EarningsMomentumStrategy
from app.strategies.long_term import LongTermStrategy
from app.strategies.new_high_breakout import NewHighBreakoutStrategy
from app.strategies.shareholder_benefit_demand import ShareholderBenefitDemandStrategy


StrategyClass: TypeAlias = type[BaseStrategy]

STRATEGY_REGISTRY: dict[StrategyId, StrategyClass] = {
    StrategyId.NEW_HIGH_BREAKOUT: NewHighBreakoutStrategy,
    StrategyId.SHAREHOLDER_BENEFIT_DEMAND: ShareholderBenefitDemandStrategy,
    StrategyId.EARNINGS_MOMENTUM: EarningsMomentumStrategy,
    StrategyId.LONG_TERM: LongTermStrategy,
}


def create_strategy(strategy_id: StrategyId | str) -> BaseStrategy:
    """Instantiate the requested strategy."""
    resolved_strategy_id = StrategyId(strategy_id)
    strategy_class = STRATEGY_REGISTRY[resolved_strategy_id]
    return strategy_class()


def create_strategy_with_settings(strategy_id: StrategyId | str, settings: AppSettings) -> BaseStrategy:
    """Instantiate the requested strategy with application settings."""
    resolved_strategy_id = StrategyId(strategy_id)
    if resolved_strategy_id is StrategyId.NEW_HIGH_BREAKOUT:
        return NewHighBreakoutStrategy(settings=settings)
    if resolved_strategy_id is StrategyId.SHAREHOLDER_BENEFIT_DEMAND:
        return ShareholderBenefitDemandStrategy(settings=settings)
    if resolved_strategy_id is StrategyId.EARNINGS_MOMENTUM:
        return EarningsMomentumStrategy(settings=settings)
    if resolved_strategy_id is StrategyId.LONG_TERM:
        return LongTermStrategy(settings=settings)
    strategy_class = STRATEGY_REGISTRY[resolved_strategy_id]
    return strategy_class()


def list_strategy_definitions() -> list[StrategyDefinition]:
    """Return definitions for all supported strategies."""
    return [create_strategy(strategy_id).get_definition() for strategy_id in STRATEGY_REGISTRY]
