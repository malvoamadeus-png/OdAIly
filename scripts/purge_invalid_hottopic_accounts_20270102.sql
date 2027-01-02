\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '5min';

LOCK TABLE hottopic.hottopic_accounts IN SHARE ROW EXCLUSIVE MODE;

CREATE TEMP TABLE purge_targets ON COMMIT DROP AS
SELECT screen_name_lower
FROM hottopic.hottopic_accounts
WHERE screen_name_lower IN (
  '0xjamesxxx',
  'himgajria',
  'leslieloser_',
  'daji_357',
  'asomeasu',
  'jacehoix',
  'rr_hodl',
  'btc_789',
  'cz101010',
  '0xtykoo',
  '0v0_sevenlee',
  'hfangca'
);

CREATE UNIQUE INDEX ON purge_targets (screen_name_lower);

SELECT count(*) AS candidates, count(*) = :expected_count AS count_matches
FROM purge_targets \gset
\echo Confirmed invalid accounts selected for permanent purge: :candidates
\if :count_matches
\else
DO $$ BEGIN RAISE EXCEPTION 'Candidate count (%) differs from expected_count', (SELECT count(*) FROM purge_targets); END $$;
\endif

CREATE TEMP TABLE purge_items ON COMMIT DROP AS
SELECT content_item_id, tweet_id
FROM hottopic.content_items
WHERE lower(activity_account) IN (SELECT screen_name_lower FROM purge_targets);

CREATE UNIQUE INDEX ON purge_items (content_item_id);

CREATE TEMP TABLE purge_claims ON COMMIT DROP AS
SELECT claim_id
FROM hottopic.claims
WHERE content_item_id IN (SELECT content_item_id FROM purge_items);

CREATE UNIQUE INDEX ON purge_claims (claim_id);

CREATE TEMP TABLE purge_orphan_materials ON COMMIT DROP AS
SELECT DISTINCT o.material_id, o.content_hash
FROM hottopic.investment_lead_observations o
JOIN purge_targets p ON p.screen_name_lower = o.screen_name_lower
WHERE NOT EXISTS (
  SELECT 1
  FROM hottopic.investment_lead_observations other
  WHERE other.material_id = o.material_id
    AND other.content_hash = o.content_hash
    AND other.screen_name_lower NOT IN (SELECT screen_name_lower FROM purge_targets)
);

CREATE UNIQUE INDEX ON purge_orphan_materials (material_id, content_hash);

CREATE TEMP TABLE purge_orphan_leads ON COMMIT DROP AS
SELECT DISTINCT s.lead_id
FROM hottopic.investment_lead_sources s
JOIN purge_orphan_materials m
  ON m.material_id = s.material_id AND m.content_hash = s.content_hash
WHERE NOT EXISTS (
  SELECT 1
  FROM hottopic.investment_lead_sources s2
  WHERE s2.lead_id = s.lead_id
    AND NOT EXISTS (
      SELECT 1
      FROM purge_orphan_materials m2
      WHERE m2.material_id = s2.material_id AND m2.content_hash = s2.content_hash
    )
);

CREATE UNIQUE INDEX ON purge_orphan_leads (lead_id);

-- 1-7: HotTopic topic/claim/content graph
DELETE FROM hottopic.topic_claim_reviews
WHERE claim_id IN (SELECT claim_id FROM purge_claims);

DELETE FROM hottopic.topic_evidence
WHERE claim_id IN (SELECT claim_id FROM purge_claims);

DELETE FROM hottopic.memberships
WHERE claim_id IN (SELECT claim_id FROM purge_claims);

DELETE FROM hottopic.decision_audit
WHERE claim_id IN (SELECT claim_id FROM purge_claims)
   OR content_item_id IN (SELECT content_item_id FROM purge_items);

DELETE FROM hottopic.claims
WHERE claim_id IN (SELECT claim_id FROM purge_claims);

DELETE FROM hottopic.content_items
WHERE content_item_id IN (SELECT content_item_id FROM purge_items);

DELETE FROM hottopic.topic_participations
WHERE lower(activity_account) IN (SELECT screen_name_lower FROM purge_targets);

