/* Generated from backend/openapi.json. Do not edit by hand. */
export type JSONValue = string | number | boolean | null | JSONValue[] | { [key: string]: JSONValue };

export type ActiveSyncResponse = {
  "operation": SyncOperationResponse | null;
};

export type ActivityEventResponse = {
  "id": string;
  "created_at": string;
  "event_type": string;
  "status": string;
  "correlation_id": string;
  "details": JSONValue;
};

export type ActivityPageResponse = {
  "items": Array<ActivityEventResponse>;
  "total": number;
  "offset": number;
  "limit": number;
};

export type AllocationResponse = {
  "current": AllocationWeightsResponse | null;
  "proposed": AllocationWeightsResponse | null;
  "target": AllocationTargetResponse | null;
};

export type AllocationTargetResponse = {
  "sleeve_weights_pct": Record<string, string>;
};

export type AllocationWeightsResponse = {
  "total_portfolio_usd": string;
  "sleeve_weights_pct": Record<string, string>;
};

export type BrokerOrder = {
  "order_id": string;
  "order_type": string;
  "messages": Array<string>;
  "details": Array<BrokerOrderDetail>;
};

export type BrokerOrderDetail = {
  "status": string;
  "messages": Array<string>;
  "legs": Array<BrokerOrderLeg>;
  "order_number"?: string | null;
  "order_value"?: string | null;
  "placed_at"?: string | null;
  "executed_at"?: string | null;
};

export type BrokerOrderLeg = {
  "symbol": string;
  "security_type": string;
  "action": string;
  "ordered": string | null;
  "filled": string | null;
  "average_price": string | null;
  "progress": string;
  "estimated_commission"?: string | null;
  "estimated_fees"?: string | null;
};

export type BrokerPreviewTerms = {
  "preview_time": string | null;
  "market_session": "REGULAR";
  "execution_date": string | null;
  "estimated_order_value_usd": string | null;
  "estimated_commission_usd": string | null;
  "estimated_fees_usd": string | null;
  "estimated_total_usd"?: string | null;
  "estimated_net_usd": string | null;
  "messages": Array<string>;
  "disclosures": Array<string>;
  "blockers": Array<string>;
};

export type CoverageResponse = {
  "positions": boolean;
  "lots": boolean;
  "transactions": boolean;
  "balances": boolean;
  "quotes": boolean;
  "lookthrough"?: boolean;
  "transaction_history_start_date"?: string | null;
  "transaction_history_end_date"?: string | null;
};

export type CurrentSleeveResponse = {
  "sleeve_key": string;
  "display_name": string;
  "market_value_usd": string;
  "weight_pct": string | null;
  "target_pct": string;
  "target_gap_pp": string | null;
  "lower_pct": string;
  "upper_pct": string;
  "outside_band_usd": string | null;
};

export type ErrorEnvelope = {
  "code": string;
  "message": string;
  "details": JSONValue;
  "correlation_id": string;
};

export type EtradeAuthStartResponse = {
  "authorize_url": string;
};

export type EtradeAuthStatusResponse = {
  "status": "disabled" | "unavailable" | "unauthenticated" | "pending" | "authenticated" | "expired";
  "available": boolean;
  "authenticated": boolean;
  "account_id_key": null;
  "phase": 3;
  "message": string;
  "expires_at"?: string | null;
  "idle_expires_at"?: string | null;
  "pending_expires_at"?: string | null;
  "last_activity_at"?: string | null;
  "renewal_due"?: boolean;
};

export type EtradeAuthVerifyInput = {
  "verifier": string;
};

export type ExposureCacheTickerResponse = {
  "ticker": string;
  "freshness": "configured_missing" | "current" | "stale";
  "configured_provider": "vanguard" | "ishares" | "manual_csv";
  "provider": "vanguard" | "ishares" | "manual_csv" | null;
  "as_of_date": string | null;
  "cached_at": string | null;
  "last_attempted_at": string | null;
  "last_attempt_provider": "vanguard" | "ishares" | "manual_csv" | null;
  "last_attempt_status": "never" | "success" | "failure";
  "last_error_code": string | null;
  "last_error_summary": string | null;
  "publication_revision": number;
  "dimensions": Array<ExposureDimensionCoverageResponse>;
  "unmatched_holdings"?: Array<UnmatchedExposureHoldingResponse>;
};

export type ExposureDimensionCoverageResponse = {
  "dimension": string;
  "covered_weight": string;
  "complete": boolean;
  "observed_item_count": number;
  "scope_item_count": number;
  "provider_universe_verified": boolean;
};

