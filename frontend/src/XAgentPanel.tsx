import { type FormEvent, useEffect, useRef, useState } from 'react';
import { ChartLine, Check, ChevronDown, ChevronLeft, ChevronRight, CircleAlert, ExternalLink, Eye, Flame, Plus, Power, RefreshCcw, Rocket, Search, Sparkles, TrendingUp, X } from 'lucide-react';
import { HotTopicPanel } from './HotTopicPanel';
import './investment-leads.css';
import { AutoNewsflashPanel } from './AutoNewsflashPanel';
import {
  addXAgentAccount,
  decideHotspotSource,
  decideXAgentAccountAudit,
  getXAgentDashboard,
  getXAgentInvestmentLeadsStatus,
  getXAgentMarketSentimentDetail,
  getXAgentMarketSentimentHistory,
  getXAgentInvestmentLeadDetail,
  getXAgentProjectPromotionDetail,
  listXAgentAccounts,
  listHotspotSources,
  listXAgentMarketSentiment,
  listXAgentProjectPromotion,
  listXAgentInvestmentLeads,
  retryXAgentInvestmentLeadJobs,
  retryXAgentFailedJobs,
  setXAgentInvestmentLeadPlaybookFeedback,
  triggerXAgentAccountAudit,
  updateXAgentSubscriptions,
  type HotspotSourceCandidate,
  type XAgentAccount,
  type XAgentAccountAudit,
  type XAgentAccountAuditSummary,
  type XAgentAccountModule,
  type XAgentAuditFilter,
  type XAgentDashboard,
  type XAgentMarketSentimentDetailItem,
  type XAgentMarketSentimentHistory,
  type XAgentMarketSentimentItem,
  type XAgentInvestmentLead,
  type XAgentInvestmentLeadDetail,
  type XAgentInvestmentLeadPlaybook,
  type XAgentInvestmentLeadsStatus,
  type XAgentOperationAdvice,
  type XAgentPage,
  type XAgentProjectPromotionDetailItem,
  type XAgentProjectPromotionItem,
  type XAgentReviewScope,
  type XAgentSubscriptionPatch,
} from './xCaptureStore';

type XAgentTab = 'hot_topic' | 'auto_newsflash' | 'accounts' | 'market_sentiment' | 'project_promotion' | 'investment_leads';
type SubscriptionField = keyof XAgentSubscriptionPatch;
type EnabledFilter = 'all' | 'enabled' | 'disabled';
type AccountAvailabilityFilter = 'all' | 'suspected_invalid';

const PAGE_SIZE = 50;
const INVESTMENT_PAGE_SIZE = 15;
const MARKET_WINDOW_OPTIONS = [
  { value: '1h', label: '1 小时' },
  { value: '24h', label: '24 小时' },
  { value: '7d', label: '7 天' },
];
const PROJECT_WINDOW_OPTIONS = [
  { value: '24h', label: '24 小时' },
  { value: '7d', label: '7 天' },
  { value: '30d', label: '30 天' },
];
const SENTIMENT_OPTIONS = ['极度狂热', '偏多/乐观', '中性/分歧', '偏空/谨慎', '极度恐慌'];
const MODULE_FIELD: Record<XAgentAccountModule, SubscriptionField> = {
  hot_topic: 'hotTopicEnabled',
  market_sentiment: 'marketSentimentEnabled',
  project_promotion: 'projectPromotionEnabled',
  investment_leads: 'investmentLeadsEnabled',
};
const DASHBOARD_SUBSCRIPTION_FIELD: Record<SubscriptionField, 'hotTopicEnabled' | 'marketSentimentEnabled' | 'projectPromotionEnabled' | 'investmentLeadsEnabled'> = {
  hotTopicEnabled: 'hotTopicEnabled',
  marketSentimentEnabled: 'marketSentimentEnabled',
  projectPromotionEnabled: 'projectPromotionEnabled',
  investmentLeadsEnabled: 'investmentLeadsEnabled',
};
const SUBSCRIPTION_FIELDS: SubscriptionField[] = [
  'hotTopicEnabled',
  'marketSentimentEnabled',
  'projectPromotionEnabled',
  'investmentLeadsEnabled',
];

const INVESTMENT_WINDOW_OPTIONS = [
  { value: '24h', label: '24 小时' },
  { value: '7d', label: '7 天' },
  { value: '30d', label: '30 天' },
] as const;

const AUDIT_MODULE_LABELS: Record<XAgentAccountModule, string> = {
  hot_topic: '热点',
  investment_leads: '线索',
  project_promotion: '按头',
  market_sentiment: '情绪',
};

const AUDIT_ACTIVITY_LABELS: Record<string, string> = {
  original: '原创',
  quote: '引用',
  reply: '回复',
  repost: '纯转发',
};

function summarizeAuditAction(audit: XAgentAccountAudit): { badge: string; detail: string; tone: string } {
  const disables = (Object.keys(AUDIT_MODULE_LABELS) as XAgentAccountModule[])
    .filter((module) => audit.moduleRecommendations?.[module] === 'disable')
    .map((module) => AUDIT_MODULE_LABELS[module]);
  const enables = (Object.keys(AUDIT_MODULE_LABELS) as XAgentAccountModule[])
    .filter((module) => audit.moduleRecommendations?.[module] === 'enable')
    .map((module) => AUDIT_MODULE_LABELS[module]);
  if (audit.recommendation === 'switch_modules') {
    const parts: string[] = [];
    if (disables.length) parts.push(`关${disables.join('·')}`);
    if (enables.length) parts.push(`开${enables.join('·')}`);
    return { badge: parts.join(' → ') || '建议调整模块', detail: parts.join('，'), tone: 'switch' };
  }
  if (audit.recommendation === 'disable_modules') {
    const label = disables.length ? `建议关闭 ${disables.join('·')}` : '建议关闭部分模块';
    return { badge: label, detail: disables.length ? `关闭${disables.join('、')}` : '关闭低效模块', tone: 'disable' };
  }
  if (audit.recommendation === 'keep') {
    return { badge: '建议保留', detail: '', tone: 'keep' };
  }
  if (audit.recommendation === 'insufficient_data') {
    return { badge: '样本不足', detail: '', tone: 'muted' };
  }
  return { badge: '体检失败', detail: '', tone: 'error' };
}

function formatTime(value: string | null | undefined): string {
  if (!value) return '-';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date);
}

function accountUrl(account: XAgentAccount): string {
  return account.profileUrl || `https://x.com/${account.screenName}`;
}

function subscriptionKey(screenName: string, field: SubscriptionField): string {
  return `${screenName}:${field}`;
}

function mergeSubscriptionResponse(
  current: XAgentAccount,
  updated: XAgentAccount,
  changedField: SubscriptionField,
): XAgentAccount {
  const merged = { ...current, ...updated };
  SUBSCRIPTION_FIELDS.forEach((field) => {
    if (field !== changedField) merged[field] = current[field];
  });
  return merged;
}

function pageCount(total: number, pageSize: number): number {
  return Math.max(1, Math.ceil(total / pageSize));
}

function pageNumber(offset: number, pageSize: number): number {
  return Math.floor(offset / pageSize) + 1;
}

function PageControls({
  offset,
  total,
  disabled,
  onChange,
  pageSize = PAGE_SIZE,
}: {
  offset: number;
  total: number;
  disabled: boolean;
  onChange: (offset: number) => void;
  pageSize?: number;
}) {
  const page = pageNumber(offset, pageSize);
  const pages = pageCount(total, pageSize);
  return (
    <div className="xAgentPager">
      <span>{total.toLocaleString()} 条 · 第 {page} / {pages} 页</span>
      <div>
        <button className="iconButton" type="button" title="上一页" aria-label="上一页" disabled={disabled || offset === 0} onClick={() => onChange(Math.max(0, offset - pageSize))}><ChevronLeft size={17} /></button>
        <button className="iconButton" type="button" title="下一页" aria-label="下一页" disabled={disabled || offset + pageSize >= total} onClick={() => onChange(offset + pageSize)}><ChevronRight size={17} /></button>
      </div>
    </div>
  );
}

function sentimentTone(score: number): 'positive' | 'neutral' | 'negative' {
  if (score > 12) return 'positive';
  if (score < -12) return 'negative';
  return 'neutral';
}

function scoreLabel(score: number): string {
  return `${score > 0 ? '+' : ''}${score}`;
}

function SentimentScore({ sentiment, score }: { sentiment: string; score: number }) {
  const clamped = Math.max(-100, Math.min(100, score));
  const left = clamped < 0 ? 50 + clamped / 2 : 50;
  const width = Math.abs(clamped) / 2;
  return (
    <div className={`xAgentSentimentScore ${sentimentTone(clamped)}`}>
      <div><span>{sentiment}</span><strong>{scoreLabel(clamped)}</strong></div>
      <div className="xAgentSentimentTrack" aria-label={`情绪分数 ${scoreLabel(clamped)}`}><i style={{ left: `${left}%`, width: `${width}%` }} /></div>
    </div>
  );
}

function MarketHistoryModal({
  instrument,
  history,
  loading,
  error,
  onClose,
}: {
  instrument: XAgentMarketSentimentItem;
  history: XAgentMarketSentimentHistory | null;
  loading: boolean;
  error: string;
  onClose: () => void;
}) {
  const snapshots = history?.items || [];
  const points = snapshots.map((item, index) => {
    const x = snapshots.length === 1 ? 320 : 30 + index * 580 / (snapshots.length - 1);
    const y = 20 + (100 - Math.max(-100, Math.min(100, item.score))) * 0.8;
    return `${x},${y}`;
  }).join(' ');
  return (
    <div className="xAgentModalBackdrop" role="presentation" onMouseDown={onClose}>
      <section className="xAgentHistoryModal" role="dialog" aria-modal="true" aria-label={`${instrument.instrumentName} 情绪变化`} onMouseDown={(event) => event.stopPropagation()}>
        <header><div><span>每 12 小时快照</span><h2>{history?.instrumentName || instrument.instrumentName}{(history?.ticker || instrument.ticker) && <small>{history?.ticker || instrument.ticker}</small>}</h2></div><button className="iconButton" type="button" title="关闭" aria-label="关闭" onClick={onClose}><X size={18} /></button></header>
        {loading && <div className="xAgentHistoryLoading">正在读取情绪快照…</div>}
        {error && <div className="notice error xAgentHistoryNotice"><CircleAlert size={16} /> {error}</div>}
        {!loading && !error && snapshots.length === 0 && <div className="xAgentHistoryLoading">首个快照将在有有效市场情绪的 12 小时周期结束后出现。</div>}
        {!loading && !error && snapshots.length > 0 && <>
          <div className="xAgentHistoryChart" aria-label="情绪分数变化曲线">
            <div className="xAgentHistoryAxis top">狂热 +100</div><div className="xAgentHistoryAxis middle">中性 0</div><div className="xAgentHistoryAxis bottom">恐慌 -100</div>
            <svg viewBox="0 0 640 200" role="img" aria-label={`${instrument.instrumentName} 的情绪曲线`} preserveAspectRatio="none">
              <line x1="30" x2="610" y1="100" y2="100" className="xAgentHistoryZero" />
              <polyline points={points} className="xAgentHistoryLine" />
              {snapshots.map((item, index) => {
                const x = snapshots.length === 1 ? 320 : 30 + index * 580 / (snapshots.length - 1);
                const y = 20 + (100 - Math.max(-100, Math.min(100, item.score))) * 0.8;
                return <circle key={item.snapshotAt} cx={x} cy={y} r="4" className={`xAgentHistoryPoint ${sentimentTone(item.score)}`}><title>{`${formatTime(item.snapshotAt)} ${scoreLabel(item.score)} · ${item.mentionCount} 人提及`}</title></circle>;
              })}
            </svg>
          </div>
          <div className="xAgentHistoryList">
            {snapshots.map((item) => <div key={item.snapshotAt}><time>{formatTime(item.snapshotAt)}</time><SentimentScore sentiment={item.sentiment} score={item.score} /><span>{item.mentionCount} 人提及</span></div>)}
          </div>
        </>}
      </section>
    </div>
  );
}

function AccountSubscriptionToggle({
  account,
  field,
  label,
  pending,
  onChange,
}: {
  account: XAgentAccount;
  field: SubscriptionField;
  label: string;
  pending: boolean;
  onChange: (account: XAgentAccount, field: SubscriptionField, nextValue: boolean) => void;
}) {
  return (
    <label className="xAgentSubscriptionToggle">
      <input
        type="checkbox"
        aria-label={`@${account.screenName} 的${label}订阅`}
        aria-busy={pending}
        checked={Boolean(account[field])}
        disabled={pending}
        onChange={(event) => onChange(account, field, event.target.checked)}
      />
      <span>{label}</span>
    </label>
  );
}

