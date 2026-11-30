import { useEffect, useState, type FormEvent } from 'react';

import {
  getScheduledJin10Dashboard,
  updateScheduledJin10,
  type ScheduledJin10Dashboard,
  type ScheduledJin10Event,
} from './xCaptureStore';

const beijingTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
});

const stopReasons: Record<string, string> = {
  quiet: '无新进展',
  manual: '手动停止',
  fetch_error: '采集异常',
  review_error: '判断或查重异常',
};

const taskStatuses: Record<string, string> = {
  judged: '待查重',
  deduping: '查重中',
  written: '待定稿',
  formatting: '定稿中',
  publisher_pending: '待发布',
  publishing: '发布中',
  ready_review: '已挂后台',
  auto_published: '已直发',
  duplicate: '全站查重重复',
  expired: '快讯已过期',
  search_failed: '查重失败',
  format_failed: '定稿失败',
  publisher_failed: '发布失败',
};

function formatTime(value: string | null): string {
  return value ? beijingTime.format(new Date(value)) : '—';
}

function describeState(event: ScheduledJin10Event): string {
  if (event.stop_reason) return stopReasons[event.stop_reason] ?? event.stop_reason;
  if (event.poll_interval_seconds) return `每 ${event.poll_interval_seconds} 秒采集`;
  if (Date.parse(event.tracking_start_at) > Date.now()) return '待开始';
  return '等待本轮判断和查重';
}

export function ScheduledJin10Panel({ refreshToken }: { refreshToken: number }) {
  const [dashboard, setDashboard] = useState<ScheduledJin10Dashboard | null>(null);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let disposed = false;
    let loading = false;
    async function load() {
      if (loading) return;
      loading = true;
      try {
        const result = await getScheduledJin10Dashboard();
        if (!disposed) {
          setDashboard(result);
          setLoadError('');
        }
      } catch (error) {
        if (!disposed) setLoadError(error instanceof Error ? error.message : String(error));
      } finally {
        loading = false;
      }
    }
    void load();
    const timer = window.setInterval(() => {
      if (!document.hidden) void load();
    }, 5_000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [refresh, refreshToken]);

  async function mutate(mutation: Parameters<typeof updateScheduledJin10>[0]): Promise<boolean> {
    setBusy(true);
    setActionError('');
    try {
      await updateScheduledJin10(mutation);
      setRefresh((value) => value + 1);
      return true;
    } catch (error) {
      setActionError(error instanceof Error ? error.message : String(error));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const success = await mutate({
      action: 'create',
      topic: String(data.get('topic')).trim(),
      scheduled_at: `${data.get('scheduled_at')}:00+08:00`,
      allow_auto_publish: data.get('allow_auto_publish') === 'on',
    });
    if (success) form.reset();
  }

  const events = new Map(dashboard?.events.map((event) => [event.id, event.topic]));
  return (
    <div className="macroNewsflashLayout">
      <div className="section">
        <div className="sectionHeader"><h2>新增排程</h2></div>
        <form className="settingsForm" onSubmit={create}>
          <label>事件话题
            <input name="topic" required maxLength={300} placeholder="例如：黄仁勋出席美国参议院听证会" />
          </label>
          <label>计划开始时间（北京时间）
            <input name="scheduled_at" type="datetime-local" required />
          </label>
          <label className="inlineToggle">
            <input name="allow_auto_publish" type="checkbox" />
            <span>允许发布者判断是否直发</span>
          </label>
          <button className="primaryButton" type="submit" disabled={busy}>新增排程</button>
        </form>
        {actionError && <p role="alert">{actionError}</p>}
      </div>
      {loadError && <p role="alert">{loadError}</p>}
      <div className="section">
        <div className="sectionHeader"><h2>追踪排程</h2></div>
        {!dashboard && !loadError && <p>正在加载排程…</p>}
        {dashboard?.events.length === 0 && <p>暂无排程。</p>}
        {!!dashboard?.events.length && (
          <div className="scheduledJin10Table"><table>
            <thead><tr>
              <th>事件</th><th>计划开始</th><th>状态</th><th>最近查重通过</th>
              <th>预计停止／已停止</th><th>发布设置</th><th>操作</th>
            </tr></thead>
            <tbody>{dashboard.events.map((event) => (
              <tr key={event.id}>
                <td>{event.topic}</td>
                <td>{formatTime(event.scheduled_at)}</td>
                <td title={event.last_poll_error ?? undefined}>
                  {describeState(event)}
                  {event.last_poll_error && !event.stop_reason && ' · 最近采集失败'}
                  {event.last_poll_at && <small>上次请求 {formatTime(event.last_poll_at)}</small>}
                </td>
                <td>{formatTime(event.last_match_at)}</td>
                <td>{formatTime(event.finished_at ?? event.expected_stop_at)}</td>
                <td>{event.allow_auto_publish ? '发布者判断' : '挂后台'}</td>
                <td>
                  {Date.parse(event.tracking_start_at) <= Date.now() && (
                    <button type="button" className="secondaryButton compact" disabled={busy}
                      onClick={() => void mutate({ action: 'extend', event_id: event.id })}>
                      {event.stop_reason ? '继续 15 分钟' : '延长 15 分钟'}
                    </button>
                  )}
                  {!event.stop_reason && (
                    <button type="button" className="secondaryButton compact" disabled={busy}
                      onClick={() => void mutate({ action: 'stop', event_id: event.id })}>停止</button>
                  )}
                </td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </div>
      {!!dashboard?.matches.length && (
        <div className="section">
          <div className="sectionHeader"><h2>快讯处理记录</h2></div>
          <div className="scheduledJin10Table"><table>
            <thead><tr><th>事件</th><th>快讯</th><th>金十时间</th><th>结果</th></tr></thead>
            <tbody>{dashboard.matches.map((match) => (
              <tr key={`${match.event_id}-${match.source_item_id}`}>
                <td>{events.get(match.event_id)}</td>
                <td>{match.source_url && /^https?:\/\//i.test(match.source_url) ? (
                  <a href={match.source_url} target="_blank" rel="noreferrer">{match.title}</a>
                ) : match.title}</td>
                <td>{formatTime(match.source_at)}</td>
                <td title={match.error ?? match.reason ?? undefined}>
                  {match.status ? (taskStatuses[match.status] ?? match.status)
                    : match.decision === 'duplicate_source' ? '金十 ID 已存在' : '判断失败'}
                  {match.error && match.task_id && ' · 入队重试中'}
                </td>
              </tr>
            ))}</tbody>
          </table></div>
        </div>
      )}
    </div>
  );
}
