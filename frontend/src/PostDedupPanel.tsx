import { useEffect, useState } from 'react';
import { newsflashOperations } from './newsflashOperations';

type Article = { id: string; title: string; content: string; published_at: string };
type Comparison = {
  related_id: string;
  article: Article;
  comparison: { source_id: string; candidate_id: string; decision: string; source_point: string; candidate_point: string;
    overlap: string[]; new_facts: string[]; independent_value: string; reason: string;
    initial_review?: { decision: string; reason: string };
    identity_confirmation?: { confirmed: boolean; evidence_kind: string; source_quote?: string; candidate_quote?: string; decision: string; reason: string } };
};
type Alert = { id: number; decision: string; message: string; members: Article[]; created_at: string; superseded_by: number | null;
  withdrawn_at: string | null; withdrawal_reason: string | null;
  accuracy: string; handling: string; note: string; reviewed_by: string | null; reviewed_at: string | null;
  wechat_state: string; comparisons: Comparison[] };
type Job = { source_id: string; title: string; content: string; published_at: string; category: string; status: string; attempts: number;
  keywords: string[][] | null; candidate_ids: string[]; comparisons: Comparison[]; completed_at: string | null; last_error: string | null };

const labels: Record<string, string> = { duplicate: '高度重复', merge: '有实质新增', independent_progress: '独立报道', unrelated: '不同事件', uncertain: '依据不足', pending: '等待', running: '检查中', done: '已完成', failed: '失败', skipped: '已跳过' };
const wechatLabels: Record<string, string> = { pending: '等待在线助手', claimed: '已领取', sent: '已发送', failed: '发送失败', skipped: '已跳过' };
const stamp = (value: string) => new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false });
const articleUrl = (id: string) => `https://www.odaily.news/zh-CN/newsflash/${encodeURIComponent(id)}`;

function ComparisonDetails({ items }: { items: Comparison[] }) {
  return items.map(({ related_id, article, comparison }) => (
    <details key={related_id} style={{ margin: '8px 0' }}>
      <summary>{labels[comparison.decision] || comparison.decision} · {article.title}</summary>
      <p><a href={articleUrl(article.id)} target="_blank" rel="noreferrer">{article.title}</a> · {stamp(article.published_at)}</p>
      <p>稿件 {comparison.source_id} 的主要新闻点 — {comparison.source_point}</p>
      <p>稿件 {comparison.candidate_id} 的主要新闻点 — {comparison.candidate_point}</p>
      <p>重复事实 — {comparison.overlap.join('；') || '无'}</p>
      <p>新增事实 — {comparison.new_facts.join('；') || '无'}</p>
      <p>独立报道价值 — {comparison.independent_value}</p>
      <p>判定依据 — {comparison.reason}</p>
      {comparison.identity_confirmation && <details>
        <summary>同一新闻点复核 · {comparison.identity_confirmation.confirmed ? '确认' : '不成立'}</summary>
        {comparison.initial_review && <p>初判 {labels[comparison.initial_review.decision] || comparison.initial_review.decision} — {comparison.initial_review.reason}</p>}
        <p>源稿原文 — {comparison.identity_confirmation.source_quote || '无'}</p>
        <p>候选原文 — {comparison.identity_confirmation.candidate_quote || '无'}</p>
        <p>复核 {labels[comparison.decision] || comparison.decision} — {comparison.identity_confirmation.reason}</p>
      </details>}
      <details><summary>候选正文</summary><p style={{ whiteSpace: 'pre-wrap' }}>{article.content}</p></details>
    </details>
  ));
}