function MarketDetail({
  detail,
  loading,
  error,
  offset,
  onOffsetChange,
}: {
  detail: XAgentPage<XAgentMarketSentimentDetailItem> | null;
  loading: boolean;
  error: string;
  offset: number;
  onOffsetChange: (offset: number) => void;
}) {
  if (loading) return <div className="xAgentDetailLoading">正在读取原帖…</div>;
  if (error) return <div className="notice error xAgentDetailNotice"><CircleAlert size={16} /> {error}</div>;
  if (!detail?.items.length) return <div className="xAgentDetailLoading">当前窗口暂无原帖。</div>;
  return (
    <div className="xAgentPostList">
      {detail.items.map((item) => (
        <article className="xAgentPostItem" key={item.tweetId}>
          <div className="xAgentPostMeta"><strong>@{item.account}</strong><span>{item.sentiment}</span><time>{formatTime(item.postedAt)}</time>{item.sourceUrl && <a href={item.sourceUrl} target="_blank" rel="noreferrer" title="打开原帖" aria-label={`打开 ${item.account} 的原帖`}><ExternalLink size={15} /></a>}</div>
          <p>{item.sourceText}</p>
          {item.reason && <footer><span>{item.reason}</span></footer>}
        </article>
      ))}
      <PageControls offset={offset} total={detail.total} disabled={loading} onChange={onOffsetChange} />
    </div>
  );
}

function ProjectDetail({
  detail,
  loading,
  error,
  offset,
  onOffsetChange,
}: {
  detail: XAgentPage<XAgentProjectPromotionDetailItem> | null;
  loading: boolean;
  error: string;
  offset: number;
  onOffsetChange: (offset: number) => void;
}) {
  if (loading) return <div className="xAgentDetailLoading">正在读取原帖…</div>;
  if (error) return <div className="notice error xAgentDetailNotice"><CircleAlert size={16} /> {error}</div>;
  if (!detail?.items.length) return <div className="xAgentDetailLoading">当前窗口暂无原帖。</div>;
  return (
    <div className="xAgentPostList">
      {detail.items.map((item) => (
        <article className="xAgentPostItem" key={item.id}>
          <div className="xAgentPostMeta"><strong>@{item.account}</strong><time>{formatTime(item.lastMentionedAt)}</time>{item.sourceUrl && <a href={item.sourceUrl} target="_blank" rel="noreferrer" title="打开原帖" aria-label={`打开 ${item.account} 的原帖`}><ExternalLink size={15} /></a>}</div>
          <p>{item.sourceText}</p>
          {(item.directPromotions ?? []).length > 0 && <div className="xAgentSignalStack">{item.directPromotions?.map((promotion, index) => <div className="xAgentSignal" key={`direct-${index}`}><strong>直接推介 · {promotion.stance}</strong><span>{promotion.logic}</span></div>)}</div>}
          {(item.operationAdvices ?? []).length > 0 && <div className="xAgentSignalStack">{item.operationAdvices?.map((advice, index) => <OperationAdviceFields advice={advice} key={`operation-${index}`} />)}</div>}
          {(item.legacyLogic || item.logic) && <div className="xAgentLegacySignal"><strong>历史项目观察</strong><span>{item.legacyLogic || item.logic}</span></div>}
        </article>
      ))}
      <PageControls offset={offset} total={detail.total} disabled={loading} onChange={onOffsetChange} />
    </div>
  );
}

function OperationAdviceFields({ advice }: { advice: XAgentOperationAdvice }) {
  const fields: Array<[string, string]> = [
    ['操作', advice.action],
    ['路径', advice.route],
    ['获利来源', advice.profitSource],
    ['作者声称收益', advice.claimedReturn],
    ['费用', advice.fees],
    ['限制', advice.constraints],
    ['风险', advice.risks],
    ['有效时段', advice.validUntil],
  ];
  return <div className="xAgentSignal"><strong>操作建议</strong>{fields.filter(([, value]) => value).map(([label, value]) => <span key={label}><em>{label}</em>{value}</span>)}</div>;
}

function InvestmentSourceControls({
  leadId,
  accounts,
  hasPlaybook,
  playbookFeedback,
  onPlaybookFeedbackChanged,
  onChanged,
}: {
  leadId: string;
  accounts: string;
  hasPlaybook: boolean;
  playbookFeedback: string;
  onPlaybookFeedbackChanged: (nextFeedback: string, nextFeedbackAt: string | null) => void;
  onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [sources, setSources] = useState<XAgentAccount[]>([]);
  const [pending, setPending] = useState<string | null>(null);
  const [markingFeedback, setMarkingFeedback] = useState(false);
  const [error, setError] = useState('');
  const [feedback, setFeedback] = useState('');
  const [playbookFeedbackError, setPlaybookFeedbackError] = useState('');

  const isMarkedNotWorth = playbookFeedback === '没必要深度剧本';

  async function togglePlaybookFeedback() {
    if (markingFeedback) return;
    setMarkingFeedback(true);
    setPlaybookFeedbackError('');
    try {
      const nextValue: '' | '没必要深度剧本' = isMarkedNotWorth ? '' : '没必要深度剧本';
      const result = await setXAgentInvestmentLeadPlaybookFeedback(leadId, nextValue);
      onPlaybookFeedbackChanged(result.playbookFeedback, result.playbookFeedbackAt);
    } catch (cause) {
      setPlaybookFeedbackError(cause instanceof Error ? cause.message : '标记失败，请重试');
    } finally {
      setMarkingFeedback(false);
    }
  }

  async function showSources() {
    if (open) { setOpen(false); return; }
    setOpen(true);
    setLoading(true);
    setError('');
    setSources([]);
    try {
      const names = [...new Set(accounts.split(',').map((name) => name.trim().replace(/^@/, '').toLowerCase()).filter(Boolean))];
      const results = await Promise.all(names.map(async (name) => {
        const page = await listXAgentAccounts({ query: name, limit: 100 });
        const account = page.items.find((item) => item.screenName.toLowerCase() === name);
        if (!account) throw new Error(`未找到来源账号 @${name}`);
        return account;
      }));
      setSources(results);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '无法读取来源账号');
    } finally {
      setLoading(false);
    }
  }

  async function disableSource(account: XAgentAccount) {
    if (pending) return;
    setPending(account.screenName);
    setError('');
    setFeedback('');
    try {
      const result = await updateXAgentSubscriptions([account.screenName], { investmentLeadsEnabled: false });
      const updated = result.items.find((item) => item.screenName.toLowerCase() === account.screenName.toLowerCase());
      if (!updated || updated.investmentLeadsEnabled) throw new Error('关闭未成功，请重试');
      setSources((current) => current.map((item) => item.screenName === account.screenName ? updated : item));
      setFeedback(`已关闭 @${account.screenName} 的投资线索监控`);
      onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '关闭来源监控失败');
    } finally {
      setPending(null);
    }
  }

  return <div className="xAgentInvestmentDetail">
    <div className="investmentCardActionRow">
      {hasPlaybook && (
        <button
          className={`secondaryButton compact playbookFeedbackBtn${isMarkedNotWorth ? ' playbookFeedbackBtn--marked' : ''}`}
          type="button"
          disabled={markingFeedback}
          aria-pressed={isMarkedNotWorth}
          title={isMarkedNotWorth ? '已标记为“没必要深度剧本”，点击可取消标记' : '标记为“没必要深度剧本”，留作后续规则升级案例'}
          onClick={() => void togglePlaybookFeedback()}
        >
          {markingFeedback ? '保存中…' : isMarkedNotWorth ? '已标：没必要深度剧本' : '不值得深度剧本'}
        </button>
      )}
      <button className="secondaryButton compact" type="button" disabled={!accounts || pending !== null} aria-expanded={open} onClick={() => void showSources()}><Power size={14} /> 关闭来源监控</button>
    </div>
    {playbookFeedbackError && <p role="alert" className="playbookFeedbackError">{playbookFeedbackError}</p>}
    {open && <div>
      <p>选择要关闭投资线索监控的来源账号。历史线索保留，其他订阅继续。</p>
      {loading && <span role="status">正在读取来源账号…</span>}
      <div className="inlineActions">{sources.map((account) => <button className="secondaryButton compact" type="button" key={account.screenName} disabled={pending !== null || !account.investmentLeadsEnabled} onClick={() => void disableSource(account)}>
        @{account.screenName} · {pending === account.screenName ? '关闭中…' : account.investmentLeadsEnabled ? '关闭投资线索' : '已关闭'}
      </button>)}</div>
      {feedback && <p role="status">{feedback}</p>}
      {error && <p role="alert">{error}</p>}
    </div>}
  </div>;
}

const investmentLevel = (value?: string): string => ({ high: '强', medium: '中', low: '弱', unknown: '待判断' }[value || 'unknown'] || '待判断');

function playbookStageShort(stage: string): string {
  const map: Record<string, string> = {
    第一阶段: 'S1',
    第二阶段: 'S2',
    第三阶段: 'S3',
    第四阶段: 'S4',
    第五阶段: 'S5',
    第六阶段: 'S6',
    第七阶段: 'S7',
  };
  return map[stage] || stage;
}

function playbookDirectionTone(direction: string): string {
  if (direction === '做空') return 'short';
  if (direction === '做多') return 'long';
  if (direction === '反向套利') return 'reversal';
  return 'watch';
}

function playbookStatusTone(status: string): string {
  if (status === '部分发生') return 'partial';
  if (status === '等待开市') return 'market-open';
  if (status === '重点验证') return 'verify';
  if (status === '等待机会') return 'opportunity';
  if (status === '已发生') return 'done';
  return 'unconfirmed';
}

function playbookTradeNature(value?: string): string {
  if (!value) return '';
  return value.split(/[|/、，,]+/)[0]?.trim() || value;
}

function samePlaybookTarget(target: string, name?: string, ticker?: string): boolean {
  const values = [name, ticker].filter(Boolean).flatMap((value) => {
    const label = value!.trim().toLocaleLowerCase();
    const base = label.split('(', 1)[0].trim();
    const code = label.match(/(?:^|:|\()\s*([a-z0-9.\-]+)\)?$/)?.[1];
    return [label, base, code].filter(Boolean) as string[];
  });
  const label = target.trim().toLocaleLowerCase();
  const base = label.split('(', 1)[0].trim();
  const code = label.match(/(?:^|:|\()\s*([a-z0-9.\-]+)\)?$/)?.[1];
  return values.includes(label) || values.includes(base) || Boolean(code && values.includes(code));
}

function playbookTrigger(item: {
  playbook?: { event_title?: string; event_summary?: string } | null;
  sourceClaims?: XAgentInvestmentLeadDetail['sourceClaims'];
}): { title: string; summary: string } {
  const summary = item.playbook?.event_summary?.trim()
    || item.sourceClaims?.find((claim) => claim.kind === 'post' && claim.text?.trim())?.text.trim()
    || '';
  const title = item.playbook?.event_title?.trim();
  if (title) return { title, summary: summary === title ? '' : summary };
  return { title: summary.split(/[。！？；;\n]/, 1)[0].trim() || '', summary: '' };
}

