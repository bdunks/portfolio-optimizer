"""Frozen initial SQLite schema, matching the application ORM metadata."""

from __future__ import annotations

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the complete baseline schema without runtime model imports."""
    op.execute(
        "CREATE TABLE account (\n\tid INTEGER NOT NULL, \n\tbroker_account_id_key VARCHAR(128) NOT NULL, \n\tdisplay_name VARCHAR(200) NOT NULL, \n\taccount_type VARCHAR(40) NOT NULL, \n\ttax_treatment VARCHAR(40), \n\tcash_usd TEXT NOT NULL, \n\tsettled_buying_power_usd TEXT NOT NULL, \n\tsource VARCHAR(24) NOT NULL, \n\tas_of DATETIME NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_account_singleton CHECK (id = 1), \n\tUNIQUE (broker_account_id_key)\n)"
    )
    op.execute(
        "CREATE TABLE security (\n\tid INTEGER NOT NULL, \n\tticker VARCHAR(32) NOT NULL, \n\tcusip VARCHAR(16), \n\tisin VARCHAR(16), \n\tasset_type VARCHAR(12) NOT NULL, \n\tis_completion_etf BOOLEAN NOT NULL, \n\tvanguard_fund_id VARCHAR(40), \n\tishares_holdings_url TEXT, \n\ttradable BOOLEAN NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_security_asset_type CHECK (asset_type IN ('EQUITY', 'ETF')), \n\tUNIQUE (ticker), \n\tUNIQUE (cusip), \n\tUNIQUE (isin)\n)"
    )
    op.execute(
        "CREATE TABLE sync_state (\n\tid INTEGER NOT NULL, \n\tcurrent_generation INTEGER NOT NULL, \n\tstarted_at DATETIME, \n\tcompleted_at DATETIME, \n\tcoverage JSON NOT NULL, \n\tcomplete BOOLEAN NOT NULL, \n\tlast_error_code VARCHAR(64), \n\tlast_error_summary VARCHAR(500), \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_sync_state_singleton CHECK (id = 1)\n)"
    )
    op.execute(
        "CREATE TABLE lot_cache_state (\n\tid INTEGER NOT NULL, \n\trevision INTEGER NOT NULL, \n\tsource_generation INTEGER, \n\tsource_as_of DATETIME, \n\tcached_at DATETIME, \n\tlast_attempted_at DATETIME, \n\tlast_error_code VARCHAR(64), \n\tlast_error_summary VARCHAR(500), \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_lot_cache_state_singleton CHECK (id = 1)\n)"
    )
    op.execute(
        "CREATE TABLE exposure_cache_state (\n\tticker VARCHAR(32) NOT NULL, \n\tprovider VARCHAR(24), \n\tas_of_date DATE, \n\tcached_at DATETIME, \n\tpublication_revision INTEGER NOT NULL, \n\tlast_attempted_at DATETIME, \n\tlast_attempt_provider VARCHAR(24), \n\tlast_attempt_status VARCHAR(16) NOT NULL, \n\tlast_error_code VARCHAR(64), \n\tlast_error_summary VARCHAR(500), \n\tPRIMARY KEY (ticker), \n\tCONSTRAINT ck_exposure_cache_revision_nonnegative CHECK (publication_revision >= 0), \n\tCONSTRAINT ck_exposure_cache_attempt_status CHECK (last_attempt_status IN ('success', 'failure')), \n\tCONSTRAINT ck_exposure_cache_provider CHECK (provider IS NULL OR provider IN ('vanguard', 'ishares', 'manual_csv')), \n\tCONSTRAINT ck_exposure_cache_attempt_provider CHECK (last_attempt_provider IS NULL OR last_attempt_provider IN ('vanguard', 'ishares', 'manual_csv'))\n)"
    )
    op.execute(
        "CREATE TABLE policy_revision (\n\tid VARCHAR(36) NOT NULL, \n\trevision_number INTEGER NOT NULL, \n\tstatus VARCHAR(16) NOT NULL, \n\tcreated_at DATETIME NOT NULL, \n\tactivated_at DATETIME, \n\tshort_term_tax_rate TEXT, \n\tlong_term_tax_rate TEXT, \n\tst_loss_carryforward_usd TEXT NOT NULL, \n\tlt_loss_carryforward_usd TEXT NOT NULL, \n\tytd_realized_st_usd TEXT NOT NULL, \n\tytd_realized_lt_usd TEXT NOT NULL, \n\ttarget_retained_net_loss_usd TEXT NOT NULL, \n\tordinary_income_deduction_limit_usd TEXT NOT NULL, \n\tcarryforward_loss_discount_factor TEXT NOT NULL, \n\tmin_tlh_loss_pct TEXT NOT NULL, \n\tmin_tlh_loss_usd TEXT NOT NULL, \n\tgain_budget_usd TEXT, \n\tmax_incremental_tax_cost_usd TEXT, \n\tst_gain_limit_usd TEXT, \n\tlt_gain_limit_usd TEXT, \n\tmax_sell_tickers_per_batch INTEGER NOT NULL, \n\tmax_sell_lots_per_batch INTEGER NOT NULL, \n\tmax_total_orders_per_batch INTEGER NOT NULL, \n\tmax_batch_turnover_pct TEXT NOT NULL, \n\tmax_sector_drift_pp TEXT, \n\tobjective_band_weight TEXT NOT NULL, \n\tobjective_allocation_weight TEXT NOT NULL, \n\tobjective_tax_weight TEXT NOT NULL, \n\tobjective_cleanup_weight TEXT NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_policy_status CHECK (status IN ('DRAFT', 'ACTIVE', 'SUPERSEDED')), \n\tCONSTRAINT uq_policy_revision_number UNIQUE (revision_number)\n)"
    )
    op.execute(
        "CREATE TABLE activity_event (\n\tid VARCHAR(36) NOT NULL, \n\tcreated_at DATETIME NOT NULL, \n\tevent_type VARCHAR(48) NOT NULL, \n\tstatus VARCHAR(24) NOT NULL, \n\tcorrelation_id VARCHAR(64) NOT NULL, \n\tdetails JSON NOT NULL, \n\tPRIMARY KEY (id)\n)"
    )
    op.execute(
        "CREATE TABLE current_position (\n\tid INTEGER NOT NULL, \n\taccount_id INTEGER NOT NULL, \n\tsecurity_id INTEGER NOT NULL, \n\tshares TEXT NOT NULL, \n\tmarket_value_usd TEXT NOT NULL, \n\tsync_generation INTEGER NOT NULL, \n\tas_of DATETIME NOT NULL, \n\tbroker_position_id VARCHAR(128), \n\tbroker_product_id TEXT, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_position_account_security UNIQUE (account_id, security_id), \n\tFOREIGN KEY(account_id) REFERENCES account (id) ON DELETE CASCADE, \n\tFOREIGN KEY(security_id) REFERENCES security (id)\n)"
    )
    op.execute(
        "CREATE TABLE current_tax_lot (\n\tid INTEGER NOT NULL, \n\taccount_id INTEGER NOT NULL, \n\tbroker_lot_id VARCHAR(128) NOT NULL, \n\tsecurity_id INTEGER NOT NULL, \n\tacquired_date DATE NOT NULL, \n\tshares TEXT NOT NULL, \n\tavailable_shares TEXT NOT NULL, \n\tadjusted_unit_basis_usd TEXT NOT NULL, \n\tbroker_wash_adjustment_usd TEXT, \n\tsource VARCHAR(40) NOT NULL, \n\tas_of DATETIME NOT NULL, \n\tquality_flags JSON NOT NULL, \n\tfractional_cleanup_unsupported BOOLEAN NOT NULL, \n\tsync_generation INTEGER NOT NULL, \n\tbroker_total_cost_usd TEXT, \n\tbroker_total_cost_source_usd TEXT, \n\treserved_shares TEXT, \n\tbroker_acquired_date_source TEXT, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_lot_account_broker_id UNIQUE (account_id, broker_lot_id), \n\tCONSTRAINT ck_lot_available_nonnegative CHECK (available_shares NOT LIKE '-%'), \n\tCONSTRAINT ck_lot_shares_positive CHECK (shares NOT LIKE '-%' AND shares <> '0'), \n\tFOREIGN KEY(account_id) REFERENCES account (id) ON DELETE CASCADE, \n\tFOREIGN KEY(security_id) REFERENCES security (id)\n)"
    )
    op.execute(
        "CREATE TABLE current_quote (\n\tid INTEGER NOT NULL, \n\tsecurity_id INTEGER NOT NULL, \n\tbid_usd TEXT, \n\task_usd TEXT, \n\tlast_usd TEXT, \n\tsource VARCHAR(40) NOT NULL, \n\tas_of DATETIME NOT NULL, \n\tquality VARCHAR(32) NOT NULL, \n\tsync_generation INTEGER NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_quote_bid_positive CHECK (bid_usd IS NULL OR (bid_usd NOT LIKE '-%' AND bid_usd <> '0')), \n\tCONSTRAINT ck_quote_ask_positive CHECK (ask_usd IS NULL OR (ask_usd NOT LIKE '-%' AND ask_usd <> '0')), \n\tCONSTRAINT ck_quote_last_positive CHECK (last_usd IS NULL OR (last_usd NOT LIKE '-%' AND last_usd <> '0')), \n\tUNIQUE (security_id), \n\tFOREIGN KEY(security_id) REFERENCES security (id) ON DELETE CASCADE\n)"
    )
    op.execute(
        "CREATE TABLE broker_transaction (\n\tid INTEGER NOT NULL, \n\tbroker_transaction_key VARCHAR(128) NOT NULL, \n\taccount_id INTEGER NOT NULL, \n\tsecurity_id INTEGER NOT NULL, \n\ttransaction_kind VARCHAR(16) NOT NULL, \n\ttransaction_time DATETIME NOT NULL, \n\ttrade_date DATE NOT NULL, \n\tshares TEXT NOT NULL, \n\tamount_usd TEXT NOT NULL, \n\trealized_pl_usd TEXT, \n\tis_acquisition BOOLEAN NOT NULL, \n\tbroker_lot_id VARCHAR(128), \n\tsource VARCHAR(40) NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_transaction_kind CHECK (transaction_kind IN ('BUY', 'SELL', 'DIVIDEND', 'OTHER')), \n\tUNIQUE (broker_transaction_key), \n\tFOREIGN KEY(account_id) REFERENCES account (id) ON DELETE CASCADE, \n\tFOREIGN KEY(security_id) REFERENCES security (id)\n)"
    )
    op.execute(
        "CREATE TABLE security_exposure (\n\tid INTEGER NOT NULL, \n\tsecurity_id INTEGER NOT NULL, \n\tdimension VARCHAR(32) NOT NULL, \n\texposure_key VARCHAR(128) NOT NULL, \n\tweight TEXT NOT NULL, \n\tprovider VARCHAR(24) NOT NULL, \n\tas_of_date DATE NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_exposure_source UNIQUE (security_id, dimension, exposure_key, provider), \n\tCONSTRAINT ck_exposure_provider CHECK (provider IN ('vanguard', 'ishares', 'manual_csv')), \n\tFOREIGN KEY(security_id) REFERENCES security (id) ON DELETE CASCADE\n)"
    )
    op.execute(
        "CREATE TABLE exposure_dimension_coverage (\n\tticker VARCHAR(32) NOT NULL, \n\tdimension VARCHAR(32) NOT NULL, \n\tcovered_weight TEXT NOT NULL, \n\tcomplete BOOLEAN NOT NULL, \n\tobserved_item_count INTEGER NOT NULL, \n\tscope_item_count INTEGER NOT NULL, \n\tprovider_universe_verified BOOLEAN NOT NULL, \n\tPRIMARY KEY (ticker, dimension), \n\tCONSTRAINT fk_exposure_coverage_cache_state FOREIGN KEY(ticker) REFERENCES exposure_cache_state (ticker) ON DELETE CASCADE, \n\tCONSTRAINT ck_exposure_coverage_item_counts CHECK (observed_item_count >= 0 AND scope_item_count >= observed_item_count)\n)"
    )
    op.execute(
        "CREATE TABLE policy_sleeve (\n\tid INTEGER NOT NULL, \n\tpolicy_revision_id VARCHAR(36) NOT NULL, \n\tsleeve_key VARCHAR(64) NOT NULL, \n\tdisplay_name VARCHAR(120) NOT NULL, \n\tsort_order INTEGER NOT NULL, \n\tparent_sleeve_key VARCHAR(64), \n\ttarget_pct TEXT NOT NULL, \n\tdrift_band_pp TEXT NOT NULL, \n\tis_direct_index_container BOOLEAN NOT NULL, \n\tis_direct_index_sleeve BOOLEAN NOT NULL, \n\tis_transition_destination BOOLEAN NOT NULL, \n\tis_cash_sleeve BOOLEAN NOT NULL, \n\tenabled BOOLEAN NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_policy_sleeve_key UNIQUE (policy_revision_id, sleeve_key), \n\tCONSTRAINT fk_sleeve_parent FOREIGN KEY(policy_revision_id, parent_sleeve_key) REFERENCES policy_sleeve (policy_revision_id, sleeve_key), \n\tFOREIGN KEY(policy_revision_id) REFERENCES policy_revision (id) ON DELETE CASCADE\n)"
    )
    op.execute(
        "CREATE TABLE optimizer_run (\n\tid VARCHAR(36) NOT NULL, \n\tpolicy_revision_id VARCHAR(36) NOT NULL, \n\tsource_generation INTEGER NOT NULL, \n\tas_of DATETIME NOT NULL, \n\tproposed_trade_date DATE, \n\tsolver_version VARCHAR(64), \n\tstatus VARCHAR(16) NOT NULL, \n\tbatch_settings JSON NOT NULL, \n\tmetrics JSON NOT NULL, \n\twarnings JSON NOT NULL, \n\tinput_fingerprint VARCHAR(128), \n\tfrozen_input_bundle JSON NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_optimizer_run_status CHECK (status IN ('CREATED', 'COMPLETE', 'INFEASIBLE', 'TIMEOUT', 'FAILED')), \n\tFOREIGN KEY(policy_revision_id) REFERENCES policy_revision (id)\n)"
    )
    op.execute(
        "CREATE TABLE policy_allowed_security (\n\tid INTEGER NOT NULL, \n\tpolicy_revision_id VARCHAR(36) NOT NULL, \n\tsleeve_key VARCHAR(64) NOT NULL, \n\tsub_sleeve_key VARCHAR(64), \n\tticker VARCHAR(32) NOT NULL, \n\tpriority INTEGER NOT NULL, \n\tenabled BOOLEAN NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT fk_allowed_security_sleeve FOREIGN KEY(policy_revision_id, sleeve_key) REFERENCES policy_sleeve (policy_revision_id, sleeve_key), \n\tCONSTRAINT fk_allowed_security_ticker FOREIGN KEY(ticker) REFERENCES security (ticker)\n)"
    )
    op.execute(
        "CREATE TABLE policy_security_override (\n\tid INTEGER NOT NULL, \n\tpolicy_revision_id VARCHAR(36) NOT NULL, \n\tsecurity_id INTEGER NOT NULL, \n\tsleeve_key VARCHAR(64) NOT NULL, \n\tsub_sleeve_key VARCHAR(64), \n\tPRIMARY KEY (id), \n\tCONSTRAINT fk_override_sleeve FOREIGN KEY(policy_revision_id, sleeve_key) REFERENCES policy_sleeve (policy_revision_id, sleeve_key), \n\tCONSTRAINT fk_override_security FOREIGN KEY(security_id) REFERENCES security (id), \n\tCONSTRAINT uq_policy_security_override UNIQUE (policy_revision_id, security_id)\n)"
    )
    op.execute(
        "CREATE TABLE recommendation_group (\n\tid VARCHAR(36) NOT NULL, \n\trun_id VARCHAR(36) NOT NULL, \n\trank INTEGER NOT NULL, \n\tgroup_type VARCHAR(48) NOT NULL, \n\tsleeve_key VARCHAR(64), \n\trationale TEXT NOT NULL, \n\testimated_benefit_usd TEXT, \n\timpact JSON NOT NULL, \n\tdependencies JSON NOT NULL, \n\tselected BOOLEAN NOT NULL, \n\tnote TEXT, \n\trejected BOOLEAN NOT NULL, \n\trejection_reason TEXT, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_recommendation_group_rank UNIQUE (run_id, rank), \n\tFOREIGN KEY(run_id) REFERENCES optimizer_run (id) ON DELETE CASCADE\n)"
    )
    op.execute(
        "CREATE TABLE recommendation_leg (\n\tid VARCHAR(36) NOT NULL, \n\tgroup_id VARCHAR(36) NOT NULL, \n\taccount_id INTEGER NOT NULL, \n\tsecurity_id INTEGER NOT NULL, \n\tside VARCHAR(4) NOT NULL, \n\tshares TEXT NOT NULL, \n\testimated_unit_price_usd TEXT NOT NULL, \n\tnet_st_realized_usd TEXT NOT NULL, \n\tnet_lt_realized_usd TEXT NOT NULL, \n\tsequence INTEGER NOT NULL, \n\tdetails JSON NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_recommendation_leg_side CHECK (side IN ('BUY', 'SELL')), \n\tFOREIGN KEY(group_id) REFERENCES recommendation_group (id) ON DELETE CASCADE, \n\tFOREIGN KEY(account_id) REFERENCES account (id), \n\tFOREIGN KEY(security_id) REFERENCES security (id)\n)"
    )
    op.execute(
        "CREATE TABLE recommendation_group_leg (\n\tgroup_id VARCHAR(36) NOT NULL, \n\tleg_id VARCHAR(36) NOT NULL, \n\tPRIMARY KEY (group_id, leg_id), \n\tFOREIGN KEY(group_id) REFERENCES recommendation_group (id) ON DELETE CASCADE, \n\tFOREIGN KEY(leg_id) REFERENCES recommendation_leg (id) ON DELETE CASCADE\n)"
    )
    op.execute(
        "CREATE TABLE recommendation_selected_lot (\n\tid INTEGER NOT NULL, \n\tleg_id VARCHAR(36) NOT NULL, \n\tbroker_lot_id VARCHAR(128) NOT NULL, \n\tshares TEXT NOT NULL, \n\tacquired_date DATE NOT NULL, \n\tadjusted_basis_usd TEXT NOT NULL, \n\tst_lt_term VARCHAR(2) NOT NULL, \n\trealized_pl_usd TEXT NOT NULL, \n\tselected BOOLEAN NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_selected_lot_leg_broker_id UNIQUE (leg_id, broker_lot_id), \n\tCONSTRAINT ck_selected_lot_shares_positive CHECK (shares NOT LIKE '-%' AND shares <> '0'), \n\tCONSTRAINT ck_selected_lot_term CHECK (st_lt_term IN ('ST', 'LT')), \n\tFOREIGN KEY(leg_id) REFERENCES recommendation_leg (id) ON DELETE CASCADE\n)"
    )
    op.execute("CREATE INDEX ix_security_ticker ON security (ticker)")
    op.execute(
        "CREATE INDEX ix_policy_status_revision ON policy_revision (status, revision_number)"
    )
    op.execute("CREATE INDEX ix_activity_correlation ON activity_event (correlation_id)")
    op.execute("CREATE INDEX ix_activity_created_type ON activity_event (created_at, event_type)")
    op.execute(
        "CREATE INDEX ix_position_account_security ON current_position (account_id, security_id)"
    )
    op.execute(
        "CREATE INDEX ix_lot_account_broker_id ON current_tax_lot (account_id, broker_lot_id)"
    )
    op.execute("CREATE INDEX ix_lot_account_security ON current_tax_lot (account_id, security_id)")
    op.execute("CREATE INDEX ix_quote_as_of ON current_quote (as_of)")
    op.execute(
        "CREATE INDEX ix_transaction_account_time ON broker_transaction (account_id, transaction_time)"
    )
    op.execute(
        "CREATE INDEX ix_transaction_security_time ON broker_transaction (security_id, transaction_time)"
    )
    op.execute(
        "CREATE INDEX ix_exposure_security_dimension ON security_exposure (security_id, dimension)"
    )
    op.execute(
        "CREATE INDEX ix_policy_sleeve_order ON policy_sleeve (policy_revision_id, sort_order)"
    )
    op.execute(
        "CREATE INDEX ix_optimizer_run_policy_asof ON optimizer_run (policy_revision_id, as_of)"
    )
    op.execute(
        "CREATE INDEX ix_allowed_security_policy_sleeve ON policy_allowed_security (policy_revision_id, sleeve_key)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_allowed_security_sleeve_ticker ON policy_allowed_security (policy_revision_id, sleeve_key, coalesce(sub_sleeve_key, ''), ticker)"
    )
    op.execute(
        "CREATE INDEX ix_recommendation_group_run_rank ON recommendation_group (run_id, rank)"
    )
    op.execute("CREATE INDEX ix_recommendation_leg_group ON recommendation_leg (group_id)")
    op.execute("CREATE INDEX ix_recommendation_group_leg_leg ON recommendation_group_leg (leg_id)")
    op.execute(
        "CREATE INDEX ix_selected_lot_broker_id ON recommendation_selected_lot (broker_lot_id)"
    )


def downgrade() -> None:
    """Drop the baseline schema in reverse dependency order."""
    op.execute("DROP TABLE recommendation_selected_lot")
    op.execute("DROP TABLE recommendation_group_leg")
    op.execute("DROP TABLE recommendation_leg")
    op.execute("DROP TABLE recommendation_group")
    op.execute("DROP TABLE policy_security_override")
    op.execute("DROP TABLE policy_allowed_security")
    op.execute("DROP TABLE optimizer_run")
    op.execute("DROP TABLE policy_sleeve")
    op.execute("DROP TABLE exposure_dimension_coverage")
    op.execute("DROP TABLE security_exposure")
    op.execute("DROP TABLE broker_transaction")
    op.execute("DROP TABLE current_quote")
    op.execute("DROP TABLE current_tax_lot")
    op.execute("DROP TABLE current_position")
    op.execute("DROP TABLE activity_event")
    op.execute("DROP TABLE policy_revision")
    op.execute("DROP TABLE exposure_cache_state")
    op.execute("DROP TABLE lot_cache_state")
    op.execute("DROP TABLE sync_state")
    op.execute("DROP TABLE security")
    op.execute("DROP TABLE account")