export type FrozenRunDisplayContextResponse = {
  "available": boolean;
  "source": "frozen_input_bundle" | null;
  "policy_revision_id": string;
  "revision_number": number | null;
  "created_at": string | null;
  "activated_at": string | null;
  "sleeves": Array<RunPolicySleeveResponse> | null;
  "settings": Record<string, JSONValue> | null;
  "allowed_securities": Array<RunPolicyAllowedSecurityResponse> | null;
  "transition_revision"?: number | null;
  "provisional_transition"?: TransitionBudgetResponse | null;
  "unavailable_reason": string | null;
};

export type FundingCheckResponse = {
  "ticker": string;
  "listing": OrderCheckResponse;
  "investable_cash_usd": string;
  "settled_buying_power_usd": string;
  "open_order_cash_usd": string | null;
  "withheld_purchase_power_usd": string | null;
  "withheld_withdrawal_usd": string | null;
  "unsettled_cash_usd": string | null;
  "cash_call_usd": string | null;
  "balance_as_of": string | null;
  "balance_observed_at": string;
  "quote_observed_at": string;
  "quote_as_of": string | null;
  "quote_status": string | null;
  "last_trade_usd": string | null;
  "quote_quality": "good" | "missing" | "unusable";
};

export type GainDifference = {
  "key": string;
  "ticker": string;
  "sold": string;
  "lots": Array<ReportLot>;
  "comparison": Array<LotComparison>;
  "counted": string | null;
  "reported": string;
  "gross_delta": string;
  "short_delta": string;
  "long_delta": string;
};

export type GainReview = {
  "revision": number;
  "start": string;
  "through": string;
  "account_suffix": string;
  "differences": Array<GainDifference>;
  "matched": number;
  "projected": TransitionBudgetResponse;
  "gross_delta": string;
  "short_delta": string;
  "long_delta": string;
  "tax_delta": string | null;
  "has_estimates": boolean;
};

export type GainReviewInput = {
  "report": string;
  "expected_revision"?: number | null;
  "selected"?: Array<string>;
  "accept"?: boolean;
};

export type GroupImpactResponse = {
  "wash_status": string;
  "selected_sell_lots_count": number;
  "sell_proceeds_usd": string;
  "realized_st_usd": string;
  "realized_lt_usd": string;
  "replacement_buy_shares": string | null;
  "replacement_buy_cost_usd": string | null;
  "cash_after_usd": string | null;
  "portfolio_effects": PortfolioEffectsResponse | null;
};

export type HealthResponse = {
  "status": "ok" | "not_ready";
  "schema_ready": boolean;
  "broker_mode": string;
  "live_broker_enabled": false;
  "order_submission_enabled": false;
  "worktree_snapshot"?: boolean;
};

export type InspectedLot = {
  "lot_id": string;
  "acquired_date": string;
  "remaining": string;
};

export type LotCacheStatusResponse = {
  "freshness": "unknown" | "current" | "stale";
  "current_generation": number | null;
  "cache_revision": number | null;
  "source_generation": number | null;
  "source_as_of": string | null;
  "cached_at": string | null;
  "last_attempted_at": string | null;
  "last_error_code": string | null;
  "last_error_summary": string | null;
  "position_count": number;
  "covered_position_count": number;
  "lot_count": number;
  "quantity_coverage_complete": boolean;
};

export type LotComparison = {
  "acquired": string | null;
  "cost_per_share": string | null;
  "app_shares": string;
  "broker_shares": string;
  "difference": string;
};

export type LotPageResponse = {
  "items": Array<LotResponse>;
  "total": number;
  "offset": number;
  "limit": number;
  "source_generation": number | null;
  "cache"?: LotCacheStatusResponse | null;
};

export type LotResponse = {
  "ticker": string;
  "asset_type": "EQUITY" | "ETF" | "UNCLASSIFIED";
  "broker_lot_id": string;
  "acquired_date": string;
  "remaining_shares": string;
  "adjusted_unit_basis_usd": string;
  "adjusted_total_basis_usd": string;
  "current_price_usd": string | null;
  "unrealized_pl_usd": string | null;
  "unrealized_pl_pct": string | null;
  "source": string;
  "as_of": string;
  "term": "ST" | "LT";
  "sleeve_key": string | null;
  "sub_sleeve_key": string | null;
  "quality_flags": Array<string>;
  "small_lot_cleanup_candidate": boolean;
  "position_cleanup_candidate": boolean;
  "has_fractional_shares": boolean;
};

