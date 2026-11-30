"""Hard-rule events -> shared write flow; durable semantic dedup, no judging."""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packages.common.storage import connect_sqlite
from packages.local_pipeline.client import LocalPipelineClient
from packages.x_processing.models import HYPERLIQUID_SOURCE
from .copy import source_url
from .search import search_material
from .eligibility import news_eligibility
from .store import NewsStore, encode
from .production import production_allowed, without_ineligible_win_rate
from .scenarios import prompt_key_for_event


def fingerprint(event: dict[str, Any]) -> str:
    evidence = event['evidence']
    stable = {'addresses': sorted(event['addresses']), 'coin': event['coin'],
              'kinds': sorted(event['kinds']), 'signals': evidence.get('trigger_levels', {}),
              'fills': sorted(evidence.get('actions', {}).get('fill_keys', [])),
              'sides': evidence.get('sides'), 'reversal': evidence.get('reversal_basis'),
              'net_change': evidence.get('net_position_change')}
    if 'highlighted_address_action' in event['kinds']:
        # Equal-sized successive reductions are distinct actions, even when
        # price and episode are unchanged. Replayed identical snapshots still dedup.
        stable['position_sizes'] = [(evidence.get(k) or {}).get('size', '0')
                                    for k in ('previous_position', 'position')]
    if set(event['kinds']) & {'large_profit','large_loss','profit_giveback','profit_to_loss','pnl_sign_flip'}:
        stable['pnl_change'] = {
            'anchor': evidence.get('previous_reported_floating_pnl'),
            'previous': evidence.get('news_change', {}).get('previous_floating_pnl'),
            'current': (evidence.get('position') or {}).get('unrealized_pnl')}
    if evidence.get('reversal_basis'):
        stable['direction'] = (evidence.get('position') or {}).get('size')
    if evidence.get('sides'):
        stable['positions'] = evidence.get('positions')
    # Episode anchor allows a later close/reopen cycle to trigger again, while
    # the same first-observed unchanged position cannot create a duplicate task.
    stable['episode_started_ms'] = evidence.get('episode_started_ms')
    return hashlib.sha256(encode(stable).encode()).hexdigest()


