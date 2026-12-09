CREATE OR REPLACE FUNCTION x_agent_feed.record_lead(lead_id text, lead_revision integer) RETURNS void
LANGUAGE sql AS $$
    INSERT INTO x_agent_feed.events(event_key, kind, item_id, occurred_at, payload)
    SELECT 'lead:' || l.id || ':' || l.revision, 'lead', 'lead:' || l.id,
           l.last_substantive_at,
           jsonb_build_object(
               'title', coalesce(nullif(l.playbook_json->>'event_title', ''), l.subject),
               'logic', l.driver_logic, 'conditions', l.conditions,
               'assets', l.assets_json, 'playbook', l.playbook_json, 'revision', l.revision,
               'sourceClaims', l.source_claims_json, 'leadId', l.id,
               'status', l.status, 'firstSeenAt', l.first_seen_at
           )
    FROM hottopic.investment_leads l
    WHERE l.id = lead_id AND l.revision = lead_revision AND l.replay_json = '{}'::jsonb
      AND EXISTS (
          SELECT 1 FROM hottopic.investment_lead_revisions r
          WHERE r.lead_id = l.id AND r.prompt_version IN (
              'investment_leads_derive_v4', 'investment_leads_derive_v5',
              'investment_leads_derive_v6', 'investment_leads_playbook_v1',
              'investment_leads_playbook_v2'
          )
      )
    ON CONFLICT (event_key) DO NOTHING;
$$;

UPDATE x_agent_feed.events
SET payload = jsonb_set(payload, '{title}', to_jsonb(playbook_title), true)
FROM (
    SELECT event_key, nullif(payload->'playbook'->>'event_title', '') AS playbook_title
    FROM x_agent_feed.events
    WHERE kind = 'lead'
) titled
WHERE x_agent_feed.events.event_key = titled.event_key
  AND titled.playbook_title IS NOT NULL;