export type ManagedTransitionResponse = {
  "revision": number;
  "status": "not_started" | "active" | "paused" | "finished";
  "started_at": string | null;
  "updated_at": string | null;
  "tax_facts_locked": boolean;
  "planning_block_reason": "paused" | "tax_year_changed" | "tax_facts_changed" | null;
  "provisional": TransitionBudgetResponse | null;
};

export type ObservedFill = {
  "executed_at": string | null;
  "shares": string;
  "price": string | null;
};

export type OpeningTaxFacts = {
  "short_term_tax_rate": string | null;
  "long_term_tax_rate": string | null;
  "st_loss_carryforward_usd": string;
  "lt_loss_carryforward_usd": string;
  "ytd_realized_st_usd": string;
  "ytd_realized_lt_usd": string;
  "target_retained_net_loss_usd": string;
  "ordinary_deduction_usd": string;
  "retained_loss_discount": string;
};

export type OperationAccepted = {
  "operation_id": string;
  "status_url": string;
};

export type OptimizerActiveOperationResponse = {
  "starts_available": boolean;
  "operation": OptimizerOperationResponse | null;
};

export type OptimizerOperationResponse = {
  "operation_id": string;
  "status_url": string;
  "kind": "fresh" | "selection";
  "status": "active" | "stopping" | "completed" | "cancelled" | "failed" | "superseded" | "stale";
  "stage": "preparing" | "comparing" | "sizing" | "validating" | "publishing" | "stopping" | null;
  "mode": "orders_20" | "full_portfolio";
  "proposed_trade_date": string;
  "source_run_id": string | null;
  "result_run_id": string | null;
  "basket_revision": number | null;
  "outcome": "validated" | "validated_with_omissions" | "no_beneficial_trades" | "inconclusive" | "infeasible" | null;
  "reason": string | null;
  "message": string | null;
  "details": JSONValue;
};

export type OptimizerRecommendationsResponse = {
  "run_id": string;
  "basket_revision": number;
  "mode": "orders_20" | "full_portfolio";
  "status": string;
  "policy_revision_id": string;
  "source_generation": number;
  "as_of": string;
  "solver_version": string;
  "proposed_trade_date"?: string | null;
  "actionable": false;
  "input_fingerprint": string | null;
  "prices_updated_at"?: string | null;
  "source_checksum": string | null;
  "batch_settings": Record<string, JSONValue>;
  "estimated_realized_st_usd": string;
  "estimated_realized_lt_usd": string;
  "estimated_tax_benefit_usd": string | null;
  "estimated_tax_benefit_status": string;
  "lots_sold_count": number;
  "positions_exited_count": number;
  "orders_count": number;
  "cash_before_usd": string | null;
  "cash_after_usd": string | null;
  "portfolio_effects": PortfolioEffectsResponse | null;
  "constraints_satisfied": boolean | null;
  "no_trade_reason": JSONValue | null;
  "warnings": Array<string>;
  "tax_profile_configured": boolean;
  "frozen_display_context": FrozenRunDisplayContextResponse;
  "optimizer_metrics"?: Record<string, JSONValue>;
  "groups": Array<RecommendationGroupResponse>;
  "consolidated_legs": Array<RecommendationLegResponse>;
};

export type OptimizerRunInput = {
  "request_id": string;
  "mode"?: "orders_20" | "full_portfolio";
  "proposed_trade_date"?: string | null;
};

export type OptimizerSelectionInput = {
  "request_id": string;
  "basket_revision": number;
  "selected_group_ids": Array<string>;
  "save_as_new"?: boolean;
};

export type OrderActivityResponse = {
  "order_id": string;
  "listing": OrderCheckResponse;
  "observed_at": string;
  "start_date": string;
  "end_date": string;
  "transaction_count": number;
  "missing_order_numbers": number;
  "excluded_before_start": number;
  "unlinked_trades": Array<OrderTransaction>;
  "comparisons": Array<OrderTransaction>;
  "evidence_notices": Array<string>;
  "fills_observed_at": string;
  "fills": Array<ObservedFill>;
  "fill_total": string | null;
  "fill_status": "pending" | "consistent" | "conflict";
  "linked_shares": string | null;
  "cumulative_shares": string | null;
};

export type OrderApproval = {
  "approval_token": string;
  "request_id": string;
  "confirm": boolean;
};

export type OrderCheckResponse = {
  "observed_at": string;
  "orders": Array<BrokerOrder>;
  "messages": Array<string>;
  "budget_changed"?: boolean;
};