class EventDispatcher:
    def __init__(self, store: NewsStore, *, pipeline_client: LocalPipelineClient | None = None,
                 pipeline_database_path: Path | None = None) -> None:
        self.store = store
        self.pipeline_client = pipeline_client or LocalPipelineClient()
        self.pipeline_database_path = (pipeline_database_path or store.path).resolve()

    def dispatch(self, *, limit: int = 3, event_keys: list[str] | None = None) -> list[dict[str, Any]]:
        if not 1 <= limit <= 100:
            raise ValueError('Dispatch limit must be 1..100')
        results = []
        policy = self.store.metadata('production_account_profit', None)
        if policy is not None and not policy.get('enabled'):
            return []
        scope = ''
        params = ()
        if policy is not None:
            scope = " AND ((c.observed_ms>=? AND json_extract(c.payload,'$.evidence.production_direction') IN ('account_profit','historical_loss')) OR c.observed_ms>=?)"
            params = (min(int(policy['started_ms']),
                          int(policy.get('loss_started_ms', policy['started_ms']))),
                      int(policy.get('scenario_started_ms', policy['started_ms'])))
        if getattr(self.store, "backend", "sqlite") == "postgres":
            rows = self._postgres_candidates(policy, event_keys)
        else:
            with connect_sqlite(self.store.path) as conn:
                rows = conn.execute(f'''SELECT c.event_key,c.payload FROM hl_news_candidates c
                    LEFT JOIN hl_news_dispatch d ON d.event_key=c.event_key
                    WHERE (d.event_key IS NULL OR d.status IN ('created','enqueue_failed')) {scope}
                    ORDER BY c.observed_ms,c.event_key LIMIT 500''', params).fetchall()
        for row in rows:
            if event_keys and row['event_key'] not in event_keys:
                continue
            if len(results) >= limit:
                break
            import json
            payload = row['payload']
            event = payload if isinstance(payload, dict) else json.loads(payload)
            filtered = without_ineligible_win_rate(event)
            if filtered is not event and not filtered['kinds']:
                self._record_win_rate_rejection(event)
                continue
            event = filtered
            if not production_allowed(event, policy):
                continue
            result = self._create_task(event)
            result['event_observed_ms'] = event.get('observed_ms')
            result['dispatch_delay_ms'] = max(0, int(datetime.now(UTC).timestamp() * 1000) - int(event.get('observed_ms', 0)))
            if result['status'] in ('duplicate', 'no_change_evidence', 'direction_disabled', 'address_blocked'):
                results.append(result)
                continue
            try:
                if getattr(self.store, "backend", "sqlite") == "postgres":
                    from packages.local_pipeline.postgres_queue import create_local_pipeline_queue
                    create_local_pipeline_queue().enqueue(job_type='write_flow', task_id=result['task_id'],
                                                          source=HYPERLIQUID_SOURCE, source_item_id=event['key'])
                else:
                    self.pipeline_client.submit_job(job_type='write_flow', task_id=result['task_id'],
                                                   source=HYPERLIQUID_SOURCE, source_item_id=event['key'])
                result['status'] = 'queued'
                self._set_status(event['key'], 'queued', None)
            except Exception as exc:
                result.update(status='enqueue_failed', error=str(exc))
                self._set_status(event['key'], 'enqueue_failed', str(exc))
            results.append(result)
        return results

    def _record_win_rate_rejection(self, event: dict[str, Any]) -> None:
        now = datetime.now(UTC)
        if getattr(self.store, 'backend', 'sqlite') == 'postgres':
            with self.store._connect() as conn:
                conn.execute("""INSERT INTO hl_news_dispatch(event_key,signature,status,error,created_at,updated_at)
                    VALUES(%s,%s,'direction_disabled','hyperliquid_win_rate_round_pnl',%s,%s)
                    ON CONFLICT(event_key) DO UPDATE SET status=excluded.status,error=excluded.error,updated_at=excluded.updated_at
                    WHERE hl_news_dispatch.status IN ('created','enqueue_failed')""",
                    (event['key'], fingerprint(event), now, now))
            return
        stamp = now.isoformat()
        with connect_sqlite(self.store.path) as conn:
            conn.execute("""INSERT INTO hl_news_dispatch(event_key,signature,status,error,created_at,updated_at)
                VALUES(?,?,'direction_disabled','hyperliquid_win_rate_round_pnl',?,?)
                ON CONFLICT(event_key) DO UPDATE SET status=excluded.status,error=excluded.error,updated_at=excluded.updated_at
                WHERE hl_news_dispatch.status IN ('created','enqueue_failed')""",
                (event['key'], fingerprint(event), stamp, stamp))

    def _set_status(self, key: str, status: str, error: str | None) -> None:
        if getattr(self.store, "backend", "sqlite") == "postgres":
            with self.store._connect() as conn:
                conn.execute("UPDATE hl_news_dispatch SET status=%s,error=%s,updated_at=%s WHERE event_key=%s",
                             (status, error, datetime.now(UTC), key))
            return
        with connect_sqlite(self.store.path) as conn:
            conn.execute('UPDATE hl_news_dispatch SET status=?,error=?,updated_at=? WHERE event_key=?',
                         (status, error, datetime.now(UTC).isoformat(), key))

    def _create_task(self, event: dict[str, Any]) -> dict[str, Any]:
        if getattr(self.store, "backend", "sqlite") == "postgres":
            return self._create_postgres_task(event)
        now = datetime.now(UTC).isoformat()
        signature = fingerprint(event)
        with connect_sqlite(self.store.path) as conn:
            separate_pipeline_database = self.pipeline_database_path != self.store.path.resolve()
            if separate_pipeline_database:
                conn.execute('ATTACH DATABASE ? AS odaily_main', (str(self.pipeline_database_path),))
            pipeline_prefix = 'odaily_main.' if separate_pipeline_database else ''
            conn.execute('BEGIN IMMEDIATE')
            if self.store.event_blocked(event, conn=conn):
                conn.execute('INSERT OR IGNORE INTO hl_news_dispatch VALUES(?,?,?,?,?,?,?)',
                             (event['key'], signature, None, 'address_blocked', None, now, now))
                return {'event_key': event['key'], 'task_id': None, 'status': 'address_blocked'}
            policy_row = conn.execute("SELECT payload FROM hl_news_metadata WHERE key='production_account_profit'").fetchone()
            import json
            if not production_allowed(event, json.loads(policy_row[0]) if policy_row else None):
                return {'event_key': event['key'], 'task_id': None, 'status': 'direction_disabled'}
            existing = conn.execute('SELECT * FROM hl_news_dispatch WHERE event_key=?', (event['key'],)).fetchone()
            if existing and news_eligibility(event)['eligible'] and existing['task_id'] is not None:
                task_exists = conn.execute(
                    f'SELECT 1 FROM {pipeline_prefix}tasks WHERE id=?', (existing['task_id'],)
                ).fetchone()
                if task_exists:
                    return {'event_key': event['key'], 'task_id': existing['task_id'], 'status': existing['status']}
            if not news_eligibility(event)['eligible']:
                if existing:
                    conn.execute('UPDATE hl_news_dispatch SET status=?,error=?,updated_at=? WHERE event_key=?',
                                 ('no_change_evidence', 'baseline_without_change', now, event['key']))
                    return {'event_key': event['key'], 'task_id': existing['task_id'], 'status': 'no_change_evidence'}
                conn.execute('INSERT INTO hl_news_dispatch VALUES(?,?,?,?,?,?,?)',
                             (event['key'], signature, None, 'no_change_evidence', 'baseline_without_change', now, now))
                return {'event_key': event['key'], 'task_id': None, 'status': 'no_change_evidence'}
            duplicate = conn.execute('SELECT task_id FROM hl_news_dispatch WHERE signature=? AND status!=? '
                                     'AND event_key!=? AND task_id IS NOT NULL',
                                     (signature, 'duplicate', event['key'])).fetchone()
            duplicate_task = (conn.execute(
                f'SELECT 1 FROM {pipeline_prefix}tasks WHERE id=?', (duplicate['task_id'],)
            ).fetchone() if duplicate else None)
            if duplicate and duplicate_task:
                conn.execute('INSERT INTO hl_news_dispatch VALUES(?,?,?,?,?,?,?)',
                             (event['key'], signature, duplicate['task_id'], 'duplicate', None, now, now))
                return {'event_key': event['key'], 'task_id': duplicate['task_id'], 'status': 'duplicate'}
            metadata = {'writer_template_key': prompt_key_for_event(event), 'force_backend_only': True,
                        'hyperliquid_event_key': event['key'], 'rule_kinds': event['kinds'],
                        'production_direction': event['evidence'].get('production_direction')}
            url = source_url(event)
            search_title, search_content = search_material(event)
            conn.execute(f'''INSERT OR IGNORE INTO {pipeline_prefix}tasks(source,source_item_id,source_url,title,content,
                published_at,raw_payload,metadata,status,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?, 'judged',?,?)''',
                (HYPERLIQUID_SOURCE, event['key'], url, search_title, search_content,
                 datetime.fromtimestamp(event['observed_ms']/1000, UTC).isoformat(), encode(event), encode(metadata), now, now))
            task_id = conn.execute(f'SELECT id FROM {pipeline_prefix}tasks WHERE source=? AND source_item_id=?',
                                   (HYPERLIQUID_SOURCE, event['key'])).fetchone()['id']
            conn.execute(f'INSERT OR IGNORE INTO {pipeline_prefix}x_task_pipeline(task_id,news_type) VALUES(?,?)',
                         (task_id, 'onchain'))
            conn.execute('''INSERT INTO hl_news_dispatch VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(event_key) DO UPDATE SET signature=excluded.signature,task_id=excluded.task_id,
                status=excluded.status,error=NULL,updated_at=excluded.updated_at''',
                         (event['key'], signature, task_id, 'created', None, now, now))
        return {'event_key': event['key'], 'task_id': task_id, 'status': 'created'}

    def _postgres_candidates(self, policy: dict[str, Any] | None, event_keys: list[str] | None):
        clauses = ["(d.event_key IS NULL OR d.status IN ('created','enqueue_failed'))"]
        params: list[Any] = []
        if event_keys:
            clauses.append("c.event_key = ANY(%s)")
            params.append(event_keys)
        if policy is not None:
            clauses.append("((c.observed_ms >= %s AND c.payload->'evidence'->>'production_direction' IN ('account_profit','historical_loss')) OR c.observed_ms >= %s)")
            params.extend((min(int(policy['started_ms']), int(policy.get('loss_started_ms', policy['started_ms']))),
                           int(policy.get('scenario_started_ms', policy['started_ms']))))
        with self.store._connect() as conn:
            return conn.execute(f"""SELECT c.event_key,c.payload FROM hl_news_candidates c
                LEFT JOIN hl_news_dispatch d ON d.event_key=c.event_key
                WHERE {' AND '.join(clauses)} ORDER BY c.observed_ms,c.event_key LIMIT 500""", params).fetchall()

    def _create_postgres_task(self, event: dict[str, Any]) -> dict[str, Any]:
        import json

        now = datetime.now(UTC)
        key = event['key']
        signature = fingerprint(event)
        if self.store.event_blocked(event):
            with self.store._connect() as conn:
                conn.execute("INSERT INTO hl_news_dispatch(event_key,signature,status,created_at,updated_at) VALUES(%s,%s,'address_blocked',%s,%s) ON CONFLICT(event_key) DO NOTHING", (key, signature, now, now))
            return {'event_key': key, 'task_id': None, 'status': 'address_blocked'}
        if not news_eligibility(event)['eligible']:
            with self.store._connect() as conn:
                conn.execute("INSERT INTO hl_news_dispatch(event_key,signature,status,error,created_at,updated_at) VALUES(%s,%s,'no_change_evidence','baseline_without_change',%s,%s) ON CONFLICT(event_key) DO UPDATE SET status='no_change_evidence',error='baseline_without_change',updated_at=excluded.updated_at", (key, signature, now, now))
            return {'event_key': key, 'task_id': None, 'status': 'no_change_evidence'}
        with self.store._connect() as conn:
            row = conn.execute("SELECT payload FROM hl_news_metadata WHERE key='production_account_profit'").fetchone()
            policy = row['payload'] if row else None
            if isinstance(policy, str):
                policy = json.loads(policy)
            if not production_allowed(event, policy):
                return {'event_key': key, 'task_id': None, 'status': 'direction_disabled'}
            existing = conn.execute("SELECT task_id,status FROM hl_news_dispatch WHERE event_key=%s FOR UPDATE", (key,)).fetchone()
            if existing and existing['task_id'] is not None:
                task = conn.execute("SELECT 1 FROM main.tasks WHERE id=%s", (existing['task_id'],)).fetchone()
                if task:
                    return {'event_key': key, 'task_id': int(existing['task_id']), 'status': existing['status']}
            duplicate = conn.execute("""SELECT d.task_id FROM hl_news_dispatch d JOIN main.tasks t ON t.id=d.task_id
                WHERE d.signature=%s AND d.status<>'duplicate' AND d.event_key<>%s ORDER BY d.created_at LIMIT 1""", (signature, key)).fetchone()
            if duplicate:
                conn.execute("INSERT INTO hl_news_dispatch(event_key,signature,task_id,status,created_at,updated_at) VALUES(%s,%s,%s,'duplicate',%s,%s) ON CONFLICT(event_key) DO UPDATE SET signature=excluded.signature,task_id=excluded.task_id,status='duplicate',error=NULL,updated_at=excluded.updated_at", (key, signature, duplicate['task_id'], now, now))
                return {'event_key': key, 'task_id': int(duplicate['task_id']), 'status': 'duplicate'}
            metadata = {'writer_template_key': prompt_key_for_event(event), 'force_backend_only': True,
                        'hyperliquid_event_key': key, 'rule_kinds': event['kinds'],
                        'production_direction': event['evidence'].get('production_direction')}
            url = source_url(event)
            title, content = search_material(event)
            task = conn.execute("""INSERT INTO main.tasks(source,source_item_id,source_url,title,content,published_at,raw_payload,metadata,status,created_at,updated_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,'judged',%s,%s)
                ON CONFLICT(source,source_item_id) DO UPDATE SET source_url=excluded.source_url
                RETURNING id""", (HYPERLIQUID_SOURCE, key, url, title, content,
                    datetime.fromtimestamp(event['observed_ms']/1000, UTC), encode(event), encode(metadata), now, now)).fetchone()
            task_id = int(task['id'])
            conn.execute("INSERT INTO main.x_task_pipeline(task_id,news_type) VALUES(%s,'onchain') ON CONFLICT(task_id) DO NOTHING", (task_id,))
            conn.execute("INSERT INTO hl_news_dispatch(event_key,signature,task_id,status,created_at,updated_at) VALUES(%s,%s,%s,'created',%s,%s) ON CONFLICT(event_key) DO UPDATE SET signature=excluded.signature,task_id=excluded.task_id,status='created',error=NULL,updated_at=excluded.updated_at", (key, signature, task_id, now, now))
        return {'event_key': key, 'task_id': task_id, 'status': 'created'}