function PlaybookDetailSection({ item, playbook }: { item: XAgentInvestmentLeadDetail; playbook: XAgentInvestmentLeadPlaybook }) {
  const triggerLabel = playbook.trigger_type === 'anomaly_behavior' ? '反常博弈' : '多阶段催化';
  const trigger = playbookTrigger(item);
  const primary = playbook.primary_bet;
  const stages = playbook.staged_playbook.filter((row) => {
    const samePrimary = primary?.target
      ? row.targets.every((target) => samePlaybookTarget(target, primary.target, primary.ticker))
      : false;
    const logic = row.logic.trim().toLocaleLowerCase();
    const repeatedLogic = [playbook.headline_call, primary?.asymmetry_pitch]
      .some((value) => Boolean(value?.trim()) && value!.trim().toLocaleLowerCase() === logic);
    return !(samePrimary && repeatedLogic);
  });
  const motive = playbook.hidden_motive;
  const cp = playbook.counterparty_simulation;
  const risk = playbook.risk_and_invalidation;
  const citations = playbook.research_citations || [];

  return (
    <div className="playbookDetail">
      {(item.subject || trigger.title || trigger.summary) && (
        <section className="playbookSection playbookSection--fact">
          <div className="playbookSectionHead">
            <h3>触发消息（原始事件事实）</h3>
            <span className={`playbookBadge playbookBadge--${playbook.trigger_type === 'anomaly_behavior' ? 'anomaly' : 'catalyst'}`}>深度剧本 · {triggerLabel}</span>
          </div>
          <p className="playbookDetailFact">
            <strong>{trigger.title || item.subject}</strong>
            {trigger.summary && <span>{trigger.summary}</span>}
          </p>
        </section>
      )}
      <section className="playbookSection">
        <div className="playbookSectionHead">
          <h3>逻辑与对手盘推演</h3>
          {risk?.trade_nature && <span className="playbookSubMeta">{playbookTradeNature(risk.trade_nature)}</span>}
        </div>
        <div className="playbookLogicGrid">
          {primary?.target && (
            <div className="playbookLogicBox playbookLogicBox--primary">
              <div className="playbookLogicLabel">
                <strong>主攻第一枪</strong>
                <span className={`playbookDir playbookDir--${playbookDirectionTone(primary.direction || '')}`}>{primary.direction || '关注'} {primary.target}{primary.ticker ? ` (${primary.ticker})` : ''}</span>
              </div>
              {primary.asymmetry_pitch && <p>{primary.asymmetry_pitch}</p>}
            </div>
          )}
          {(motive?.most_lethal_hypothesis || motive?.why_not_normal) && (
            <div className="playbookLogicBox">
              <div className="playbookLogicLabel"><strong>反常归因与隐藏动机脑洞</strong></div>
              {motive.most_lethal_hypothesis && <p>{motive.most_lethal_hypothesis}</p>}
              {motive.why_not_normal && <p className="playbookSubtext">反常依据：{motive.why_not_normal}</p>}
            </div>
          )}
          {(cp?.crowd_blindspot || cp?.market_maker_reaction || cp?.short_hunter_angle) && (
            <div className="playbookLogicBox">
              <div className="playbookLogicLabel"><strong>无新公告前的对手盘推演</strong></div>
              {cp.crowd_blindspot && <p><em>大众盲区：</em>{cp.crowd_blindspot}</p>}
              {cp.market_maker_reaction && <p><em>做市商/对手方抢跑：</em>{cp.market_maker_reaction}</p>}
              {cp.short_hunter_angle && <p><em>聪明资金狙击路径：</em>{cp.short_hunter_angle}</p>}
            </div>
          )}
        </div>
      </section>

      {stages.length > 0 && (
        <section className="playbookSection">
          <div className="playbookSectionHead">
            <h3>分阶段传导剧本</h3>
            <span className="playbookSubMeta">按定价速度与传导距离排序</span>
          </div>
          <div className="playbookTableWrap">
            <table className="playbookTable">
              <thead>
                <tr>
                  <th>阶段</th>
                  <th>方向与标的</th>
                  <th>当前状态</th>
                  <th>偏远传导逻辑</th>
                </tr>
              </thead>
              <tbody>
                {stages.map((row, index) => (
                  <tr key={`${row.stage}:${index}`}>
                    <td className="playbookTableStage">
                      <strong>{row.stage}</strong>
                      <span>{row.opportunity}</span>
                    </td>
                    <td className="playbookTableTargets">
                      <span className={`playbookDir playbookDir--${playbookDirectionTone(row.direction)}`}>{row.direction}</span>
                      <div className="playbookTargetList">
                        {row.targets.filter((target) => !samePlaybookTarget(target, primary?.target, primary?.ticker)).map((target) => <span className="playbookTargetChip" key={target}>{target}</span>)}
                        {row.targets.every((target) => samePlaybookTarget(target, primary?.target, primary?.ticker)) && <span className="playbookTargetChip">主标的确认</span>}
                      </div>
                    </td>
                    <td className="playbookTableStatus">
                      <span className={`playbookStatus playbookStatus--${playbookStatusTone(row.current_status)}`}>{row.current_status}</span>
                    </td>
                    <td className="playbookTableLogic">{row.logic}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {(risk || playbook.assumption_boundary || citations.length > 0) && (
        <section className="playbookSection">
          <div className="playbookSectionHead">
            <h3>试错纪律与事实边界</h3>
            {risk?.trade_nature && <span className="playbookSubMeta">{risk.trade_nature}</span>}
          </div>
          <div className="playbookRiskGrid">
            {risk && (
              <div className="playbookRiskBox">
                {risk.time_stop_loss && <p><strong>时间止损：</strong>{risk.time_stop_loss}</p>}
                {risk.thesis_stop_loss && <p><strong>逻辑止损：</strong>{risk.thesis_stop_loss}</p>}
                {(risk.confirming_signals || []).length > 0 && (
                  <div className="playbookSignals">
                    <strong>放大确认信号：</strong>
                    <ul>
                      {(risk.confirming_signals || []).map((signal, index) => <li key={index}>{signal}</li>)}
                    </ul>
                  </div>
                )}
              </div>
            )}
            <div className="playbookBoundaryBox">
              {playbook.assumption_boundary && <p><strong>事实与脑洞边界：</strong>{playbook.assumption_boundary}</p>}
              {citations.length > 0 && (
                <div className="playbookCitations">
                  <strong>事前公开检索出处（{citations.length}）：</strong>
                  <ul>
                    {citations.map((item) => (
                      <li key={item.url}>
                        <a href={item.url} target="_blank" rel="noreferrer">
                          {item.title || item.url} <ExternalLink size={12} />
                        </a>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </div>
        </section>
      )}
    </div>
  );
}

function InvestmentLeadDetail({
  detail,
  loading,
  error,
}: {
  detail: XAgentInvestmentLeadDetail | null;
  loading: boolean;
  error: string;
}) {
  if (loading) return <div className="xAgentDetailLoading">正在读取线索来源…</div>;
  if (error) return <div className="notice error xAgentDetailNotice"><CircleAlert size={16} /> {error}</div>;
  if (!detail) return <div className="xAgentDetailLoading">线索详情暂不可用。</div>;
  const playbook = detail.playbook?.mode === 'deep_playbook' ? detail.playbook : null;
  return (
    <div className="xAgentInvestmentDetail">
      {playbook && <PlaybookDetailSection item={detail} playbook={playbook} />}
      {!playbook && detail.conditions && <p><strong>条件：</strong>{detail.conditions}</p>}
      {!playbook && detail.assets.map((asset) => asset.assessment && <section className="investmentAssessment" key={`${asset.name}:${asset.ticker}`}><h3>{asset.name} 的预期判断</h3>
        <p>预期影响：{investmentLevel(asset.assessment.impact)} · 判断把握：{investmentLevel(asset.assessment.confidence)}</p>
        {asset.assessment.expectation_change && <p><strong>可能改变的预期：</strong>{asset.assessment.expectation_change}</p>}
        {asset.assessment.market_acceptance && <p><strong>市场为何可能接受或忽略：</strong>{asset.assessment.market_acceptance}</p>}
        {asset.assessment.key_uncertainty && <p><strong>关键未知：</strong>{asset.assessment.key_uncertainty}</p>}
        {asset.assessment.reconsider_if && <p><strong>重新判断的条件：</strong>{asset.assessment.reconsider_if}</p>}
      </section>)}
      {detail.sourceClaims.length > 0 && <section><h3>原文与推导</h3>{detail.sourceClaims.map((claim, index) => (
        <p key={`${claim.material_id}:${index}`}><span className={claim.kind === 'post' ? 'xAgentClaimSource' : 'xAgentClaimInference'}>{claim.kind === 'post' ? '原帖' : '推导'}</span>{claim.text}</p>
      ))}</section>}
      {detail.identitySearches.length > 0 && <section><h3>标的身份浅搜索</h3>{detail.identitySearches.map((search) => <article className="xAgentInvestmentSource" key={search.assetName}>
        <div className="xAgentPostMeta"><strong>{search.assetName}</strong><span>{search.status === 'pending' ? '待查询' : search.status === 'processing' ? '查询中' : search.status === 'succeeded' ? '找到代码' : search.status === 'unresolved' ? '仍待定位' : search.status === 'budget_paused' ? '预算暂停' : search.status === 'failed' ? '查询失败' : search.status === 'expired' ? '已过期' : '已跳过'}</span><time>{formatTime(search.updatedAt)}</time></div>
        {search.identity.summary && <p>{search.identity.summary}</p>}
        {search.identity.ticker && <small>搜索结果：{search.identity.name || search.assetName} ({search.identity.ticker}){search.identity.market ? ` · ${search.identity.market}` : ''}</small>}
        {search.error && <small className="xAgentSearchError">{search.error}</small>}
        {search.summaries.map((summary) => <blockquote key={summary.url}><p>{summary.text || summary.url}</p><a href={summary.url} target="_blank" rel="noreferrer">查看搜索来源 <ExternalLink size={13} /></a></blockquote>)}
      </article>)}</section>}
      <section><h3>来源材料</h3>
        {detail.sources.map((source) => <article className="xAgentInvestmentSource" key={`${source.materialId}:${source.role}`}>
          <div className="xAgentPostMeta"><strong>{source.author ? `@${source.author}` : source.authorName || '未知作者'}</strong><span>{source.relation === 'repost' ? '转发材料' : source.relation === 'quote' ? '引用帖' : source.relation === 'reply' ? '回复帖' : '原帖'}</span><time>{formatTime(source.postedAt)}</time>{source.url && <a href={source.url} target="_blank" rel="noreferrer" title="打开原帖" aria-label="打开原帖"><ExternalLink size={15} /></a>}</div>
          {source.account && <small>由目录账号 @{source.account} 收集</small>}
          <p>{source.text || '原帖正文不可用'}</p>
          {source.activityTimeComplete === false && source.relation === 'repost' && <small>转发发生时间不可用；按原帖时间展示。</small>}
          {source.relatedMaterials.map((related) => <blockquote key={related.material_id}><small>{related.role === 'quoted_post' ? '引用原文' : related.role === 'reply_parent' ? '回复上下文' : '关联材料'} · @{related.author_screen_name || 'unknown'}</small><p>{related.text}</p>{related.url && <a href={related.url} target="_blank" rel="noreferrer">打开关联原帖</a>}</blockquote>)}
          {source.supplementMaterials.map((supplement, index) => <blockquote key={`${supplement.url}:${index}`}><small>补充读取</small><p>{supplement.text}</p>{supplement.url && <a href={supplement.url} target="_blank" rel="noreferrer">打开原始链接</a>}</blockquote>)}
        </article>)}
      </section>
      {detail.revisions.length > 1 && <section><h3>实质修订</h3><ol>{detail.revisions.map((revision) => <li key={revision.revision}>v{revision.revision} · {formatTime(revision.createdAt)} · {revision.driverLogic}</li>)}</ol></section>}
    </div>
  );
}

function HotspotSourceReview({ onApproved }: { onApproved: () => void }) {
  const [open, setOpen] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [items, setItems] = useState<HotspotSourceCandidate[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function refresh() {
    setError('');
    setBusy(true);
    try {
      const result = await listHotspotSources();
      setItems(result.items);
      setLoaded(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '读取热点信源候选失败');
    } finally {
      setBusy(false);
    }
  }

  function toggleOpen() {
    setOpen((current) => {
      const next = !current;
      if (next && !loaded && !busy) {
        void refresh();
      }
      return next;
    });
  }

  async function decide(item: HotspotSourceCandidate, action: 'approve' | 'reject' | 'retry') {
    setBusy(true);
    setError('');
    try {
      await decideHotspotSource(item, action);
      setItems((current) => current.filter((candidate) => (
        candidate.request_id !== item.request_id || candidate.handle_lower !== item.handle_lower
      )));
      if (action === 'approve') onApproved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '处理候选失败');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="xAgentHotspotReview" aria-label="热点信源待审核">
      <div className="xAgentHotspotHeader">
        <button
          type="button"
          className="xAgentHotspotToggle"
          aria-expanded={open}
          onClick={toggleOpen}
        >
          <ChevronDown size={16} className={open ? 'xAgentHotspotChevron open' : 'xAgentHotspotChevron'} />
          <Sparkles size={15} className="xAgentHotspotIcon" />
          <strong>热点信源待审核</strong>
          <span>大热话题自动发现候选，需人工批准后加入热点轮询</span>
          {loaded && (
            items.length > 0
              ? <span className="xAgentHotspotCount">{items.length} 条待处理</span>
              : <span className="xAgentHotspotCount muted">暂无候选</span>
          )}
        </button>
        {open && (
          <button
            type="button"
            className="secondaryButton compact"
            disabled={busy}
            onClick={() => void refresh()}
          >
            <RefreshCcw size={14} /> {busy ? '刷新中' : '刷新候选'}
          </button>
        )}
      </div>
      {open && (
        <div className="xAgentHotspotBody">
          {error ? (
            <div className="notice error"><CircleAlert size={16} /> {error}</div>
          ) : busy && !loaded ? (
            <div className="xAgentHotspotEmpty">正在加载候选账号…</div>
          ) : !items.length ? (
            <div className="xAgentHotspotEmpty">暂无待审核或待重试的候选账号</div>
          ) : (
            <div className="xAgentHotspotList">
              {items.map((item) => (
                <article className="xAgentHotspotCard" key={`${item.request_id}:${item.handle_lower}`}>
                  <div className="xAgentHotspotCardHead">
                    <div className="xAgentHotspotIdentity">
                      <a
                        className="xAgentHotspotHandle"
                        href={`https://x.com/${item.evidence_json.handle}`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        @{item.evidence_json.handle}
                      </a>
                      {item.state === 'review'
                        ? <span className="xAgentAuditBadge keep">待审核</span>
                        : <span className="xAgentAuditBadge error">待重新取样</span>}
                    </div>
                    <div className="xAgentHotspotActions">
                      {item.state === 'review' ? (
                        <>
                          <button
                            type="button"
                            className="xAgentAuditMiniBtn primary"
                            disabled={busy}
                            onClick={() => void decide(item, 'approve')}
                          >
                            <Check size={13} /> 批准加入热点轮询
                          </button>
                          <button
                            type="button"
                            className="xAgentAuditMiniBtn"
                            disabled={busy}
                            onClick={() => void decide(item, 'reject')}
                          >
                            <X size={13} /> 驳回
                          </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          className="xAgentAuditMiniBtn"
                          disabled={busy}
                          onClick={() => void decide(item, 'retry')}
                        >
                          <RefreshCcw size={13} /> 重新取样
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="xAgentHotspotMeta">
                    <span className="xAgentHotspotTopic" title={item.working_title}>来源话题：{item.working_title}</span>
                    <a
                      className="xAgentHotspotLink"
                      href={item.evidence_json.url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      早期传播原帖 <ExternalLink size={12} />
                    </a>
                    <span>{formatTime(item.evidence_json.posted_at)}</span>
                  </div>
                  {item.evidence_json.reason && (
                    <p className="xAgentHotspotEvidence">{item.evidence_json.reason}</p>
                  )}
                  {(item.profile_json?.reason || item.profile_json?.sample_count) && (
                    <div className={`xAgentHotspotProfile${item.state === 'retry' ? ' retry' : ''}`}>
                      {item.profile_json?.reason && <p>{item.profile_json.reason}</p>}
                      {item.profile_json?.sample_count ? (
                        <small>
                          样本 {item.profile_json.sample_count} 条 · {formatTime(item.profile_json.oldest_at)} 至 {formatTime(item.profile_json.newest_at)}
                        </small>
                      ) : null}
                    </div>
                  )}
                  {item.profile_json?.posts?.length ? (
                    <ul className="xAgentHotspotSamples">
                      {item.profile_json.posts.slice(0, 5).map((post) => (
                        <li key={post.url}>
                          <div className="xAgentAuditPostMeta">
                            <span>{formatTime(post.posted_at)}</span>
                            <a href={post.url} target="_blank" rel="noreferrer">查看原帖 <ExternalLink size={12} /></a>
                          </div>
                          <p>{post.text}</p>
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </article>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export function XAgentPanel({ refreshToken = 0 }: { refreshToken?: number }) {
  const initialTab = new URLSearchParams(window.location.search).get('x_agent_tab');
  const [tab, setTab] = useState<XAgentTab>(
    initialTab === 'hot_topic' || initialTab === 'auto_newsflash' || initialTab === 'accounts' || initialTab === 'market_sentiment' || initialTab === 'project_promotion' || initialTab === 'investment_leads'
      ? initialTab
      : 'hot_topic',
  );
  const [hotTopicRefreshToken, setHotTopicRefreshToken] = useState(0);
  const [autoNewsflashRefreshToken, setAutoNewsflashRefreshToken] = useState(0);
  const [dashboard, setDashboard] = useState<XAgentDashboard | null>(null);
  const [dashboardError, setDashboardError] = useState('');

  const [accounts, setAccounts] = useState<XAgentAccount[]>([]);
  const [accountsTotal, setAccountsTotal] = useState(0);
  const [accountRatioReviewCohortCount, setAccountRatioReviewCohortCount] = useState(0);
  const [accountsLoading, setAccountsLoading] = useState(false);
  const [accountsError, setAccountsError] = useState('');
  const [accountQuery, setAccountQuery] = useState('');
  const [accountModule, setAccountModule] = useState<'all' | XAgentAccountModule>('all');
  const [accountEnabled, setAccountEnabled] = useState<EnabledFilter>('all');
  const [accountAvailability, setAccountAvailability] = useState<AccountAvailabilityFilter>('all');
  const [accountHotTopicRatioReview, setAccountHotTopicRatioReview] = useState(false);
  const [accountReviewScope, setAccountReviewScope] = useState<XAgentReviewScope>('bottom_decile');
  const [accountAuditFilter, setAccountAuditFilter] = useState<XAgentAuditFilter>('all');
  const [accountAuditSummary, setAccountAuditSummary] = useState<XAgentAccountAuditSummary | null>(null);
  const [accountAuditExpanded, setAccountAuditExpanded] = useState<Set<string>>(() => new Set());
  const [accountAuditBusyKey, setAccountAuditBusyKey] = useState<string | null>(null);
  const [accountAuditNotice, setAccountAuditNotice] = useState('');
  const [accountOffset, setAccountOffset] = useState(0);
  const [accountReload, setAccountReload] = useState(0);
  const [batchSaving, setBatchSaving] = useState<SubscriptionField | null>(null);
  const [retryingFailed, setRetryingFailed] = useState(false);
  const [retryFeedback, setRetryFeedback] = useState('');
  const [retryFeedbackError, setRetryFeedbackError] = useState(false);
  const [newScreenName, setNewScreenName] = useState('');
  const [newDisplayName, setNewDisplayName] = useState('');
  const [addingAccount, setAddingAccount] = useState(false);

  const [marketItems, setMarketItems] = useState<XAgentMarketSentimentItem[]>([]);
  const [marketTotal, setMarketTotal] = useState(0);
  const [marketLoading, setMarketLoading] = useState(false);
  const [marketError, setMarketError] = useState('');
  const [marketWindow, setMarketWindow] = useState('7d');
  const [marketQuery, setMarketQuery] = useState('');
  const [marketSentiment, setMarketSentiment] = useState('all');
  const [marketOffset, setMarketOffset] = useState(0);
  const [marketReload, setMarketReload] = useState(0);
  const [marketSelectedKey, setMarketSelectedKey] = useState<string | null>(null);
  const [marketDetail, setMarketDetail] = useState<XAgentPage<XAgentMarketSentimentDetailItem> | null>(null);
  const [marketDetailLoading, setMarketDetailLoading] = useState(false);
  const [marketDetailError, setMarketDetailError] = useState('');
  const [marketDetailOffset, setMarketDetailOffset] = useState(0);
  const [marketHistoryInstrument, setMarketHistoryInstrument] = useState<XAgentMarketSentimentItem | null>(null);
  const [marketHistory, setMarketHistory] = useState<XAgentMarketSentimentHistory | null>(null);
  const [marketHistoryLoading, setMarketHistoryLoading] = useState(false);
  const [marketHistoryError, setMarketHistoryError] = useState('');

  const [projectItems, setProjectItems] = useState<XAgentProjectPromotionItem[]>([]);
  const [projectTotal, setProjectTotal] = useState(0);
  const [projectLoading, setProjectLoading] = useState(false);
  const [projectError, setProjectError] = useState('');
  const [projectWindow, setProjectWindow] = useState('7d');
  const [projectQuery, setProjectQuery] = useState('');
  const [projectOffset, setProjectOffset] = useState(0);
  const [projectReload, setProjectReload] = useState(0);
  const [projectSelectedKey, setProjectSelectedKey] = useState<string | null>(null);
  const [projectDetail, setProjectDetail] = useState<XAgentPage<XAgentProjectPromotionDetailItem> | null>(null);
  const [projectDetailLoading, setProjectDetailLoading] = useState(false);
  const [projectDetailError, setProjectDetailError] = useState('');
  const [projectDetailOffset, setProjectDetailOffset] = useState(0);

  const [investmentStatus, setInvestmentStatus] = useState<XAgentInvestmentLeadsStatus | null>(null);
  const [investmentItems, setInvestmentItems] = useState<XAgentInvestmentLead[]>([]);
  const [investmentTotal, setInvestmentTotal] = useState(0);
  const [investmentLoading, setInvestmentLoading] = useState(false);
  const [investmentError, setInvestmentError] = useState('');
  const [investmentWindow, setInvestmentWindow] = useState<'24h' | '7d' | '30d'>('7d');
  const [investmentQuery, setInvestmentQuery] = useState('');
  const [investmentAccount, setInvestmentAccount] = useState('');
  const [investmentImpact, setInvestmentImpact] = useState('');
  const [investmentMode, setInvestmentMode] = useState<'' | 'playbook' | 'standard'>('');
  const [investmentOffset, setInvestmentOffset] = useState(0);
  const [investmentReload, setInvestmentReload] = useState(0);
  const [investmentSelectedId, setInvestmentSelectedId] = useState<string | null>(null);
  const [investmentDetail, setInvestmentDetail] = useState<XAgentInvestmentLeadDetail | null>(null);
  const [investmentDetailLoading, setInvestmentDetailLoading] = useState(false);
  const [investmentDetailError, setInvestmentDetailError] = useState('');

  const [pendingSubscriptionKeys, setPendingSubscriptionKeys] = useState<Set<string>>(() => new Set());
  const pendingSubscriptionKeysRef = useRef(new Set<string>());
  const subscriptionVersions = useRef(new Map<string, number>());
  const dashboardRequestVersion = useRef(0);
  const accountRequestVersion = useRef(0);
  const accountRefreshTimer = useRef<number | null>(null);
  const lastExternalRefreshToken = useRef(refreshToken);
  const mounted = useRef(true);

  async function refreshDashboard() {
    const requestVersion = dashboardRequestVersion.current + 1;
    dashboardRequestVersion.current = requestVersion;
    try {
      const nextDashboard = await getXAgentDashboard();
      if (mounted.current && dashboardRequestVersion.current === requestVersion) {
        setDashboard(nextDashboard);
        setDashboardError('');
      }
    } catch (cause) {
      if (mounted.current && dashboardRequestVersion.current === requestVersion) {
        setDashboardError(cause instanceof Error ? cause.message : 'X Agent 状态暂不可用');
      }
    }
  }

  function invalidateAccountPage() {
    accountRequestVersion.current += 1;
    setAccountsLoading(false);
  }

  function refreshFilteredAccountPageSoon(field: SubscriptionField) {
    if (accountHotTopicRatioReview && field === 'hotTopicEnabled') {
      invalidateAccountPage();
      if (accountRefreshTimer.current !== null) window.clearTimeout(accountRefreshTimer.current);
      accountRefreshTimer.current = window.setTimeout(() => {
        accountRefreshTimer.current = null;
        if (mounted.current && pendingSubscriptionKeysRef.current.size === 0) {
          setAccountReload((value) => value + 1);
        }
      }, 120);
      return;
    }
    if (accountEnabled === 'all' || accountModule === 'all' || MODULE_FIELD[accountModule] !== field) return;
    invalidateAccountPage();
    if (!mounted.current) return;
    if (accountRefreshTimer.current !== null) window.clearTimeout(accountRefreshTimer.current);
    accountRefreshTimer.current = window.setTimeout(() => {
      accountRefreshTimer.current = null;
      if (mounted.current && pendingSubscriptionKeysRef.current.size === 0) {
        setAccountReload((value) => value + 1);
      }
    }, 120);
  }

  function updateDashboardSubscriptionCount(field: SubscriptionField, delta: number) {
    if (delta === 0) return;
    dashboardRequestVersion.current += 1;
    const dashboardField = DASHBOARD_SUBSCRIPTION_FIELD[field];
    setDashboard((current) => {
      if (!current) return current;
      return {
        ...current,
        accounts: {
          ...current.accounts,
          [dashboardField]: Math.max(0, current.accounts[dashboardField] + delta),
        },
      };
    });
  }

  useEffect(() => {
    void refreshDashboard();
  }, []);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (accountRefreshTimer.current !== null) window.clearTimeout(accountRefreshTimer.current);
    };
  }, []);

  useEffect(() => {
    if (lastExternalRefreshToken.current === refreshToken) return;
    lastExternalRefreshToken.current = refreshToken;
    refreshActiveTab();
  }, [refreshToken]);

  useEffect(() => {
    if (tab !== 'accounts') return;
    let active = true;
    const requestVersion = accountRequestVersion.current + 1;
    accountRequestVersion.current = requestVersion;
    const timer = window.setTimeout(() => {
      if (!active || accountRequestVersion.current !== requestVersion) return;
      setAccountsLoading(true);
      void listXAgentAccounts({
        query: accountQuery.trim(),
        module: accountModule === 'all' ? undefined : accountModule,
        enabled: accountEnabled === 'all' ? undefined : accountEnabled === 'enabled',
        availability: accountAvailability,
        hotTopicRatioReview: accountHotTopicRatioReview,
        reviewScope: accountHotTopicRatioReview ? accountReviewScope : undefined,
        auditFilter: accountHotTopicRatioReview ? accountAuditFilter : 'all',
        offset: accountOffset,
        limit: PAGE_SIZE,
      }).then((page) => {
        if (!active || accountRequestVersion.current !== requestVersion) return;
        if (accountOffset > 0 && accountOffset >= page.total) {
          setAccountOffset(page.total > 0 ? Math.floor((page.total - 1) / PAGE_SIZE) * PAGE_SIZE : 0);
          return;
        }
        setAccounts(page.items);
        setAccountsTotal(page.total);
        setAccountRatioReviewCohortCount(page.hotTopicRatioReviewCohortCount ?? 0);
        if (page.auditSummary !== undefined) {
          setAccountAuditSummary(page.auditSummary ?? null);
        }
        setAccountsError('');
      }).catch((cause) => {
        if (active && accountRequestVersion.current === requestVersion) {
          setAccountsError(cause instanceof Error ? cause.message : '无法读取 X Agent 账号');
        }
      }).finally(() => {
        if (active && accountRequestVersion.current === requestVersion) setAccountsLoading(false);
      });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [tab, accountQuery, accountModule, accountEnabled, accountAvailability, accountHotTopicRatioReview, accountReviewScope, accountAuditFilter, accountOffset, accountReload]);

  useEffect(() => {
    const runStatus = accountAuditSummary?.latestRun?.status;
    if (tab !== 'accounts' || !accountHotTopicRatioReview || (runStatus !== 'queued' && runStatus !== 'running')) {
      return;
    }
    const interval = window.setInterval(() => {
      if (mounted.current) setAccountReload((value) => value + 1);
    }, 5000);
    return () => window.clearInterval(interval);
  }, [tab, accountHotTopicRatioReview, accountAuditSummary?.latestRun?.status]);

  useEffect(() => {
    if (tab !== 'market_sentiment') return;
    let active = true;
    const timer = window.setTimeout(() => {
      setMarketLoading(true);
      void listXAgentMarketSentiment({
        window: marketWindow,
        query: marketQuery.trim(),
        sentiment: marketSentiment === 'all' ? undefined : marketSentiment,
        offset: marketOffset,
        limit: PAGE_SIZE,
      }).then((page) => {
        if (!active) return;
        setMarketItems(page.items);
        setMarketTotal(page.total);
        setMarketError('');
      }).catch((cause) => {
        if (active) setMarketError(cause instanceof Error ? cause.message : '无法读取市场情绪');
      }).finally(() => {
        if (active) setMarketLoading(false);
      });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [tab, marketWindow, marketQuery, marketSentiment, marketOffset, marketReload]);

  useEffect(() => {
    if (tab !== 'project_promotion') return;
    let active = true;
    const timer = window.setTimeout(() => {
      setProjectLoading(true);
      void listXAgentProjectPromotion({
        window: projectWindow,
        query: projectQuery.trim(),
        offset: projectOffset,
        limit: PAGE_SIZE,
      }).then((page) => {
        if (!active) return;
        setProjectItems(page.items);
        setProjectTotal(page.total);
        setProjectError('');
      }).catch((cause) => {
        if (active) setProjectError(cause instanceof Error ? cause.message : '无法读取按头操作');
      }).finally(() => {
        if (active) setProjectLoading(false);
      });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [tab, projectWindow, projectQuery, projectOffset, projectReload]);

  useEffect(() => {
    if (tab !== 'investment_leads') return;
    let active = true;
    const timer = window.setTimeout(() => {
      setInvestmentLoading(true);
      void Promise.all([
        listXAgentInvestmentLeads({
          window: investmentWindow,
          query: investmentQuery.trim(),
          account: investmentAccount.trim(),
          impact: investmentImpact,
          mode: investmentMode,
          offset: investmentOffset,
          limit: INVESTMENT_PAGE_SIZE,
        }),
        getXAgentInvestmentLeadsStatus(),
      ]).then(([page, status]) => {
        if (!active) return;
        setInvestmentItems(page.items);
        setInvestmentTotal(page.total);
        setInvestmentStatus(status);
        setInvestmentError('');
      }).catch((cause) => {
        if (active) setInvestmentError(cause instanceof Error ? cause.message : '无法读取投资线索');
      }).finally(() => {
        if (active) setInvestmentLoading(false);
      });
    }, 200);
    return () => { active = false; window.clearTimeout(timer); };
  }, [tab, investmentWindow, investmentQuery, investmentAccount, investmentImpact, investmentMode, investmentOffset, investmentReload]);

  useEffect(() => {
    if (tab !== 'investment_leads' || !investmentSelectedId) {
      setInvestmentDetail(null);
      return;
    }
    let active = true;
    setInvestmentDetailLoading(true);
    setInvestmentDetail(null);
    setInvestmentDetailError('');
    void getXAgentInvestmentLeadDetail(investmentSelectedId)
      .then((detail) => {
        if (!active) return;
        setInvestmentDetail(detail);
      })
      .catch((cause) => {
        if (active) setInvestmentDetailError(cause instanceof Error ? cause.message : '无法读取线索详情');
      })
      .finally(() => { if (active) setInvestmentDetailLoading(false); });
    return () => { active = false; };
  }, [tab, investmentSelectedId]);

  useEffect(() => {
    if (tab !== 'market_sentiment' || !marketSelectedKey) {
      setMarketDetail(null);
      return;
    }
    let active = true;
    setMarketDetailLoading(true);
    setMarketDetail(null);
    setMarketDetailError('');
    void getXAgentMarketSentimentDetail({ instrumentKey: marketSelectedKey, window: marketWindow, offset: marketDetailOffset, limit: PAGE_SIZE })
      .then((page) => {
        if (!active) return;
        setMarketDetail(page);
        setMarketDetailError('');
      })
      .catch((cause) => {
        if (active) setMarketDetailError(cause instanceof Error ? cause.message : '无法读取原帖');
      })
      .finally(() => { if (active) setMarketDetailLoading(false); });
    return () => { active = false; };
  }, [tab, marketSelectedKey, marketWindow, marketDetailOffset]);

  useEffect(() => {
    if (tab !== 'project_promotion' || !projectSelectedKey) {
      setProjectDetail(null);
      return;
    }
    let active = true;
    setProjectDetailLoading(true);
    setProjectDetail(null);
    setProjectDetailError('');
    void getXAgentProjectPromotionDetail({ identityKey: projectSelectedKey, window: projectWindow, offset: projectDetailOffset, limit: PAGE_SIZE })
      .then((page) => {
        if (!active) return;
        setProjectDetail(page);
        setProjectDetailError('');
      })
      .catch((cause) => {
        if (active) setProjectDetailError(cause instanceof Error ? cause.message : '无法读取原帖');
      })
      .finally(() => { if (active) setProjectDetailLoading(false); });
    return () => { active = false; };
  }, [tab, projectSelectedKey, projectWindow, projectDetailOffset]);

  useEffect(() => {
    if (!marketHistoryInstrument) {
      setMarketHistory(null);
      return;
    }
    let active = true;
    setMarketHistoryLoading(true);
    setMarketHistory(null);
    setMarketHistoryError('');
    void getXAgentMarketSentimentHistory({ instrumentKey: marketHistoryInstrument.instrumentKey })
      .then((result) => {
        if (!active) return;
        setMarketHistory(result);
      })
      .catch((cause) => {
        if (active) setMarketHistoryError(cause instanceof Error ? cause.message : '无法读取情绪快照');
      })
      .finally(() => { if (active) setMarketHistoryLoading(false); });
    return () => { active = false; };
  }, [marketHistoryInstrument]);

  function setSubscriptionPending(key: string, pending: boolean) {
    if (pending) pendingSubscriptionKeysRef.current.add(key);
    else pendingSubscriptionKeysRef.current.delete(key);
    setPendingSubscriptionKeys((current) => {
      const next = new Set(current);
      if (pending) next.add(key);
      else next.delete(key);
      return next;
    });
  }

  function saveSubscriptionChange(account: XAgentAccount, field: SubscriptionField, nextValue: boolean) {
    if (batchSaving !== null) return;
    const key = subscriptionKey(account.screenName, field);
    const previousValue = Boolean(account[field]);
    const nextVersion = (subscriptionVersions.current.get(key) || 0) + 1;
    subscriptionVersions.current.set(key, nextVersion);
    invalidateAccountPage();
    setAccounts((current) => current.map((item) => item.screenName === account.screenName ? { ...item, [field]: nextValue } : item));
    setSubscriptionPending(key, true);
    const patch: XAgentSubscriptionPatch = { [field]: nextValue };
    void updateXAgentSubscriptions([account.screenName], patch).then((result) => {
      if (subscriptionVersions.current.get(key) !== nextVersion || !mounted.current) return;
      const updated = result.items.find((item) => item.screenName === account.screenName);
      if (updated) {
        setAccounts((current) => current.map((item) => item.screenName === account.screenName
          ? mergeSubscriptionResponse(item, updated, field)
          : item));
      }
      updateDashboardSubscriptionCount(field, previousValue === nextValue ? 0 : nextValue ? 1 : -1);
      setSubscriptionPending(key, false);
      refreshFilteredAccountPageSoon(field);
    }).catch((cause) => {
      if (subscriptionVersions.current.get(key) !== nextVersion || !mounted.current) return;
      setAccounts((current) => current.map((item) => item.screenName === account.screenName ? { ...item, [field]: previousValue } : item));
      setAccountsError(cause instanceof Error ? cause.message : '订阅开关保存失败');
      setSubscriptionPending(key, false);
      refreshFilteredAccountPageSoon(field);
    });
  }

  async function applyBatchSubscription(field: SubscriptionField, nextValue: boolean) {
    if (!accounts.length || batchSaving || pendingSubscriptionKeys.size > 0) return;
    const screenNames = accounts.map((account) => account.screenName);
    const previousValues = new Map(accounts.map((account) => [account.screenName, Boolean(account[field])]));
    const keys = screenNames.map((screenName) => subscriptionKey(screenName, field));
    invalidateAccountPage();
    keys.forEach((key) => {
      subscriptionVersions.current.set(key, (subscriptionVersions.current.get(key) || 0) + 1);
    });
    setAccounts((current) => current.map((account) => ({ ...account, [field]: nextValue })));
    setAccountsError('');
    setBatchSaving(field);
    try {
      const result = await updateXAgentSubscriptions(screenNames, { [field]: nextValue });
      if (!mounted.current) return;
      const updatedByName = new Map(result.items.map((item) => [item.screenName, item]));
      setAccounts((current) => current.map((account) => {
        const updated = updatedByName.get(account.screenName);
        return updated ? { ...account, ...updated } : account;
      }));
      const changedCount = screenNames.reduce((count, screenName) => count + (previousValues.get(screenName) === nextValue ? 0 : nextValue ? 1 : -1), 0);
      updateDashboardSubscriptionCount(field, changedCount);
      setAccountsError('');
      refreshFilteredAccountPageSoon(field);
    } catch (cause) {
      if (!mounted.current) return;
      setAccounts((current) => current.map((account) => previousValues.has(account.screenName)
        ? { ...account, [field]: previousValues.get(account.screenName) }
        : account));
      setAccountsError(cause instanceof Error ? cause.message : '当前页订阅开关保存失败');
      refreshFilteredAccountPageSoon(field);
    } finally {
      if (mounted.current) setBatchSaving(null);
    }
  }

  function toggleAuditSamples(screenName: string) {
    setAccountAuditExpanded((current) => {
      const next = new Set(current);
      if (next.has(screenName)) next.delete(screenName);
      else next.add(screenName);
      return next;
    });
  }

  async function runIncrementalAccountAudit(force = false) {
    if (accountAuditBusyKey !== null) return;
    setAccountAuditBusyKey('__run__');
    setAccountAuditNotice('');
    setAccountsError('');
    try {
      const result = await triggerXAgentAccountAudit(force);
      if (!mounted.current) return;
      setAccountAuditSummary(result.summary);
      setAccountAuditNotice(result.alreadyActive ? '已有体检任务正在执行中，将自动刷新进度。' : '已提交账号内容体检任务，后台将陆续更新建议。');
      setAccountReload((value) => value + 1);
    } catch (cause) {
      if (mounted.current) {
        setAccountsError(cause instanceof Error ? cause.message : '提交账号体检任务失败');
      }
    } finally {
      if (mounted.current) setAccountAuditBusyKey(null);
    }
  }

  async function decideAccountAudit(account: XAgentAccount, action: 'apply' | 'dismiss') {
    if (accountAuditBusyKey !== null || batchSaving !== null) return;
    setAccountAuditBusyKey(account.screenName);
    setAccountsError('');
    setAccountAuditNotice('');
    try {
      const result = await decideXAgentAccountAudit(account.screenName, action);
      if (!mounted.current) return;
      setAccounts((current) => current.map((item) => item.screenName === account.screenName ? result.item : item));
      setAccountAuditSummary(result.summary);
      if (action === 'apply') {
        SUBSCRIPTION_FIELDS.forEach((field) => {
          const prev = Boolean(account[field]);
          const next = Boolean(result.item[field]);
          if (prev !== next) updateDashboardSubscriptionCount(field, next ? 1 : -1);
        });
        setAccountAuditNotice(`已采纳对 @${account.screenName} 的模块调整建议。`);
        setAccountReload((value) => value + 1);
      } else {
        setAccountAuditNotice(`已忽略对 @${account.screenName} 的建议，保留当前配置。`);
        if (accountAuditFilter !== 'all') {
          setAccountReload((value) => value + 1);
        }
      }
    } catch (cause) {
      if (mounted.current) {
        setAccountsError(cause instanceof Error ? cause.message : '更新体检建议状态失败');
      }
    } finally {
      if (mounted.current) setAccountAuditBusyKey(null);
    }
  }

  async function retryFailedJobs() {
    if (retryingFailed) return;
    const module = tab === 'market_sentiment'
      ? 'market_sentiment'
      : tab === 'project_promotion'
        ? 'project_promotion'
        : '';
    setRetryingFailed(true);
    setRetryFeedback('');
    setRetryFeedbackError(false);
    try {
      if (tab === 'investment_leads') {
        const result = await retryXAgentInvestmentLeadJobs('', 100);
        if (!mounted.current) return;
        setRetryFeedback(result.requeued > 0
          ? `已将 ${result.requeued.toLocaleString()} 个投资线索任务重新加入队列。`
          : '当前范围内没有可重试的失败任务。');
        setInvestmentReload((value) => value + 1);
        void refreshDashboard();
        return;
      }
      const result = await retryXAgentFailedJobs(module, 100);
      if (!mounted.current) return;
      setRetryFeedback(result.requeued > 0
        ? `已将 ${result.requeued.toLocaleString()} 个失败任务重新加入队列。`
        : '当前范围内没有可重试的失败任务。');
      void refreshDashboard();
      if (tab === 'accounts') setAccountReload((value) => value + 1);
      if (tab === 'market_sentiment') setMarketReload((value) => value + 1);
      if (tab === 'project_promotion') setProjectReload((value) => value + 1);
    } catch (cause) {
      if (!mounted.current) return;
      setRetryFeedback(cause instanceof Error ? cause.message : '失败任务重新入队失败');
      setRetryFeedbackError(true);
    } finally {
      if (mounted.current) setRetryingFailed(false);
    }
  }

  async function addAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const screenName = newScreenName.trim();
    if (!screenName) return;
    setAddingAccount(true);
    try {
      await addXAgentAccount(screenName, newDisplayName.trim());
      if (!mounted.current) return;
      setNewScreenName('');
      setNewDisplayName('');
      setAccountOffset(0);
      setAccountReload((value) => value + 1);
      void refreshDashboard();
    } catch (cause) {
      if (mounted.current) setAccountsError(cause instanceof Error ? cause.message : '添加账号失败');
    } finally {
      if (mounted.current) setAddingAccount(false);
    }
  }

  function refreshActiveTab() {
    void refreshDashboard();
    if (tab === 'hot_topic') setHotTopicRefreshToken((value) => value + 1);
    if (tab === 'auto_newsflash') setAutoNewsflashRefreshToken((value) => value + 1);
    if (tab === 'accounts') setAccountReload((value) => value + 1);
    if (tab === 'market_sentiment') setMarketReload((value) => value + 1);
    if (tab === 'project_promotion') setProjectReload((value) => value + 1);
    if (tab === 'investment_leads') setInvestmentReload((value) => value + 1);
  }

  function selectTab(nextTab: XAgentTab) {
    setTab(nextTab);
  }

  function openSubscribedAccounts(module: Extract<XAgentAccountModule, 'market_sentiment' | 'project_promotion' | 'investment_leads'>) {
    setAccountQuery('');
    setAccountModule(module);
    setAccountEnabled('enabled');
    setAccountAvailability('all');
    setAccountOffset(0);
    setAccounts([]);
    setAccountsTotal(0);
    setTab('accounts');
  }

  function toggleMarketDetail(instrumentKey: string) {
    setMarketSelectedKey((current) => current === instrumentKey ? null : instrumentKey);
    setMarketDetailOffset(0);
  }

  function toggleProjectDetail(identityKey: string) {
    setProjectSelectedKey((current) => current === identityKey ? null : identityKey);
    setProjectDetailOffset(0);
  }

  const batchDisabled = accountsLoading || accounts.length === 0 || batchSaving !== null || pendingSubscriptionKeys.size > 0;
  const showsAnalysisControls = tab === 'accounts' || tab === 'market_sentiment' || tab === 'project_promotion' || tab === 'investment_leads';

  return (
    <section className="xAgentLayout">
      <div className="xAgentTabBar" role="tablist" aria-label="X Agent 模块">
        {([
          ['hot_topic', '热点话题'],
          ['auto_newsflash', '热点自动快讯'],
          ['accounts', '账号目录'],
          ['market_sentiment', '市场情绪'],
          ['project_promotion', '按头操作'],
          ['investment_leads', '投资线索'],
        ] as Array<[XAgentTab, string]>).map(([key, label]) => (
          <button key={key} className={tab === key ? 'active' : ''} type="button" role="tab" aria-selected={tab === key} onClick={() => selectTab(key)}>{label}</button>
        ))}
        <button className="iconButton xAgentRefresh" type="button" title="刷新当前模块" aria-label="刷新当前模块" onClick={refreshActiveTab}><RefreshCcw size={17} /></button>
      </div>

      {showsAnalysisControls && <div className="xAgentUtilityBar">
        <button className="secondaryButton compact" type="button" disabled={retryingFailed} onClick={() => void retryFailedJobs()}><RefreshCcw size={15} /> {retryingFailed ? '正在重试' : '重试失败任务'}</button>
        {retryFeedback && <span className={retryFeedbackError ? 'xAgentRetryFeedback error' : 'xAgentRetryFeedback'} role={retryFeedbackError ? 'alert' : 'status'}>{retryFeedback}</span>}
      </div>}

      {dashboardError && <div className="notice error"><CircleAlert size={17} /> {dashboardError}</div>}
      {dashboard && showsAnalysisControls && <div className="xAgentSummary">
        <Metric label="账号" value={dashboard.accounts.total} />
        <Metric label="热点话题" value={dashboard.accounts.hotTopicEnabled} />
        <Metric label="情绪订阅账号" value={dashboard.accounts.marketSentimentEnabled} onClick={() => openSubscribedAccounts('market_sentiment')} />
        <Metric label="按头操作订阅账号" value={dashboard.accounts.projectPromotionEnabled} onClick={() => openSubscribedAccounts('project_promotion')} />
        <Metric label="投资线索订阅账号" value={dashboard.accounts.investmentLeadsEnabled} onClick={() => openSubscribedAccounts('investment_leads')} />
        <Metric label="待处理" value={dashboard.jobs.pending} />
        <Metric label="失败" value={dashboard.jobs.failed + dashboard.accounts.errors} warning={dashboard.jobs.failed + dashboard.accounts.errors > 0} />
      </div>}

      {tab === 'hot_topic' && <HotTopicPanel key={hotTopicRefreshToken} hotTopicAccountCount={dashboard?.accounts.hotTopicEnabled} />}

      {tab === 'auto_newsflash' && <AutoNewsflashPanel key={autoNewsflashRefreshToken} />}

      {tab === 'accounts' && <>
        <HotspotSourceReview onApproved={() => setAccountReload((value) => value + 1)} />
        <section className="xAgentTableSection">
          <div className="sectionHeader">
          <div><h2>账号目录</h2><span>每次采集供已订阅模块共享使用</span></div>
          <span>{accountsLoading ? '加载中' : accountHotTopicRatioReview ? `${accountReviewScope === 'low_efficiency_pool' ? '低效推荐池' : '后 10%'} · ${accountsTotal.toLocaleString()} 个账号` : `${accountsTotal.toLocaleString()} 个账号`}</span>
        </div>
        <form className="xAgentAddAccount" onSubmit={addAccount}>
          <input value={newScreenName} onChange={(event) => setNewScreenName(event.target.value)} placeholder="@username 或 username" aria-label="X 用户名" />
          <input value={newDisplayName} onChange={(event) => setNewDisplayName(event.target.value)} placeholder="显示名，可选" aria-label="显示名" />
          <button className="primaryButton" type="submit" disabled={addingAccount || !newScreenName.trim()}><Plus size={17} /> 添加</button>
        </form>
        <div className="xAgentFilters">
          <label><Search size={16} /><input value={accountQuery} onChange={(event) => { setAccountQuery(event.target.value); setAccountOffset(0); }} placeholder="搜索账号" /></label>
          <button
            className={`secondaryButton compact xAgentRatioReviewButton${accountHotTopicRatioReview ? ' active' : ''}`}
            type="button"
            aria-pressed={accountHotTopicRatioReview}
            onClick={() => {
              setAccountHotTopicRatioReview((current) => !current);
              setAccountQuery('');
              setAccountOffset(0);
            }}
          ><Flame size={15} />{accountHotTopicRatioReview ? '退出后 10% 筛选' : '筛出命中率后 10%'}</button>
          {!accountHotTopicRatioReview && <>
            <div className="segmentedControl" aria-label="模块筛选">
              {([
                ['all', '全部'],
                ['hot_topic', '热点话题'],
                ['market_sentiment', '市场情绪'],
                ['project_promotion', '按头操作'],
                ['investment_leads', '投资线索'],
              ] as Array<['all' | XAgentAccountModule, string]>).map(([value, label]) => <button key={value} className={accountModule === value ? 'active' : ''} type="button" onClick={() => { setAccountModule(value); setAccountOffset(0); }}>{label}</button>)}
            </div>
            <div className="segmentedControl" aria-label="订阅状态筛选">
              {([
                ['all', '全部'],
                ['enabled', '已打开'],
                ['disabled', '未打开'],
              ] as Array<[EnabledFilter, string]>).map(([value, label]) => <button key={value} className={accountEnabled === value ? 'active' : ''} type="button" onClick={() => { setAccountEnabled(value); setAccountOffset(0); }}>{label}</button>)}
            </div>
            <div className="segmentedControl" aria-label="账号状态筛选">
              {([
                ['all', '全部账号'],
                ['suspected_invalid', '疑似无效'],
              ] as Array<[AccountAvailabilityFilter, string]>).map(([value, label]) => <button key={value} className={accountAvailability === value ? 'active' : ''} type="button" onClick={() => { setAccountAvailability(value); setAccountOffset(0); }}>{label}</button>)}
            </div>
          </>}
        </div>
        {accountHotTopicRatioReview && <div className="xAgentAuditBar">
          <div className="segmentedControl" aria-label="低效筛选范围">
            <button
              type="button"
              className={accountReviewScope === 'bottom_decile' ? 'active' : ''}
              onClick={() => { setAccountReviewScope('bottom_decile'); setAccountOffset(0); }}
            >命中率后 10%</button>
            <button
              type="button"
              className={accountReviewScope === 'low_efficiency_pool' ? 'active' : ''}
              onClick={() => { setAccountReviewScope('low_efficiency_pool'); setAccountOffset(0); }}
            >低效推荐池（{(accountAuditSummary?.eligibleCount ?? 0).toLocaleString()}）</button>
          </div>
          <div className="segmentedControl" aria-label="AI 推荐筛选">
            {([
              ['all', '全部'],
              ['actionable', `待处理 (${(accountAuditSummary?.actionableCount ?? 0).toLocaleString()})`],
              ['disable_modules', `建议关闭 (${(accountAuditSummary?.disableCount ?? 0).toLocaleString()})`],
              ['switch_modules', `建议转模块 (${(accountAuditSummary?.switchCount ?? 0).toLocaleString()})`],
              ['keep', `保留 (${(accountAuditSummary?.keepCount ?? 0).toLocaleString()})`],
              ['insufficient_data', `样本不足 (${(accountAuditSummary?.insufficientCount ?? 0).toLocaleString()})`],
              ['dismissed', `已忽略 (${(accountAuditSummary?.dismissedCount ?? 0).toLocaleString()})`],
              ['unaudited', '待体检'],
            ] as Array<[XAgentAuditFilter, string]>).map(([value, label]) => (
              <button
                key={value}
                type="button"
                className={accountAuditFilter === value ? 'active' : ''}
                onClick={() => { setAccountAuditFilter(value); setAccountOffset(0); }}
              >{label}</button>
            ))}
          </div>
          <button
            type="button"
            className="secondaryButton compact"
            disabled={accountAuditBusyKey !== null || accountAuditSummary?.latestRun?.status === 'queued' || accountAuditSummary?.latestRun?.status === 'running'}
            onClick={() => void runIncrementalAccountAudit(false)}
          >
            <Sparkles size={15} />
            {accountAuditSummary?.latestRun?.status === 'queued' || accountAuditSummary?.latestRun?.status === 'running'
              ? `体检中 ${accountAuditSummary.latestRun.processedCount}/${accountAuditSummary.latestRun.candidateCount || '?'}`
              : '立即增量体检'}
          </button>
        </div>}
        {accountHotTopicRatioReview && <div className="xAgentRatioReviewNote">
          <div>
            已订阅热点且累计收录至少 {accountAuditSummary?.minContentCount ?? 10} 条发言的账号共有 {accountRatioReviewCohortCount.toLocaleString()} 个。推荐池每 7 天检查接近 16 个热点或 6% 包含率门槛的账号，以及因市场情绪订阅保留的双低账号。推荐由人工采纳。
          </div>
          {accountAuditSummary && <div className="xAgentAuditMetaRow">
            <span>已体检 {accountAuditSummary.auditedCount.toLocaleString()} / {accountAuditSummary.eligibleCount.toLocaleString()} 个低效候选</span>
            <span>·</span>
            <span>待处理 {accountAuditSummary.actionableCount.toLocaleString()}（关闭 {accountAuditSummary.disableCount.toLocaleString()} / 转模块 {accountAuditSummary.switchCount.toLocaleString()}）</span>
            <span>·</span>
            <span>最近体检：{formatTime(accountAuditSummary.latestRun?.completedAt || accountAuditSummary.latestRun?.startedAt)}</span>
            {accountAuditSummary.nextScheduledAt && <><span>·</span><span>下次定时：{formatTime(accountAuditSummary.nextScheduledAt)}</span></>}
          </div>}
        </div>}
        {accountAuditNotice && <div className="notice xAgentInlineNotice">{accountAuditNotice}</div>}
        {!accountHotTopicRatioReview && <div className="xAgentBatchActions">
          <span>当前页 {accounts.length.toLocaleString()} 个账号</span>
          <button className="secondaryButton compact" type="button" disabled={batchDisabled} onClick={() => void applyBatchSubscription('hotTopicEnabled', true)}><Flame size={15} /> 开启热点</button>
          <button className="secondaryButton compact" type="button" disabled={batchDisabled} onClick={() => void applyBatchSubscription('marketSentimentEnabled', true)}><TrendingUp size={15} /> 开启情绪</button>
          <button className="secondaryButton compact" type="button" disabled={batchDisabled} onClick={() => void applyBatchSubscription('projectPromotionEnabled', true)}><Rocket size={15} /> 开启按头操作</button>
          <button className="secondaryButton compact" type="button" disabled={batchDisabled} onClick={() => void applyBatchSubscription('investmentLeadsEnabled', true)}><ChartLine size={15} /> 开启投资线索</button>
          {accountModule !== 'all' && <button className="secondaryButton compact danger" type="button" disabled={batchDisabled} onClick={() => void applyBatchSubscription(MODULE_FIELD[accountModule], false)}><Power size={15} /> 关闭本页{accountModule === 'hot_topic' ? '热点' : accountModule === 'market_sentiment' ? '情绪' : accountModule === 'project_promotion' ? '按头操作' : '投资线索'}订阅</button>}
        </div>}
        {accountsError && <div className="notice error xAgentInlineNotice"><CircleAlert size={17} /> {accountsError}</div>}
        <div className="xAgentTableWrap" role="table">
          <div className={`xAgentAccountHead${accountHotTopicRatioReview ? ' xAgentAccountRatioReview' : ''}`} role="row"><span>账号</span><span title="累计去重收录的发言条数，不随短期原帖清理减少">收录发言</span><span title="包含该账号的不同永久热点话题数">热点包含数</span>{accountHotTopicRatioReview && <span title="热点包含数除以收录发言数，及已产出投资线索数">命中率 / 线索</span>}{accountHotTopicRatioReview && <span>AI 体检建议</span>}<span>热点话题</span><span>市场情绪</span><span>按头操作</span><span>投资线索</span><span>最近采集</span><span>最近分析</span></div>
          {!accountsLoading && accounts.length === 0 && <div className="emptyState">没有匹配的账号。</div>}
          {accounts.map((account) => {
            const accountError = account.lastAnalysisError || (account.suspectedInvalid ? null : account.lastError);
            const hotTopicRatio = account.cumulativeContentCount > 0
              ? `${(account.cumulativeHotTopicCount / account.cumulativeContentCount * 100).toFixed(2)}%`
              : '-';
            const audit = account.audit;
            const auditSummaryText = audit ? summarizeAuditAction(audit) : null;
            const isExpanded = accountAuditExpanded.has(account.screenName);
            const isActionable = Boolean(
              audit
              && (audit.recommendation === 'disable_modules' || audit.recommendation === 'switch_modules')
              && audit.humanDecision === 'pending',
            );
            return <div className="xAgentAccountGroup" key={account.screenName}>
              <div className={`xAgentAccountRow${accountHotTopicRatioReview ? ' xAgentAccountRatioReview' : ''}`} role="row">
                <div className="xAgentAccountIdentity">
                  <a href={accountUrl(account)} target="_blank" rel="noreferrer">@{account.screenName}</a>
                  {account.displayName && <span>{account.displayName}</span>}
                  {!accountHotTopicRatioReview && audit && auditSummaryText && (audit.recommendation === 'disable_modules' || audit.recommendation === 'switch_modules') && audit.humanDecision === 'pending' && (
                    <small className={`xAgentAuditInlineTag ${auditSummaryText.tone}`}>{auditSummaryText.badge}{audit.styleLabel ? ` · ${audit.styleLabel}` : ''}</small>
                  )}
                  {account.suspectedInvalid && <small className="xAgentInvalidAccount" title={`连续 ${account.consecutiveNotFoundCount} 次收到 HTTP 404，请人工检查账号是否改名或注销。`}><CircleAlert size={13} /> 疑似无效 · 连续 404 {account.consecutiveNotFoundCount} 次</small>}
                  {accountError && <small title={accountError}><CircleAlert size={13} /> {accountError}</small>}
                </div>
                <span>{account.cumulativeContentCount?.toLocaleString() ?? '-'}</span>
                <span>{account.cumulativeHotTopicCount?.toLocaleString() ?? '-'}</span>
                {accountHotTopicRatioReview && <span className="xAgentRatioCell">
                  <strong>{hotTopicRatio}</strong>
                  <small>线索 {(account.investmentLeadCount ?? 0).toLocaleString()}</small>
                </span>}
                {accountHotTopicRatioReview && <div className="xAgentAuditCell">
                  {!audit && <span className="xAgentAuditBadge muted">待体检</span>}
                  {audit && auditSummaryText && <>
                    <div className="xAgentAuditBadgeRow">
                      <span className={`xAgentAuditBadge ${auditSummaryText.tone}`}>{auditSummaryText.badge}</span>
                      {audit.styleLabel && <span className="xAgentAuditStyleTag">{audit.styleLabel}</span>}
                    </div>
                    {audit.reason && <p className="xAgentAuditReason" title={audit.reason}>{audit.reason}</p>}
                    {audit.lastError && !audit.reason && <p className="xAgentAuditReason error" title={audit.lastError}>{audit.lastError}</p>}
                    <div className="xAgentAuditActions">
                      {audit.evidencePosts.length > 0 && (
                        <button type="button" className="xAgentAuditMiniBtn" onClick={() => toggleAuditSamples(account.screenName)}>
                          <Eye size={12} /> {isExpanded ? '收起抽样' : `抽样(${audit.sampleCount})`}
                        </button>
                      )}
                      {isActionable && <>
                        <button
                          type="button"
                          className="xAgentAuditMiniBtn primary"
                          disabled={accountAuditBusyKey !== null || batchSaving !== null}
                          title={auditSummaryText.detail ? `将按建议调整：${auditSummaryText.detail}` : '采纳建议'}
                          onClick={() => void decideAccountAudit(account, 'apply')}
                        ><Check size={12} /> 采纳</button>
                        <button
                          type="button"
                          className="xAgentAuditMiniBtn"
                          disabled={accountAuditBusyKey !== null || batchSaving !== null}
                          onClick={() => void decideAccountAudit(account, 'dismiss')}
                        >忽略</button>
                      </>}
                      {audit.humanDecision === 'applied' && <span className="xAgentAuditDecision done">已采纳</span>}
                      {audit.humanDecision === 'dismissed' && <span className="xAgentAuditDecision muted">已忽略</span>}
                    </div>
                  </>}
                </div>}
                <AccountSubscriptionToggle account={account} field="hotTopicEnabled" label="热点话题" pending={batchSaving !== null || pendingSubscriptionKeys.has(subscriptionKey(account.screenName, 'hotTopicEnabled'))} onChange={saveSubscriptionChange} />
                <AccountSubscriptionToggle account={account} field="marketSentimentEnabled" label="市场情绪" pending={batchSaving !== null || pendingSubscriptionKeys.has(subscriptionKey(account.screenName, 'marketSentimentEnabled'))} onChange={saveSubscriptionChange} />
                <AccountSubscriptionToggle account={account} field="projectPromotionEnabled" label="按头操作" pending={batchSaving !== null || pendingSubscriptionKeys.has(subscriptionKey(account.screenName, 'projectPromotionEnabled'))} onChange={saveSubscriptionChange} />
                <AccountSubscriptionToggle account={account} field="investmentLeadsEnabled" label="投资线索" pending={batchSaving !== null || pendingSubscriptionKeys.has(subscriptionKey(account.screenName, 'investmentLeadsEnabled'))} onChange={saveSubscriptionChange} />
                <span>{formatTime(account.lastSuccessAt || account.lastPolledAt)}</span>
                <span>{formatTime(account.lastAnalyzedAt)}</span>
              </div>
              {accountHotTopicRatioReview && isExpanded && audit && audit.evidencePosts.length > 0 && (
                <div className="xAgentAuditEvidenceDrawer">
                  <div className="xAgentAuditEvidenceTitle">库内近期抽样原帖（共读取 {audit.sampleCount} 条，以下展示 {audit.evidencePosts.length} 条代表样本）</div>
                  <ul>
                    {audit.evidencePosts.map((post, idx) => (
                      <li key={post.tweetId || idx}>
                        <div className="xAgentAuditPostMeta">
                          <span>{AUDIT_ACTIVITY_LABELS[post.activityType] || post.activityType}</span>
                          <span>{formatTime(post.createdAt)}</span>
                          {post.url && <a href={post.url} target="_blank" rel="noreferrer">查看原帖 <ExternalLink size={12} /></a>}
                        </div>
                        <p>{post.authorText}</p>
                        {post.quotedText && <blockquote className="xAgentAuditQuoted">引用原文：{post.quotedText}</blockquote>}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>;
          })}
        </div>
        <PageControls offset={accountOffset} total={accountsTotal} disabled={accountsLoading} onChange={setAccountOffset} />
        </section>
      </>}

      {tab === 'market_sentiment' && <section className="xAgentTableSection">
        <div className="sectionHeader"><div><h2>市场情绪</h2><span>按提及账号数排序的标的情绪观察</span></div><span>{marketLoading ? '加载中' : `${marketTotal.toLocaleString()} 个标的`}</span></div>
        <div className="xAgentFilters xAgentResultFilters">
          <label><Search size={16} /><input value={marketQuery} onChange={(event) => { setMarketQuery(event.target.value); setMarketOffset(0); setMarketSelectedKey(null); }} placeholder="搜索标的" /></label>
          <select value={marketWindow} onChange={(event) => { setMarketWindow(event.target.value); setMarketOffset(0); setMarketSelectedKey(null); }}>{MARKET_WINDOW_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select>
          <select value={marketSentiment} onChange={(event) => { setMarketSentiment(event.target.value); setMarketOffset(0); setMarketSelectedKey(null); }}><option value="all">全部情绪</option>{SENTIMENT_OPTIONS.map((value) => <option key={value} value={value}>{value}</option>)}</select>
        </div>
        {marketError && <div className="notice error xAgentInlineNotice"><CircleAlert size={17} /> {marketError}</div>}
        <div className="xAgentTableWrap" role="table">
          <div className="xAgentMarketHead" role="row"><span>标的</span><span>情绪</span><span>汇总说明</span><span>最近提及</span></div>
          {!marketLoading && marketItems.length === 0 && <div className="emptyState xAgentResultEmpty"><span>当前窗口暂无运行时观察。</span><div className="inlineActions"><button className="secondaryButton compact" type="button" onClick={() => { setMarketWindow('7d'); setMarketOffset(0); setMarketSelectedKey(null); }}>查看近 7 天</button><button className="secondaryButton compact" type="button" onClick={() => openSubscribedAccounts('market_sentiment')}>查看 {dashboard?.accounts.marketSentimentEnabled ?? 0} 个订阅账号</button></div></div>}
          {marketItems.map((item) => <div key={item.instrumentKey} className="xAgentResultGroup">
            <div className={marketSelectedKey === item.instrumentKey ? 'xAgentMarketRow active' : 'xAgentMarketRow'} role="row">
              <div className="xAgentInstrumentCell"><button className="xAgentDetailTrigger" type="button" aria-expanded={marketSelectedKey === item.instrumentKey} onClick={() => toggleMarketDetail(item.instrumentKey)}><ChevronDown size={16} className={marketSelectedKey === item.instrumentKey ? 'rotated' : ''} /><span><strong>{item.instrumentName}</strong>{item.ticker && <small>{item.ticker}</small>}<em>{item.mentionCount} 人提及</em></span></button><button className="iconButton xAgentHistoryButton" type="button" title="查看情绪变化" aria-label={`查看 ${item.instrumentName} 的情绪变化`} onClick={() => setMarketHistoryInstrument(item)}><ChartLine size={16} /></button></div>
              <SentimentScore sentiment={item.sentiment || '-'} score={item.score} /><span className="xAgentReason">{item.reason || '-'}</span><span>{formatTime(item.latestAt)}</span>
            </div>
            {marketSelectedKey === item.instrumentKey && <MarketDetail detail={marketDetail} loading={marketDetailLoading} error={marketDetailError} offset={marketDetailOffset} onOffsetChange={setMarketDetailOffset} />}
          </div>)}
        </div>
        <PageControls offset={marketOffset} total={marketTotal} disabled={marketLoading} onChange={(offset) => { setMarketOffset(offset); setMarketSelectedKey(null); }} />
        {marketHistoryInstrument && <MarketHistoryModal instrument={marketHistoryInstrument} history={marketHistory} loading={marketHistoryLoading} error={marketHistoryError} onClose={() => setMarketHistoryInstrument(null)} />}
      </section>}

      {tab === 'project_promotion' && <section className="xAgentTableSection">
        <div className="sectionHeader"><div><h2>按头操作</h2><span>分别判断直接推介，以及有明确获利来源的操作建议</span></div><span>{projectLoading ? '加载中' : `${projectTotal.toLocaleString()} 个项目`}</span></div>
        <div className="xAgentFilters xAgentResultFilters">
          <label><Search size={16} /><input value={projectQuery} onChange={(event) => { setProjectQuery(event.target.value); setProjectOffset(0); setProjectSelectedKey(null); }} placeholder="搜索项目或代币" /></label>
          <select value={projectWindow} onChange={(event) => { setProjectWindow(event.target.value); setProjectOffset(0); setProjectSelectedKey(null); }}>{PROJECT_WINDOW_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select>
        </div>
        {projectError && <div className="notice error xAgentInlineNotice"><CircleAlert size={17} /> {projectError}</div>}
        <div className="xAgentTableWrap" role="table">
          <div className="xAgentProjectHead" role="row"><span>项目</span><span>链 / 合约</span><span>直接推介</span><span>操作建议</span><span>最近提及</span></div>
          {!projectLoading && projectItems.length === 0 && <div className="emptyState xAgentResultEmpty"><span>当前窗口暂无运行时观察。</span><div className="inlineActions"><button className="secondaryButton compact" type="button" onClick={() => { setProjectWindow('7d'); setProjectOffset(0); setProjectSelectedKey(null); }}>查看近 7 天</button><button className="secondaryButton compact" type="button" onClick={() => openSubscribedAccounts('project_promotion')}>查看 {dashboard?.accounts.projectPromotionEnabled ?? 0} 个订阅账号</button></div></div>}
          {projectItems.map((item) => <div key={item.identityKey} className="xAgentResultGroup">
            <div className={projectSelectedKey === item.identityKey ? 'xAgentProjectRow active' : 'xAgentProjectRow'} role="row">
              <button className="xAgentDetailTrigger" type="button" aria-expanded={projectSelectedKey === item.identityKey} onClick={() => toggleProjectDetail(item.identityKey)}><ChevronDown size={16} className={projectSelectedKey === item.identityKey ? 'rotated' : ''} /><span><strong>{item.projectName}</strong>{item.ticker && <small>{item.ticker}</small>}</span></button>
              <span className="xAgentContract" title={item.contractAddress || ''}>{[item.chainName, item.contractAddress].filter(Boolean).join(' · ') || '-'}</span>
              {item.directPromotion ? <span className="xAgentSignalSummary"><strong>{item.directPromotion.stance}</strong>{item.directPromotion.logic}</span> : (item.legacyLogic || item.logic) ? <span className="xAgentLegacySignal"><strong>历史项目观察</strong>{item.legacyLogic || item.logic}</span> : <span className="xAgentSignalEmpty">-</span>}
              {item.operationAdvice ? <span className="xAgentSignalSummary"><strong>{item.operationAdvice.action}</strong><small>获利来源：{item.operationAdvice.profitSource}</small></span> : <span className="xAgentSignalEmpty">-</span>}
              <span>{formatTime(item.lastMentionedAt)}</span>
            </div>
            {projectSelectedKey === item.identityKey && <ProjectDetail detail={projectDetail} loading={projectDetailLoading} error={projectDetailError} offset={projectDetailOffset} onOffsetChange={setProjectDetailOffset} />}
          </div>)}
        </div>
        <PageControls offset={projectOffset} total={projectTotal} disabled={projectLoading} onChange={(offset) => { setProjectOffset(offset); setProjectSelectedKey(null); }} />
      </section>}

      {tab === 'investment_leads' && <section className="xAgentTableSection xAgentInvestmentSection">
        <div className="sectionHeader"><div><h2>投资线索</h2><span>供继续思考和调研；不代表来源或逻辑已经核实</span></div><span>{investmentLoading ? '加载中' : `${investmentTotal.toLocaleString()} 条线索`}</span></div>
        {investmentStatus && <div className="xAgentInvestmentStatus">
          <Metric label="已开启账号" value={investmentStatus.accounts.investmentLeadsEnabled} onClick={() => openSubscribedAccounts('investment_leads')} />
          <Metric label="待扫描" value={investmentStatus.tasks.pendingScan + investmentStatus.tasks.processingScan} />
          <Metric label="待推导" value={investmentStatus.tasks.pendingDerive + investmentStatus.tasks.processingDerive} />
          <Metric label="待深度剧本" value={(investmentStatus.tasks.pendingPlaybook ?? 0) + (investmentStatus.tasks.processingPlaybook ?? 0)} />
          <Metric label="待定位搜索" value={investmentStatus.tasks.pendingIdentitySearch + investmentStatus.tasks.processingIdentitySearch} />
          <Metric label="已保留线索" value={investmentStatus.results.active} />
          <Metric label="深度剧本" value={investmentStatus.results.playbooks ?? 0} onClick={() => { setInvestmentMode((current) => current === 'playbook' ? '' : 'playbook'); setInvestmentOffset(0); setInvestmentSelectedId(null); }} />
          <Metric label="失败任务" value={investmentStatus.tasks.failed} warning={investmentStatus.tasks.failed > 0} />
          <div className="xAgentInvestmentUsage"><strong>今日用量</strong><span>输入 {investmentStatus.usage.inputTokens.toLocaleString()} tokens</span><span>推导 {investmentStatus.usage.deriveCalls.toLocaleString()} 次</span><span>深度剧本 {(investmentStatus.usage.playbookCalls ?? 0).toLocaleString()} 次</span><span>身份搜索 {investmentStatus.usage.searchCalls.toLocaleString()} 次</span></div>
          <div className="xAgentInvestmentStatusFoot"><span>采集起点 {formatTime(investmentStatus.captureStartedAt)}</span><span>Worker {formatTime(investmentStatus.workerLastSeenAt)}</span><span>最早待处理 {formatTime(investmentStatus.tasks.oldestPendingAt)}</span><span>待补充 {investmentStatus.tasks.pendingSupplement + investmentStatus.tasks.processingSupplement}</span><span>材料不完整 {investmentStatus.tasks.incomplete}</span><span>补充读取 {investmentStatus.usage.supplementReads} 次</span><span>身份搜索未定位 {investmentStatus.tasks.identitySearchUnresolved}</span><span>身份搜索失败 {investmentStatus.tasks.identitySearchFailures}</span></div>
        </div>}
        {investmentStatus?.modelError && <div className="notice error xAgentInlineNotice"><CircleAlert size={17} /> 模型路由不可用：{investmentStatus.modelError}</div>}
        {investmentError && <div className="notice error xAgentInlineNotice"><CircleAlert size={17} /> {investmentError}</div>}
        <div className="xAgentFilters xAgentResultFilters xAgentInvestmentFilters">
          <label><Search size={16} /><input value={investmentQuery} onChange={(event) => { setInvestmentQuery(event.target.value); setInvestmentOffset(0); setInvestmentSelectedId(null); }} placeholder="搜索驱动、标的、协议或美股" /></label>
          <input value={investmentAccount} onChange={(event) => { setInvestmentAccount(event.target.value); setInvestmentOffset(0); setInvestmentSelectedId(null); }} placeholder="账号筛选，如 @username" aria-label="账号筛选" />
          <select value={investmentMode} onChange={(event) => { setInvestmentMode(event.target.value as '' | 'playbook' | 'standard'); setInvestmentOffset(0); setInvestmentSelectedId(null); }} aria-label="线索模式筛选"><option value="">全部线索（混排）</option><option value="playbook">仅看深度剧本</option><option value="standard">仅看常规线索</option></select>
          <select value={investmentImpact} onChange={(event) => { setInvestmentImpact(event.target.value); setInvestmentOffset(0); setInvestmentSelectedId(null); }} aria-label="预期影响筛选"><option value="">全部影响</option><option value="high">影响强</option><option value="medium">影响中</option><option value="low">影响弱</option><option value="unknown">影响待判断</option></select>
          <select value={investmentWindow} onChange={(event) => { setInvestmentWindow(event.target.value as '24h' | '7d' | '30d'); setInvestmentOffset(0); setInvestmentSelectedId(null); }}>{INVESTMENT_WINDOW_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select>
        </div>
        <div className="xAgentInvestmentList">
          {!investmentLoading && investmentItems.length === 0 && <div className="emptyState xAgentResultEmpty"><span>当前筛选没有投资线索。</span><div className="inlineActions"><button className="secondaryButton compact" type="button" onClick={() => { setInvestmentMode(''); setInvestmentWindow('30d'); setInvestmentOffset(0); }}>查看近 30 天</button><button className="secondaryButton compact" type="button" onClick={() => openSubscribedAccounts('investment_leads')}>查看 {investmentStatus?.accounts.investmentLeadsEnabled ?? dashboard?.accounts.investmentLeadsEnabled ?? 0} 个订阅账号</button></div></div>}
          {investmentItems.map((item) => {
            const selected = investmentSelectedId === item.id;
            const playbook = item.playbook?.mode === 'deep_playbook' ? item.playbook : null;
            const trigger = playbook ? playbookTrigger(item) : null;
            const primaryTarget = playbook?.primary_bet?.target;
            const primaryTicker = playbook?.primary_bet?.ticker;
            const previewStages = playbook?.staged_playbook.filter((stage) =>
              !primaryTarget || !stage.targets.every((target) => samePlaybookTarget(target, primaryTarget, primaryTicker)),
            ).slice(0, 2) || [];
            return <article className={`${selected ? 'xAgentInvestmentCard active' : 'xAgentInvestmentCard'}${playbook ? ' xAgentInvestmentCard--playbook' : ''}`} key={item.id}>
              <button className="xAgentInvestmentCardButton" type="button" aria-expanded={selected} onClick={() => setInvestmentSelectedId((current) => current === item.id ? null : item.id)}>
                {playbook ? (
                  <>
                    <span className="playbookCardHeader">
                      <span className="playbookBadgeGroup">
                        <span className={`playbookBadge playbookBadge--${playbook.trigger_type === 'anomaly_behavior' ? 'anomaly' : 'catalyst'}`}>
                          深度剧本 · {playbook.trigger_type === 'anomaly_behavior' ? '反常博弈' : '多阶段催化'}
                        </span>
                      </span>
                      <time>{formatTime(item.lastSubstantiveAt)}</time>
                    </span>
                    <span className="playbookTriggerFact">
                      <span className="playbookFactTag">触发消息</span>
                      <span className="playbookFactBody">
                        <strong>{trigger?.title || item.subject}</strong>
                        {trigger?.summary && <span className="playbookFactText">{trigger.summary}</span>}
                      </span>
                    </span>
                    <span className="playbookHeadline">{playbook.headline_call}</span>
                    {playbook.primary_bet?.target && <span className="playbookPreviewBox">
                      <span className="playbookPreviewRow">
                        <strong className="playbookPreviewKey">主标的</strong>
                        <span className="playbookPreviewContent">
                          <em className={`playbookInlineDir playbookInlineDir--${playbookDirectionTone(playbook.primary_bet?.direction || '')}`}>
                            {playbook.primary_bet?.direction} {playbook.primary_bet?.target}{playbook.primary_bet?.ticker ? ` (${playbook.primary_bet.ticker})` : ''}
                          </em>
                        </span>
                      </span>
                    </span>}
                    {previewStages.length > 0 && <span className="playbookStageStrip">
                      {previewStages.map((stage, index) => (
                        <span className={`playbookStagePill playbookStagePill--${playbookDirectionTone(stage.direction)}`} key={`${stage.stage}:${index}`}>
                          <span className="playbookStageCode">{playbookStageShort(stage.stage)}</span>
                          <strong>{stage.targets.filter((target) => !samePlaybookTarget(target, primaryTarget, primaryTicker)).slice(0, 2).join(' / ')}</strong>
                          <span className={`playbookDir playbookDir--${playbookDirectionTone(stage.direction)}`}>{stage.direction}</span>
                          <span className={`playbookStatus playbookStatus--${playbookStatusTone(stage.current_status)}`}>{stage.current_status}</span>
                        </span>
                      ))}
                    </span>}
                  </>
                ) : (
                  <>
                    <span className="xAgentInvestmentCardHeading"><strong>{item.subject}</strong><span>{item.status === 'unlocated' ? '标的待定位' : `${item.assets.length} 个标的`}</span><time>{formatTime(item.lastSubstantiveAt)}</time></span>
                    <span className="xAgentInvestmentLogic">{item.driverLogic}</span>
                    <span className="xAgentInvestmentAssets">{item.assets.length ? item.assets.map((asset) => <span className="investmentAsset" key={`${asset.name}:${asset.ticker}`}>
                      <span className="investmentAssetName"><strong>{asset.name}</strong>{asset.ticker && <span className="investmentTicker">{asset.ticker}</span>}</span>
                      <span className="investmentAssetTag">{asset.direction}</span>
                      {asset.driver_type && <span className="investmentAssetTag">{asset.driver_type === 'theme' ? '题材驱动' : '经营驱动'}</span>}
                      <span className={`investmentImpact investmentImpact--${asset.assessment?.impact || 'unknown'}`}><span>预期影响</span><strong>{investmentLevel(asset.assessment?.impact)}</strong></span>
                      <span className="investmentConfidence"><span>判断把握</span><strong>{investmentLevel(asset.assessment?.confidence)}</strong></span>
                    </span>) : <span>标的待定位：可继续调研驱动涉及的具体资产。</span>}</span>
                  </>
                )}
                {item.replay?.label && <span className="xAgentInvestmentMeta">{item.replay.label} · 原帖 {formatTime(item.replay.sourcePostedAt)} · 分析更新 {formatTime(item.replay.importedAt)}</span>}
                <span className="xAgentInvestmentMeta">
                  {playbook ? `触发主体 ${item.subject} · 含 ${playbook.research_citation_count} 份公开出处 · ` : ''}
                  来源账号 {item.accounts || '-'} · 首次发现 {formatTime(item.firstSeenAt)}{item.revision > 1 && ` · v${item.revision}`}
                </span>
              </button>
              <InvestmentSourceControls
                leadId={item.id}
                accounts={item.accounts || ''}
                hasPlaybook={Boolean(playbook)}
                playbookFeedback={item.playbookFeedback || ''}
                onPlaybookFeedbackChanged={(nextFeedback, nextFeedbackAt) => {
                  setInvestmentItems((current) => current.map((row) => (
                    row.id === item.id
                      ? { ...row, playbookFeedback: nextFeedback, playbookFeedbackAt: nextFeedbackAt }
                      : row
                  )));
                  setInvestmentDetail((current) => (
                    current && current.id === item.id
                      ? { ...current, playbookFeedback: nextFeedback, playbookFeedbackAt: nextFeedbackAt }
                      : current
                  ));
                }}
                onChanged={() => {
                  void refreshDashboard();
                  setAccountReload((value) => value + 1);
                  void getXAgentInvestmentLeadsStatus().then(setInvestmentStatus).catch(() => {});
                }}
              />
              {selected && <InvestmentLeadDetail detail={investmentDetail} loading={investmentDetailLoading} error={investmentDetailError} />}
            </article>;
          })}
        </div>
        <PageControls offset={investmentOffset} total={investmentTotal} disabled={investmentLoading} pageSize={INVESTMENT_PAGE_SIZE} onChange={(offset) => { setInvestmentOffset(offset); setInvestmentSelectedId(null); }} />
      </section>}
    </section>
  );
}

function Metric({ label, value, warning = false, onClick }: { label: string; value: number; warning?: boolean; onClick?: () => void }) {
  const className = warning ? 'xAgentMetric warning' : 'xAgentMetric';
  const content = <><span>{label}</span><strong>{value.toLocaleString()}</strong></>;
  if (onClick) return <button className={`${className} interactive`} type="button" onClick={onClick} title={`查看${label}`}>{content}</button>;
  return <div className={className}>{content}</div>;
}