export type OrderLot = {
  "lot_id": string;
  "shares": string;
};

export type OrderPreviewResponse = {
  "approval_token"?: string | null;
  "review": OrderReviewResponse;
  "broker": BrokerPreviewTerms;
  "observed_at": string;
  "expires_at": string | null;
  "blockers": Array<string>;
};

export type OrderReceipt = {
  "broker_order_id": string | null;
};

export type OrderReceiptLink = {
  "run_id": string;
  "basket_revision": number;
  "leg_id": string;
  "claimed_at": string;
  "broker_order_id": string;
  "placed_at": string;
  "confirmed_placement": boolean;
};

export type OrderReservationDeletion = {
  "run_id": string;
  "basket_revision": number;
  "leg_id": string;
  "claimed_at": string;
  "confirmed_not_placed": boolean;
};

export type OrderReviewInput = {
  "run_id": string;
  "basket_revision": number;
};

export type OrderReviewResponse = {
  "side": "BUY" | "SELL";
  "lots": Array<OrderLot>;
  "estimated_gain_usd": string | null;
  "run_id": string;
  "basket_revision": number;
  "leg_id": string;
  "ticker": string;
  "shares": string;
  "estimated_unit_price_usd": string;
  "estimated_notional_usd": string;
  "quote_as_of": string | null;
  "quote_status": string | null;
  "proposed_trade_date": string;
  "cash_usd": string;
  "settled_buying_power_usd": string;
};

export type OrderSaleAccounting = {
  "accounted_shares": string;
  "verified_gross_gain_usd": string;
  "verified_net_gain_usd": string;
  "outstanding_gain_hold_usd": string;
};

export type OrderSubmission = {
  "run_id": string;
  "basket_revision": number;
  "leg_id": string;
  "side": "BUY" | "SELL";
  "ticker": string;
  "shares": string;
  "claimed_at": string;
  "broker_order_id": string | null;
  "receipt_at": string | null;
  "status": string;
  "filled": string | null;
  "observed_at": string | null;
  "notices": Array<string>;
  "sale_accounting"?: OrderSaleAccounting | null;
  "can_delete_reservation"?: boolean;
  "rejection_code"?: number | string | null;
  "rejection_message"?: string | null;
};

export type OrderTransaction = {
  "transaction_id": string;
  "order_no": string | null;
  "comparison": "order number" | "order ID only" | "ambiguous" | "unlinked" | "verified";
  "detail": TransactionDetailEvidence | null;
  "trade_date": string;
  "post_date": string | null;
  "settlement_date": string | null;
  "shares": string | null;
  "transaction_type": string | null;
  "ticker": string | null;
  "amount_usd": string | null;
  "reported_price": string | null;
  "reported_fee": string | null;
};

export type PlanLotResponse = {
  "broker_lot_id": string;
  "acquired_date": string;
  "available_shares": string;
  "cost_per_share_usd": string;
  "st_lt": "ST" | "LT";
};

export type PolicyDocument = {
  "settings": PolicySettingsResponse;
  "sleeves": Array<PolicySleeveResponse>;
};

export type PolicyResponse = {
  "policy": PolicyDocument | null;
  "policy_revision_id": string | null;
  "defaults": PolicyDocument;
  "stock_exit_limits"?: StockExitLimits;
};

export type PolicySaveResponse = {
  "policy": PolicyDocument;
  "policy_revision_id": string;
};

export type PolicySettingsInput = {
  "stock_exit"?: "hold" | "full";
  "short_term_tax_rate": string | null;
  "long_term_tax_rate": string | null;
  "st_loss_carryforward_usd": string;
  "lt_loss_carryforward_usd": string;
  "ytd_realized_st_usd": string;
  "ytd_realized_lt_usd": string;
  "target_retained_net_loss_usd": string;
  "min_tlh_loss_pct": string;
  "min_tlh_loss_usd": string;
  "gain_budget_usd": string | null;
  "max_incremental_tax_cost_usd": string | null;
};

export type PolicySettingsResponse = {
  "stock_exit"?: "hold" | "full";
  "short_term_tax_rate": string | null;
  "long_term_tax_rate": string | null;
  "st_loss_carryforward_usd": string;
  "lt_loss_carryforward_usd": string;
  "ytd_realized_st_usd": string;
  "ytd_realized_lt_usd": string;
  "target_retained_net_loss_usd": string;
  "min_tlh_loss_pct": string;
  "min_tlh_loss_usd": string;
  "gain_budget_usd": string | null;
  "max_incremental_tax_cost_usd": string | null;
};

