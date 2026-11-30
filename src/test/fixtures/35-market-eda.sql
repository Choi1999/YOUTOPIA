-- SYNTHETIC TEST ONLY. Flat persisted EDA adapters, not an operational migration.
DO $$ BEGIN
 IF current_database()<>'youtopia_test' OR current_user<>'postgres'
 OR current_setting('youtopia.synthetic_test',true) IS DISTINCT FROM 'fixture-v1'
 THEN RAISE EXCEPTION 'Synthetic observation database required'; END IF;
END $$;
CREATE SCHEMA youtopia_eda;
CREATE TABLE youtopia_eda.market_summary_fixture (
 profile text NOT NULL,run_id bigint NOT NULL,tag_id bigint NOT NULL,tag_name text NOT NULL,source_language text NOT NULL DEFAULT 'korean',
 as_of timestamptz NOT NULL,membership_captured_at timestamptz NOT NULL,
 window_from timestamptz NOT NULL,window_to timestamptz NOT NULL,previous_from timestamptz,
 compare_previous boolean NOT NULL DEFAULT false,window_days integer NOT NULL DEFAULT 7,slot_seconds integer NOT NULL DEFAULT 3600,
 slot_origin timestamptz NOT NULL DEFAULT '1970-01-01T00:00:00Z',
 min_game_coverage numeric NOT NULL DEFAULT 0.8,min_complete_slot_coverage numeric NOT NULL DEFAULT 0.8,
 calculation_version text NOT NULL DEFAULT 'tag-ccu-exact-slots-v1',population text NOT NULL DEFAULT 'CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM',
 requested_tag_ids bigint[] NOT NULL DEFAULT '{}',requested_app_ids bigint[],
 target_games integer NOT NULL DEFAULT 0,eligible_games integer NOT NULL DEFAULT 0,excluded_games integer NOT NULL DEFAULT 0,
 expected_slots bigint NOT NULL DEFAULT 168,complete_slots bigint NOT NULL DEFAULT 0,complete_slot_coverage numeric NOT NULL DEFAULT 0,
 state text NOT NULL DEFAULT 'NO_ELIGIBLE_GAMES',
 mean_total_ccu numeric,median_game_ccu numeric,q25_game_ccu numeric,q75_game_ccu numeric,top1_share numeric,top3_share numeric,
 paired_slots bigint NOT NULL DEFAULT 0,paired_slot_coverage numeric NOT NULL DEFAULT 0,comparison_state text NOT NULL DEFAULT 'NOT_REQUESTED',
 comparison_current_mean numeric,comparison_previous_mean numeric,change_absolute numeric,change_percent numeric,
 ascending_games integer,descending_games integer,unchanged_games integer,ascending_game_fraction numeric,
 PRIMARY KEY(profile,tag_id,run_id)
);
CREATE TABLE youtopia_eda.market_benchmark_fixture (
 profile text NOT NULL,run_id bigint NOT NULL,tag_id bigint NOT NULL,
 as_of timestamptz NOT NULL,membership_captured_at timestamptz NOT NULL,window_from timestamptz NOT NULL,window_to timestamptz NOT NULL,
 calculation_version text NOT NULL DEFAULT 'tag-ccu-exact-slots-v1',population text NOT NULL DEFAULT 'CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM',
 app_id bigint NOT NULL,game_name text NOT NULL,aligned_slots bigint NOT NULL,aligned_mean_ccu numeric,share_of_tag numeric,benchmark_fraction numeric,
 paired_slots bigint NOT NULL DEFAULT 0,comparison_current_mean numeric,comparison_previous_mean numeric,change_absolute numeric,change_percent numeric,
 PRIMARY KEY(profile,tag_id,run_id,app_id)
);
CREATE TABLE youtopia_eda.market_current_fixture(profile text NOT NULL,tag_id bigint NOT NULL,run_id bigint NOT NULL,PRIMARY KEY(profile,tag_id));
CREATE VIEW youtopia_eda.v_tag_run_summary AS SELECT * FROM youtopia_eda.market_summary_fixture;
CREATE VIEW youtopia_eda.v_current_tag_summary AS
 SELECT s.* FROM youtopia_eda.market_current_fixture c JOIN youtopia_eda.market_summary_fixture s USING(profile,tag_id,run_id);
CREATE VIEW youtopia_eda.v_tag_run_benchmarks AS SELECT * FROM youtopia_eda.market_benchmark_fixture;
CREATE VIEW youtopia_eda.v_current_tag_benchmarks AS
 SELECT s.* FROM youtopia_eda.market_current_fixture c JOIN youtopia_eda.market_benchmark_fixture s USING(profile,tag_id,run_id);
GRANT USAGE ON SCHEMA youtopia_eda TO ytp_test_data_ro;
GRANT SELECT ON youtopia_eda.v_tag_run_summary,youtopia_eda.v_current_tag_summary,
                youtopia_eda.v_tag_run_benchmarks,youtopia_eda.v_current_tag_benchmarks TO ytp_test_data_ro;
