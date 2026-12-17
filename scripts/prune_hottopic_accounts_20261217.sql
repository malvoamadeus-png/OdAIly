\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

LOCK TABLE hottopic.hottopic_accounts IN SHARE ROW EXCLUSIVE MODE;

CREATE TEMP TABLE prune_candidates ON COMMIT DROP AS
SELECT screen_name_lower
FROM hottopic.hottopic_accounts
WHERE status = 'followed'
  AND hot_topic_enabled
  AND NOT market_sentiment_enabled
  AND cumulative_hot_topic_count < 16
  AND (
    cumulative_content_count = 0
    OR cumulative_hot_topic_count::bigint * 100 < cumulative_content_count::bigint * 6
  );

SELECT count(*) AS candidates, count(*) = :expected_count AS count_matches
FROM prune_candidates \gset
\echo HotTopic accounts selected: :candidates
\if :count_matches
\else
DO $$ BEGIN RAISE EXCEPTION 'Candidate count differs from the verified preview'; END $$;
\endif

CREATE TABLE IF NOT EXISTS hottopic.x_agent_pruned_accounts (
  run_key text NOT NULL,
  screen_name_lower text NOT NULL,
  pruned_at timestamptz NOT NULL,
  account_snapshot jsonb NOT NULL,
  audit_snapshot jsonb,
  cleanup_snapshot jsonb,
  PRIMARY KEY (run_key, screen_name_lower)
);

INSERT INTO hottopic.x_agent_pruned_accounts
  (run_key, screen_name_lower, pruned_at, account_snapshot, audit_snapshot, cleanup_snapshot)
SELECT '2026-12-17-hot-accounts', p.screen_name_lower, transaction_timestamp(),
       to_jsonb(a), to_jsonb(au), to_jsonb(cleanup)
FROM prune_candidates p
JOIN hottopic.hottopic_accounts a USING (screen_name_lower)
LEFT JOIN hottopic.x_agent_account_audits au USING (screen_name_lower)
LEFT JOIN hottopic.hottopic_account_cleanup cleanup USING (screen_name_lower);

UPDATE hottopic.x_agent_analysis_jobs j
SET status = 'ignored', next_attempt_at = NULL, last_error = NULL,
    completed_at = transaction_timestamp(), updated_at = transaction_timestamp()
FROM hottopic.hottopic_inbox i
JOIN prune_candidates p ON p.screen_name_lower = i.screen_name_lower
WHERE j.tweet_id = i.tweet_id AND j.status IN ('pending', 'failed', 'processing');

UPDATE hottopic.hottopic_inbox i
SET processed_at = transaction_timestamp()
FROM prune_candidates p
WHERE i.screen_name_lower = p.screen_name_lower AND i.processed_at IS NULL;

DELETE FROM hottopic.hottopic_account_cleanup c
USING prune_candidates p WHERE c.screen_name_lower = p.screen_name_lower;

DELETE FROM hottopic.hottopic_accounts a
USING prune_candidates p WHERE a.screen_name_lower = p.screen_name_lower;

SELECT
  (SELECT count(*) FROM hottopic.hottopic_accounts WHERE status='followed' AND hot_topic_enabled) AS hot_subscriptions,
  (SELECT count(*) FROM hottopic.hottopic_accounts WHERE status='followed' AND market_sentiment_enabled) AS sentiment_subscriptions,
  (SELECT count(*) FROM hottopic.x_agent_pruned_accounts WHERE run_key='2026-12-17-hot-accounts') AS archived_accounts,
  (SELECT count(*) FROM hottopic.investment_lead_observations o
     WHERE EXISTS (SELECT 1 FROM prune_candidates p WHERE p.screen_name_lower=o.screen_name_lower)) AS preserved_observations;

\if :apply
COMMIT;
\else
ROLLBACK;
\endif