export type PolicySleeveResponse = {
  "sleeve_key": string;
  "display_name": string;
  "sort_order": number;
  "target_pct": string;
  "drift_band_pp": string;
  "is_direct_index_container": boolean;
  "is_cash_sleeve": boolean;
  "etfs": Array<string>;
};

export type PolicyUpdateInput = {
  "settings": PolicySettingsInput;
  "sleeves": Array<SleeveInput>;
};

export type PortfolioAccountResponse = {
  "display_name": string;
  "account_type": string;
  "tax_treatment": string | null;
};

export type PortfolioEffectsResponse = {
  "allocation": AllocationResponse;
  "us_transition": USTransitionResponse | null;
};

export type PortfolioNotSyncedResponse = {
  "status": "not_synced";
  "account": null;
  "as_of": null;
  "cash_usd": string;
  "portfolio_total_usd": string;
  "positions": Array<PositionResponse>;
  "coverage": Record<string, boolean | string | null>;
  "sync": SyncStatusResponse;
  "allocation": AllocationResponse;
  "us_transition": null;
};

export type PortfolioReadyResponse = {
  "status": "ready";
  "source": string;
  "account": PortfolioAccountResponse;
  "as_of": string;
  "cash_usd": string;
  "settled_buying_power_usd": string;
  "positions_market_value_usd": string | null;
  "portfolio_total_usd": string | null;
  "prices_updated_at"?: string | null;
  "unrefreshed_tickers"?: Array<string>;
  "unpriced_tickers"?: Array<string>;
  "unpriced_candidates"?: Array<string>;
  "position_count": number;
  "positions": Array<PositionResponse>;
  "unassigned_tickers": Array<string>;
  "coverage": Record<string, boolean | string | null>;
  "sync": SyncStatusResponse;
  "allocation": AllocationResponse;
  "current_sleeves"?: Array<CurrentSleeveResponse> | null;
  "us_transition": USTransitionResponse | null;
};

export type PositionCheckResponse = {
  "ticker": string;
  "position_id": string;
  "position_quantity": string;
  "position_as_of": string;
  "lots_observed_at": string;
  "lots": Array<InspectedLot>;
  "open_orders": OrderCheckResponse;
};

export type PositionResponse = {
  "ticker": string;
  "asset_type": "EQUITY" | "ETF" | "UNCLASSIFIED";
  "shares": string;
  "market_value_usd": string | null;
  "last_price_usd": string | null;
  "quote_source": string | null;
  "quote_as_of": string | null;
  "quote_status"?: string | null;
  "sleeve_key": string | null;
};

export type PriceRefreshResponse = {
  "prices_updated_at": string | null;
  "unrefreshed_tickers"?: Array<string>;
};

export type ProvisionalTotals = {
  "gross_gain_usd": string;
  "realized_st_usd": string;
  "realized_lt_usd": string;
};

export type RecommendationGroupResponse = {
  "group_id": string;
  "rank": number;
  "group_type": string;
  "sleeve_key": string | null;
  "rationale": string;
  "estimated_benefit_usd": string | null;
  "impact": GroupImpactResponse | null;
  "dependencies": Array<string>;
  "selected": boolean;
  "leg_ids": Array<string>;
  "warnings": Array<string>;
  "wash_history_reviews"?: Array<WashHistoryReviewResponse>;
};

export type RecommendationLegResponse = {
  "leg_id": string;
  "side": "BUY" | "SELL";
  "ticker": string | null;
  "shares": string;
  "estimated_unit_price_usd": string;
  "estimated_notional_usd": string;
  "net_st_realized_usd": string;
  "selected": boolean;
  "group_ids": Array<string>;
  "net_lt_realized_usd": string;
  "sequence": number;
  "dependencies": Array<string>;
  "selected_lots": Array<SelectedLotResponse>;
  "plan_lots"?: Array<PlanLotResponse>;
  "details": Record<string, JSONValue>;
};

export type ReportLot = {
  "acquired": string;
  "shares": string;
  "cost_per_share": string;
  "term": "Short" | "Long";
  "gain": string;
};

export type RunPolicyAllowedSecurityResponse = {
  "ticker": string;
  "sleeve_key": string;
  "priority": number;
};

export type RunPolicySleeveResponse = {
  "sleeve_key": string;
  "display_name": string;
  "sort_order": number;
  "target_pct": string | null;
  "drift_band_pp": string | null;
  "is_direct_index_container": boolean;
  "is_cash_sleeve": boolean;
};