-- 8-11: Inbox and X Agent module tables
DELETE FROM hottopic.x_agent_analysis_jobs
WHERE tweet_id IN (
  SELECT tweet_id
  FROM hottopic.hottopic_inbox
  WHERE screen_name_lower IN (SELECT screen_name_lower FROM purge_targets)
);

DELETE FROM hottopic.hottopic_inbox
WHERE screen_name_lower IN (SELECT screen_name_lower FROM purge_targets);

DELETE FROM hottopic.x_agent_sentiment_results
WHERE account_lower IN (SELECT screen_name_lower FROM purge_targets);

DELETE FROM hottopic.x_agent_project_observations
WHERE account_lower IN (SELECT screen_name_lower FROM purge_targets);

-- 12-16: Investment leads observations, orphan sources/leads/materials
DELETE FROM hottopic.investment_lead_observations
WHERE screen_name_lower IN (SELECT screen_name_lower FROM purge_targets);

DELETE FROM hottopic.investment_lead_sources s
USING purge_orphan_materials m
WHERE s.material_id = m.material_id AND s.content_hash = m.content_hash;

DELETE FROM hottopic.investment_lead_replay_imports
WHERE lead_id IN (SELECT lead_id FROM purge_orphan_leads);

DELETE FROM hottopic.investment_leads
WHERE id IN (SELECT lead_id FROM purge_orphan_leads);

DELETE FROM hottopic.investment_lead_materials m
USING purge_orphan_materials pm
WHERE m.material_id = pm.material_id AND m.content_hash = pm.content_hash;

-- 17-20: Source candidates, cleanup queue, audits, account directory
DELETE FROM hottopic.hotspot_source_candidates
WHERE handle_lower IN (SELECT screen_name_lower FROM purge_targets);

DELETE FROM hottopic.hottopic_account_cleanup
WHERE screen_name_lower IN (SELECT screen_name_lower FROM purge_targets);

DELETE FROM hottopic.x_agent_account_audits
WHERE screen_name_lower IN (SELECT screen_name_lower FROM purge_targets);

DELETE FROM hottopic.hottopic_accounts
WHERE screen_name_lower IN (SELECT screen_name_lower FROM purge_targets);

-- 21-22: Event logs and spool receipts
DELETE FROM hottopic.hottopic_events
WHERE lower(detail_json->>'account') IN (SELECT screen_name_lower FROM purge_targets);

DELETE FROM hottopic.hottopic_collect_spool_receipts
WHERE lower(split_part(spool_id, ':', 1)) IN (SELECT screen_name_lower FROM purge_targets);

-- Post-delete verification snapshot
SELECT
  (SELECT count(*) FROM hottopic.hottopic_accounts) AS remaining_total,
  (SELECT count(*) FROM hottopic.hottopic_accounts WHERE hot_topic_enabled) AS remaining_hot_topic,
  (SELECT count(*) FROM hottopic.hottopic_accounts WHERE market_sentiment_enabled) AS remaining_sentiment,
  (SELECT count(*) FROM hottopic.hottopic_accounts WHERE status = 'followed' AND (hot_topic_enabled OR market_sentiment_enabled)) AS remaining_active_collectible,
  (SELECT count(*) FROM hottopic.hottopic_accounts WHERE screen_name_lower IN (SELECT screen_name_lower FROM purge_targets)) AS rem_accounts,
  (SELECT count(*) FROM hottopic.hottopic_inbox WHERE screen_name_lower IN (SELECT screen_name_lower FROM purge_targets)) AS rem_inbox,
  (SELECT count(*) FROM hottopic.content_items WHERE lower(activity_account) IN (SELECT screen_name_lower FROM purge_targets)) AS rem_content_items,
  (SELECT count(*) FROM hottopic.investment_lead_observations WHERE screen_name_lower IN (SELECT screen_name_lower FROM purge_targets)) AS rem_lead_obs,
  (SELECT count(*) FROM hottopic.hottopic_events WHERE lower(detail_json->>'account') IN (SELECT screen_name_lower FROM purge_targets)) AS rem_events,
  (SELECT count(*) FROM hottopic.hottopic_collect_spool_receipts WHERE lower(split_part(spool_id, ':', 1)) IN (SELECT screen_name_lower FROM purge_targets)) AS rem_spool_receipts;

\if :apply
COMMIT;
\else
ROLLBACK;
\endif