function AlertCard({ alert, onSaved, onError }: { alert: Alert; onSaved: () => void; onError: (message: string) => void }) {
  const [accuracy, setAccuracy] = useState(alert.accuracy);
  const [handling, setHandling] = useState(alert.handling);
  const [note, setNote] = useState(alert.note);
  const [saving, setSaving] = useState(false);
  async function save() {
    setSaving(true);
    try {
      await newsflashOperations('post_dedup_annotate', { id: alert.id, accuracy, handling, note });
      onSaved();
    } catch (error) {
      onError(String(error));
    } finally { setSaving(false); }
  }
  return <section className="post-dedup-card" style={{ border: '1px solid var(--border-color, #8884)', borderRadius: 8, padding: 14, marginBottom: 12 }}>
    <header><strong>{labels[alert.decision]} · {alert.message}</strong><p>{stamp(alert.created_at)} · 记录 #{alert.id} · 微信 {wechatLabels[alert.wechat_state] || alert.wechat_state}{alert.superseded_by ? ` · 已由 #${alert.superseded_by} 更新` : ''}</p></header>
    {alert.withdrawn_at && <p>提醒已撤回 · {alert.withdrawal_reason}</p>}
    <ul>{alert.members.map(member => <li key={member.id}><a href={articleUrl(member.id)} target="_blank" rel="noreferrer">{member.title}</a> · {stamp(member.published_at)}<details><summary>正文</summary><p style={{ whiteSpace: 'pre-wrap' }}>{member.content}</p></details></li>)}</ul>
    <ComparisonDetails items={alert.comparisons.filter(item => alert.members.some(member => member.id === item.related_id))} />
    <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
      <label>AI 判定 <select value={accuracy} onChange={e => setAccuracy(e.target.value)}><option value="unreviewed">未标注</option><option value="correct">准确</option><option value="incorrect">误判</option></select></label>
      <label>处理状态 <select value={handling} onChange={e => setHandling(e.target.value)}><option value="pending">待处理</option><option value="processed">已处理</option><option value="no_merge">无需合并</option></select></label>
      <label>备注 <input value={note} onChange={e => setNote(e.target.value)} maxLength={2000} /></label>
      <button type="button" disabled={saving} onClick={save}>{saving ? '保存中' : '保存标注'}</button>
    </div>
    {alert.reviewed_by && <small>{alert.reviewed_by} · {alert.reviewed_at && stamp(alert.reviewed_at)}</small>}
  </section>;
}

export default function PostDedupPanel({ refreshToken }: { refreshToken: number }) {
  const [mode, setMode] = useState<'alerts' | 'jobs'>('alerts');
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [items, setItems] = useState<Array<Alert | Job>>([]);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    newsflashOperations<{ items: Array<Alert | Job>; total: number }>('post_dedup_list', { mode, page })
      .then(result => { if (active) { setItems(result.items); setTotal(result.total); } })
      .catch(err => { if (active) setError(String(err)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [mode, page, refreshToken, reload]);
  return <div>
    <div style={{ display: 'flex', gap: 8, marginBottom: 16 }}>
      <button type="button" disabled={mode === 'alerts'} onClick={() => { setMode('alerts'); setPage(1); }}>重复提醒</button>
      <button type="button" disabled={mode === 'jobs'} onClick={() => { setMode('jobs'); setPage(1); }}>全部检查</button>
      <button type="button" onClick={() => setReload(n => n + 1)}>刷新</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {loading ? <p>加载中…</p> : !items.length ? <p>暂无后查重记录</p> : items.map(item => 'id' in item
      ? <AlertCard key={item.id} alert={item} onSaved={() => setReload(n => n + 1)} onError={setError} />
      : <details key={item.source_id} style={{ marginBottom: 12 }}>
        <summary>{labels[item.status]} · {item.title} · 候选 {item.candidate_ids.length} 条 · {stamp(item.published_at)}</summary>
        <p><a href={articleUrl(item.source_id)} target="_blank" rel="noreferrer">查看源快讯</a> · {item.category === 'manual' ? '人工' : 'AI常规'}</p>
        <details><summary>源快讯正文</summary><p style={{ whiteSpace: 'pre-wrap' }}>{item.content}</p></details>
        <p>关键词 — {item.keywords?.map(group => group.join(' + ')).join(' / ') || '等待生成'}</p>
        {item.last_error && <p role="alert">{item.last_error}</p>}
        <ComparisonDetails items={item.comparisons} />
      </details>)}
    <div style={{ display: 'flex', gap: 8 }}><button disabled={page <= 1} onClick={() => setPage(p => p - 1)}>上一页</button><span>{page} / {Math.max(1, Math.ceil(total / 30))} · 共 {total} 条</span><button disabled={page * 30 >= total} onClick={() => setPage(p => p + 1)}>下一页</button></div>
  </div>;
}