export type SelectedLotResponse = {
  "broker_lot_id": string;
  "shares": string;
  "acquired_date": string;
  "adjusted_basis_usd": string;
  "st_lt": "ST" | "LT";
  "realized_pl_usd": string;
  "selected": boolean;
};

export type SleeveInput = {
  "sleeve_key": string;
  "display_name": string;
  "sort_order": number;
  "target_pct": string;
  "drift_band_pp": string;
  "is_direct_index_container": boolean;
  "is_cash_sleeve": boolean;
  "etfs": Array<string>;
};

export type StockExitLimits = {
  "benchmark"?: "IVV";
  "ticker_warning_pp"?: string;
  "sector_warning_pp"?: string;
  "extra_retirement_usd"?: string;
};

export type StockExitResponse = {
  "opening_usd": string;
  "remaining_usd": string;
  "retired_usd": string;
  "retired_pct": string | null;
  "already_exited": boolean;
  "exited_tickers": Array<string>;
};

export type SyncOperationResponse = {
  "operation_id": string;
  "status_url": string;
  "scope": "all" | "holdings" | "transactions";
  "status": "active" | "completed" | "failed";
  "stage"?: string | null;
  "result"?: SyncResponseDTO | null;
  "error"?: ErrorEnvelope | null;
};

export type SyncRequest = {
  "request_id": string;
  "scope"?: "all" | "holdings" | "transactions";
};

export type SyncResponseDTO = {
  "generation": number;
  "status": "complete";
  "as_of": string;
  "coverage": CoverageResponse;
  "account": string;
  "omitted_tickers"?: Array<string>;
};

export type SyncStatusResponse = {
  "omitted_tickers"?: Array<string> | null;
  "generation": number;
  "complete": boolean;
  "started_at": string | null;
  "completed_at": string | null;
  "last_error_code": string | null;
  "last_error_summary": string | null;
};

export type TransactionDetailEvidence = {
  "observed_at": string;
  "order_no": string | null;
  "shares": string | null;
  "conflicting_fields": Array<string>;
};

export type TransitionBudget = {
  "transition_id": string;
  "tax_year": number;
  "opening": TransitionOpening;
  "counted": ProvisionalTotals;
};

export type TransitionBudgetResponse = {
  "budget": TransitionBudget;
  "effective_gain_cap_usd": string | null;
  "remaining_gain_budget_usd": string | null;
  "effective_cumulative_tax_cap_usd": string | null;
  "counted_cumulative_tax_usd": string | null;
  "remaining_cumulative_tax_usd": string | null;
};

export type TransitionEstimateConfirmationInput = {
  "run_id": string;
  "basket_revision": number;
  "transition_id": string;
  "expected_transition_revision": number;
  "reviewed_policy_save_token": string;
};

export type TransitionEstimateConfirmationResponse = {
  "transition_revision": number;
  "provisional": TransitionBudgetResponse;
  "counted_basket_fits_current_limits": boolean;
};

export type TransitionEstimateLotResponse = {
  "leg_id": string;
  "broker_lot_id": string;
  "ticker": string;
  "shares": string;
  "term": "ST" | "LT";
  "unit_price_usd": string;
  "allocated_basis_usd": string;
  "realized_pl_usd": string;
  "positive_gain_usd": string;
};

export type TransitionEstimatePreviewInput = {
  "run_id": string;
  "basket_revision": number;
  "transition_id": string;
  "expected_transition_revision": number;
};

export type TransitionEstimatePreviewResponse = {
  "run_id": string;
  "basket_revision": number;
  "transition_id": string;
  "transition_revision": number;
  "policy_save_token": string;
  "proposed_trade_date": string;
  "order_count": number;
  "sell_lots": Array<TransitionEstimateLotResponse>;
  "proposed": ProvisionalTotals;
  "incremental_tax_cost_usd": string | null;
  "before": TransitionBudgetResponse;
  "projected_after": TransitionBudgetResponse;
  "current_per_basket_gain_cap_usd": string | null;
  "current_per_basket_tax_cap_usd": string | null;
  "fits_current_limits": boolean;
};

export type TransitionOpening = {
  "tax": OpeningTaxFacts;
  "gain_budget_usd": string | null;
  "max_incremental_tax_cost_usd": string | null;
  "source_generation": number;
  "direct_stock_value_usd": string | null;
};

export type TransitionRevisionInput = {
  "expected_revision": number;
};

