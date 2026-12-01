\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

\if :activate
DO $$
BEGIN
    UPDATE hottopic.investment_leads_meta SET capture_started_at = clock_timestamp()
    WHERE singleton_key = 'global' AND capture_started_at = timestamptz '2099-01-01 00:00:00+00';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Investment leads are not waiting for cutover activation';
    END IF;
END $$;
\else
DO $$
BEGIN
    UPDATE hottopic.investment_leads_meta SET capture_started_at = timestamptz '2099-01-01 00:00:00+00',
        worker_last_seen_at = NULL, model_error = NULL, last_maintenance_at = NULL, maintenance_next_at = NULL
    WHERE singleton_key = 'global' AND capture_started_at < clock_timestamp();
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Investment leads cutoff is missing or there is a cutover in progress';
    END IF;
END $$;

-- Remove all live feed payloads. Keep deletion markers so installed clients can discard cached leads.
DELETE FROM x_agent_feed.events WHERE kind = 'lead' AND NOT (payload @> '{"deleted":true}'::jsonb);
DELETE FROM hottopic.investment_lead_replay_imports;
-- Cascades through revisions, source links, identity searches and relationship decisions.
-- Use DELETE because the feed trigger publishes a deletion for each old card.
DELETE FROM hottopic.investment_leads;
-- Cascades through scan events, observations, stage tasks and residual relationship decisions.
DELETE FROM hottopic.investment_lead_materials;
DELETE FROM hottopic.investment_lead_scheduler_cursor;
DELETE FROM hottopic.investment_lead_maintenance_progress;
\endif

SELECT capture_started_at AS cutoff,
       (SELECT count(*) FROM hottopic.investment_leads) AS leads,
       (SELECT count(*) FROM hottopic.investment_lead_materials) AS materials,
       (SELECT count(*) FROM hottopic.investment_lead_tasks) AS tasks,
       (SELECT count(*) FROM x_agent_feed.events WHERE kind = 'lead' AND NOT (payload @> '{"deleted":true}'::jsonb)) AS lead_feed_payloads
FROM hottopic.investment_leads_meta WHERE singleton_key = 'global';
COMMIT;
