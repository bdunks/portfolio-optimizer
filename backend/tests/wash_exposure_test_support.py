from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.domain.allocation import AllocationPolicy, SecurityIdentity
from app.domain.financial_inputs import (
    AccountInput,
    ExposureCacheInput,
    FinancialInputs,
    InputSourceMetadata,
    LookThroughExposureInput,
    LotInput,
    PolicyInput,
    PolicySettings,
    PositionInput,
    SecurityInput,
    TransactionInput,
)

TRADE_DATE = date(2026, 11, 13)
NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)


def _metadata(
    *,
    history_complete: bool | None = True,
    history_start: date | None = TRADE_DATE - timedelta(days=30),
    history_end: date | None = TRADE_DATE,
    lookthrough_complete: bool | None = True,
) -> InputSourceMetadata:
    return InputSourceMetadata(
        transaction_history_complete=history_complete,
        transaction_history_start_date=history_start,
        transaction_history_end_date=history_end,
        lookthrough_complete=lookthrough_complete,
    )


def _inputs(
    *,
    positions: tuple[PositionInput, ...] = (),
    lots: tuple[LotInput, ...] = (),
    transactions: tuple[TransactionInput, ...] = (),
    exposures: tuple[LookThroughExposureInput, ...] = (),
    metadata: InputSourceMetadata | None = None,
    exposure_cache: tuple[ExposureCacheInput, ...] = (),
    asset_types: dict[str, str] | None = None,
) -> FinancialInputs:
    security_tickers = {position.ticker for position in positions}
    security_asset_types = {position.ticker: position.asset_type for position in positions}
    security_asset_types.update(asset_types or {})
    securities = tuple(
        SecurityInput(
            SecurityIdentity(
                ticker,
                security_asset_types.get(ticker, "ETF"),
                ticker in {"VB", "VXF"},
            )
        )
        for ticker in sorted(security_tickers)
    )
    return FinancialInputs(
        account=AccountInput(
            local_account_id=1,
            account_key_fingerprint="test-account",
            display_name="Test account",
            account_type="BROKERAGE",
            tax_treatment=None,
            source="TEST",
            as_of=NOW,
            cash_usd=Decimal(0),
            settled_buying_power_usd=Decimal(0),
        ),
        source_generation=1,
        proposed_trade_date=TRADE_DATE,
        policy=PolicyInput("test-policy", AllocationPolicy((), (), ()), PolicySettings(())),
        securities=securities,
        positions=positions,
        lots=lots,
        quotes=(),
        transactions=transactions,
        exposures=exposures,
        source_metadata=metadata if metadata is not None else _metadata(),
        exposure_cache=exposure_cache,
    )


inputs = _inputs
metadata = _metadata