export type TransitionStartInput = {
  "expected_revision": number;
  "reviewed_policy_save_token": string;
  "reviewed_tax_year": number;
};

export type TransitionStateResponse = {
  "us_sleeve_value_usd": string;
  "us_sleeve_whole_portfolio_pct": string;
  "etf_value_usd": string;
  "etf_pct": string | null;
  "direct_index_value_usd": string;
  "direct_index_pct": string | null;
  "completion_etf_value_usd"?: string | null;
};

export type TransitionTargetResponse = {
  "us_sleeve_whole_portfolio_pct": string;
};

export type USTransitionResponse = {
  "sleeve_key": string;
  "label": string;
  "current": TransitionStateResponse;
  "proposed_basket": TransitionStateResponse | null;
  "target": TransitionTargetResponse;
  "direct_equity_count": number;
  "completion_etf_tickers": Array<string>;
  "stock_exit"?: StockExitResponse | null;
  "net_out_of_us_usd"?: string | null;
};

export type UnmatchedExposureHoldingResponse = {
  "ticker": string | null;
  "name": string | null;
};

export type WashAcquisitionResponse = {
  "broker_transaction_key": string;
  "ticker": string | null;
  "transaction_kind": "BUY" | "SELL" | "DIVIDEND" | "OTHER";
  "trade_date": string;
  "transaction_time": string;
  "shares": string;
  "source": string;
  "is_acquisition": boolean;
  "lookback_window_end_date": string;
};

export type WashHistoryReviewResponse = {
  "leg_id": string;
  "ticker": string;
  "side": "BUY" | "SELL";
  "broker_lot_ids": Array<string>;
  "reason": "incomplete_acquisition_history" | "incomplete_executed_loss_history";
  "proposed_trade_date": string;
  "verified_interval": [string, string];
  "missing_intervals": Array<[string, string]>;
  "verification_instruction": string;
};

export type WashRestrictionResponse = {
  "run_id"?: string | null;
  "ticker": string;
  "trigger": string;
  "loss_sale_date": string;
  "source": string;
  "next_eligible_purchase_date": string;
  "validation": string;
};

export type WashSalesResponse = {
  "source": string;
  "history": Array<WashTransactionResponse>;
  "acquisitions": Array<WashAcquisitionResponse>;
  "current_restrictions": Array<WashRestrictionResponse>;
  "proposed_restrictions": Array<WashRestrictionResponse>;
  "warnings": Array<string>;
};

export type WashTransactionResponse = {
  "broker_transaction_key": string;
  "ticker": string | null;
  "transaction_kind": "BUY" | "SELL" | "DIVIDEND" | "OTHER";
  "trade_date": string;
  "transaction_time": string;
  "shares": string;
  "source": string;
  "is_acquisition": boolean;
};

