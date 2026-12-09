ALTER TABLE x_agent_feed.events DROP CONSTRAINT IF EXISTS events_kind_check;
ALTER TABLE x_agent_feed.events
    ADD CONSTRAINT events_kind_check CHECK (kind IN ('lead', 'call', 'aggregate'));

CREATE FUNCTION x_agent_feed.record_aggregate(item main.editor_plugin_local_feed_items) RETURNS void
LANGUAGE sql AS $$
    INSERT INTO x_agent_feed.events(event_key, kind, item_id, occurred_at, payload)
    SELECT 'aggregate:' || item.feed_item_id,
           'aggregate',
           'aggregate:' || item.feed_item_id,
           item.occurred_at,
           jsonb_build_object(
               'title', item.title,
               'channel', COALESCE(NULLIF(item.meta_json->>'channel', ''), item.badges_json->0->>'value', ''),
               'sourceUrl', item.source_url,
               'messageId', item.meta_json->>'message_id'
           )
    WHERE item.feed_kind = 'telegram_aggregate' AND btrim(item.title) <> ''
    ON CONFLICT (event_key) DO NOTHING;
$$;

CREATE FUNCTION x_agent_feed.record_aggregate_feed_item() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM x_agent_feed.record_aggregate(NEW);
    RETURN NEW;
END;
$$;

CREATE TRIGGER x_agent_feed_telegram_aggregate
AFTER INSERT OR UPDATE OF title, occurred_at, source_url, meta_json
ON main.editor_plugin_local_feed_items
FOR EACH ROW
WHEN (NEW.feed_kind = 'telegram_aggregate')
EXECUTE FUNCTION x_agent_feed.record_aggregate_feed_item();

SELECT x_agent_feed.record_aggregate(item)
FROM main.editor_plugin_local_feed_items item
WHERE item.feed_kind = 'telegram_aggregate'
  AND item.occurred_at >= now() - interval '24 hours';
