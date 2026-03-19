"""CLI smoke test entrypoint."""

from __future__ import annotations

from datetime import date

from app.application import StrategyApplication, StrategyRunRequest
from app.config import get_settings
from app.data import create_market_data_provider
from app.strategies import StrategyId


def main() -> None:
    """Run a minimal local smoke test with mock data."""
    settings = get_settings()
    application = StrategyApplication(
        provider=create_market_data_provider(settings=settings),
        settings=settings,
    )

    result = application.execute(
        StrategyRunRequest(
            strategy_id=StrategyId.NEW_HIGH_BREAKOUT,
            symbols=application.get_default_symbols()[:2],
            start_date=settings.default_start_date,
            end_date=date.today(),
        )
    )

    print(f"Strategy: {result.strategy.display_name}")
    print(f"As of: {result.as_of.isoformat()}")
    for signal in result.signals:
        print(
            f"{signal.symbol} | action={signal.action.value} | price={signal.price} | "
            f"reason={signal.reason}"
        )


if __name__ == "__main__":
    main()