export interface ApiOperations {
  "GET /health": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": HealthResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/portfolio/sync": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: SyncRequest;
    responses: {
      "202": OperationAccepted;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/portfolio/sync/operations/active": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": ActiveSyncResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/portfolio/sync/operations/{operation_id}": {
    path: {
  "operation_id": string;
};
    query: Record<never, never>;
    request: never;
    responses: {
      "200": SyncOperationResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/portfolio/refresh-prices": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": PriceRefreshResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/portfolio": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": PortfolioNotSyncedResponse | PortfolioReadyResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/market-data/exposures/refresh": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": Array<ExposureCacheTickerResponse>;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/market-data/exposures/cache": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": Array<ExposureCacheTickerResponse>;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/lots": {
    path: Record<never, never>;
    query: {
  "ticker"?: string | null;
  "term"?: string | null;
  "fractional"?: boolean | null;
  "search"?: string | null;
  "sort_by"?: "ticker" | "broker_lot_id" | "acquired_date" | "remaining_shares" | "adjusted_unit_basis_usd" | "adjusted_total_basis_usd" | "current_price_usd" | "unrealized_pl_usd" | "unrealized_pl_pct" | "term" | "sleeve_key" | "sub_sleeve_key";
  "sort_direction"?: "asc" | "desc";
  "offset"?: number;
  "limit"?: number;
};
    request: never;
    responses: {
      "200": LotPageResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/policy": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": PolicyResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "PUT /api/v1/policy": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: PolicyUpdateInput;
    responses: {
      "200": PolicySaveResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/activity": {
    path: Record<never, never>;
    query: {
  "offset"?: number;
  "limit"?: number;
  "event_type"?: string | null;
  "status"?: string | null;
  "correlation_id"?: string | null;
  "since"?: string | null;
  "until"?: string | null;
};
    request: never;
    responses: {
      "200": ActivityPageResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "DELETE /api/v1/activity": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "204": void;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/optimizer/runs": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: OptimizerRunInput;
    responses: {
      "202": OperationAccepted;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/optimizer/runs/{run_id}/selection": {
    path: {
  "run_id": string;
};
    query: Record<never, never>;
    request: OptimizerSelectionInput;
    responses: {
      "202": OperationAccepted;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/optimizer/operations/active": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": OptimizerActiveOperationResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/optimizer/operations/{operation_id}": {
    path: {
  "operation_id": string;
};
    query: Record<never, never>;
    request: never;
    responses: {
      "200": OptimizerOperationResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/optimizer/operations/{operation_id}/cancel": {
    path: {
  "operation_id": string;
};
    query: Record<never, never>;
    request: never;
    responses: {
      "200": OptimizerOperationResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/optimizer/runs/{run_id}/recommendations": {
    path: {
  "run_id": string;
};
    query: {
  "basket_revision"?: number | null;
};
    request: never;
    responses: {
      "200": OptimizerRecommendationsResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/wash-sales": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": WashSalesResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/transition": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": ManagedTransitionResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/transition/estimate-preview": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: TransitionEstimatePreviewInput;
    responses: {
      "200": TransitionEstimatePreviewResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/transition/estimate-confirmation": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: TransitionEstimateConfirmationInput;
    responses: {
      "200": TransitionEstimateConfirmationResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/transition/start": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: TransitionStartInput;
    responses: {
      "200": ManagedTransitionResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/transition/lifecycle/{action}": {
    path: {
  "action": "pause" | "resume" | "finish";
};
    query: Record<never, never>;
    request: TransitionRevisionInput;
    responses: {
      "200": ManagedTransitionResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/transition/gains": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: GainReviewInput;
    responses: {
      "200": GainReview;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/auth/etrade/status": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": EtradeAuthStatusResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/auth/etrade/start": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": EtradeAuthStartResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/auth/etrade/verify": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: EtradeAuthVerifyInput;
    responses: {
      "200": EtradeAuthStatusResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "GET /api/v1/orders/submissions": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": Array<OrderSubmission>;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/orders/delete-reservation": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: OrderReservationDeletion;
    responses: {
      "204": void;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/orders/link-receipt": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: OrderReceiptLink;
    responses: {
      "204": void;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/orders/check": {
    path: Record<never, never>;
    query: Record<never, never>;
    request: never;
    responses: {
      "200": OrderCheckResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/orders/check-funding": {
    path: Record<never, never>;
    query: {
  "ticker": string;
};
    request: never;
    responses: {
      "200": FundingCheckResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/orders/check-activity": {
    path: Record<never, never>;
    query: {
  "order_id": string;
};
    request: never;
    responses: {
      "200": OrderActivityResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/orders/check-position": {
    path: Record<never, never>;
    query: {
  "ticker": string;
};
    request: never;
    responses: {
      "200": PositionCheckResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/orders/{leg_id}/preview": {
    path: {
  "leg_id": string;
};
    query: Record<never, never>;
    request: OrderReviewInput;
    responses: {
      "200": OrderPreviewResponse;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
  "POST /api/v1/orders/{leg_id}/submit": {
    path: {
  "leg_id": string;
};
    query: Record<never, never>;
    request: OrderApproval;
    responses: {
      "200": OrderReceipt;
      "403": ErrorEnvelope;
      "404": ErrorEnvelope;
      "409": ErrorEnvelope;
      "422": ErrorEnvelope;
      "500": ErrorEnvelope;
      "502": ErrorEnvelope;
      "503": ErrorEnvelope;
    };
  };
}

export type ApiOperationName = keyof ApiOperations;
export type ApiPath<K extends ApiOperationName> = ApiOperations[K]['path'];
export type ApiQuery<K extends ApiOperationName> = ApiOperations[K]['query'];
export type ApiRequest<K extends ApiOperationName> = ApiOperations[K]['request'];
export type ApiResponse<K extends ApiOperationName> = ApiOperations[K]['responses'][keyof ApiOperations[K]['responses']];
export type ApiSuccessResponse<K extends ApiOperationName> = {
  [S in keyof ApiOperations[K]['responses']]: `${S & (string | number)}` extends `2${string}`
    ? ApiOperations[K]['responses'][S]
    : never
}[keyof ApiOperations[K]['responses']];
