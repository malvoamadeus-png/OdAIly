CREATE SEQUENCE x_agent_feed.event_sequence;

CREATE TABLE x_agent_feed.events (
    event_key text PRIMARY KEY,
    sequence bigint UNIQUE,
    kind text NOT NULL CHECK (kind IN ('lead', 'call')),
    item_id text NOT NULL,
    occurred_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL
);
CREATE INDEX x_agent_feed_pending ON x_agent_feed.events(created_at, event_key) WHERE sequence IS NULL;
CREATE INDEX x_agent_feed_expiry ON x_agent_feed.events(created_at);
CREATE TABLE x_agent_feed.bootstrap (singleton boolean PRIMARY KEY CHECK(singleton));

CREATE FUNCTION x_agent_feed.record_lead(lead_id text, lead_revision integer) RETURNS void
LANGUAGE sql AS $$
    INSERT INTO x_agent_feed.events(event_key, kind, item_id, occurred_at, payload)
    SELECT 'lead:' || l.id || ':' || l.revision, 'lead', 'lead:' || l.id,
           l.last_substantive_at,
           jsonb_build_object(
               'title', l.subject, 'logic', l.driver_logic, 'conditions', l.conditions,
               'assets', l.assets_json, 'playbook', l.playbook_json, 'revision', l.revision,
               'sourceClaims', l.source_claims_json, 'leadId', l.id,
               'status', l.status, 'firstSeenAt', l.first_seen_at
           )
    FROM hottopic.investment_leads l
    WHERE l.id = lead_id AND l.revision = lead_revision AND l.replay_json = '{}'::jsonb
      AND EXISTS (
          SELECT 1 FROM hottopic.investment_lead_revisions r
          WHERE r.lead_id = l.id AND r.prompt_version IN (
              'investment_leads_derive_v4', 'investment_leads_derive_v5', 'investment_leads_playbook_v1'
          )
      )
    ON CONFLICT (event_key) DO NOTHING;
$$;

CREATE FUNCTION x_agent_feed.record_lead_revision() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM x_agent_feed.record_lead(NEW.lead_id, NEW.revision);
    RETURN NEW;
END;
$$;

CREATE TRIGGER x_agent_feed_lead_revision
AFTER INSERT ON hottopic.investment_lead_revisions
FOR EACH ROW EXECUTE FUNCTION x_agent_feed.record_lead_revision();

CREATE FUNCTION x_agent_feed.delete_lead() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO x_agent_feed.events(event_key, kind, item_id, occurred_at, payload)
    VALUES ('delete:lead:' || OLD.id, 'lead', 'lead:' || OLD.id, clock_timestamp(), '{"deleted":true}'::jsonb)
    ON CONFLICT (event_key) DO NOTHING;
    RETURN OLD;
END;
$$;

CREATE TRIGGER x_agent_feed_lead_delete
AFTER DELETE ON hottopic.investment_leads
FOR EACH ROW EXECUTE FUNCTION x_agent_feed.delete_lead();

CREATE FUNCTION x_agent_feed.record_call(observation hottopic.x_agent_project_observations) RETURNS void
LANGUAGE sql AS $$
    INSERT INTO x_agent_feed.events(event_key, kind, item_id, occurred_at, payload)
    SELECT 'call:' || observation.id || ':' || observation.source_tweet_id, 'call',
           'call:' || observation.id || ':' || observation.source_tweet_id,
           observation.updated_at,
           jsonb_build_object(
               'title', observation.project_name, 'ticker', observation.ticker,
               'chain', observation.chain_name, 'contractAddress', observation.contract_address,
               'officialUrl', observation.official_url, 'directPromotion', observation.direct_promotion_json,
               'operationAdvice', observation.operation_advice_json, 'account', observation.account_lower,
               'sourceUrl', observation.source_url, 'sourceText', observation.source_text,
               'postedAt', observation.last_mentioned_at
           )
    WHERE observation.direct_promotion_json IS NOT NULL OR observation.operation_advice_json IS NOT NULL
    ON CONFLICT (event_key) DO NOTHING;
$$;

CREATE FUNCTION x_agent_feed.record_call_observation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM x_agent_feed.record_call(NEW);
    RETURN NEW;
END;
$$;

CREATE TRIGGER x_agent_feed_call_observation
AFTER INSERT OR UPDATE OF source_tweet_id, direct_promotion_json, operation_advice_json
ON hottopic.x_agent_project_observations
FOR EACH ROW EXECUTE FUNCTION x_agent_feed.record_call_observation();
