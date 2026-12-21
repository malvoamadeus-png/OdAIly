import { Suspense, lazy, type ReactNode, FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import type { Session } from './localApiClient';
import {
  Activity,
  ArrowLeftRight,
  Ban,
  CalendarDays,
  ClipboardCheck,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Copy,
  Database,
  FileText,
  Globe2,
  Layers3,
  Megaphone,
  MessageSquareText,
  Newspaper,
  Pause,
  Plus,
  Radio,
  RefreshCcw,
  Search,
  Save,
  Send,
  Timer,
  Trash2,
  Wallet,
  Zap,
} from 'lucide-react';
import NewsflashOperationsPanel from './NewsflashOperationsPanel';
import SystemInformationPanel from './SystemInformationPanel';
import WorkflowGuidePanel from './WorkflowGuidePanel';
import SystemReviewPanel from './SystemReviewPanel';
import SystemHealthPanel from './SystemHealthPanel';
import DuplicateSearchPanel from './DuplicateSearchPanel';
import { XAgentPanel } from './XAgentPanel';
const EmergencyPublishPanel = lazy(() => import('./EmergencyPublishPanel'));
const AIReviewPanel = lazy(() => import('./AIReviewPanel'));
const AITextSelfUpgradePanel = lazy(() => import('./AITextSelfUpgradePanel'));
import {
  createSourceExclusionRuleGroup,
  createAccount,
  createBinanceSquareAccount,
  createWhaleWatchAddress,
  deleteSourceExclusionRuleGroup,
  deleteAccount as deleteLocalAccount,
  deleteBinanceSquareAccount,
  deleteWhaleWatchAddress,
  getJin10Settings,
  getCurrentConsoleAdmin,
  getCurrentSession,
  getGateMarketDashboard,
  getStockMarketDashboard,
  getMemeDashboard,
  getPredictHtmlDashboard,
  getMemeNarrativeDetail,
  reconcileMemeDelivery,
  getBlockbeatsKeyConfig,
  getPipelineTimingDashboard,
  getTaskFailureDiagnostics,
  getRuntimeRules,
  getKnownTitleSubjects,
  getPublisherRuleConfig,
  getPublisherRuleConfigSnapshot,
  listSourceExclusionRuleGroups,
  listProcessingTaskPage,
  listRecentJin10Tasks,
  loadDashboard,
  loadBinanceSquareDashboard,
  loadWhaleWatchDashboard,
  listPromptTemplates,
  onConsoleAuthStateChange,
  listPromptVersions,
  createPromptVersion,
  deletePromptVersion,
  publishPromptVersion,
  saveBlockbeatsKey,
  saveKnownTitleSubjects,
  signInWithPassword,
  signOut as signOutLocal,
  loadNonMainstreamDashboard,
  updateSourceExclusionRuleGroup,
  updateAccount,
  updateBinanceSquareAccount,
  updateBinanceSquareEnabled,
  updateNonMainstreamSettings,
  updateNonMainstreamSource,
  updateJin10Settings,
  savePublisherRuleConfig,
  updatePromptTemplateFeatureMode,
  updateSettings,
  updateWhaleWatchAddress,
  type Account,
  type AccountMonitorGroup,
  type AccountPatch,
  type BinanceSquareAccount,
  type BinanceSquareAccountPatch,
  type BinanceSquareAttempt,
  type BinanceSquareSettings,
  type Attempt,
  type BlockbeatsKeyConfig,
  type NonMainstreamDashboardPayload,
  type Jin10Settings,
  type NonMainstreamSettings,
  type PipelineTimingDashboard,
  type PipelineTimingFlow,
  type PipelineTimingStage,
  type PipelineTimingWindow,
  type NonMainstreamSource,
  type ProxyPoolState,
  type PublisherRule,
  type PublisherRuleConfig,
  type PublisherRuleProfile,
  type PublisherRuleProfileKey,
  type Settings,
  type TaskItem,
  type DuplicateTargetSnapshot,
  type TaskFailureDiagnostics,
  type WhaleWatchActivity,
  type WhaleWatchAddress,
  type WhaleWatchAddressPatch,
  type WhaleWatchChainState,
  type PromptTemplate,
  type PromptVersion,
  type RuntimeRuleEntry,
  type RuntimeRulesPayload,
  type SourceExclusionRuleGroup,
  type SourceExclusionRuleGroupInput,
  type SourceExclusionMatchTarget,
  type SourceExclusionScope,
  type ConsoleAdmin,
  type GateMarketDashboard,
  type StockMarketDashboard,
  type MemeDashboard,
  type PredictHtmlDashboard,
  type MemeDashboardItem,
  type MemeNarrativeDetail,
  type MemeNarrativeMaterial,
  processingTaskSources,
} from './xCaptureStore';
import { HyperliquidNewsPanel } from './HyperliquidNewsPanel';
import { GateMarketPanel } from './GateMarketPanel';
import { StockMarketPanel } from './StockMarketPanel';
import { MacroNewsflashPanel } from './MacroNewsflashPanel';
import { ScheduledJin10Panel } from './ScheduledJin10Panel';
import { BusinessNewsPanel } from './BusinessNewsPanel';
import TelegramChannelsPanel from './TelegramChannelsPanel';
import {
  workflowFilters,
  workflowGroups,
  workflowPrinciples,
  workflowSideNotes,
  type WorkflowFilterKey,
  type WorkflowGroup,
  type WorkflowNode,
} from './workflowCatalog';

type SourceManagementView = 'source_health' | 'x' | 'telegram' | 'binance_square' | 'non_mainstream' | 'ai_source' | 'mixed_source' | 'blockbeats_key';

type ConsoleView =
  | SourceManagementView
  | 'tasks'
  | 'system_information'
  | 'system_health'
  | 'scheduled_brief'
  | 'macro_newsflash'
  | 'jin10_scheduled'
  | 'dedupe'
  | 'timing'
  | 'gate_market'
  | 'stock_market'
  | 'meme'
  | 'predict_market'
  | 'publisher'
  | 'workflow'
  | 'whale'
  | 'hyperliquid_news'
  | 'prompts'
  | 'competitor'
  | 'newsflash'
  | 'business_news'
  | 'jin10'
  | 'x_agent'
  | 'ai_review'
  | 'emergency_publish'
  | 'system_review'
  | 'ai_text_self_upgrade';

function resolveInitialView(value: string | null): ConsoleView {
  if (!value || value === 'tasks') return value === 'tasks' ? 'system_information' : 'x';
  const views: ConsoleView[] = [
    'source_health', 'x', 'telegram', 'binance_square', 'non_mainstream', 'ai_source', 'mixed_source', 'blockbeats_key', 'system_information', 'system_health', 'scheduled_brief', 'macro_newsflash', 'jin10_scheduled',
    'tasks', 'dedupe', 'timing', 'gate_market', 'stock_market', 'meme', 'predict_market', 'publisher', 'workflow', 'whale',
    'hyperliquid_news', 'prompts', 'competitor', 'newsflash', 'business_news', 'jin10', 'x_agent', 'ai_review', 'emergency_publish', 'system_review', 'ai_text_self_upgrade',
  ];
  return views.includes(value as ConsoleView) ? value as ConsoleView : 'x';
}

function NavButton({
  active,
  onClick,
  icon,
  children,
}: {
  active: boolean;
  onClick: () => void;
  icon: ReactNode;
  children: ReactNode;
}) {
  return <button className={active ? 'navItem active' : 'navItem'} type="button" onClick={onClick}>{icon}<span>{children}</span></button>;
}

function isSourceManagementView(view: ConsoleView): view is SourceManagementView {
  return view === 'source_health' || view === 'x' || view === 'telegram' || view === 'binance_square' || view === 'non_mainstream' || view === 'ai_source' || view === 'mixed_source' || view === 'blockbeats_key';
}

const emptySettings: Settings = {
  global_interval_seconds: 30,
  max_concurrency: 2,
  jitter_seconds: 5,
  updated_at: null,
};

const emptyBinanceSquareSettings: BinanceSquareSettings = {
  enabled: false,
  interval_seconds: 180,
  worker_status: 'stopped',
  worker_last_seen_at: null,
  updated_at: null,
};

const emptyNonMainstreamSettings: NonMainstreamSettings = {
  global_interval_seconds: 60,
  jitter_seconds: 5,
  updated_at: null,
};

const emptyJin10Settings: Jin10Settings = {
  enabled: false,
  interval_seconds: 60,
  endpoint_url: 'https://www.jin10.com/flash_newest.js',
  channel: null,
  request_headers: {},
  last_polled_at: null,
  last_success_at: null,
  last_error: null,
  updated_at: null,
};

const emptyPublisherRuleConfig: PublisherRuleConfig = {
  version: 1,
    regular: {
      key: 'regular',
      label: '常规',
      enabled: true,
      note: '适用于 X、Crypto信源、竞品、金十等非 AI 信源链路。',
      allow_rules: [],
      deny_rules: [],
    },
  ai_source: {
    key: 'ai_source',
    label: 'AI信源',
    enabled: false,
    note: '暂未启用。当前 AI 信源进入发布者时只挂后台，不自动放行。',
    allow_rules: [],
    deny_rules: [],
  },
  updated_at: null,
  updated_by: null,
};

const emptyRuntimeRules: RuntimeRulesPayload = { schema_version: 1, sections: [] };

function normalizeKnownTitleSubjectDraft(value: string): string[] {
  const names: string[] = [];
  const seen = new Set<string>();
  value
    .split(/[、,\n\r;；，]+/)
    .map((item) => item.replace(/\s+/g, ' ').trim())
    .filter(Boolean)
    .forEach((name) => {
      const key = name.toLocaleLowerCase();
      if (seen.has(key)) return;
      seen.add(key);
      names.push(name);
    });
  return names;
}

const emptyBlockbeatsKeyConfig: BlockbeatsKeyConfig = {
  api_key: '',
  status: 'unknown',
  last_checked_at: null,
  last_success_at: null,
  last_quota_error_at: null,
  last_error: null,
  last_error_payload: null,
  updated_at: null,
  updated_by: null,
  auto_register_status: 'idle',
  last_auto_register_at: null,
  last_auto_register_error: null,
  last_auto_register_error_payload: null,
};

const emptyPipelineTimingDashboard: PipelineTimingDashboard = {
  generated_at: null,
  windows: [],
  last_error: null,
};

function fmtTime(value: string | null | undefined): string {
  if (!value) return '-';
  const raw = value.trim();
  // SQLite CURRENT_TIMESTAMP is UTC but has no timezone suffix.
  const normalized = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(raw)
    ? `${raw.replace(' ', 'T')}Z`
    : raw;
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) return '-';
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(date);
}

function fmtSeconds(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '-';
  if (value >= 60) return `${(value / 60).toFixed(1)}m`;
  return `${value.toFixed(1)}s`;
}

function fmtPercent(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '-';
  return `${(value * 100).toFixed(1)}%`;
}

function fmtUnixMs(value: number | null | undefined): string {
  if (!value) return '-';
  return fmtTime(new Date(value).toISOString());
}

function trimText(value: string | null | undefined): string {
  return typeof value === 'string' ? value.trim() : '';
}

function firstLine(value: string | null | undefined): string {
  return trimText(value).split(/\r?\n/).map((line) => line.trim()).find(Boolean) || '';
}

function compactText(value: string | null | undefined): string {
  return trimText(value).replace(/\s+/g, ' ');
}

function taskHeadline(task: TaskItem): string {
  return trimText(task.pipeline?.final_title) || trimText(task.title) || firstLine(task.content) || task.source_item_id;
}

function taskSummary(task: TaskItem): string {
  const summary = compactText(task.pipeline?.final_content) || compactText(task.content);
  if (!summary) return '-';
  return summary.length > 160 ? `${summary.slice(0, 157)}...` : summary;
}

function taskMetadataValue(task: TaskItem, key: string): string {
  const raw = task.metadata && typeof task.metadata === 'object' ? task.metadata[key] : null;
  return typeof raw === 'string' ? raw.trim() : '';
}

function taskSourceLabel(task: TaskItem): { primary: string; secondary: string } {
  if (task.source === 'telegram_channel') {
    return { primary: taskMetadataValue(task, 'effective_author_name') || 'Telegram频道', secondary: 'Telegram' };
  }
  if (task.source === 'binance_square') {
    return {
      primary: taskMetadataValue(task, 'effective_author_name') || taskMetadataValue(task, 'author_display_name') || '币安广场',
      secondary: taskMetadataValue(task, 'author_username') || 'Binance Square',
    };
  }
  if (task.source === 'x') {
    const primary = taskMetadataValue(task, 'effective_author_name')
      || taskMetadataValue(task, 'author_display_name')
      || taskMetadataValue(task, 'author_username')
      || 'X 账号';
    const username = taskMetadataValue(task, 'author_username');
    return {
      primary,
      secondary: username ? `@${username.replace(/^@+/, '')}` : 'X',
    };
  }

  if (task.source === 'jin10') {
    return { primary: '金十', secondary: '网页端快讯接口' };
  }

  if (task.source === 'blockbeats') {
    return { primary: 'BlockBeats', secondary: '竞品快讯' };
  }

  if (task.source === 'panews') {
    return { primary: 'PANews', secondary: '竞品快讯' };
  }

  if (task.source === 'jinse') {
    return { primary: '金色财经', secondary: '竞品快讯' };
  }

  if (task.source === 'external_media_alert') {
    return { primary: taskMetadataValue(task, 'site_display_name') || 'Crypto信源', secondary: '标题提醒' };
  }

  if (task.source === 'ai_source_alert') {
    return { primary: taskMetadataValue(task, 'site_display_name') || 'AI信源', secondary: '标题提醒' };
  }

  const siteDisplayName = taskMetadataValue(task, 'site_display_name');
  if (siteDisplayName) {
    const target = taskMetadataValue(task, 'classified_target');
    return {
      primary: siteDisplayName,
      secondary: target ? `混合信源 -> ${target === 'ai' ? 'AI信源' : 'Crypto信源'}` : task.source,
    };
  }

  return { primary: task.source, secondary: task.source_url || '-' };
}

function taskStatusLabel(status: string): string {
  switch (status) {
    case 'pending':
      return '已入库待处理';
    case 'judged':
      return '判断完成';
    case 'deduped':
      return '已进入主链路';
    case 'domain_failed':
      return '领域判断失败';
    case 'searched':
      return '已完成查重';
    case 'duplicate':
      return '判定重复';
    case 'discarded':
      return '已丢弃';
    case 'published':
      return '已发布';
    case 'auto_published':
      return '已直发';
    case 'ready_review':
      return '挂后台';
    case 'notified':
      return '已提醒';
    case 'judge_failed':
      return '判断失败';
    case 'search_failed':
      return '查重失败';
    case 'write_failed':
      return '写作失败';
    case 'format_failed':
      return '格式化失败';
    case 'publish_failed':
      return '发布失败';
    case 'publisher_failed':
      return '发布阶段失败';
    case 'notify_failed':
      return '提醒失败';
    case 'legacy_skipped':
      return '旧任务已跳过';
    default:
      return status || '-';
  }
}

function isTaskStatusWarn(status: string): boolean {
  return status.endsWith('_failed') || status === 'duplicate' || status === 'discarded';
}

type TaskOverviewFilter = 'all' | 'x' | 'media' | 'alert' | 'competitor' | 'jin10' | 'publisher';

const taskOverviewFilters: { key: TaskOverviewFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'x', label: 'X' },
  { key: 'media', label: '媒体信源' },
  { key: 'alert', label: '标题提醒' },
  { key: 'competitor', label: '竞品' },
  { key: 'jin10', label: '金十' },
  { key: 'publisher', label: '到发布者' },
];

function taskSourceBucket(task: TaskItem): TaskOverviewFilter {
  if (task.source === 'x' || task.source === 'binance_square') return 'x';
  if (task.source === 'jin10') return 'jin10';
  if (['blockbeats', 'panews', 'jinse'].includes(task.source)) return 'competitor';
  if (['external_media_alert', 'ai_source_alert'].includes(task.source)) return 'alert';
  if (['non_mainstream_media', 'ai_source', 'mainstream_media'].includes(task.source)) return 'media';
  return 'all';
}

function taskMatchesOverviewQuery(task: TaskItem, query: string): boolean {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return true;
  const source = taskSourceLabel(task);
  const fields = [
    String(task.id),
    task.source,
    task.source_item_id,
    task.source_url || '',
    task.title || '',
    task.content || '',
    task.pipeline?.final_title || '',
    task.pipeline?.final_content || '',
    taskStatusLabel(task.status),
    source.primary,
    source.secondary,
    taskPublisherExplanation(task),
  ];
  return fields.some((field) => field.toLowerCase().includes(normalized));
}

function filterTaskOverview(tasks: TaskItem[], filter: TaskOverviewFilter, query = ''): TaskItem[] {
  const filtered =
    filter === 'all'
      ? tasks
      : filter === 'publisher'
        ? tasks.filter((task) => Boolean(task.pipeline?.publisher_decided_at || task.pipeline?.publisher_decision))
        : tasks.filter((task) => taskSourceBucket(task) === filter);
  return filtered.filter((task) => taskMatchesOverviewQuery(task, query));
}

function taskPublisherExplanation(task: TaskItem): string {
  const pipeline = task.pipeline;
  if (!pipeline?.publisher_decided_at && !pipeline?.publisher_decision) return '';
  const output = pipeline.publisher_output && typeof pipeline.publisher_output === 'object' ? pipeline.publisher_output : {};
  const reason = typeof output.reason === 'string' ? output.reason.trim() : '';
  if (!reason) return '';
  const pieces = [`发布者理由：${reason}`];
  if (pipeline.last_error) {
    pieces.push(`错误：${pipeline.last_error}`);
  }
  return pieces.join(' ');
}

type TitleTrace = {
  schema_version?: number;
  title_trace_status?: string;
  title_strategy?: string;
  title_strategy_reason?: string;
  matched_known_subjects?: { name?: string; type?: string; importance?: string; matched_alias?: string }[];
  matched_title_rules?: string[];
  feature_mode_applied?: boolean;
  feature_mode_reason?: string;
  feature_mode_trace_status?: string;
};

const titleStrategyLabels: Record<string, string> = {
  plain: '常规直述',
  speaker_anchor: '发言人前置',
  entity_front: '主体前置',
  action_first: '动作前置',
  result_front: '结果前置',
  amount_front: '金额前置',
  time_window_front: '时间窗前置',
};

function taskTitleTrace(task: TaskItem): TitleTrace | null {
  const writerOutput = task.pipeline?.writer_output;
  if (!writerOutput || typeof writerOutput !== 'object') return null;
  const trace = writerOutput.trace;
  return trace && typeof trace === 'object' ? trace as TitleTrace : null;
}

function taskDuplicateTarget(task: TaskItem): DuplicateTargetSnapshot | null {
  if (task.status !== 'duplicate') return null;
  const value = task.pipeline?.search_result?.duplicate_target;
  if (!value || typeof value !== 'object') return null;
  const target = value as Partial<DuplicateTargetSnapshot>;
  if (typeof target.target_type !== 'string' || !target.target_type.trim()) return null;
  return {
    target_type: target.target_type,
    target_id: typeof target.target_id === 'string' ? target.target_id : null,
    candidate_id: typeof target.candidate_id === 'number' ? target.candidate_id : null,
    title: typeof target.title === 'string' ? target.title : null,
    source_url: typeof target.source_url === 'string' ? target.source_url : null,
    similarity: typeof target.similarity === 'number' ? target.similarity : null,
  };
}

function duplicateTargetTypeLabel(value: string): string {
  switch (value) {
    case 'odaily_published':
      return '已发布快讯';
    case 'inflight_candidate':
      return '运行中候选';
    case 'recent_processed':
      return '近期已处理';
    default:
      return value;
  }
}

function TaskTable({ tasks, emptyText }: { tasks: TaskItem[]; emptyText: string }) {
  const [expandedTaskId, setExpandedTaskId] = useState<number | null>(null);
  const [diagnosticsByTaskId, setDiagnosticsByTaskId] = useState<Record<number, TaskFailureDiagnostics | null>>({});
  const [diagnosticsErrorByTaskId, setDiagnosticsErrorByTaskId] = useState<Record<number, string>>({});
  const [loadingDiagnosticsTaskId, setLoadingDiagnosticsTaskId] = useState<number | null>(null);

  async function toggleTaskDetails(taskId: number): Promise<void> {
    if (expandedTaskId === taskId) {
      setExpandedTaskId(null);
      return;
    }
    setExpandedTaskId(taskId);
    if (Object.prototype.hasOwnProperty.call(diagnosticsByTaskId, taskId)) return;
    setLoadingDiagnosticsTaskId(taskId);
    try {
      const diagnostics = await getTaskFailureDiagnostics(taskId);
      setDiagnosticsByTaskId((current) => ({ ...current, [taskId]: diagnostics }));
    } catch (error) {
      setDiagnosticsErrorByTaskId((current) => ({
        ...current,
        [taskId]: error instanceof Error ? error.message : String(error),
      }));
    } finally {
      setLoadingDiagnosticsTaskId((current) => (current === taskId ? null : current));
    }
  }

  return (
    <div className="taskTable">
      <div className="taskTableHeader">
        <span>收集到什么</span>
        <span>来自哪里</span>
        <span>如何处理了</span>
      </div>
      {tasks.length === 0 && <div className="emptyState">{emptyText}</div>}
      {tasks.map((task) => {
        const source = taskSourceLabel(task);
        const statusLabel = taskStatusLabel(task.status);
        const publisherExplanation = taskPublisherExplanation(task);
        const trace = taskTitleTrace(task);
        const expanded = expandedTaskId === task.id;
        const strategy = trace?.title_strategy || '';
        return (
          <div className="taskTableItem" key={task.id}>
            <div className="taskTableRow">
              <div className="taskCell taskPrimaryCell">
                <a href={task.source_url ?? '#'} target="_blank" rel="noreferrer">
                  {taskHeadline(task)}
                </a>
                <div className="traceBadgeRow">
                  {strategy && strategy !== 'plain' && <span className="traceBadge">标题：{titleStrategyLabels[strategy] || strategy}</span>}
                  {trace?.feature_mode_applied && <span className="traceBadge feature">特色已用</span>}
                </div>
                <p>{taskSummary(task)}</p>
              </div>
              <div className="taskCell">
                <strong>{source.primary}</strong>
                <span>{source.secondary}</span>
              </div>
              <div className="taskCell taskActionCell">
                <span className={isTaskStatusWarn(task.status) ? 'statusPill warn' : 'statusPill'}>{statusLabel}</span>
                <span>{fmtTime(task.created_at)}</span>
                {publisherExplanation && <span className="publisherReason">{publisherExplanation}</span>}
                <button className="iconButton" type="button" title="查看处理详情" onClick={() => { void toggleTaskDetails(task.id); }}>
                  {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                </button>
              </div>
            </div>
            {expanded && (
              <TaskTraceDetails
                task={task}
                trace={trace}
                diagnostics={diagnosticsByTaskId[task.id]}
                diagnosticsError={diagnosticsErrorByTaskId[task.id]}
                diagnosticsLoading={loadingDiagnosticsTaskId === task.id}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}

function visiblePromptTemplates(templates: PromptTemplate[]): PromptTemplate[] {
  return templates.filter((template) => !['non_mainstream_media_writer', 'ai_source_writer'].includes(template.template_key));
}

function normalizePublisherRulesForSave(config: PublisherRuleConfig): PublisherRuleConfig {
  const normalizeRule = (rule: PublisherRule) => ({
    ...rule,
    name: rule.name.trim(),
    description: rule.description.trim(),
    examples: rule.examples.map((example) => example.trim()).filter(Boolean),
  });
  const keepRule = (rule: PublisherRule) => rule.name.trim() || rule.description.trim() || rule.examples.some((example) => example.trim());
  const normalizeProfile = (profile: PublisherRuleProfile): PublisherRuleProfile => ({
    ...profile,
    allow_rules: profile.allow_rules.filter(keepRule).map(normalizeRule),
    deny_rules: profile.deny_rules.filter(keepRule).map(normalizeRule),
  });
  return {
    ...config,
    regular: normalizeProfile(config.regular),
    ai_source: normalizeProfile(config.ai_source),
  };
}

type ConsoleAppProps = {
  adminEmail: string;
  onSignOut: () => Promise<void>;
  signingOut: boolean;
};

function AuthShell({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
}) {
  return (
    <div className="authShell">
      <div className="authCard">
        <div className="brand">
          <div className="brandMark">O</div>
          <div>
            <strong>OdAIly</strong>
            <span>Console Access</span>
          </div>
        </div>
        <div className="authIntro">
          <h1>{title}</h1>
          <p>{subtitle}</p>
        </div>
        {children}
      </div>
    </div>
  );
}

export function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [admin, setAdmin] = useState<ConsoleAdmin | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [authChecking, setAuthChecking] = useState(true);
  const [authError, setAuthError] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [signingIn, setSigningIn] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const authRequestRef = useRef(0);
  const mountedRef = useRef(true);
  const sessionRef = useRef<Session | null>(null);
  const adminRef = useRef<ConsoleAdmin | null>(null);

  useEffect(() => {
    sessionRef.current = session;
  }, [session]);

  useEffect(() => {
    adminRef.current = admin;
  }, [admin]);

  useEffect(() => {
    mountedRef.current = true;

    const syncAccess = async (nextSession: Session | null) => {
      const requestId = authRequestRef.current + 1;
      authRequestRef.current = requestId;
      const currentSession = sessionRef.current;
      const currentAdmin = adminRef.current;
      const previousEmail = currentSession?.user.email?.toLowerCase() ?? null;
      const nextEmail = nextSession?.user.email?.toLowerCase() ?? null;
      const isSameAccount = previousEmail !== null && previousEmail === nextEmail;
      setSession(nextSession);

      if (!nextSession) {
        setAdmin(null);
        setAuthError('');
        setAuthChecking(false);
        setAuthReady(true);
        return;
      }

      if (!isSameAccount || !currentAdmin) {
        setAuthChecking(true);
        setAuthReady(false);
      }
      setAuthError('');
      try {
        const nextAdmin = await getCurrentConsoleAdmin();
        if (!mountedRef.current || authRequestRef.current !== requestId) {
          return;
        }
        setAdmin(nextAdmin);
        if (!nextAdmin) {
          setAuthError('当前邮箱没有控制台权限，请先运行 console-grant-admin 加入白名单。');
        }
      } catch (err) {
        if (!mountedRef.current || authRequestRef.current !== requestId) {
          return;
        }
        if (!isSameAccount || !currentAdmin) {
          setAdmin(null);
          setAuthError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!mountedRef.current || authRequestRef.current !== requestId) {
          return;
        }
        if (!isSameAccount || !currentAdmin) {
          setAuthChecking(false);
          setAuthReady(true);
        }
      }
    };

    getCurrentSession()
      .then((nextSession) => syncAccess(nextSession))
      .catch((err) => {
        if (!mountedRef.current) {
          return;
        }
        setSession(null);
        setAdmin(null);
        setAuthChecking(false);
        setAuthReady(true);
        setAuthError(err instanceof Error ? err.message : String(err));
      });

    const unsubscribe = onConsoleAuthStateChange((nextSession) => {
      void syncAccess(nextSession);
    });

    return () => {
      mountedRef.current = false;
      unsubscribe();
    };
  }, []);

  async function handleSignIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSigningIn(true);
    setAuthError('');
    try {
      await signInWithPassword(email, password);
      setPassword('');
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : String(err));
    } finally {
      if (mountedRef.current) {
        setSigningIn(false);
      }
    }
  }

  async function handleSignOut() {
    setSigningOut(true);
    try {
      await signOutLocal();
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : String(err));
    } finally {
      if (mountedRef.current) {
        setSigningOut(false);
      }
    }
  }

  if (!authReady || authChecking) {
    return (
      <AuthShell title="验证控制台访问权限" subtitle="正在检查 本地登录状态和单账号权限。">
        <div className="emptyState">正在验证，请稍候。</div>
      </AuthShell>
    );
  }

  if (!session) {
    return (
      <AuthShell title="登录控制台" subtitle="使用本地单账号密码登录。">
        <form className="authForm" onSubmit={handleSignIn}>
          <label>
            <span>邮箱</span>
            <input
              type="email"
              autoComplete="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="name@example.com"
            />
          </label>
          <label>
            <span>密码</span>
            <input
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="请输入密码"
            />
          </label>
          {authError && <div className="notice error">{authError}</div>}
          <button className="primaryButton authSubmit" type="submit" disabled={signingIn}>
            登录
          </button>
        </form>
      </AuthShell>
    );
  }

  if (!admin) {
    return (
      <AuthShell title="已登录，但没有控制台权限" subtitle="当前账号已通过身份验证，但不在管理员白名单中。">
        <div className="authMeta">
          <strong>当前账号</strong>
          <span>{session.user.email ?? '-'}</span>
        </div>
        {authError && <div className="notice error">{authError}</div>}
        <button className="secondaryButton" type="button" onClick={() => void handleSignOut()} disabled={signingOut}>
          退出登录
        </button>
      </AuthShell>
    );
  }

  return <ConsoleApp adminEmail={admin.email} onSignOut={handleSignOut} signingOut={signingOut} />;
}

function ConsoleApp({ adminEmail, onSignOut, signingOut }: ConsoleAppProps) {
  const [settings, setSettings] = useState<Settings>(emptySettings);
  const [binanceSquareSettings, setBinanceSquareSettings] = useState<BinanceSquareSettings>(emptyBinanceSquareSettings);
  const [nonMainstreamSettings, setNonMainstreamSettings] = useState<NonMainstreamSettings>(emptyNonMainstreamSettings);
  const [publisherRules, setPublisherRules] = useState<PublisherRuleConfig>(emptyPublisherRuleConfig);
  const [publisherPromptPreview, setPublisherPromptPreview] = useState('');
  const [publisherLoadWarning, setPublisherLoadWarning] = useState('');
  const [pipelineTiming, setPipelineTiming] = useState<PipelineTimingDashboard>(emptyPipelineTimingDashboard);
  const [gateMarket, setGateMarket] = useState<GateMarketDashboard | null>(null);
  const [stockMarket, setStockMarket] = useState<StockMarketDashboard | null>(null);
  const [memeColumn, setMemeColumn] = useState<'digest' | 'daily_hot' | 'kol_zero'>('digest');
  const [memeDashboard, setMemeDashboard] = useState<MemeDashboard | null>(null);
  const [jin10Settings, setJin10Settings] = useState<Jin10Settings>(emptyJin10Settings);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [binanceSquareAccounts, setBinanceSquareAccounts] = useState<BinanceSquareAccount[]>([]);
  const [binanceSquareAttempts, setBinanceSquareAttempts] = useState<BinanceSquareAttempt[]>([]);
  const [nonMainstreamSources, setNonMainstreamSources] = useState<NonMainstreamSource[]>([]);
  const [proxyPoolState, setProxyPoolState] = useState<ProxyPoolState | null>(null);
  const [attempts, setAttempts] = useState<Attempt[]>([]);
  const [processingTasks, setProcessingTasks] = useState<TaskItem[]>([]);
  const [processingTaskPage, setProcessingTaskPage] = useState(0);
  const [hasNextProcessingTaskPage, setHasNextProcessingTaskPage] = useState(false);
  const [jin10Tasks, setJin10Tasks] = useState<TaskItem[]>([]);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const requestedView = new URLSearchParams(window.location.search).get('view');
  const initialView = resolveInitialView(requestedView);
  const [view, setView] = useState<ConsoleView>(initialView);
  const [jin10MenuOpen, setJin10MenuOpen] = useState(initialView === 'macro_newsflash' || initialView === 'jin10_scheduled');
  const [newsflashRefreshToken, setNewsflashRefreshToken] = useState(0);
  const [businessNewsRefreshToken, setBusinessNewsRefreshToken] = useState(0);
  const [xAgentRefreshToken, setXAgentRefreshToken] = useState(0);
  const [aiReviewRefreshToken, setAIReviewRefreshToken] = useState(0);
  const [systemInformationRefreshToken, setSystemInformationRefreshToken] = useState(0);
  const [macroNewsflashRefreshToken, setMacroNewsflashRefreshToken] = useState(0);
  const [lastSourceManagementView, setLastSourceManagementView] = useState<SourceManagementView>('x');
  const [loading, setLoading] = useState(true);
  const [loadingProcessingTasks, setLoadingProcessingTasks] = useState(true);
  const [loadingPipelineTiming, setLoadingPipelineTiming] = useState(true);
  const [loadingGateMarket, setLoadingGateMarket] = useState(true);
  const [loadingStockMarket, setLoadingStockMarket] = useState(true);
  const [loadingMeme, setLoadingMeme] = useState(true);
  const [loadingNonMainstream, setLoadingNonMainstream] = useState(true);
  const [loadingPublisher, setLoadingPublisher] = useState(true);
  const [loadingJin10, setLoadingJin10] = useState(true);
  const [loadingWhaleWatch, setLoadingWhaleWatch] = useState(true);
  const [savingSettings, setSavingSettings] = useState(false);
  const [savingNonMainstreamSettings, setSavingNonMainstreamSettings] = useState(false);
  const [savingPublisherSettings, setSavingPublisherSettings] = useState(false);
  const [savingJin10Settings, setSavingJin10Settings] = useState(false);
  const [newAccount, setNewAccount] = useState({
    username_or_url: '',
    display_name: '',
    write_name: '',
    interval_seconds: '',
    monitor_group: 'high' as AccountMonitorGroup,
    is_ai_source: false,
  });
  const [newBinanceSquareUrl, setNewBinanceSquareUrl] = useState('');
  const [promptTemplates, setPromptTemplates] = useState<PromptTemplate[]>([]);
  const [whaleAddresses, setWhaleAddresses] = useState<WhaleWatchAddress[]>([]);
  const [whaleStates, setWhaleStates] = useState<WhaleWatchChainState[]>([]);
  const [whaleActivities, setWhaleActivities] = useState<WhaleWatchActivity[]>([]);
  const [newWhaleAddress, setNewWhaleAddress] = useState({ address: '', label: '' });
  const [savingWhaleAddress, setSavingWhaleAddress] = useState(false);
  const [selectedPromptKey, setSelectedPromptKey] = useState('');
  const [promptVersions, setPromptVersions] = useState<PromptVersion[]>([]);
  const [promptContent, setPromptContent] = useState('');
  const [promptNote, setPromptNote] = useState('');
  const [featureModeText, setFeatureModeText] = useState('');
  const [knownTitleSubjectsDraft, setKnownTitleSubjectsDraft] = useState('');
  const [savingPrompt, setSavingPrompt] = useState(false);
  const [updatingPromptFeatureMode, setUpdatingPromptFeatureMode] = useState(false);
  const [savingKnownTitleSubjects, setSavingKnownTitleSubjects] = useState(false);
  const [deletingPromptVersionId, setDeletingPromptVersionId] = useState<number | null>(null);
  const [exclusionGroups, setExclusionGroups] = useState<SourceExclusionRuleGroup[]>([]);
  const [savingExclusionGroup, setSavingExclusionGroup] = useState(false);
  const [runtimeRules, setRuntimeRules] = useState<RuntimeRulesPayload>(emptyRuntimeRules);
  const [blockbeatsKeyConfig, setBlockbeatsKeyConfig] = useState<BlockbeatsKeyConfig>(emptyBlockbeatsKeyConfig);
  const [blockbeatsKeyDraft, setBlockbeatsKeyDraft] = useState('');
  const [savingBlockbeatsKey, setSavingBlockbeatsKey] = useState(false);
  const [taskOverviewFilter, setTaskOverviewFilter] = useState<TaskOverviewFilter>('all');
  const [taskOverviewQuery, setTaskOverviewQuery] = useState('');
  const loadedViewsRef = useRef<Set<string>>(new Set());
  const stockMarketRequestRef = useRef(false);

  const enabledCount = useMemo(() => accounts.filter((account) => account.enabled).length, [accounts]);
  const highFrequencyAccounts = useMemo(
    () => accounts.filter((account) => (account.monitor_group || 'high') === 'high'),
    [accounts],
  );
  const lowFrequencyAccounts = useMemo(
    () => accounts.filter((account) => account.monitor_group === 'low'),
    [accounts],
  );
  const enabledBinanceSquareCount = useMemo(
    () => binanceSquareAccounts.filter((account) => account.enabled).length,
    [binanceSquareAccounts],
  );
  const enabledNonMainstreamCount = useMemo(
    () => nonMainstreamSources.filter((source) => source.enabled && source.source_group === 'external_media').length,
    [nonMainstreamSources],
  );
  const enabledAiSourceCount = useMemo(
    () => nonMainstreamSources.filter((source) => source.enabled && source.source_group === 'ai_source').length,
    [nonMainstreamSources],
  );
  const enabledMixedSourceCount = useMemo(
    () => nonMainstreamSources.filter((source) => source.enabled && source.source_group === 'mixed_source').length,
    [nonMainstreamSources],
  );
  const externalMediaSources = useMemo(
    () => nonMainstreamSources.filter((source) => source.source_group === 'external_media'),
    [nonMainstreamSources],
  );
  const aiSources = useMemo(
    () => nonMainstreamSources.filter((source) => source.source_group === 'ai_source'),
    [nonMainstreamSources],
  );
  const mixedSources = useMemo(
    () => nonMainstreamSources.filter((source) => source.source_group === 'mixed_source'),
    [nonMainstreamSources],
  );
  const sourceManagementActive = isSourceManagementView(view);
  const sourceManagementView: SourceManagementView = isSourceManagementView(view) ? view : lastSourceManagementView;
  const sourceManagementLabel =
    sourceManagementView === 'source_health'
      ? '失效一览表'
      : sourceManagementView === 'x'
      ? 'X'
      : sourceManagementView === 'telegram' ? 'Telegram'
      : sourceManagementView === 'binance_square'
        ? '币安广场'
      : sourceManagementView === 'non_mainstream'
        ? 'Crypto信源'
        : sourceManagementView === 'ai_source'
          ? 'AI信源'
          : sourceManagementView === 'mixed_source'
            ? '混合信源'
            : '律动key';
  const failedSourcesOverviewCount = useMemo(
    () =>
      nonMainstreamSources.filter((s) => s.enabled && (Boolean(s.last_error) || Boolean(s.proxy_enabled))).length +
      accounts.filter((a) => a.enabled && Boolean(a.last_error)).length +
      binanceSquareAccounts.filter((a) => a.enabled && Boolean(a.last_error)).length,
    [nonMainstreamSources, accounts, binanceSquareAccounts],
  );
  const sourceManagementSummary =
    sourceManagementView === 'source_health'
      ? `异常/代理中 ${failedSourcesOverviewCount} 个 · 网站 ${nonMainstreamSources.length} / X ${accounts.length} / 币安广场 ${binanceSquareAccounts.length}`
      : sourceManagementView === 'x'
      ? `${enabledCount} 个启用 X 账号 · 全局 ${settings.global_interval_seconds}s · 抓取频率 / 写作名 / AI标签`
      : sourceManagementView === 'telegram' ? '个人频道 · 写作名'
      : sourceManagementView === 'binance_square'
        ? `${binanceSquareSettings.enabled ? '总开关已打开' : '总开关关闭'} · ${enabledBinanceSquareCount} 个启用账号 · 固定 180s`
      : sourceManagementView === 'non_mainstream'
        ? `${enabledNonMainstreamCount} 个启用站点 · 全局 ${nonMainstreamSettings.global_interval_seconds}s · 全文 / 标题提醒`
        : sourceManagementView === 'ai_source'
          ? `${enabledAiSourceCount} 个启用站点 · 默认 300s · AI/半导体全文链路`
          : sourceManagementView === 'mixed_source'
            ? `${enabledMixedSourceCount} 个启用站点 · 全局 ${nonMainstreamSettings.global_interval_seconds}s · 轻量 AI 分流`
            : `${blockbeatsStatusLabel(blockbeatsKeyConfig.status)} · Linux 本地 JSON`;
  const enabledRegularRuleCount = useMemo(
    () => publisherRules.regular.allow_rules.filter((rule) => rule.enabled).length + publisherRules.regular.deny_rules.filter((rule) => rule.enabled).length,
    [publisherRules],
  );
  const visibleProcessingTasks = useMemo(
    () => filterTaskOverview(processingTasks, taskOverviewFilter, taskOverviewQuery),
    [processingTasks, taskOverviewFilter, taskOverviewQuery],
  );

  useEffect(() => {
    if (isSourceManagementView(view)) {
      setLastSourceManagementView(view);
    }
  }, [view]);

  function updateSetting<K extends keyof Pick<Settings, 'global_interval_seconds' | 'max_concurrency' | 'jitter_seconds'>>(
    key: K,
    value: string,
  ) {
    setSettings((current) => ({
      ...current,
      [key]: Number(value),
    }));
  }

  function updateNonMainstreamSetting<K extends keyof Pick<NonMainstreamSettings, 'global_interval_seconds' | 'jitter_seconds'>>(
    key: K,
    value: string,
  ) {
    setNonMainstreamSettings((current) => ({
      ...current,
      [key]: Number(value),
    }));
  }

  async function loadAll() {
    setError('');
    const dashboard = await loadDashboard();
    setSettings(dashboard.settings);
    setAccounts(dashboard.accounts);
    setAttempts(dashboard.attempts);
    setLoading(false);
  }

  async function loadBinanceSquareAll() {
    setError('');
    const dashboard = await loadBinanceSquareDashboard();
    setBinanceSquareSettings(dashboard.settings);
    setBinanceSquareAccounts(dashboard.accounts);
    setBinanceSquareAttempts(dashboard.attempts);
  }

  async function loadNonMainstreamAll() {
    setError('');
    const dashboard: NonMainstreamDashboardPayload = await loadNonMainstreamDashboard();
    setNonMainstreamSettings(dashboard.settings);
    setNonMainstreamSources(dashboard.sources);
    setProxyPoolState(dashboard.proxyPool);
    setLoadingNonMainstream(false);
  }

  async function loadProcessingTasks(nextPage = processingTaskPage) {
    setError('');
    setLoadingProcessingTasks(true);
    try {
      const result = await listProcessingTaskPage(processingTaskSources, nextPage, 50);
      if (nextPage > 0 && result.tasks.length === 0) {
        const previousPage = nextPage - 1;
        setProcessingTaskPage(previousPage);
        await loadProcessingTasks(previousPage);
        return;
      }
      setProcessingTasks(result.tasks);
      setHasNextProcessingTaskPage(result.hasNextPage);
    } finally {
      setLoadingProcessingTasks(false);
    }
  }

  async function loadPipelineTiming() {
    setError('');
    setLoadingPipelineTiming(true);
    try {
      const dashboard = await getPipelineTimingDashboard();
      setPipelineTiming(dashboard);
    } finally {
      setLoadingPipelineTiming(false);
    }
  }

  async function loadGateMarket() {
    setError('');
    setLoadingGateMarket(true);
    try {
      setGateMarket(await getGateMarketDashboard());
    } finally {
      setLoadingGateMarket(false);
    }
  }

  async function loadStockMarket() {
    if (stockMarketRequestRef.current) return;
    stockMarketRequestRef.current = true;
    setError('');
    setLoadingStockMarket(true);
    try {
      setStockMarket(await getStockMarketDashboard());
    } finally {
      stockMarketRequestRef.current = false;
      setLoadingStockMarket(false);
    }
  }

  async function loadMemeDashboard(column: 'digest' | 'daily_hot' | 'kol_zero' = memeColumn) {
    setError('');
    setLoadingMeme(true);
    try {
      setMemeDashboard(await getMemeDashboard(column));
    } finally {
      setLoadingMeme(false);
    }
  }

  async function loadPublisherAll() {
    setError('');
    setPublisherLoadWarning('');
    try {
      const payload = await getPublisherRuleConfig();
      setPublisherRules(payload.config);
      setPublisherPromptPreview(payload.prompt_text);
      setLoadingPublisher(false);
      return;
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      try {
        const snapshot = await getPublisherRuleConfigSnapshot();
        if (snapshot) {
          setPublisherRules(snapshot.config);
          setPublisherPromptPreview(snapshot.prompt_text);
          setPublisherLoadWarning(`发布者接口加载失败，已回退显示 本地数据库快照：${message}`);
          setLoadingPublisher(false);
          return;
        }
      } catch (snapshotErr) {
        const snapshotMessage = snapshotErr instanceof Error ? snapshotErr.message : String(snapshotErr);
        setPublisherLoadWarning(`发布者接口与快照加载均失败：${message}；快照错误：${snapshotMessage}`);
        setLoadingPublisher(false);
        throw err;
      }
      setPublisherLoadWarning(`发布者接口加载失败，当前显示本地默认规则：${message}`);
      setLoadingPublisher(false);
    }
  }

  async function loadJin10All() {
    setError('');
    const [nextSettings, nextTasks] = await Promise.all([getJin10Settings(), listRecentJin10Tasks(30)]);
    setJin10Settings(nextSettings);
    setJin10Tasks(nextTasks);
    setLoadingJin10(false);
  }

  async function loadWhaleWatchAll() {
    setError('');
    const dashboard = await loadWhaleWatchDashboard();
    setWhaleAddresses(dashboard.addresses);
    setWhaleStates(dashboard.states);
    setWhaleActivities(dashboard.activities);
    setLoadingWhaleWatch(false);
  }

  async function loadPrompts(nextSelectedKey?: string) {
    setError('');
    const [allTemplates, rules, knownSubjects] = await Promise.all([
      listPromptTemplates(),
      getRuntimeRules(),
      getKnownTitleSubjects(),
    ]);
    const templates = visiblePromptTemplates(allTemplates);
    setRuntimeRules(rules);
    setPromptTemplates(templates);
    setKnownTitleSubjectsDraft((knownSubjects.names || []).join('、'));
    const requestedKey = nextSelectedKey || new URLSearchParams(window.location.search).get('prompt_key') || selectedPromptKey;
    const key = templates.some((template) => template.template_key === requestedKey)
      ? requestedKey || ''
      : templates[0]?.template_key || '';
    setSelectedPromptKey(key);
    if (!key) {
      setPromptVersions([]);
      setPromptContent('');
      setFeatureModeText('');
      return;
    }
    const versions = await listPromptVersions(key);
    setPromptVersions(versions);
    const template = templates.find((item) => item.template_key === key);
    const activeId = template?.active_version_id;
    const active = versions.find((version) => version.id === activeId) || versions[0];
    setPromptContent(active?.content ?? '');
    setFeatureModeText(template?.feature_mode_text ?? '');
    setPromptNote('');
  }

  async function loadCompetitorKeywords() {
    setError('');
    const groups = await listSourceExclusionRuleGroups();
    setExclusionGroups(groups);
  }

  async function loadBlockbeatsKey() {
    setError('');
    const blockbeatsConfig = await getBlockbeatsKeyConfig();
    setBlockbeatsKeyConfig(blockbeatsConfig);
    setBlockbeatsKeyDraft(blockbeatsConfig.api_key);
  }

  useEffect(() => {
    const loadCurrentView = async () => {
      if (loadedViewsRef.current.has(view)) {
        return;
      }
      loadedViewsRef.current.add(view);
      switch (view) {
        case 'x':
          await loadAll();
          return;
        case 'binance_square':
          await loadBinanceSquareAll();
          return;
        case 'tasks':
        case 'system_information':
        case 'system_health':
        case 'scheduled_brief':
          return;
        case 'timing':
          await loadPipelineTiming();
          return;
        case 'gate_market':
          await loadGateMarket();
          return;
        case 'stock_market':
          await loadStockMarket();
          return;
        case 'meme':
          await loadMemeDashboard();
          return;
        case 'source_health':
          await Promise.all([loadAll(), loadBinanceSquareAll(), loadNonMainstreamAll()]);
          return;
        case 'non_mainstream':
        case 'ai_source':
        case 'mixed_source':
          await loadNonMainstreamAll();
          return;
        case 'blockbeats_key':
          await loadBlockbeatsKey();
          return;
        case 'publisher':
          await loadPublisherAll();
          return;
        case 'jin10':
          await loadJin10All();
          return;
        case 'whale':
          await loadWhaleWatchAll();
          return;
        case 'prompts':
          await loadPrompts();
          return;
        case 'competitor':
          await loadCompetitorKeywords();
          return;
        case 'x_agent':
        case 'ai_review':
        case 'emergency_publish':
        case 'workflow':
        default:
          return;
      }
    };

    loadCurrentView().catch((err: Error) => {
      setError(err.message);
      setLoading(false);
      setLoadingProcessingTasks(false);
      setLoadingPipelineTiming(false);
      setLoadingGateMarket(false);
      setLoadingStockMarket(false);
      setLoadingMeme(false);
      setLoadingNonMainstream(false);
      setLoadingPublisher(false);
      setLoadingJin10(false);
      setLoadingWhaleWatch(false);
    });
  }, [view]);

  useEffect(() => {
    if (view !== 'stock_market') return;
    void loadStockMarket().catch((err: Error) => setError(err.message));
    const timer = window.setInterval(() => {
      void loadStockMarket().catch((err: Error) => setError(err.message));
    }, 30_000);
    return () => window.clearInterval(timer);
  }, [view]);

  async function saveSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSavingSettings(true);
    setError('');
    const form = new FormData(event.currentTarget);
    try {
      const updated = await updateSettings({
        global_interval_seconds: Number(form.get('global_interval_seconds')),
        max_concurrency: Number(form.get('max_concurrency')),
        jitter_seconds: Number(form.get('jitter_seconds')),
      });
      setSettings(updated);
      setMessage('设置已保存');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingSettings(false);
    }
  }

  async function saveNonMainstreamSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSavingNonMainstreamSettings(true);
    setError('');
    const form = new FormData(event.currentTarget);
    try {
      const updated = await updateNonMainstreamSettings({
        global_interval_seconds: Number(form.get('global_interval_seconds')),
        jitter_seconds: Number(form.get('jitter_seconds')),
      });
      setNonMainstreamSettings(updated);
      setMessage('Crypto信源设置已保存');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingNonMainstreamSettings(false);
    }
  }

  async function savePublisherRules() {
    setSavingPublisherSettings(true);
    setError('');
    try {
      const updated = await savePublisherRuleConfig(normalizePublisherRulesForSave(publisherRules));
      setPublisherRules(updated.config);
      setPublisherPromptPreview(updated.prompt_text);
      setMessage('发布者配置已保存');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingPublisherSettings(false);
    }
  }

  async function saveJin10Settings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSavingJin10Settings(true);
    setError('');
    const form = new FormData(event.currentTarget);
    try {
      const headersText = String(form.get('request_headers') || '{}');
      const parsedHeaders = JSON.parse(headersText) as Record<string, string>;
      if (!parsedHeaders || typeof parsedHeaders !== 'object' || Array.isArray(parsedHeaders)) {
        throw new Error('headers 必须是 JSON 对象');
      }
      const updated = await updateJin10Settings({
        enabled: form.get('enabled') === 'on',
        interval_seconds: Number(form.get('interval_seconds')),
        endpoint_url: String(form.get('endpoint_url') || jin10Settings.endpoint_url).trim(),
        channel: String(form.get('channel') || '').trim() || null,
        request_headers: parsedHeaders,
      });
      setJin10Settings(updated);
      setMessage('金十配置已保存');
      await loadJin10All();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingJin10Settings(false);
    }
  }

  function switchView(nextView: typeof view) {
    setView(nextView);
    const params = new URLSearchParams(window.location.search);
    params.set('view', nextView);
    if (nextView !== 'workflow') params.delete('item_id');
    window.history.replaceState({}, '', `${window.location.pathname}?${params.toString()}${window.location.hash}`);
  }

  function openWorkflowPath(itemId: string) {
    const params = new URLSearchParams(window.location.search);
    params.set('view', 'workflow');
    params.set('item_id', itemId);
    window.history.replaceState({}, '', `${window.location.pathname}?${params.toString()}${window.location.hash}`);
    setView('workflow');
  }

  function openHyperliquidPrompt(templateKey: string) {
    const params = new URLSearchParams(window.location.search);
    params.set('view', 'prompts');
    params.set('prompt_key', templateKey);
    window.history.replaceState({}, '', `${window.location.pathname}?${params.toString()}${window.location.hash}`);
    setSelectedPromptKey(templateKey);
    switchView('prompts');
  }

  async function addAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError('');
    const body = {
      username_or_url: newAccount.username_or_url,
      display_name: newAccount.display_name || null,
      write_name: newAccount.write_name || null,
      interval_seconds: newAccount.interval_seconds ? Number(newAccount.interval_seconds) : null,
      enabled: true,
      is_ai_source: newAccount.is_ai_source,
      monitor_group: newAccount.monitor_group,
    };
    try {
      await createAccount(body);
      setNewAccount({ username_or_url: '', display_name: '', write_name: '', interval_seconds: '', monitor_group: 'high', is_ai_source: false });
      setMessage('X 账号已保存');
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function patchAccount(account: Account, patch: AccountPatch) {
    setError('');
    try {
      await updateAccount(account.id, patch);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function addBinanceSquareAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError('');
    try {
      await createBinanceSquareAccount(newBinanceSquareUrl);
      setNewBinanceSquareUrl('');
      setMessage('币安广场账号已保存；总开关与服务仍需同时开启才会监控');
      await loadBinanceSquareAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function toggleBinanceSquareMonitoring() {
    setError('');
    try {
      const enabled = !binanceSquareSettings.enabled;
      setBinanceSquareSettings(await updateBinanceSquareEnabled(enabled));
      setMessage(enabled ? '总开关已打开；还需运维启动服务才会开始监控' : '币安广场监控总开关已关闭');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function patchBinanceSquareAccount(account: BinanceSquareAccount, patch: BinanceSquareAccountPatch) {
    setError('');
    try {
      await updateBinanceSquareAccount(account.id, patch);
      await loadBinanceSquareAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function removeBinanceSquareAccount(account: BinanceSquareAccount) {
    setError('');
    try {
      await deleteBinanceSquareAccount(account.id);
      await loadBinanceSquareAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function patchNonMainstreamSource(source: NonMainstreamSource, enabled: boolean) {
    setError('');
    try {
      await updateNonMainstreamSource(source.id, { enabled });
      await loadNonMainstreamAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function renameNonMainstreamSource(source: NonMainstreamSource, displayName: string) {
    setError('');
    try {
      await updateNonMainstreamSource(source.id, { display_name: displayName.trim() });
      await loadNonMainstreamAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function resetNonMainstreamSourceProxy(source: NonMainstreamSource) {
    setError('');
    try {
      await updateNonMainstreamSource(source.id, { proxy_enabled: false });
      await loadNonMainstreamAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function deleteAccount(account: Account) {
    setError('');
    try {
      await deleteLocalAccount(account.id);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function addWhaleAddress(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (savingWhaleAddress) {
      return;
    }
    setSavingWhaleAddress(true);
    setError('');
    try {
      await createWhaleWatchAddress({ ...newWhaleAddress, enabled: true });
      setNewWhaleAddress({ address: '', label: '' });
      setMessage('巨鲸地址已保存');
      await loadWhaleWatchAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingWhaleAddress(false);
    }
  }

  async function patchWhaleAddress(address: WhaleWatchAddress, patch: WhaleWatchAddressPatch) {
    setError('');
    try {
      await updateWhaleWatchAddress(address.id, patch);
      await loadWhaleWatchAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function removeWhaleAddress(address: WhaleWatchAddress) {
    setError('');
    try {
      await deleteWhaleWatchAddress(address.id);
      await loadWhaleWatchAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function selectPrompt(templateKey: string) {
    await loadPrompts(templateKey);
  }

  async function savePromptVersion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedPromptKey) return;
    setSavingPrompt(true);
    setError('');
    try {
      const version = await createPromptVersion(selectedPromptKey, promptContent, promptNote || null);
      await publishPromptVersion(selectedPromptKey, version.id);
      setMessage(`Prompt 已发布为 v${version.version_number}`);
      await loadPrompts(selectedPromptKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingPrompt(false);
    }
  }

  async function publishExistingVersion(version: PromptVersion) {
    setError('');
    try {
      await publishPromptVersion(version.template_key, version.id);
      setMessage(`已发布 v${version.version_number}`);
      await loadPrompts(version.template_key);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function togglePromptFeatureMode(enabled: boolean) {
    if (!selectedPromptKey) return;
    setUpdatingPromptFeatureMode(true);
    setError('');
    try {
      await updatePromptTemplateFeatureMode(selectedPromptKey, enabled, featureModeText);
      setMessage(enabled ? '已开启特色模式' : '已关闭特色模式');
      await loadPrompts(selectedPromptKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setUpdatingPromptFeatureMode(false);
    }
  }

  async function saveFeatureModeText() {
    const selected = promptTemplates.find((template) => template.template_key === selectedPromptKey);
    if (!selected) return;
    setUpdatingPromptFeatureMode(true);
    setError('');
    try {
      await updatePromptTemplateFeatureMode(selected.template_key, selected.feature_mode_enabled, featureModeText);
      setMessage('特色模式文本已保存');
      await loadPrompts(selected.template_key);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setUpdatingPromptFeatureMode(false);
    }
  }

  async function saveKnownTitleSubjectDraft() {
    setSavingKnownTitleSubjects(true);
    setError('');
    try {
      const saved = await saveKnownTitleSubjects(normalizeKnownTitleSubjectDraft(knownTitleSubjectsDraft));
      setKnownTitleSubjectsDraft((saved.names || []).join('、'));
      setRuntimeRules(await getRuntimeRules());
      setMessage('知名人物名单已保存');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingKnownTitleSubjects(false);
    }
  }

  async function removePromptVersion(version: PromptVersion) {
    const confirmed = window.confirm(
      version.id === promptTemplates.find((item) => item.template_key === version.template_key)?.active_version_id
        ? `确认删除当前生效的 v${version.version_number} 吗？删除后会自动切换到剩余最新版本。`
        : `确认删除 v${version.version_number} 吗？`,
    );
    if (!confirmed) return;

    setDeletingPromptVersionId(version.id);
    setError('');
    try {
      await deletePromptVersion(version.template_key, version.id);
      setMessage(`已删除 v${version.version_number}`);
      await loadPrompts(version.template_key);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setDeletingPromptVersionId(null);
    }
  }

  async function saveExclusionGroup(id: number | null, input: SourceExclusionRuleGroupInput): Promise<number> {
    setSavingExclusionGroup(true);
    setError('');
    try {
      const saved = id === null
        ? await createSourceExclusionRuleGroup(input)
        : await updateSourceExclusionRuleGroup(id, input);
      setMessage('排除规则组已保存');
      await loadCompetitorKeywords();
      return saved.id;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingExclusionGroup(false);
    }
    return id ?? 0;
  }

  async function saveBlockbeatsKeyConfig(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSavingBlockbeatsKey(true);
    setError('');
    try {
      const saved = await saveBlockbeatsKey(blockbeatsKeyDraft);
      setBlockbeatsKeyConfig(saved);
      setBlockbeatsKeyDraft(saved.api_key);
      setMessage('BlockBeats API Key 已保存');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingBlockbeatsKey(false);
    }
  }

  async function removeExclusionGroup(group: SourceExclusionRuleGroup) {
    setError('');
    try {
      await deleteSourceExclusionRuleGroup(group.id);
      await loadCompetitorKeywords();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  const productLabel =
    sourceManagementActive
      ? 'Source Management'
      : view === 'tasks'
        ? 'Cycle Monitor'
      : view === 'newsflash'
        ? 'Newsflash Operations'
      : view === 'business_news'
        ? 'Business News'
      : view === 'ai_review'
        ? 'AI Review'
      : view === 'emergency_publish'
        ? '紧急发布台'
      : view === 'ai_text_self_upgrade'
        ? '浮士德'
      : view === 'dedupe'
        ? 'AI Duplicate Check'
      : view === 'timing'
        ? 'Timing'
      : view === 'hyperliquid_news'
        ? 'Hyperliquid Monitor'
      : view === 'gate_market'
        ? 'Gate Market'
      : view === 'stock_market'
        ? 'Stock Market'
      : view === 'meme'
        ? 'Meme Express'
      : view === 'predict_market'
        ? 'Prediction Markets'
      : view === 'x_agent'
        ? 'X Agent'
      : view === 'publisher'
        ? 'Publisher'
      : view === 'jin10'
        ? 'Jin10'
      : view === 'workflow'
        ? 'Workflow'
        : view === 'whale'
          ? 'Whale Watch'
        : view === 'prompts'
          ? 'Prompt及规则管理'
        : '排除词';
  const titleLabel =
    sourceManagementActive
      ? '信源管理'
      : view === 'scheduled_brief'
        ? '定时行情简报'
      : view === 'macro_newsflash'
        ? '美国数据追踪'
      : view === 'jin10_scheduled'
        ? '定时事件追踪'
      : view === 'system_health'
        ? '运行健康'
      : view === 'tasks' || view === 'system_information'
        ? '全量信息流'
      : view === 'newsflash'
        ? 'Odaily快讯总览'
      : view === 'business_news'
        ? '商务快讯'
      : view === 'ai_review'
        ? 'AI 审阅'
      : view === 'emergency_publish'
        ? '紧急发布台'
      : view === 'system_review'
        ? '系统巡检问题'
      : view === 'ai_text_self_upgrade'
        ? '浮士德'
      : view === 'dedupe'
        ? 'AI查重'
      : view === 'timing'
        ? '耗时看板'
      : view === 'hyperliquid_news'
        ? 'Hyperliquid监测'
      : view === 'gate_market'
        ? 'Gate行情播报'
      : view === 'stock_market'
        ? '股票行情播报'
      : view === 'meme'
        ? 'Meme速递'
      : view === 'predict_market'
        ? '预测市场'
      : view === 'x_agent'
        ? 'X Agent'
      : view === 'publisher'
        ? '发布者控制台'
      : view === 'jin10'
        ? '金十监控'
      : view === 'workflow'
        ? '流程展示'
        : view === 'whale'
        ? '巨鲸'
      : view === 'prompts'
        ? 'Prompt及规则管理'
        : '排除词';
  const subtitle =
    sourceManagementActive
      ? `当前子页：${sourceManagementLabel} · ${sourceManagementSummary}`
      : view === 'scheduled_brief'
        ? '现有调度、最近执行结果与稿件'
      : view === 'macro_newsflash'
        ? '美国宏观指标发布时间、数据采集和直发状态'
      : view === 'jin10_scheduled'
        ? '按排程追踪金十快讯'
      : view === 'system_health'
        ? 'Worker 心跳、数据接入和信息流投影状态'
      : view === 'tasks' || view === 'system_information'
        ? '跨业务处理记录、结果与证据'
      : view === 'newsflash'
        ? '快讯、排班、值班绩效、贡献和首发事件统一工作区'
      : view === 'business_news'
        ? '商务群消息、AI 分类、脱水和挂后台结果'
      : view === 'ai_review'
        ? '竞品先发及未覆盖事件的原始信源审阅'
      : view === 'emergency_publish'
        ? '人工提交快讯，执行编写者2格式整理后直接发布'
      : view === 'system_review'
        ? '渠道覆盖、产出质量、规则和故障恢复的异步证据审阅'
      : view === 'ai_text_self_upgrade'
        ? '文本与事实审核意见的第三方复核'
      : view === 'dedupe'
        ? '粘贴一段快讯内容，检索疑似重复的已发布快讯和运行中候选'
      : view === 'timing'
        ? `本地快照${pipelineTiming.generated_at ? ` · ${fmtTime(pipelineTiming.generated_at)}` : '生成中'} · 每小时刷新`
      : view === 'hyperliquid_news'
        ? '硬规则事件、地址属性与写作流程 · 强制挂后台'
      : view === 'gate_market'
        ? `${gateMarket?.symbols.length || 0} 个标的 · ${gateMarket?.mode === 'live' ? '正式发布' : '后台生成'} · 只读`
      : view === 'stock_market'
        ? `${stockMarket?.contract_count || 0} 个合约 · 每${stockMarket?.poll_interval_seconds || 30}秒轮询 · 只读`
      : view === 'meme'
        ? `${memeDashboard?.items.length || 0} 条记录 · ${memeColumn === 'daily_hot' ? '每小时扫描 · 首次达标 · 100万美元起' : memeColumn === 'kol_zero' ? 'KOL数量为0' : '市值里程碑与社群热议'} · 只读`
      : view === 'x_agent'
        ? '热点话题、热点自动快讯、市场情绪与按头操作的独立工作区'
      : view === 'publisher'
        ? `常规${publisherRules.regular.enabled ? '已开启' : '已关闭'} · ${enabledRegularRuleCount} 条启用规则 · AI信源暂未启用`
      : view === 'jin10'
        ? `${jin10Settings.enabled ? '已开启' : '已关闭'} · ${jin10Settings.interval_seconds}s`
      : view === 'workflow'
        ? '自动化主链路全景 · 分流、查重、发布后审核一图看清'
      : view === 'whale'
        ? `${whaleAddresses.filter((item) => item.enabled).length} 个链上地址`
      : view === 'prompts'
        ? `${promptTemplates.length} 个模板 · ${selectedPromptKey || '-'}`
        : `${exclusionGroups.filter((item) => item.enabled).length} 个启用规则组`;
  const refreshCurrent = () =>
    view === 'x'
      ? loadAll()
      : view === 'binance_square'
        ? loadBinanceSquareAll()
      : view === 'newsflash'
        ? (setNewsflashRefreshToken((value) => value + 1), Promise.resolve())
      : view === 'business_news'
        ? (setBusinessNewsRefreshToken((value) => value + 1), Promise.resolve())
      : view === 'ai_review'
        ? (setAIReviewRefreshToken((value) => value + 1), Promise.resolve())
      : view === 'emergency_publish'
        ? Promise.resolve()
      : view === 'system_review'
        ? (setSystemInformationRefreshToken((value) => value + 1), Promise.resolve())
      : view === 'ai_text_self_upgrade'
        ? (setSystemInformationRefreshToken((value) => value + 1), Promise.resolve())
      : view === 'dedupe'
        ? Promise.resolve()
      : view === 'tasks' || view === 'system_information' || view === 'system_health' || view === 'scheduled_brief'
        ? (setSystemInformationRefreshToken((value) => value + 1), Promise.resolve())
      : view === 'timing'
        ? loadPipelineTiming()
      : view === 'gate_market'
        ? loadGateMarket()
      : view === 'stock_market'
        ? loadStockMarket()
      : view === 'macro_newsflash' || view === 'jin10_scheduled'
        ? (setMacroNewsflashRefreshToken((value) => value + 1), Promise.resolve())
      : view === 'meme'
        ? loadMemeDashboard()
      : view === 'x_agent'
        ? (setXAgentRefreshToken((value) => value + 1), Promise.resolve())
      : view === 'source_health'
        ? Promise.all([loadAll(), loadBinanceSquareAll(), loadNonMainstreamAll()])
      : view === 'non_mainstream' || view === 'ai_source' || view === 'mixed_source'
        ? loadNonMainstreamAll()
      : view === 'blockbeats_key'
        ? loadBlockbeatsKey()
      : view === 'publisher'
        ? loadPublisherAll()
      : view === 'jin10'
        ? loadJin10All()
      : view === 'workflow'
        ? Promise.resolve()
      : view === 'whale'
        ? loadWhaleWatchAll()
      : view === 'prompts'
        ? loadPrompts(selectedPromptKey)
        : loadCompetitorKeywords();

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brandMark">O</div>
          <div>
            <strong>OdAIly</strong>
            <span>{productLabel}</span>
          </div>
        </div>
        <nav>
          <div className="navGroup"><span className="navGroupTitle">信息工作台</span>
            <NavButton active={view === 'system_information' || view === 'tasks'} onClick={() => switchView('system_information')} icon={<Database size={18} />}>全量信息流</NavButton>
            <NavButton active={view === 'newsflash'} onClick={() => switchView('newsflash')} icon={<Newspaper size={18} />}>Odaily快讯总览</NavButton>
            <NavButton active={view === 'business_news'} onClick={() => switchView('business_news')} icon={<MessageSquareText size={18} />}>商务快讯</NavButton>
            <NavButton active={view === 'dedupe'} onClick={() => switchView('dedupe')} icon={<Search size={18} />}>AI查重</NavButton>
          </div>
          <div className="navGroup"><span className="navGroupTitle">信源与监测</span>
            <NavButton active={isSourceManagementView(view)} onClick={() => switchView('x')} icon={<Globe2 size={18} />}>账号与网站</NavButton>
            <div className="navExpandable">
              <div className="navExpandableRow">
                <NavButton active={view === 'jin10'} onClick={() => switchView('jin10')} icon={<Radio size={18} />}>金十</NavButton>
                <button
                  className={jin10MenuOpen ? 'navExpandToggle open' : 'navExpandToggle'}
                  type="button"
                  title={jin10MenuOpen ? '收起金十子页' : '展开金十子页'}
                  aria-label={jin10MenuOpen ? '收起金十子页' : '展开金十子页'}
                  aria-expanded={jin10MenuOpen}
                  onClick={() => setJin10MenuOpen((open) => !open)}
                ><ChevronDown size={15} /></button>
              </div>
              {jin10MenuOpen && (
                <>
                  <button
                    className={view === 'macro_newsflash' ? 'navSubItem active' : 'navSubItem'}
                    type="button"
                    onClick={() => switchView('macro_newsflash')}
                  ><CalendarDays size={16} /><span>美国数据追踪</span></button>
                  <button
                    className={view === 'jin10_scheduled' ? 'navSubItem active' : 'navSubItem'}
                    type="button"
                    onClick={() => switchView('jin10_scheduled')}
                  ><CalendarDays size={16} /><span>定时事件追踪</span></button>
                </>
              )}
            </div>
            <NavButton active={view === 'whale'} onClick={() => switchView('whale')} icon={<Wallet size={18} />}>巨鲸</NavButton>
            <NavButton active={view === 'hyperliquid_news'} onClick={() => switchView('hyperliquid_news')} icon={<Wallet size={18} />}>Hyperliquid监测</NavButton>
            <NavButton active={view === 'meme'} onClick={() => switchView('meme')} icon={<Megaphone size={18} />}>Meme速递</NavButton>
            <NavButton active={view === 'predict_market'} onClick={() => switchView('predict_market')} icon={<Activity size={18} />}>预测市场</NavButton>
            <NavButton active={view === 'x_agent'} onClick={() => switchView('x_agent')} icon={<Zap size={18} />}>X Agent</NavButton>
          </div>
          <div className="navGroup"><span className="navGroupTitle">行情播报</span>
            <NavButton active={view === 'gate_market'} onClick={() => switchView('gate_market')} icon={<Activity size={18} />}>Gate行情播报</NavButton>
            <NavButton active={view === 'stock_market'} onClick={() => switchView('stock_market')} icon={<Activity size={18} />}>股票行情播报</NavButton>
            <NavButton active={view === 'scheduled_brief'} onClick={() => switchView('scheduled_brief')} icon={<Timer size={18} />}>定时行情简报</NavButton>
          </div>
          <div className="navGroup"><span className="navGroupTitle">内容与发布规则</span>
            <NavButton active={view === 'prompts'} onClick={() => switchView('prompts')} icon={<FileText size={18} />}>Prompt及规则管理</NavButton>
            <NavButton active={view === 'publisher'} onClick={() => switchView('publisher')} icon={<Send size={18} />}>发布策略</NavButton>
            <NavButton active={view === 'competitor'} onClick={() => switchView('competitor')} icon={<Ban size={18} />}>排除词</NavButton>
          </div>
          <div className="navGroup"><span className="navGroupTitle">系统运行与流程</span>
            <NavButton active={view === 'workflow'} onClick={() => switchView('workflow')} icon={<Layers3 size={18} />}>交互流程导览</NavButton>
            <NavButton active={view === 'system_health'} onClick={() => switchView('system_health')} icon={<Activity size={18} />}>运行健康</NavButton>
            <NavButton active={view === 'timing'} onClick={() => switchView('timing')} icon={<Timer size={18} />}>耗时看板</NavButton>
          </div>
          <div className="navGroup"><span className="navGroupTitle">AI质量中心</span>
            <NavButton active={view === 'ai_review'} onClick={() => switchView('ai_review')} icon={<ClipboardCheck size={18} />}>信源扩展建议</NavButton>
            <NavButton active={view === 'system_review'} onClick={() => switchView('system_review')} icon={<ClipboardCheck size={18} />}>系统巡检问题</NavButton>
            <NavButton active={view === 'ai_text_self_upgrade'} onClick={() => switchView('ai_text_self_upgrade')} icon={<ClipboardCheck size={18} />}>浮士德</NavButton>
            <NavButton active={view === 'emergency_publish'} onClick={() => switchView('emergency_publish')} icon={<Send size={18} />}>紧急发布台</NavButton>
          </div>
        </nav>
      </aside>

      <main className="content">
        <header className="topbar">
          <div>
            <h1>{titleLabel}</h1>
            <p>{subtitle}</p>
          </div>
          <div className="topbarActions">
            <div className="userBadge">
              <strong>管理员</strong>
              <span>{adminEmail}</span>
            </div>
            <button
              className="iconButton"
              type="button"
              onClick={refreshCurrent}
              title="刷新"
            >
              <RefreshCcw size={18} />
            </button>
            <button className="secondaryButton" type="button" onClick={() => void onSignOut()} disabled={signingOut}>
              退出登录
            </button>
          </div>
        </header>

        {(message || error) && (
          <div className={error ? 'notice error' : 'notice'} onAnimationEnd={() => !error && setMessage('')}>
            {error || message}
          </div>
        )}

        {sourceManagementActive && (
          <section className="sourceManagementTabsGrid" aria-label="信源管理子页">
            {[
              {
                key: 'source_health' as const,
                label: '失效一览表',
                summary: `异常/代理中 ${failedSourcesOverviewCount} 个 · 失败率与代理IP恢复状态`,
              },
              {
                key: 'x' as const,
                label: 'X',
                summary: `${enabledCount} 个启用 X 账号 · 抓取频率 / 写作名 / AI标签`,
              },
              {
                key: 'binance_square' as const,
                label: '币安广场',
                summary: `${binanceSquareSettings.enabled ? '总开关开' : '总开关关'} · ${enabledBinanceSquareCount} 个账号 · 180s`,
              },
              { key: 'telegram' as const, label: 'Telegram', summary: '个人频道 · 写作名' },
              {
                key: 'non_mainstream' as const,
                label: 'Crypto信源',
                summary: `${enabledNonMainstreamCount} 个启用站点 · 全文 / 标题提醒`,
              },
              {
                key: 'ai_source' as const,
                label: 'AI信源',
                summary: `${enabledAiSourceCount} 个启用站点 · 默认 300s`,
              },
              {
                key: 'mixed_source' as const,
                label: '混合信源',
                summary: `${enabledMixedSourceCount} 个启用站点 · 轻量 AI 分流`,
              },
              {
                key: 'blockbeats_key' as const,
                label: '律动key',
                summary: `${blockbeatsStatusLabel(blockbeatsKeyConfig.status)} · 明文本地保存`,
              },
            ].map((item) => (
              <button
                className={sourceManagementView === item.key ? 'promptTab active' : 'promptTab'}
                type="button"
                key={item.key}
                onClick={() => switchView(item.key)}
              >
                <strong>{item.label}</strong>
                <span>{item.summary}</span>
              </button>
            ))}
          </section>
        )}

        {view === 'x_agent' ? (
          <XAgentPanel refreshToken={xAgentRefreshToken} />
        ) : view === 'emergency_publish' ? (
          <Suspense fallback={<div className="aiReviewEmpty">加载紧急发布台…</div>}>
            <EmergencyPublishPanel />
          </Suspense>
        ) : view === 'ai_review' ? (
          <Suspense fallback={<div className="aiReviewEmpty">加载审阅台…</div>}>
            <AIReviewPanel refreshToken={aiReviewRefreshToken} />
          </Suspense>
        ) : view === 'system_review' ? (
          <SystemReviewPanel refreshToken={systemInformationRefreshToken} />
        ) : view === 'ai_text_self_upgrade' ? (
          <Suspense fallback={<div className="aiTextUpgradeEmpty">加载审阅案例…</div>}>
            <AITextSelfUpgradePanel refreshToken={systemInformationRefreshToken} />
          </Suspense>
        ) : view === 'newsflash' ? (
          <NewsflashOperationsPanel refreshToken={newsflashRefreshToken} />
        ) : view === 'business_news' ? (
          <BusinessNewsPanel refreshToken={businessNewsRefreshToken} />
        ) : view === 'dedupe' ? (
          <DuplicateSearchPanel />
        ) : view === 'x' ? (
          <>
            <section className="toolbarBand">
              <form className="settingsForm" onSubmit={saveSettings}>
                <label>
                  <span>全局频率</span>
                  <input
                    name="global_interval_seconds"
                    type="number"
                    min="5"
                    max="3600"
                    value={settings.global_interval_seconds}
                    onChange={(event) => updateSetting('global_interval_seconds', event.target.value)}
                  />
                </label>
                <label>
                  <span>并发</span>
                  <input
                    name="max_concurrency"
                    type="number"
                    min="1"
                    max="128"
                    value={settings.max_concurrency}
                    onChange={(event) => updateSetting('max_concurrency', event.target.value)}
                  />
                </label>
                <label>
                  <span>抖动秒</span>
                  <input
                    name="jitter_seconds"
                    type="number"
                    min="0"
                    max="300"
                    value={settings.jitter_seconds}
                    onChange={(event) => updateSetting('jitter_seconds', event.target.value)}
                  />
                </label>
                <button className="primaryButton" type="submit" disabled={savingSettings}>
                  <Save size={17} /> 保存
                </button>
              </form>
            </section>

            <section id="accounts" className="section">
              <div className="sectionHeader">
                <h2>X 规则</h2>
                <span>{loading ? '加载中' : `${accounts.length} 个 X 账号`}</span>
              </div>
              <form className="addAccount xCaptureAddAccount" onSubmit={addAccount}>
                <input
                  placeholder="@username 或 x.com/username"
                  value={newAccount.username_or_url}
                  onChange={(event) => setNewAccount({ ...newAccount, username_or_url: event.target.value })}
                />
                <input
                  placeholder="显示名"
                  value={newAccount.display_name}
                  onChange={(event) => setNewAccount({ ...newAccount, display_name: event.target.value })}
                />
                <input
                  placeholder="写作名"
                  value={newAccount.write_name}
                  onChange={(event) => setNewAccount({ ...newAccount, write_name: event.target.value })}
                />
                <input
                  placeholder="频率秒"
                  type="number"
                  min="5"
                  max="3600"
                  value={newAccount.interval_seconds}
                  onChange={(event) => setNewAccount({ ...newAccount, interval_seconds: event.target.value })}
                />
                <select
                  aria-label="监控分区"
                  value={newAccount.monitor_group}
                  onChange={(event) => setNewAccount({ ...newAccount, monitor_group: event.target.value as AccountMonitorGroup })}
                >
                  <option value="high">高频区</option>
                  <option value="low">低频区</option>
                </select>
                <label className="inlineToggle">
                  <input
                    type="checkbox"
                    checked={newAccount.is_ai_source}
                    onChange={(event) => setNewAccount({ ...newAccount, is_ai_source: event.target.checked })}
                  />
                  <span>AI信源</span>
                </label>
                <button className="primaryButton" type="submit">
                  <Plus size={17} /> 添加
                </button>
              </form>

              <div className="xCaptureAccountGroups">
                {[
                  { key: 'high' as const, title: '高频区', items: highFrequencyAccounts },
                  { key: 'low' as const, title: '低频区', items: lowFrequencyAccounts },
                ].map((group) => (
                  <section className="xCaptureAccountGroup" key={group.key}>
                    <div className="xCaptureAccountGroupHeader">
                      <h3>{group.title}</h3>
                      <span>{group.items.length} 个账号</span>
                    </div>
                    <div className="accountList xCaptureAccountRows">
                      {group.items.map((account) => (
                        <AccountRow
                          key={account.id}
                          account={account}
                          settings={settings}
                          onPatch={patchAccount}
                          onDelete={deleteAccount}
                        />
                      ))}
                      {!loading && group.items.length === 0 && (accounts.length > 0 || group.key === 'high') && (
                        <div className="emptyState compact">
                          {accounts.length === 0 ? '暂无 X 账号，先添加一个账号。' : '暂无账号'}
                        </div>
                      )}
                    </div>
                  </section>
                ))}
              </div>
            </section>

          </>
        ) : view === 'telegram' ? (
          <TelegramChannelsPanel />
        ) : view === 'binance_square' ? (
          <>
            <section className="toolbarBand">
              <div className="settingsForm">
                <div>
                  <strong>实验性监控</strong>
                  <span>固定每 180 秒检查；首次只建立最新 20 条基线；后续稿件强制挂后台。</span>
                </div>
                <button
                  className={binanceSquareSettings.enabled ? 'secondaryButton' : 'primaryButton'}
                  type="button"
                  onClick={() => void toggleBinanceSquareMonitoring()}
                >
                  {binanceSquareSettings.enabled ? <Pause size={17} /> : <Zap size={17} />}
                  {binanceSquareSettings.enabled ? '关闭总开关' : '打开总开关'}
                </button>
              </div>
            </section>
            <div className={binanceSquareSettings.enabled ? 'notice error' : 'notice'}>
              {binanceSquareSettings.enabled
                ? '总开关已打开，但只有运维启动 odaily-binance-square.service 后才会实际访问币安并提交任务。'
                : '当前总开关关闭。生产服务默认保持 disabled/inactive，不会启动浏览器、访问币安或产生任务。'}
              {' '}Worker：{binanceSquareSettings.worker_status || 'stopped'}
              {binanceSquareSettings.worker_last_seen_at ? ` · 最近心跳 ${fmtTime(binanceSquareSettings.worker_last_seen_at)}` : ' · 尚无心跳'}
            </div>
            <section className="section">
              <div className="sectionHeader">
                <h2>币安广场账号</h2>
                <span>{binanceSquareAccounts.length} 个账号 · 固定 3 分钟</span>
              </div>
              <form className="addAccount" onSubmit={addBinanceSquareAccount}>
                <input
                  placeholder="https://www.binance.com/zh-CN/square/profile/cz"
                  value={newBinanceSquareUrl}
                  onChange={(event) => setNewBinanceSquareUrl(event.target.value)}
                />
                <button className="primaryButton" type="submit"><Plus size={17} /> 添加</button>
              </form>
              <div className="accountList">
                {binanceSquareAccounts.length === 0 && <div className="emptyState">暂无币安广场账号，请粘贴官方账号主页链接。</div>}
                {binanceSquareAccounts.map((account) => (
                  <BinanceSquareAccountRow
                    key={account.id}
                    account={account}
                    onPatch={patchBinanceSquareAccount}
                    onDelete={removeBinanceSquareAccount}
                  />
                ))}
              </div>
            </section>
            <section className="section">
              <div className="sectionHeader"><h2>最近采集尝试</h2><span>{binanceSquareAttempts.length} 条</span></div>
              <div className="attemptList">
                {binanceSquareAttempts.length === 0 && <div className="emptyState">服务尚未运行，没有采集记录。</div>}
                {binanceSquareAttempts.map((attempt) => (
                  <div className="attemptRow" key={attempt.id}>
                    <strong>{attempt.slug_lower}</strong>
                    <span>{attempt.status} · 候选 {attempt.candidate_count} · 入库 {attempt.saved_count}</span>
                    <span>{fmtTime(attempt.finished_at)}</span>
                    {attempt.error && <span className="errorText">{attempt.error}</span>}
                  </div>
                ))}
              </div>
            </section>
          </>
        ) : view === 'tasks' ? (
          <TaskOverviewPanel
            tasks={visibleProcessingTasks}
            totalCount={processingTasks.length}
            page={processingTaskPage}
            pageSize={50}
            hasNextPage={hasNextProcessingTaskPage}
            loading={loadingProcessingTasks}
            filter={taskOverviewFilter}
            onFilterChange={setTaskOverviewFilter}
            query={taskOverviewQuery}
            onQueryChange={setTaskOverviewQuery}
            onPageChange={(nextPage) => {
              setProcessingTaskPage(nextPage);
              void loadProcessingTasks(nextPage);
            }}
          />
        ) : view === 'timing' ? (
          <PipelineTimingPanel dashboard={pipelineTiming} loading={loadingPipelineTiming} />
        ) : view === 'hyperliquid_news' ? (
          <HyperliquidNewsPanel onOpenPrompt={openHyperliquidPrompt} />
        ) : view === 'gate_market' ? (
          <GateMarketPanel dashboard={gateMarket} loading={loadingGateMarket} />
        ) : view === 'stock_market' ? (
          <StockMarketPanel dashboard={stockMarket} loading={loadingStockMarket} />
        ) : view === 'meme' ? (
          <>
            <div className="memeAuditNestedTabs" role="tablist" aria-label="Meme栏目">
              {([['digest', 'Meme速递'], ['daily_hot', '今日热门Meme'], ['kol_zero', 'KOL未达标']] as const).map(([key, label]) => (
                <button key={key} role="tab" aria-selected={memeColumn === key}
                  className={memeColumn === key ? 'memeAuditNestedTab active' : 'memeAuditNestedTab'}
                  disabled={loadingMeme} onClick={() => { setMemeColumn(key); setMemeDashboard(null); void loadMemeDashboard(key); }}>
                  {label}
                </button>
              ))}
            </div>
            <MemeDashboardPanel dashboard={memeDashboard} loading={loadingMeme} />
          </>
        ) : view === 'predict_market' ? (
          <PredictMarketPanel />
        ) : view === 'source_health' ? (
          <SourceHealthOverviewPanel
            nonMainstreamSources={nonMainstreamSources}
            xAccounts={accounts}
            binanceSquareAccounts={binanceSquareAccounts}
            proxyPoolState={proxyPoolState}
            loading={loadingNonMainstream}
            onRefresh={() => void Promise.all([loadAll(), loadBinanceSquareAll(), loadNonMainstreamAll()])}
            onResetProxy={resetNonMainstreamSourceProxy}
            onOpenView={(next) => switchView(next)}
          />
        ) : view === 'non_mainstream' ? (
          <NonMainstreamPanel
            settings={nonMainstreamSettings}
            sources={externalMediaSources}
            loading={loadingNonMainstream}
            saving={savingNonMainstreamSettings}
            title="已接入Crypto信源"
            emptyText="暂无已接入Crypto信源，请先运行初始化命令。"
            onSettingChange={updateNonMainstreamSetting}
            onSave={saveNonMainstreamSettings}
            onToggleSource={patchNonMainstreamSource}
            onRenameSource={renameNonMainstreamSource}
            onResetProxy={resetNonMainstreamSourceProxy}
          />
        ) : view === 'ai_source' ? (
          <NonMainstreamPanel
            settings={nonMainstreamSettings}
            sources={aiSources}
            loading={loadingNonMainstream}
            saving={savingNonMainstreamSettings}
            title="已接入AI信源"
            emptyText="暂无已接入AI信源，请先运行初始化命令。"
            onSettingChange={updateNonMainstreamSetting}
            onSave={saveNonMainstreamSettings}
            onToggleSource={patchNonMainstreamSource}
            onRenameSource={renameNonMainstreamSource}
            onResetProxy={resetNonMainstreamSourceProxy}
          />
        ) : view === 'mixed_source' ? (
          <NonMainstreamPanel
            settings={nonMainstreamSettings}
            sources={mixedSources}
            loading={loadingNonMainstream}
            saving={savingNonMainstreamSettings}
            title="已接入混合信源"
            emptyText="暂无已接入混合信源，请先运行初始化命令。"
            onSettingChange={updateNonMainstreamSetting}
            onSave={saveNonMainstreamSettings}
            onToggleSource={patchNonMainstreamSource}
            onRenameSource={renameNonMainstreamSource}
            onResetProxy={resetNonMainstreamSourceProxy}
          />
        ) : view === 'blockbeats_key' ? (
          <BlockbeatsKeyPanel
            config={blockbeatsKeyConfig}
            draft={blockbeatsKeyDraft}
            saving={savingBlockbeatsKey}
            onDraftChange={setBlockbeatsKeyDraft}
            onSave={saveBlockbeatsKeyConfig}
          />
        ) : view === 'publisher' ? (
          <PublisherPanel
            config={publisherRules}
            promptPreview={publisherPromptPreview}
            loading={loadingPublisher}
            loadWarning={publisherLoadWarning}
            saving={savingPublisherSettings}
            onChange={setPublisherRules}
            onSave={savePublisherRules}
          />
        ) : view === 'jin10' ? (
          <Jin10Panel
            settings={jin10Settings}
            tasks={jin10Tasks}
            loading={loadingJin10}
            saving={savingJin10Settings}
            onSave={saveJin10Settings}
          />
        ) : view === 'system_health' || view === 'scheduled_brief' ? (
          <SystemHealthPanel mode={view === 'scheduled_brief' ? 'briefs' : 'all'} refreshToken={systemInformationRefreshToken} onOpenInformation={() => switchView('system_information')} />
        ) : view === 'macro_newsflash' ? (
          <MacroNewsflashPanel refreshToken={macroNewsflashRefreshToken} />
        ) : view === 'jin10_scheduled' ? (
          <ScheduledJin10Panel refreshToken={macroNewsflashRefreshToken} />
        ) : view === 'system_information' ? (
          <SystemInformationPanel
            refreshToken={systemInformationRefreshToken}
            onOpenBusiness={(next) => switchView(next as ConsoleView)}
            onOpenWorkflow={openWorkflowPath}
          />
        ) : view === 'workflow' ? (
          <>
            <WorkflowGuidePanel
              instanceId={new URLSearchParams(window.location.search).get('item_id')}
              onOpenInformation={() => switchView('system_information')}
            />
            <WorkflowPanel />
          </>
        ) : view === 'whale' ? (
          <WhaleWatchPanel
            addresses={whaleAddresses}
            states={whaleStates}
            activities={whaleActivities}
            loading={loadingWhaleWatch}
            newAddress={newWhaleAddress}
            saving={savingWhaleAddress}
            onNewAddressChange={setNewWhaleAddress}
            onAdd={addWhaleAddress}
            onPatch={patchWhaleAddress}
            onDelete={removeWhaleAddress}
          />
        ) : view === 'prompts' ? (
          <PromptPanel
            templates={promptTemplates}
            runtimeRules={runtimeRules}
            selectedKey={selectedPromptKey}
            versions={promptVersions}
            content={promptContent}
            note={promptNote}
            featureModeText={featureModeText}
            knownTitleSubjectsDraft={knownTitleSubjectsDraft}
            saving={savingPrompt}
            featureModeSaving={updatingPromptFeatureMode}
            knownTitleSubjectsSaving={savingKnownTitleSubjects}
            deletingVersionId={deletingPromptVersionId}
            onSelect={selectPrompt}
            onContentChange={setPromptContent}
            onNoteChange={setPromptNote}
            onFeatureModeTextChange={setFeatureModeText}
            onKnownTitleSubjectsChange={setKnownTitleSubjectsDraft}
            onSave={savePromptVersion}
            onToggleFeatureMode={togglePromptFeatureMode}
            onSaveFeatureModeText={saveFeatureModeText}
            onSaveKnownTitleSubjects={saveKnownTitleSubjectDraft}
            onPublish={publishExistingVersion}
            onDeleteVersion={removePromptVersion}
            onRefresh={() => loadPrompts(selectedPromptKey)}
          />
        ) : view === 'competitor' ? (
          <CompetitorPanel
            groups={exclusionGroups}
            saving={savingExclusionGroup}
            onSave={saveExclusionGroup}
            onDelete={removeExclusionGroup}
          />
        ) : null}
      </main>
    </div>
  );
}

function TaskOverviewPanel({
  tasks,
  totalCount,
  page,
  pageSize,
  hasNextPage,
  loading,
  filter,
  onFilterChange,
  query,
  onQueryChange,
  onPageChange,
}: {
  tasks: TaskItem[];
  totalCount: number;
  page: number;
  pageSize: number;
  hasNextPage: boolean;
  loading: boolean;
  filter: TaskOverviewFilter;
  onFilterChange: (filter: TaskOverviewFilter) => void;
  query: string;
  onQueryChange: (query: string) => void;
  onPageChange: (page: number) => void;
}) {
  const [strategyFilter, setStrategyFilter] = useState('all');
  const [featureOnly, setFeatureOnly] = useState(false);
  const [knownOnly, setKnownOnly] = useState(false);
  const traceFilteredTasks = tasks.filter((task) => {
    const trace = taskTitleTrace(task);
    if (strategyFilter !== 'all' && trace?.title_strategy !== strategyFilter) return false;
    if (featureOnly && !trace?.feature_mode_applied) return false;
    if (knownOnly && !trace?.matched_known_subjects?.length) return false;
    return true;
  });
  const publisherCount = tasks.filter((task) => Boolean(task.pipeline?.publisher_decision || task.pipeline?.publisher_decided_at)).length;
  return (
    <section className="tasksOverviewLayout">
      <div className="filterBar">
        {taskOverviewFilters.map((item) => (
          <button
            className={filter === item.key ? 'filterButton active' : 'filterButton'}
            type="button"
            key={item.key}
            onClick={() => onFilterChange(item.key)}
          >
            {item.label}
          </button>
        ))}
        <input
          className="taskSearchInput"
          type="search"
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
          placeholder="搜索标题、链接、来源"
        />
        <select value={strategyFilter} onChange={(event) => setStrategyFilter(event.target.value)}>
          <option value="all">全部标题策略</option>
          {Object.entries(titleStrategyLabels).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
        </select>
        <label className="inlineToggle compact"><input type="checkbox" checked={featureOnly} onChange={(event) => setFeatureOnly(event.target.checked)} /><span>特色已用</span></label>
        <label className="inlineToggle compact"><input type="checkbox" checked={knownOnly} onChange={(event) => setKnownOnly(event.target.checked)} /><span>知名主体</span></label>
      </div>

      <section className="section">
        <div className="sectionHeader">
          <h2>最近信息</h2>
          <span>{loading ? '加载中' : `${traceFilteredTasks.length} 条显示 / ${totalCount} 条当前页任务 · ${publisherCount} 条到发布者`}</span>
        </div>
        <TaskTable tasks={traceFilteredTasks} emptyText={loading ? '正在加载最近任务。' : '当前筛选没有任务。'} />
      </section>
      <div className="paginationBar">
        <button className="filterButton" type="button" disabled={page === 0 || loading} onClick={() => onPageChange(Math.max(0, page - 1))}>
          <ChevronLeft size={16} /> 上一页
        </button>
        <span>第 {page + 1} 页 · 每页 {pageSize} 条</span>
        <button className="filterButton" type="button" disabled={loading || !hasNextPage} onClick={() => onPageChange(page + 1)}>
          下一页 <ChevronRight size={16} />
        </button>
      </div>
    </section>
  );
}

function TaskTraceDetails({
  task,
  trace,
  diagnostics,
  diagnosticsError,
  diagnosticsLoading,
}: {
  task: TaskItem;
  trace: TitleTrace | null;
  diagnostics?: TaskFailureDiagnostics | null;
  diagnosticsError?: string;
  diagnosticsLoading?: boolean;
}) {
  const pipeline = task.pipeline;
  const knownSubjects = trace?.matched_known_subjects || [];
  const titleRules = trace?.matched_title_rules || [];
  const duplicateTarget = taskDuplicateTarget(task);
  const judgeRuleSet = typeof pipeline?.judge_output?.rule_set === 'string' ? pipeline.judge_output.rule_set : '-';
  const judgeRuleVersion = typeof pipeline?.judge_output?.rule_version === 'string' ? pipeline.judge_output.rule_version : '-';
  return (
    <div className="taskTraceDetails">
      <TaskFailureDiagnosticsPanel
        diagnostics={diagnostics}
        error={diagnosticsError}
        loading={diagnosticsLoading}
      />
      <div className="taskTraceGrid">
        <div><span>标题策略</span><strong>{trace?.title_strategy ? titleStrategyLabels[trace.title_strategy] || trace.title_strategy : trace?.title_trace_status === 'incomplete' ? '溯源不完整' : '旧任务无标题溯源'}</strong></div>
        <div><span>特色模式</span><strong>{pipeline?.writer_feature_mode_enabled ? '已启用' : '未启用'} / {trace?.feature_mode_trace_status === 'incomplete' ? '溯源不完整' : trace?.feature_mode_applied ? '实际采用' : '未采用'}</strong></div>
        <div><span>写作 Prompt</span><strong>{pipeline?.prompt_template_key || '-'}{pipeline?.prompt_version_id ? ` · #${pipeline.prompt_version_id}` : ''}</strong></div>
        <div><span>写作模型</span><strong>{pipeline?.writer_model || '-'}</strong></div>
        <div><span>判断规则</span><strong>{judgeRuleSet} · {judgeRuleVersion}</strong></div>
      </div>
      {task.status === 'duplicate' && (
        <div className="taskDuplicateTarget">
          <span>重复对象</span>
          {duplicateTarget?.title && duplicateTarget.source_url ? (
            <a href={duplicateTarget.source_url} target="_blank" rel="noreferrer">{duplicateTarget.title}</a>
          ) : (
            <strong>{duplicateTarget?.title || '旧任务未保存重复对象快照'}</strong>
          )}
          {duplicateTarget && (
            <small>
              {duplicateTargetTypeLabel(duplicateTarget.target_type)}
              {duplicateTarget.target_id ? ` · ID ${duplicateTarget.target_id}` : ''}
              {duplicateTarget.similarity !== null ? ` · 相似度 ${(duplicateTarget.similarity * 100).toFixed(1)}%` : ''}
            </small>
          )}
        </div>
      )}
      {trace && (
        <div className="taskTraceNarrative">
          {trace.title_strategy_reason && <p><strong>策略原因</strong>{trace.title_strategy_reason}</p>}
          {knownSubjects.length > 0 && <p><strong>知名主体</strong>{knownSubjects.map((subject) => `${subject.name}${subject.matched_alias ? `（${subject.matched_alias}）` : ''}`).join('、')}</p>}
          {titleRules.length > 0 && <p><strong>命中规则</strong>{titleRules.join('、')}</p>}
          {trace.feature_mode_applied && trace.feature_mode_reason && <p><strong>特色原因</strong>{trace.feature_mode_reason}</p>}
          <details><summary>查看原始溯源</summary><pre>{JSON.stringify(trace, null, 2)}</pre></details>
        </div>
      )}
    </div>
  );
}

function TaskFailureDiagnosticsPanel({
  diagnostics,
  error,
  loading,
}: {
  diagnostics?: TaskFailureDiagnostics | null;
  error?: string;
  loading?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  if (loading) {
    return <div className="taskDiagnosticsLoading">失败诊断加载中。</div>;
  }
  if (error) {
    return <div className="taskDiagnosticsError">失败诊断加载失败：{error}</div>;
  }
  if (!diagnostics) return null;

  const { diagnosis, queue, worker } = diagnostics;
  const isFailure = diagnosis.kind === 'failure';
  const isProcessing = diagnosis.kind === 'processing';
  if (diagnosis.kind === 'none') return null;
  const handoffSummary = diagnostics.handoff_summary;
  const evidence = Object.entries(diagnosis.evidence || {});
  const evidenceLabels: Record<string, string> = {
    model: '模型',
    api_style: '接口风格',
    endpoint: '端点',
    http_status: 'HTTP',
    timeout_seconds: '客户端超时',
  };
  const queueStatusLabel: Record<string, string> = {
    pending: '待重试',
    running: '执行中',
    failed: '等待重试',
    exhausted: '已耗尽重试',
    succeeded: '已完成',
  };

  async function copyHandoffSummary(): Promise<void> {
    try {
      await navigator.clipboard.writeText(handoffSummary);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className={isFailure ? 'taskDiagnostics failure' : isProcessing ? 'taskDiagnostics processing' : 'taskDiagnostics'}>
      <div className="taskDiagnosticsHeader">
        <div>
          <strong>{isFailure ? '失败诊断' : isProcessing ? '处理中诊断' : '执行诊断'}</strong>
          <span>{diagnosis.stage_label} · {diagnosis.stage || '当前状态无阶段标识'}</span>
        </div>
        <button className="secondaryButton compact" type="button" onClick={() => { void copyHandoffSummary(); }}>
          <Copy size={14} /> {copied ? '已复制' : isFailure ? '复制故障摘要' : '复制诊断摘要'}
        </button>
      </div>
      <div className="taskDiagnosticsGrid">
        <div><span>故障分类</span><strong>{diagnosis.category_label || '未记录'}</strong></div>
        <div><span>故障代码</span><strong>{diagnosis.code || '—'}</strong></div>
        <div><span>具体原因</span><strong>{diagnosis.reason || '—'}</strong></div>
        <div><span>处理建议</span><strong>{diagnosis.action_hint || '—'}</strong></div>
        <div><span>任务尝试</span><strong>{diagnostics.task.attempt_count} 次</strong></div>
        <div><span>最近更新</span><strong>{fmtTime(diagnostics.task.updated_at)}</strong></div>
      </div>
      {evidence.length > 0 && (
        <div className="taskDiagnosticsEvidence">
          <span>可核对证据</span>
          <div>{evidence.map(([key, value]) => <code key={key}>{evidenceLabels[key] || key}={value}</code>)}</div>
        </div>
      )}
      {queue && (
        <div className="taskDiagnosticsQueue">
          <span>本地队列</span>
          <strong>{queueStatusLabel[queue.status] || queue.status} · job {queue.id} · 已尝试 {queue.attempt_count} 次</strong>
          {queue.next_attempt_at && queue.status !== 'exhausted' && <small>下次重试：{fmtTime(queue.next_attempt_at)}</small>}
        </div>
      )}
      {worker && (isProcessing || worker.stale) && (
        <div className="taskDiagnosticsWorker">
          <span>Worker 状态</span>
          <strong>{worker.stale ? '最近心跳已超时' : worker.status}</strong>
          <small>最近心跳：{fmtTime(worker.last_seen_at)} · 最近成功：{fmtTime(worker.last_success_at)}</small>
          {worker.last_error && <small>Worker 错误：{worker.last_error}</small>}
        </div>
      )}
      {diagnosis.raw_error && (
        <details className="taskDiagnosticsRaw">
          <summary>查看原始错误</summary>
          <pre>{diagnosis.raw_error}</pre>
        </details>
      )}
    </div>
  );
}

function PipelineTimingPanel({ dashboard, loading }: { dashboard: PipelineTimingDashboard; loading: boolean }) {
  const [selectedHours, setSelectedHours] = useState(24);
  const [mode, setMode] = useState<'overview' | 'flows'>('overview');
  const selectedWindow =
    dashboard.windows.find((window) => window.hours === selectedHours)
    || dashboard.windows[0]
    || null;

  useEffect(() => {
    if (dashboard.windows.length > 0 && !dashboard.windows.some((window) => window.hours === selectedHours)) {
      setSelectedHours(dashboard.windows[0].hours);
    }
  }, [dashboard.windows, selectedHours]);

  if (loading) {
    return <div className="emptyState timingEmpty">耗时快照加载中。</div>;
  }

  if (!selectedWindow) {
    return (
      <section className="timingLayout">
        <div className="emptyState timingEmpty">
          本地耗时快照还在生成中。服务启动后会在首轮计算完成后显示数据。
        </div>
      </section>
    );
  }

  return (
    <section className="timingLayout">
      <div className="timingToolbar">
        <div className="workflowModeSwitch" aria-label="耗时窗口">
          {dashboard.windows.map((window) => (
            <button
              className={selectedWindow.hours === window.hours ? 'active' : ''}
              type="button"
              key={window.hours}
              onClick={() => setSelectedHours(window.hours)}
            >
              {window.label}
            </button>
          ))}
        </div>
        <div className="workflowModeSwitch" aria-label="耗时展示模式">
          <button className={mode === 'overview' ? 'active' : ''} type="button" onClick={() => setMode('overview')}>
            总览
          </button>
          <button className={mode === 'flows' ? 'active' : ''} type="button" onClick={() => setMode('flows')}>
            按流程拆分
          </button>
        </div>
      </div>

      {dashboard.last_error && <div className="notice error">最近一次快照刷新失败：{dashboard.last_error}</div>}

      <div className="timingSummaryGrid">
        <TimingSummaryCard label="样本" value={`${selectedWindow.overall.sample_count}`} detail="进入主写作链路" />
        <TimingSummaryCard
          label="完成率"
          value={fmtPercent(selectedWindow.overall.completion_rate)}
          detail={`${selectedWindow.overall.completed_count} 条到发布完成`}
        />
        <TimingSummaryCard label="均值" value={fmtSeconds(selectedWindow.overall.mean_seconds)} detail="已完成样本总耗时" />
        <TimingSummaryCard label="中位数" value={fmtSeconds(selectedWindow.overall.median_seconds)} detail="已完成样本总耗时" />
      </div>

      {mode === 'overview' ? (
        <>
          <section className="section">
            <div className="sectionHeader">
              <h2>阶段耗时</h2>
              <span>{selectedWindow.label} · 均值 / 中位数</span>
            </div>
            <TimingStageTable stages={selectedWindow.by_stage} />
          </section>
          <section className="section">
            <div className="sectionHeader">
              <h2>状态分布</h2>
              <span>{selectedWindow.status_breakdown.length} 类状态</span>
            </div>
            <div className="timingStatusGrid">
              {selectedWindow.status_breakdown.map((item) => (
                <div className="timingStatusPill" key={item.status}>
                  <strong>{taskStatusLabel(item.status)}</strong>
                  <span>{item.count}</span>
                </div>
              ))}
            </div>
          </section>
        </>
      ) : (
        <TimingFlowTable window={selectedWindow} />
      )}
    </section>
  );
}

function TimingSummaryCard({ label, value, detail }: { label: string; value: string; detail: string }) {
  return (
    <div className="timingSummaryCard">
      <span>{label}</span>
      <strong>{value}</strong>
      <small>{detail}</small>
    </div>
  );
}

function TimingStageTable({ stages }: { stages: PipelineTimingStage[] }) {
  return (
    <div className="timingTable">
      <div className="timingTableHeader">
        <span>环节</span>
        <span>样本</span>
        <span>均值</span>
        <span>中位数</span>
      </div>
      {stages.map((stage) => (
        <div className="timingTableRow" key={stage.stage_key}>
          <strong>{stage.stage_name}</strong>
          <span>{stage.count}</span>
          <span>{fmtSeconds(stage.mean_seconds)}</span>
          <span>{fmtSeconds(stage.median_seconds)}</span>
        </div>
      ))}
    </div>
  );
}

function TimingFlowTable({ window }: { window: PipelineTimingWindow }) {
  return (
    <div className="timingFlowList">
      {window.by_flow.map((flow) => (
        <TimingFlowCard flow={flow} key={flow.flow_key} />
      ))}
      {window.by_flow.length === 0 && <div className="emptyState">当前窗口没有可展示的流程数据。</div>}
    </div>
  );
}

function TimingFlowCard({ flow }: { flow: PipelineTimingFlow }) {
  return (
    <article className="timingFlowCard">
      <div className="timingFlowHeader">
        <div>
          <h2>{flow.flow_name}</h2>
          <span>{flow.sample_count} 条样本 · {flow.completed_count} 条完成 · 完成率 {fmtPercent(flow.completion_rate)}</span>
        </div>
        <div className="timingFlowTotals">
          <strong>{fmtSeconds(flow.mean_seconds)}</strong>
          <span>均值</span>
          <strong>{fmtSeconds(flow.median_seconds)}</strong>
          <span>中位数</span>
        </div>
      </div>
      <TimingStageTable stages={flow.by_stage} />
    </article>
  );
}

function WorkflowPanel() {
  const [mode, setMode] = useState<'detail' | 'compact'>('detail');
  const [filter, setFilter] = useState<WorkflowFilterKey>('all');
  const [expanded, setExpanded] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(workflowGroups.map((group) => [group.id, true])),
  );

  const visibleGroups = workflowGroups.filter((group) => filter === 'all' || group.filterTags.includes(filter));
  const aiNodeCount = workflowGroups.reduce((count, group) => count + group.nodes.filter((node) => node.usesAi).length, 0);
  const modelSet = new Set(
    workflowGroups
      .flatMap((group) => group.nodes)
      .filter((node) => node.usesAi && node.model && !node.model.includes('规则 + 向量'))
      .map((node) => node.model),
  );

  function toggleExpanded(groupId: string) {
    setExpanded((current) => ({ ...current, [groupId]: !current[groupId] }));
  }

  return (
    <section className="workflowLayout">
      <div className="workflowHero">
        <div className="workflowHeroText">
          <span className="workflowEyebrow">OdAIly workflow atlas</span>
          <h2>一条信息从来源到发布，再到发布后复核，会经过哪些闸门？</h2>
          <p>
            这里把当前自动化主链路拆成可读的节点：谁负责收集、怎么按管理标签分流、搜索者如何查重、哪里用模型判断和写作定稿，以及发布后怎样进入文本审查者异步质检。
          </p>
        </div>
        <div className="workflowHeroStats">
          <div>
            <strong>{workflowGroups.length}</strong>
            <span>条主工作流</span>
          </div>
          <div>
            <strong>{aiNodeCount}</strong>
            <span>个 AI 节点</span>
          </div>
          <div>
            <strong>{modelSet.size}</strong>
            <span>类固定模型口径</span>
          </div>
        </div>
      </div>

      <div className="workflowToolbar">
        <div className="workflowFilters" aria-label="工作流筛选">
          {workflowFilters.map((item) => (
            <button
              className={filter === item.key ? 'workflowFilterButton active' : 'workflowFilterButton'}
              type="button"
              key={item.key}
              onClick={() => setFilter(item.key)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="workflowModeSwitch" aria-label="展示模式">
          <button className={mode === 'detail' ? 'active' : ''} type="button" onClick={() => setMode('detail')}>
            全景详细
          </button>
          <button className={mode === 'compact' ? 'active' : ''} type="button" onClick={() => setMode('compact')}>
            极简流向
          </button>
        </div>
      </div>

      {visibleGroups.length === 0 ? (
        <div className="emptyState">当前筛选没有匹配的工作流。</div>
      ) : mode === 'detail' ? (
        <div className="workflowDetailList">
          {visibleGroups.map((group) => (
            <WorkflowGroupCard
              expanded={expanded[group.id] ?? true}
              group={group}
              key={group.id}
              onToggle={() => toggleExpanded(group.id)}
            />
          ))}
        </div>
      ) : (
        <div className="workflowCompactGrid">
          {visibleGroups.map((group) => (
            <WorkflowCompactCard group={group} key={group.id} />
          ))}
        </div>
      )}

      <div className="workflowPrinciples">
        <div className="sectionHeader">
          <h2>统一规律</h2>
          <span>跨链路不变的系统约定</span>
        </div>
        <div className="workflowPrincipleGrid">
          {workflowPrinciples.map((item) => (
            <article className="workflowPrincipleCard" key={item.title}>
              <strong>{item.title}</strong>
              <p>{item.body}</p>
            </article>
          ))}
        </div>
      </div>

      <div className="workflowSideNotes">
        <div className="sectionHeader">
          <h2>系统旁路</h2>
          <span>不放入主画布，但与生产运转相关</span>
        </div>
        <div className="workflowSideNoteGrid">
          {workflowSideNotes.map((item) => (
            <article className="workflowSideNote" key={item.title}>
              <strong>{item.title}</strong>
              <p>{item.body}</p>
            </article>
          ))}
        </div>
      </div>
    </section>
  );
}

function WorkflowGroupCard({
  group,
  expanded,
  onToggle,
}: {
  group: WorkflowGroup;
  expanded: boolean;
  onToggle: () => void;
}) {
  return (
    <article className="workflowCard">
      <header className="workflowCardHeader">
        <div>
          <div className="workflowCardTitle">
            <span>{group.badge}</span>
            <h3>{group.title}</h3>
          </div>
          <p>{group.summary}</p>
        </div>
        <button className="secondaryButton" type="button" onClick={onToggle}>
          {expanded ? '收起说明' : '展开说明'}
        </button>
      </header>

      <div className="workflowMetaStrip">
        <span>入口：{group.sourceEntry}</span>
        <span>状态：{group.defaultStatus}</span>
      </div>

      {expanded && (
        <div className="workflowRoutingNote">
          <strong>分流口径</strong>
          <p>{group.routingNote}</p>
        </div>
      )}

      {group.routes && expanded && (
        <div className="workflowRoutes">
          {group.routes.map((route) => (
            <div className="workflowRoute" key={route.label}>
              <strong>{route.label}</strong>
              <div>
                {route.steps.map((step, index) => (
                  <span key={`${route.label}-${step}`}>
                    {index > 0 && <b>→</b>}
                    {step}
                  </span>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      <div className={expanded ? 'workflowRail' : 'workflowRail compact'}>
        {group.nodes.map((node, index) => (
          <WorkflowNodeCard expanded={expanded} isLast={index === group.nodes.length - 1} key={node.id} node={node} />
        ))}
      </div>
    </article>
  );
}

function WorkflowNodeCard({
  node,
  expanded,
  isLast,
}: {
  node: WorkflowNode;
  expanded: boolean;
  isLast: boolean;
}) {
  return (
    <div className="workflowNodeWrap">
      <div className={`workflowNode ${node.kind}${node.usesAi ? ' usesAi' : ''}`}>
        <div className="workflowNodeTop">
          <span className="workflowKind">{nodeKindLabel(node.kind)}</span>
          {node.usesAi && <span className="workflowAiDot">AI</span>}
        </div>
        <strong>{node.name}</strong>
        {expanded && <p>{node.description}</p>}
        {node.usesAi && (
          <div className="workflowModelCard">
            <span>{node.model ?? '模型配置未固定'}</span>
            {node.reasoningEffort && <small>思考等级：{node.reasoningEffort}</small>}
          </div>
        )}
        {expanded && (
          <div className="workflowOutput">
            <span>产出</span>
            <p>{node.output}</p>
          </div>
        )}
      </div>
      {!isLast && <div className="workflowConnector">→</div>}
    </div>
  );
}

function WorkflowCompactCard({ group }: { group: WorkflowGroup }) {
  return (
    <article className="workflowMiniMap">
      <div className="workflowMiniMapHeader">
        <span>{group.badge}</span>
        <h3>{group.title}</h3>
      </div>
      <div className="workflowMiniRail">
        {group.nodes.map((node, index) => (
          <span className={node.usesAi ? 'workflowMiniNode ai' : 'workflowMiniNode'} key={node.id}>
            {index > 0 && <b>→</b>}
            <em>{node.compactLabel}</em>
            {node.usesAi && node.model && !node.model.includes('规则 + 向量') && <small>{node.model}{node.reasoningEffort ? ` / ${node.reasoningEffort}` : ''}</small>}
          </span>
        ))}
      </div>
      {group.routes && (
        <div className="workflowMiniRoutes">
          {group.routes.map((route) => (
            <span key={route.label}>
              <strong>{route.label}</strong>
              {route.steps.join(' -> ')}
            </span>
          ))}
        </div>
      )}
    </article>
  );
}

function nodeKindLabel(kind: WorkflowNode['kind']): string {
  const labels: Record<WorkflowNode['kind'], string> = {
    collector: '收集',
    dedupe: '查重',
    judge: '判断',
    writer: '写作',
    formatter: '定稿',
    publisher: '发布',
    notify: '提醒',
    split: '分流',
  };
  return labels[kind];
}

function fmtMemeMarketCap(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '-';
  if (value >= 100_000_000) return `${(value / 100_000_000).toFixed(value >= 1_000_000_000 ? 0 : 1)} 亿美元`;
  return `${(value / 10_000).toFixed(value >= 1_000_000 ? 0 : 1)} 万美元`;
}

function fmtMemeDuration(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '-';
  const seconds = value / 1000;
  if (seconds < 1) return `${Math.round(value)} 毫秒`;
  if (seconds < 60) return `${seconds.toFixed(1)} 秒`;
  return `${Math.floor(seconds / 60)} 分 ${Math.round(seconds % 60)} 秒`;
}

function PredictMarketPanel() {
  const [platform, setPlatform] = useState<'predict' | 'polymarket'>('predict');
  const [tab, setTab] = useState<'new' | 'sports' | 'esports'>('new');
  const [data, setData] = useState<PredictHtmlDashboard | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<'all' | 'backgrounded' | 'attention' | 'filtered'>('all');
  const refresh = async () => {
    setLoading(true);
    try { setData(await getPredictHtmlDashboard()); setError(''); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setLoading(false); }
  };
  useEffect(() => { void refresh(); }, []);
  const names: Record<string, string> = {finance: '金融', tech: '科技', economy: '经济', culture: '文化', politics: '政治'};
  const statuses: Record<string, string> = {backgrounded: '已挂后台', filtered: '已过滤', too_old: '超过时限', invalid_time: '时间异常', pending: '待处理', retry_wait: '等待重试', rules_incomplete: '规则待核查', ready: '草稿已生成', delivering: '投递中', delivery_uncertain: '投递待核查'};
  const attention = new Set(['retry_wait', 'rules_incomplete', 'delivery_uncertain', 'invalid_time']);
  const items = (data?.items || []).filter(item => filter === 'all' || (filter === 'attention' ? attention.has(item.status) : item.status === filter));
  const fmtTime = (value: string | null) => value && !Number.isNaN(Date.parse(value)) ? new Date(value).toLocaleString('zh-CN', {timeZone: 'Asia/Shanghai', hour12: false}) : '—';
  return <div className="predictMonitor">
    <div className="memeAuditNestedTabs" role="tablist" aria-label="预测市场平台">
      {(['predict', 'polymarket'] as const).map(p => <button key={p} className={`memeAuditNestedTab ${platform === p ? 'active' : ''}`} onClick={() => setPlatform(p)}>{p === 'predict' ? 'Predict' : 'Polymarket'}</button>)}
    </div>
    {platform === 'polymarket' ? <div className="emptyState">Polymarket 待建设</div> : <>
      <div className="memeAuditNestedTabs" role="tablist" aria-label="Predict 分类">
        {([['new','上新'],['sports','体育'],['esports','电竞']] as const).map(([key,label]) => <button key={key} className={`memeAuditNestedTab ${tab === key ? 'active' : ''}`} onClick={() => setTab(key)}>{label}</button>)}
      </div>
      {tab !== 'new' ? <div className="emptyState">{tab === 'sports' ? '体育' : '电竞'}待建设</div> : <>
        <div className="predictToolbar"><div><h2>上新监测</h2><span>五个栏目 · 每小时扫描 · 仅覆盖热门首屏</span></div><button className="predictRefresh" onClick={() => void refresh()} disabled={loading} title="刷新" aria-label="刷新"><RefreshCcw size={16} /></button></div>
        {error && <div className="emptyState">{error}</div>}
        {loading && !data && <div className="emptyState">正在读取监测数据</div>}
        {data && <>
          <div className="predictScans">{data.scans.map(scan => <div className="predictScan" key={scan.feed}>
            <div className="predictScanTop"><strong>{names[scan.feed] || scan.feed}</strong><span className={`predictDot ${scan.status === 'success' ? 'ok' : 'bad'}`} /> <span>{scan.status === 'success' ? '正常' : '失败'}</span></div>
            <div className="predictScanCount">{scan.returned_count ?? '—'} <span>/ {scan.total_count ?? '—'} 个主题</span></div>
            <small>新增 {scan.new_count} · {fmtTime(scan.scanned_at)}</small>{scan.error && <small className="predictError">{scan.error}</small>}
          </div>)}</div>
          <div className="predictListHeader"><div><h3>发现记录 <span>{items.length}</span></h3><small>最近 200 条记录</small></div><label>状态 <select value={filter} onChange={e => setFilter(e.target.value as typeof filter)}><option value="all">全部</option><option value="backgrounded">已挂后台</option><option value="attention">待核查</option><option value="filtered">已过滤</option></select></label></div>
          <div className="predictList">{items.map(item => <details className="predictItem" key={item.category_id}>
            <summary><div className="predictItemMain"><span className="predictCategory">{names[item.first_feed] || item.first_feed}</span><strong>{item.final_title || item.title}</strong><div className="predictMeta">发现 {fmtTime(item.first_seen_at)} <span>·</span> 创建 {fmtTime(item.created_at)}</div></div><span className={`predictStatus ${attention.has(item.status) ? 'attention' : item.status === 'backgrounded' ? 'done' : ''}`}>{statuses[item.status] || item.status}</span><ChevronDown size={16} /></summary>
            <div className="predictItemDetail"><div className="predictDetailLabel">原始主题</div><a href={`https://predict.fun/zh-cn/market/${item.slug}`} target="_blank" rel="noreferrer">{item.title} ↗</a>
              {(item.reason || item.last_error) && <p className="predictError">{item.reason || item.last_error}</p>}
              {item.final_content && <><div className="predictDetailLabel">后台稿件</div><p className="predictText">{item.final_content}</p></>}
              {item.detail_json?.description && <details className="predictRules"><summary>官方结算规则 <ChevronDown size={14} /></summary><p className="predictText">{item.detail_json.description}</p></details>}
            </div>
          </details>)}</div>
          {items.length === 0 && <div className="emptyState">{data.available ? '暂无符合条件的记录' : data.message}</div>}
        </>}
      </>}
    </>}
  </div>;
}

function memeStatusLabel(item: MemeDashboardItem): string {
  if (item.reason === 'market_cap_suspect') return '市值存疑';
  if (item.reason.includes('market_verification_unavailable')) return '市值验证暂不可用';
  switch (item.status) {
    case 'publisher_pending':
      return '已挂后台';
    case 'queued':
      return '待生成';
    case 'processing':
    case 'publishing':
      return '处理中';
    case 'retry_wait':
      return item.reason === 'grok_pending' ? '等待Grok调研' : '等待重试';
    case 'discarded':
      return '未播报';
    case 'publish_failed':
      return '写入失败';
    default:
      return item.status || '-';
  }
}

type MemeAuditSection = 'diagnostic' | 'final' | 'telegram' | 'fast_sources' | 'performance';

function recordValue(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function listValue(value: unknown): MemeNarrativeMaterial[] {
  return Array.isArray(value) ? value.map(recordValue).filter((item) => Object.keys(item).length > 0) : [];
}

function textValue(value: unknown, fallback = ''): string {
  if (typeof value === 'string' || typeof value === 'number') return String(value);
  return fallback;
}

function narrativeStageLabel(stage: string | null | undefined): string {
  const labels: Record<string, string> = {
    telegram_collection: 'Telegram 搜索',
    x_ca_collection: 'X 搜索',
    grok_ca_research: 'Grok 研究',
    ca_research: 'Grok 研究',
    telegram_entity_extraction: 'Telegram 实体提取',
    grok_entity_lookup: '实体补充',
    entity_lookup: '实体补充',
    gmgn_narrative: 'GMGN 叙事',
    final_writer: '最终写作',
    final_validation: '结果校验',
    narrative_pipeline: '叙事流程',
  };
  return stage ? labels[stage] || stage : '未记录';
}

function narrativeDecisionLabel(code: string | null | undefined): string {
  const labels: Record<string, string> = {
    no_materials: '没有可用材料',
    materials_but_no_type: '有材料但未选出类型',
    type_selected_but_empty_reader_text: '已选类型但正文为空',
    writer_returned_empty: '最终写作者返回空正文',
    no_usable_angle: '没有可用叙事角度',
    final_validation_error: '最终结果校验失败',
    completed: '已完成',
    narrative_error: '叙事流程异常',
  };
  return code ? labels[code] || code : '未记录';
}

function primaryTypeLabel(value: string | null | undefined): string {
  const labels: Record<string, string> = {
    pure_meme: '纯 Meme',
    celebrity_anchor: '人物锚点',
    app_linked: '应用关联',
  };
  return value ? labels[value] || value : '未判断/未形成';
}

function materialPreview(material: MemeNarrativeMaterial, index: number): string {
  return textValue(
    material.statement
      || material.claim
      || material.text
      || material.quote
      || material.action
      || material.id,
    `材料 ${index + 1}`,
  );
}

function MaterialList({ title, materials }: { title: string; materials: MemeNarrativeMaterial[] }) {
  const [openMaterials, setOpenMaterials] = useState<Record<string, boolean>>({});
  return (
    <div className="memeAuditMaterialGroup">
      <div className="memeAuditSubheading"><strong>{title}</strong><span>{materials.length} 条</span></div>
      {materials.length === 0 ? (
        <p className="memeAuditMuted">未形成。</p>
      ) : (
        <div className="memeAuditMaterialList">
          {materials.map((material, index) => (
            <article className="memeAuditMaterial" key={textValue(material.id, `${title}-${index}`)}>
              {(() => {
                const materialKey = textValue(material.id, `${title}-${index}`);
                const isOpen = Boolean(openMaterials[materialKey]);
                return (
                  <>
                    <button
                      className="memeAuditMaterialHeader"
                      type="button"
                      aria-expanded={isOpen}
                      onClick={() => setOpenMaterials((current) => ({ ...current, [materialKey]: !isOpen }))}
                    >
                      {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                      <strong>{materialPreview(material, index)}</strong>
                    </button>
                    {isOpen && (
                      <div className="memeAuditMaterialFields">
                        {Object.entries(material).map(([key, value]) => (
                          <span key={key}><b>{key}</b>{typeof value === 'object' ? JSON.stringify(value) : textValue(value, '-')}</span>
                        ))}
                      </div>
                    )}
                  </>
                );
              })()}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}

function TelegramAudit({ contexts }: { contexts: MemeNarrativeMaterial[] }) {
  const [bucket, setBucket] = useState<'oldest' | 'newest' | null>(null);
  const [openHits, setOpenHits] = useState<Record<string, boolean>>({});
  const sorted = [...contexts].sort((left, right) => textValue(left.sent_at).localeCompare(textValue(right.sent_at)));
  const oldest = sorted.slice(0, 20);
  const newest = sorted.slice(-20).reverse();
  const activeContexts = bucket === 'oldest' ? oldest : bucket === 'newest' ? newest : [];

  return (
    <div className="memeAuditTelegram">
      <div className="memeAuditSubheading"><strong>Telegram 命中</strong><span>{contexts.length} 条</span></div>
      {contexts.length === 0 ? <p className="memeAuditMuted">没有 Telegram 命中。</p> : (
        <>
          <div className="memeAuditNestedTabs">
            {(['oldest', 'newest'] as const).map((key) => (
              <button
                className={bucket === key ? 'memeAuditNestedTab active' : 'memeAuditNestedTab'}
                key={key}
                type="button"
                aria-expanded={bucket === key}
                onClick={() => setBucket(bucket === key ? null : key)}
              >
                {key === 'oldest' ? '最老 20 条命中' : '最新 20 条命中'}
                <span>{key === 'oldest' ? oldest.length : newest.length}</span>
              </button>
            ))}
          </div>
          {activeContexts.length > 0 && (
            <div className="memeAuditHitList">
              {activeContexts.map((hit, index) => {
                const contextRows = listValue(hit.context);
                const hitRow = contextRows.find((row) => Number(row.offset) === 0) || contextRows[0] || {};
                const key = `${textValue(hit.chat_title, 'chat')}:${textValue(hit.message_id, String(index))}`;
                const open = Boolean(openHits[key]);
                return (
                  <article className={open ? 'memeAuditHit open' : 'memeAuditHit'} key={key}>
                    <button
                      className="memeAuditHitHeader"
                      type="button"
                      aria-expanded={open}
                      onClick={() => setOpenHits((current) => ({ ...current, [key]: !open }))}
                    >
                      {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                      <span>{textValue(hit.chat_title, '未命名群组')}</span>
                      <time>{textValue(hit.sent_at, '时间未知')}</time>
                      <b>#{textValue(hit.message_id, '-')}</b>
                    </button>
                    {open && (
                      <div className="memeAuditHitBody">
                        <div className="memeAuditHitMeta">
                          <span>发送者：{textValue(hitRow.sender_username || hitRow.sender_name, '未知')}</span>
                          <span>匹配词：{Array.isArray(hit.matched_terms) ? hit.matched_terms.join('、') : '未记录'}</span>
                        </div>
                        <div className="memeAuditContextBlock">
                          <strong>命中消息</strong>
                          <p>{textValue(hitRow.text, '未保存命中消息')}</p>
                        </div>
                        <div className="memeAuditContextColumns">
                          <div>
                            <strong>前 2 条上下文</strong>
                            {contextRows.filter((row) => Number(row.offset) < 0).map((row, rowIndex) => (
                              <p key={`${key}-before-${rowIndex}`}><small>{textValue(row.sent_at)}</small>{textValue(row.text, '-')}</p>
                            ))}
                          </div>
                          <div>
                            <strong>后 15 条上下文</strong>
                            {contextRows.filter((row) => Number(row.offset) > 0).map((row, rowIndex) => (
                              <p key={`${key}-after-${rowIndex}`}><small>{textValue(row.sent_at)}</small>{textValue(row.text, '-')}</p>
                            ))}
                          </div>
                        </div>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function MemeNarrativeAudit({ item }: { item: MemeDashboardItem }) {
  const [detail, setDetail] = useState<MemeNarrativeDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const [section, setSection] = useState<MemeAuditSection | null>(null);

  const loadDetail = async () => {
    if (detail || loading) return;
    setLoading(true);
    setError('');
    try {
      const nextDetail = await getMemeNarrativeDetail(item.id);
      setDetail(nextDetail);
      if (nextDetail.narrative?.status === 'error' || nextDetail.narrative?.status === 'empty' || item.status === 'retry_wait' || item.status === 'discarded') {
        setSection('diagnostic');
      }
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : String(loadError));
    } finally {
      setLoading(false);
    }
  };

  const toggleAudit = () => {
    const next = !open;
    setOpen(next);
    if (next) void loadDetail();
  };

  const narrative = detail?.narrative;
  const counts = recordValue(narrative?.material_counts) as Record<string, number>;
  const toggleSection = (key: MemeAuditSection) => setSection(section === key ? null : key);

  const sectionButton = (key: MemeAuditSection, label: string) => (
    <button className="memeAuditSectionHeader" type="button" aria-expanded={section === key} onClick={() => toggleSection(key)}>
      <span>{section === key ? <ChevronDown size={16} /> : <ChevronRight size={16} />}</span>
      <strong>{label}</strong>
    </button>
  );

  return (
    <div className="memeAudit">
      <button className={open ? 'memeAuditTrigger active' : 'memeAuditTrigger'} type="button" onClick={toggleAudit} aria-expanded={open}>
        {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        <span>叙事审计</span>
        {item.narrative_available && <em>{item.narrative_status || '已记录'}</em>}
      </button>
      {open && (
        <div className="memeAuditPanel">
          {loading && <p className="memeAuditMuted">正在加载叙事详情...</p>}
          {error && <p className="memeAuditError">详情加载失败：{error}</p>}
          {!loading && !error && detail?.narrative && (
            <>
              <div className="memeAuditSections">
                <section>
                  {sectionButton('diagnostic', '失败诊断 / 运行状态')}
                  {section === 'diagnostic' && (
                    <div className="memeAuditSectionBody">
                      <div className="memeAuditDiagnosticGrid">
                        <span><b>任务状态</b>{memeStatusLabel(item)}</span>
                        <span><b>叙事状态</b>{textValue(narrative?.status || item.narrative_status, '未记录')}</span>
                        <span><b>失败阶段</b>{narrativeStageLabel(narrative?.failure_stage || item.failure_stage)}</span>
                        <span><b>失败码</b>{textValue(narrative?.failure_code || item.failure_code, '无')}</span>
                        <span><b>决策码</b>{narrativeDecisionLabel(narrative?.decision_code)}</span>
                        <span><b>任务原因</b>{item.reason || '无'}</span>
                      </div>
                      <p className="memeAuditReason">{textValue(narrative?.failure_message || narrative?.decision_reason, item.reason || '暂无具体诊断原因。')}</p>
                    </div>
                  )}
                </section>
                <section>
                  {sectionButton('final', '最终判断')}
                  {section === 'final' && (
                    <div className="memeAuditSectionBody">
                      <div className="memeAuditDecisionGrid">
                        <span><b>最终类型</b>{primaryTypeLabel(textValue(narrative?.primary_type || item.primary_type))}</span>
                        <span><b>类型字段</b>{textValue(narrative?.primary_type || item.primary_type, '未判断/未形成')}</span>
                        <span><b>决策原因</b>{narrativeDecisionLabel(narrative?.decision_code)}</span>
                      </div>
                      <p className="memeAuditReason">{textValue(narrative?.decision_reason, '未记录确定性判断原因。')}</p>
                      <div className="memeAuditMaterialSummary">
                        <span>source {listValue(narrative?.source_materials).length ? '已形成' : '未形成'}</span>
                        <span>angle {listValue(narrative?.angle_materials).length ? '已形成' : '未形成'}</span>
                        <span>supplement {listValue(narrative?.supplemental_information).length ? '已形成' : '未形成'}</span>
                      </div>
                      <MaterialList title="Source 材料" materials={listValue(narrative?.source_materials)} />
                      <MaterialList title="Angle 材料" materials={listValue(narrative?.angle_materials)} />
                      <MaterialList title="Supplement 材料" materials={listValue(narrative?.supplemental_information)} />
                      <div className="memeAuditIds">
                        <span><b>核心逻辑材料</b>{(narrative?.core_logic_material_ids || []).join('、') || '无'}</span>
                        <span><b>使用材料</b>{(narrative?.used_material_ids || []).join('、') || '无'}</span>
                        <span><b>丢弃材料</b>{(narrative?.discarded_material_ids || []).join('、') || '无'}</span>
                      </div>
                      <div className="memeAuditReaderText">
                        <strong>最终 reader_text</strong>
                        <p>{textValue(narrative?.reader_text, '未形成可读正文。')}</p>
                      </div>
                    </div>
                  )}
                </section>
                <section>
                  {sectionButton('telegram', 'Telegram 消息')}
                  {section === 'telegram' && <div className="memeAuditSectionBody"><TelegramAudit contexts={listValue(narrative?.telegram_contexts)} /></div>}
                </section>
                <section>
                  {sectionButton('fast_sources', '快速叙事信源')}
                  {section === 'fast_sources' && (
                    <div className="memeAuditSectionBody">
                      <MaterialList title="X 原帖" materials={listValue(narrative?.x_posts)} />
                      <MaterialList title="GMGN 链接账号推文" materials={listValue(narrative?.gmgn_x_posts)} />
                      <MaterialList title="GMGN 链接网站内容" materials={listValue(narrative?.gmgn_website_pages)} />
                      <MaterialList title="某信源材料" materials={listValue(narrative?.fomo_materials)} />
                      <strong>榜单入选条件与首次入选时间</strong>
                      <pre className="memeAuditPre">{JSON.stringify(narrative?.discovery || {}, null, 2)}</pre>
                      <strong>Grok Bot 请求与原始结果</strong>
                      <pre className="memeAuditPre">{JSON.stringify(narrative?.grok_routine || {}, null, 2)}</pre>
                    </div>
                  )}
                </section>
                <section>
                  {sectionButton('performance', '性能与调用诊断')}
                  {section === 'performance' && (
                    <div className="memeAuditSectionBody">
                      <div className="memeAuditTiming">
                        <span><b>排队等待</b>{fmtMemeDuration(item.timing.queue_duration_ms)}</span>
                        <span><b>叙事流程</b>{fmtMemeDuration(item.timing.narrative_duration_ms)}</span>
                        <span><b>发布写入</b>{fmtMemeDuration(item.timing.publishing_duration_ms)}</span>
                        <span><b>总耗时</b>{fmtMemeDuration(item.timing.total_duration_ms)}</span>
                      </div>
                      {(() => {
                        const performance = recordValue(narrative?.performance);
                        const calls = Array.isArray(performance.calls)
                          ? performance.calls.map(recordValue).filter((call) => typeof call.stage === 'string' && typeof call.duration_ms === 'number')
                          : [];
                        return calls.length > 0 ? (
                          <div className="memeAuditTiming memeAuditTiming--calls">
                            {calls.map((call) => (
                              <span key={String(call.stage)}><b>{narrativeStageLabel(String(call.stage))}</b>{fmtMemeDuration(Number(call.duration_ms))}</span>
                            ))}
                          </div>
                        ) : null;
                      })()}
                      <div className="memeAuditCounts">
                        {Object.entries(counts).map(([key, value]) => <span key={key}><b>{key}</b>{String(value)}</span>)}
                      </div>
                      <strong>快速信源诊断</strong>
                      <pre className="memeAuditPre">{JSON.stringify(narrative?.fast_evidence || {}, null, 2)}</pre>
                      <pre className="memeAuditPre">{JSON.stringify(narrative?.performance || {}, null, 2)}</pre>
                    </div>
                  )}
                </section>
              </div>
            </>
          )}
          {!loading && !error && detail && !detail.available && (
            <p className="memeAuditMuted">这条任务没有保存叙事审计详情，通常是旧任务或尚未进入叙事流程。</p>
          )}
        </div>
      )}
    </div>
  );
}

function MemeDashboardPanel({ dashboard, loading }: { dashboard: MemeDashboard | null; loading: boolean }) {
  const items = dashboard?.items || [];
  const generatedCount = items.filter((item) => item.title || item.content).length;
  const communityCount = items.filter((item) => item.trigger_kind === 'tg_burst').length;

  return (
    <section className="memeLayout">
      <div className="memeSummaryBand">
        <div>
          <span>最近记录</span>
          <strong>{items.length}</strong>
        </div>
        <div>
          <span>已生成文本</span>
          <strong>{generatedCount}</strong>
        </div>
        <div>
          <span>社群热议触发</span>
          <strong>{communityCount}</strong>
        </div>
      </div>

      {loading && <div className="emptyState">Meme栏目数据加载中。</div>}
      {!loading && dashboard && !dashboard.available && (
        <div className="emptyState">{dashboard.last_error || 'Meme速递数据暂不可用。'}</div>
      )}
      {!loading && dashboard?.available && items.length === 0 && <div className="emptyState">暂无该栏目记录。</div>}

      <div className="memeList">
        {items.map((item) => {
          const community = item.trigger_kind === 'tg_burst';
          const dexscreenerUrl = `https://dexscreener.com/${encodeURIComponent(item.chain === 'eth' ? 'ethereum' : item.chain)}/${encodeURIComponent(item.address)}`;
          return (
            <article className="memeItem" key={item.id}>
              <header className="memeItemHeader">
                <div>
                  <div className="memeTitleRow">
                    <strong>{item.symbol || '?'}</strong>
                    {item.name && item.name !== item.symbol && <span>{item.name}</span>}
                    <span className={community ? 'statusPill' : 'statusPill neutral'}>
                      {item.trigger_kind === 'daily_hot' ? '今日热门Meme' : community ? '社群热议' : '普通新币'}
                    </span>
                    <span className={item.status === 'discarded' || item.status.endsWith('failed') ? 'statusPill warn' : 'statusPill'}>
                      {memeStatusLabel(item)}
                    </span>
                  </div>
                  <time>{fmtTime(item.updated_at)}</time>
                </div>
                <strong className="memeMarketCap">{fmtMemeMarketCap(item.market_cap)}</strong>
              </header>

              <div className="memeMetaGrid">
                <div className="memeAddressMeta">
                  <span>CA</span>
                  <a href={dexscreenerUrl} target="_blank" rel="noreferrer">{item.address}</a>
                </div>
                <div>
                  <span>来源</span>
                  <strong>{item.trigger_kind === 'daily_hot' ? 'GMGN 热门榜单' : community ? 'Telegram 白名单社群' : item.platform}</strong>
                </div>
                <div>
                  <span>{community ? '热议数据' : '触发档位'}</span>
                  <strong>
                    {community
                      ? `${item.mention_count ?? '-'} 次 · ${item.sender_count ?? '-'} 人 · ${item.chat_count ?? '-'} 群`
                      : fmtMemeMarketCap(item.trigger_kind === 'daily_hot' ? item.market_cap : item.trigger_level)}
                  </strong>
                </div>
              </div>

              {item.market_verification && <div className="memeQuoteAudit">
                <strong>{item.market_verification.status === 'suspect' ? '市值存疑' : item.market_verification.status === 'passed' ? '市值验证通过' : '市值验证暂不可用'}</strong>
                <span> · 写作触发时核验 · Dexscreener {fmtMemeMarketCap(item.market_verification.dexscreener_market_cap)}</span>
                {Object.entries(item.market_verification.providers).map(([name, value]) => <p key={name}>
                  {name}：{fmtMemeMarketCap(value.market_cap)}{value.deviation != null ? ` · 偏差 ${(value.deviation * 100).toFixed(2)}%` : ' · 无有效市值'}
                </p>)}
              </div>}

              <div className="memeGeneratedText">
                {item.title ? <h2>{item.title}</h2> : <h2>尚未生成标题</h2>}
                {item.content ? <p>{item.content}</p> : <p>{item.reason === 'market_cap_suspect'
                  ? '验证源与 Dexscreener 的市值偏差超过 15%，已停止写作。'
                  : item.reason.includes('market_verification_unavailable') ? '暂无有效验证市值，本次未写作。' : item.reason || '任务仍在处理中。'}</p>}
              </div>
              {item.delivery_reconciliation_available && <div className="memeDeliveryReconcile">
                <span>投递结果不确定，请先核对后台草稿。</span>
                <button type="button" className="secondaryButton" onClick={async () => {
                  if (!window.confirm('已确认上游没有创建该草稿？确认后任务会重新进入重试队列。')) return;
                  await reconcileMemeDelivery(item.id, 'confirmed_not_published');
                  window.location.reload();
                }}>确认未创建并重试</button>
                <button type="button" className="secondaryButton" onClick={async () => {
                  if (!window.confirm('已确认上游已创建该草稿？')) return;
                  await reconcileMemeDelivery(item.id, 'confirmed_published');
                  window.location.reload();
                }}>确认已创建</button>
              </div>}
              <MemeNarrativeAudit item={item} />
            </article>
          );
        })}
      </div>
    </section>
  );
}

function Jin10Panel({
  settings,
  tasks,
  loading,
  saving,
  onSave,
}: {
  settings: Jin10Settings;
  tasks: TaskItem[];
  loading: boolean;
  saving: boolean;
  onSave: (event: FormEvent<HTMLFormElement>) => Promise<void>;
}) {
  return (
    <section className="jin10Layout">
      <form className="settingsForm jin10SettingsForm" onSubmit={onSave} key={settings.updated_at ?? 'initial'}>
        <label className="inlineToggle">
          <input name="enabled" type="checkbox" defaultChecked={settings.enabled} />
          <span>{settings.enabled ? '开启' : '关闭'}</span>
        </label>
        <label>
          <span>频率秒</span>
          <input name="interval_seconds" type="number" min="10" max="3600" defaultValue={settings.interval_seconds} />
        </label>
        <label>
          <span>Channel</span>
          <input name="channel" placeholder="默认空" defaultValue={settings.channel ?? ''} />
        </label>
        <label className="wideField">
          <span>Endpoint</span>
          <input name="endpoint_url" defaultValue={settings.endpoint_url} />
        </label>
        <label className="wideField">
          <span>Headers</span>
          <textarea name="request_headers" rows={7} defaultValue={JSON.stringify(settings.request_headers || {}, null, 2)} />
        </label>
        <button className="primaryButton" type="submit" disabled={saving}>
          <Save size={17} /> 保存
        </button>
      </form>

      <section className="section">
        <div className="sectionHeader">
          <h2>运行状态</h2>
          <span>{loading ? '加载中' : settings.enabled ? '已开启' : '已关闭'}</span>
        </div>
        <div className="statusGrid">
          <div>
            <strong>最近轮询</strong>
            <span>{fmtTime(settings.last_polled_at)}</span>
          </div>
          <div>
            <strong>最近成功</strong>
            <span>{fmtTime(settings.last_success_at)}</span>
          </div>
          <div>
            <strong>最近错误</strong>
            <span>{settings.last_error || '-'}</span>
          </div>
        </div>
      </section>

      <section className="section">
        <div className="sectionHeader">
          <h2>最近入库</h2>
          <span>{tasks.length} 条</span>
        </div>
        <TaskTable tasks={tasks} emptyText="暂无金十入库任务。" />
      </section>
    </section>
  );
}

function WhaleWatchPanel({
  addresses,
  states,
  activities,
  loading,
  newAddress,
  saving,
  onNewAddressChange,
  onAdd,
  onPatch,
  onDelete,
}: {
  addresses: WhaleWatchAddress[];
  states: WhaleWatchChainState[];
  activities: WhaleWatchActivity[];
  loading: boolean;
  newAddress: { address: string; label: string };
  saving: boolean;
  onNewAddressChange: (value: { address: string; label: string }) => void;
  onAdd: (event: FormEvent<HTMLFormElement>) => Promise<void>;
  onPatch: (address: WhaleWatchAddress, patch: WhaleWatchAddressPatch) => Promise<void>;
  onDelete: (address: WhaleWatchAddress) => Promise<void>;
}) {
  const statesByAddress = useMemo(() => {
    const grouped: Record<number, WhaleWatchChainState[]> = {};
    for (const state of states) {
      grouped[state.address_id] = [...(grouped[state.address_id] || []), state];
    }
    return grouped;
  }, [states]);

  return (
    <section className="whaleLayout">
          <form className="whaleAddressForm" onSubmit={onAdd}>
            <input
              placeholder="0x..."
              value={newAddress.address}
              onChange={(event) => onNewAddressChange({ ...newAddress, address: event.target.value })}
            />
            <input
              placeholder="自定义标签，例如 Binance 充值地址"
              value={newAddress.label}
              onChange={(event) => onNewAddressChange({ ...newAddress, label: event.target.value })}
            />
            <button className="primaryButton" type="submit" disabled={saving}>
              <Plus size={17} /> 添加地址
            </button>
          </form>

          <div className="sectionHeader">
            <h2>链上地址</h2>
            <span>{loading ? '加载中...' : `${addresses.length} 个地址`}</span>
          </div>
          <div className="whaleAddressList">
            {!loading && addresses.length === 0 && <div className="emptyState">暂无链上地址，先添加一个地址。</div>}
            {addresses.map((address) => (
              <WhaleAddressRow
                key={address.id}
                address={address}
                states={statesByAddress[address.id] || []}
                onPatch={onPatch}
                onDelete={onDelete}
              />
            ))}
          </div>

          <div className="sectionHeader">
            <h2>最近播报</h2>
            <span>{activities.length} 条</span>
          </div>
          <div className="taskList">
            {activities.length === 0 && <div className="emptyState">暂无链上活动播报。</div>}
            {activities.map((activity) => (
              <article className="taskItem" key={activity.id}>
                <a href={activity.tx_url} target="_blank" rel="noreferrer">
                  {activity.activity_type === 'swap' ? 'Swap' : '转账'} · {activity.chain_key}
                </a>
                <p>{activity.telegram_text}</p>
                <div>
                  <span>{activity.summary}</span>
                  <time>{fmtTime(activity.created_at)}</time>
                </div>
              </article>
            ))}
          </div>
    </section>
  );
}

function WhaleAddressRow({
  address,
  states,
  onPatch,
  onDelete,
}: {
  address: WhaleWatchAddress;
  states: WhaleWatchChainState[];
  onPatch: (address: WhaleWatchAddress, patch: WhaleWatchAddressPatch) => Promise<void>;
  onDelete: (address: WhaleWatchAddress) => Promise<void>;
}) {
  return (
    <article className={address.enabled ? 'accountRow' : 'accountRow disabled'}>
      <div className="accountIdentity">
        <div className="statusDot" />
        <div>
          <strong>{address.label}</strong>
          <span>{address.address}</span>
        </div>
      </div>
      <div className="whaleStateList">
        {states.length === 0 ? (
          <span>等待 worker 初始化</span>
        ) : (
          states.map((state) => (
            <span key={`${address.id}-${state.chain_key}`}>
              {state.chain_key}: {state.last_error || `区块 ${state.last_seen_block ?? '-'}`} · {fmtTime(state.last_success_at)}
            </span>
          ))
        )}
      </div>
      <div className="rowActions">
        <button
          className="iconButton"
          type="button"
          onClick={() => onPatch(address, { enabled: !address.enabled })}
          title={address.enabled ? '停用' : '启用'}
        >
          {address.enabled ? <Pause size={17} /> : <Zap size={17} />}
        </button>
        <button className="iconButton danger" type="button" onClick={() => onDelete(address)} title="删除">
          <Trash2 size={17} />
        </button>
      </div>
    </article>
  );
}

function NonMainstreamPanel({
  settings,
  sources,
  loading,
  saving,
  title,
  emptyText,
  onSettingChange,
  onSave,
  onToggleSource,
  onRenameSource,
  onResetProxy,
}: {
  settings: NonMainstreamSettings;
  sources: NonMainstreamSource[];
  loading: boolean;
  saving: boolean;
  title: string;
  emptyText: string;
  onSettingChange: (key: 'global_interval_seconds' | 'jitter_seconds', value: string) => void;
  onSave: (event: FormEvent<HTMLFormElement>) => Promise<void>;
  onToggleSource: (source: NonMainstreamSource, enabled: boolean) => Promise<void>;
  onRenameSource: (source: NonMainstreamSource, displayName: string) => Promise<void>;
  onResetProxy: (source: NonMainstreamSource) => Promise<void>;
}) {
  const writeFlowSources = sources.filter((source) => source.pipeline_mode !== 'alert_only');
  const alertOnlySources = sources.filter((source) => source.pipeline_mode === 'alert_only');

  return (
    <section className="nonMainstreamLayout">
      <form className="nonMainstreamSettingsForm" onSubmit={onSave}>
        <label>
          <span>全局频率</span>
          <input
            name="global_interval_seconds"
            type="number"
            min="10"
            max="3600"
            value={settings.global_interval_seconds}
            onChange={(event) => onSettingChange('global_interval_seconds', event.target.value)}
          />
        </label>
        <label>
          <span>抖动秒</span>
          <input
            name="jitter_seconds"
            type="number"
            min="0"
            max="300"
            value={settings.jitter_seconds}
            onChange={(event) => onSettingChange('jitter_seconds', event.target.value)}
          />
        </label>
        <button className="primaryButton" type="submit" disabled={saving}>
          <Save size={17} /> 保存
        </button>
      </form>

      <div className="nonMainstreamList">
        <div className="sectionHeader">
          <h2>{title}</h2>
          <span>{loading ? '加载中' : `${sources.length} 个站点`}</span>
        </div>
        {sources.length === 0 && <div className="emptyState">{emptyText}</div>}
        {writeFlowSources.length > 0 && (
          <>
            <div className="sectionHeader">
              <h2>进入编写链路</h2>
              <span>{writeFlowSources.length} 个站点</span>
            </div>
            {writeFlowSources.map((source) => (
              <NonMainstreamSourceRow key={source.id} source={source} settings={settings} onToggleSource={onToggleSource} onRenameSource={onRenameSource} onResetProxy={onResetProxy} />
            ))}
          </>
        )}
        {alertOnlySources.length > 0 && (
          <>
            <div className="sectionHeader">
              <h2>标题提醒链路</h2>
              <span>{alertOnlySources.length} 个站点</span>
            </div>
            {alertOnlySources.map((source) => (
              <NonMainstreamSourceRow key={source.id} source={source} settings={settings} onToggleSource={onToggleSource} onRenameSource={onRenameSource} onResetProxy={onResetProxy} />
            ))}
          </>
        )}
      </div>
    </section>
  );
}

function PublisherPanel({
  config,
  promptPreview,
  loading,
  loadWarning,
  saving,
  onChange,
  onSave,
}: {
  config: PublisherRuleConfig;
  promptPreview: string;
  loading: boolean;
  loadWarning: string;
  saving: boolean;
  onChange: (config: PublisherRuleConfig) => void;
  onSave: () => Promise<void>;
}) {
  function patchProfile(profileKey: PublisherRuleProfileKey, patch: Partial<PublisherRuleProfile>) {
    onChange({ ...config, [profileKey]: { ...config[profileKey], ...patch } });
  }

  function patchRule(profileKey: PublisherRuleProfileKey, kind: 'allow_rules' | 'deny_rules', ruleId: string, patch: Partial<PublisherRule>) {
    const profile = config[profileKey];
    patchProfile(profileKey, {
      [kind]: profile[kind].map((rule) => (rule.id === ruleId ? { ...rule, ...patch } : rule)),
    } as Partial<PublisherRuleProfile>);
  }

  function addRule(profileKey: PublisherRuleProfileKey, kind: 'allow_rules' | 'deny_rules') {
    const profile = config[profileKey];
    const rule: PublisherRule = {
      id: `${kind}-${Date.now()}-${Math.random().toString(16).slice(2)}`,
      name: '',
      description: '',
      enabled: false,
      examples: [],
    };
    patchProfile(profileKey, { [kind]: [...profile[kind], rule] } as Partial<PublisherRuleProfile>);
  }

  function removeRule(profileKey: PublisherRuleProfileKey, kind: 'allow_rules' | 'deny_rules', ruleId: string) {
    const profile = config[profileKey];
    patchProfile(profileKey, { [kind]: profile[kind].filter((rule) => rule.id !== ruleId) } as Partial<PublisherRuleProfile>);
  }

  function updateExample(profileKey: PublisherRuleProfileKey, kind: 'allow_rules' | 'deny_rules', rule: PublisherRule, index: number, value: string) {
    patchRule(profileKey, kind, rule.id, {
      examples: rule.examples.map((example, currentIndex) => (currentIndex === index ? value : example)),
    });
  }

  function addExample(profileKey: PublisherRuleProfileKey, kind: 'allow_rules' | 'deny_rules', rule: PublisherRule) {
    patchRule(profileKey, kind, rule.id, { examples: [...rule.examples, ''] });
  }

  function removeExample(profileKey: PublisherRuleProfileKey, kind: 'allow_rules' | 'deny_rules', rule: PublisherRule, index: number) {
    patchRule(profileKey, kind, rule.id, { examples: rule.examples.filter((_, currentIndex) => currentIndex !== index) });
  }

  return (
    <section className="publisherLayout">
      <div className="publisherToolbar">
        <div>
          <strong>发布者规则</strong>
          <span>
            排除优先；未命中启用通过规则时默认挂后台。{config.updated_at ? `上次保存：${fmtTime(config.updated_at)}` : ''}
          </span>
        </div>
        <button className="primaryButton" type="button" disabled={saving || loading} onClick={() => void onSave()}>
          <Save size={17} /> 保存规则
        </button>
      </div>

      {loading ? <div className="emptyState">发布者规则加载中。</div> : null}
      {!loading && loadWarning ? <div className="emptyState compact">{loadWarning}</div> : null}

      {!loading && (
        <>
          <PublisherProfileEditor
            profile={config.regular}
            disabled={false}
            onPatch={(patch) => patchProfile('regular', patch)}
            onPatchRule={(kind, ruleId, patch) => patchRule('regular', kind, ruleId, patch)}
            onAddRule={(kind) => addRule('regular', kind)}
            onRemoveRule={(kind, ruleId) => removeRule('regular', kind, ruleId)}
            onAddExample={(kind, rule) => addExample('regular', kind, rule)}
            onUpdateExample={(kind, rule, index, value) => updateExample('regular', kind, rule, index, value)}
            onRemoveExample={(kind, rule, index) => removeExample('regular', kind, rule, index)}
          />

          <PublisherProfileEditor
            profile={config.ai_source}
            disabled
            badge="暂未启用"
            onPatch={(patch) => patchProfile('ai_source', patch)}
            onPatchRule={(kind, ruleId, patch) => patchRule('ai_source', kind, ruleId, patch)}
            onAddRule={(kind) => addRule('ai_source', kind)}
            onRemoveRule={(kind, ruleId) => removeRule('ai_source', kind, ruleId)}
            onAddExample={(kind, rule) => addExample('ai_source', kind, rule)}
            onUpdateExample={(kind, rule, index, value) => updateExample('ai_source', kind, rule, index, value)}
            onRemoveExample={(kind, rule, index) => removeExample('ai_source', kind, rule, index)}
          />

          {promptPreview && (
            <div className="publisherSection">
              <div className="sectionHeader">
                <h2>服务器拼接 Prompt 预览</h2>
                <span>常规</span>
              </div>
              <pre className="publisherPromptPreview">{promptPreview}</pre>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function PublisherProfileEditor({
  profile,
  disabled,
  badge,
  onPatch,
  onPatchRule,
  onAddRule,
  onRemoveRule,
  onAddExample,
  onUpdateExample,
  onRemoveExample,
}: {
  profile: PublisherRuleProfile;
  disabled: boolean;
  badge?: string;
  onPatch: (patch: Partial<PublisherRuleProfile>) => void;
  onPatchRule: (kind: 'allow_rules' | 'deny_rules', ruleId: string, patch: Partial<PublisherRule>) => void;
  onAddRule: (kind: 'allow_rules' | 'deny_rules') => void;
  onRemoveRule: (kind: 'allow_rules' | 'deny_rules', ruleId: string) => void;
  onAddExample: (kind: 'allow_rules' | 'deny_rules', rule: PublisherRule) => void;
  onUpdateExample: (kind: 'allow_rules' | 'deny_rules', rule: PublisherRule, index: number, value: string) => void;
  onRemoveExample: (kind: 'allow_rules' | 'deny_rules', rule: PublisherRule, index: number) => void;
}) {
  return (
    <div className={disabled ? 'publisherProfile disabled' : 'publisherProfile'}>
      <div className="publisherProfileHeader">
        <div>
          <h2>
            {profile.label}
            {badge && <span>{badge}</span>}
          </h2>
          <p>{profile.note}</p>
        </div>
        <label className="publisherToggle">
          <span>{profile.enabled ? '已启用' : '已停用'}</span>
          <input type="checkbox" checked={profile.enabled} disabled={disabled} onChange={(event) => onPatch({ enabled: event.target.checked })} />
        </label>
      </div>

      <div className="publisherRuleColumns">
        <PublisherRuleGroup
          title="通过规则"
          hint="命中任意启用通过规则，且未命中排除规则时，允许自动发布。"
          kind="allow_rules"
          rules={profile.allow_rules}
          disabled={disabled}
          onPatchRule={onPatchRule}
          onAddRule={onAddRule}
          onRemoveRule={onRemoveRule}
          onAddExample={onAddExample}
          onUpdateExample={onUpdateExample}
          onRemoveExample={onRemoveExample}
        />
        <PublisherRuleGroup
          title="排除规则"
          hint="排除优先。命中任意启用排除规则时直接挂后台。"
          kind="deny_rules"
          rules={profile.deny_rules}
          disabled={disabled}
          onPatchRule={onPatchRule}
          onAddRule={onAddRule}
          onRemoveRule={onRemoveRule}
          onAddExample={onAddExample}
          onUpdateExample={onUpdateExample}
          onRemoveExample={onRemoveExample}
        />
      </div>
    </div>
  );
}

function PublisherRuleGroup({
  title,
  hint,
  kind,
  rules,
  disabled,
  onPatchRule,
  onAddRule,
  onRemoveRule,
  onAddExample,
  onUpdateExample,
  onRemoveExample,
}: {
  title: string;
  hint: string;
  kind: 'allow_rules' | 'deny_rules';
  rules: PublisherRule[];
  disabled: boolean;
  onPatchRule: (kind: 'allow_rules' | 'deny_rules', ruleId: string, patch: Partial<PublisherRule>) => void;
  onAddRule: (kind: 'allow_rules' | 'deny_rules') => void;
  onRemoveRule: (kind: 'allow_rules' | 'deny_rules', ruleId: string) => void;
  onAddExample: (kind: 'allow_rules' | 'deny_rules', rule: PublisherRule) => void;
  onUpdateExample: (kind: 'allow_rules' | 'deny_rules', rule: PublisherRule, index: number, value: string) => void;
  onRemoveExample: (kind: 'allow_rules' | 'deny_rules', rule: PublisherRule, index: number) => void;
}) {
  return (
    <div className="publisherSection">
        <div className="sectionHeader">
          <h2>{title}</h2>
          <button className="secondaryButton compact" type="button" disabled={disabled} onClick={() => onAddRule(kind)}>
            <Plus size={15} /> 增加规则
          </button>
        </div>
        <p className="publisherHint">{hint}</p>
        <div className="publisherRuleList">
          {rules.map((rule) => (
            <div className="publisherRuleCard" key={rule.id}>
              <div className="publisherRuleTop">
                <label>
                  <span>规则名</span>
                  <input disabled={disabled} value={rule.name} onChange={(event) => onPatchRule(kind, rule.id, { name: event.target.value })} />
                </label>
                <label className="publisherToggle inline">
                  <span>{rule.enabled ? '启用' : '停用'}</span>
                  <input
                    type="checkbox"
                    disabled={disabled}
                    checked={rule.enabled}
                    onChange={(event) => onPatchRule(kind, rule.id, { enabled: event.target.checked })}
                  />
                </label>
                <button className="iconButton" type="button" disabled={disabled} onClick={() => onRemoveRule(kind, rule.id)}>
                  <Trash2 size={16} />
                </button>
              </div>
              <label>
                <span>规则说明</span>
                <textarea
                  disabled={disabled}
                  rows={3}
                  value={rule.description}
                  onChange={(event) => onPatchRule(kind, rule.id, { description: event.target.value })}
                />
              </label>
              <div className="publisherExamples">
                <div className="publisherExamplesHeader">
                  <span>案例列表</span>
                  <button className="secondaryButton compact" type="button" disabled={disabled} onClick={() => onAddExample(kind, rule)}>
                    <Plus size={14} /> 增加案例
                  </button>
                </div>
                {(rule.examples.length > 0 ? rule.examples : ['']).map((example, index) => (
                  <div className="publisherExampleRow" key={`${rule.id}-${index}`}>
                    <input
                      disabled={disabled}
                      value={example}
                      placeholder="例如：某项目完成 1000 万美元融资"
                      onChange={(event) => {
                        if (rule.examples.length === 0) {
                          onPatchRule(kind, rule.id, { examples: [event.target.value] });
                        } else {
                          onUpdateExample(kind, rule, index, event.target.value);
                        }
                      }}
                    />
                    <button
                      className="iconButton"
                      type="button"
                      disabled={disabled || rule.examples.length === 0}
                      onClick={() => onRemoveExample(kind, rule, index)}
                    >
                      <Trash2 size={15} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          ))}
          {rules.length === 0 && <p className="emptyHint">暂无规则。点击“增加规则”后，新规则默认停用。</p>}
        </div>
      </div>
  );
}

function formatFailureRateText(totalRuns?: number, failedRuns?: number, consecutiveFailures?: number): string | null {
  const total = totalRuns ?? 0;
  const failed = failedRuns ?? 0;
  if (total <= 0) return null;
  const pct = ((failed / total) * 100).toFixed(1);
  const streak = consecutiveFailures ?? 0;
  return streak > 0 ? `失败率 ${pct}% (${failed}/${total} · 连败 ${streak})` : `失败率 ${pct}% (${failed}/${total})`;
}

function NonMainstreamSourceRow({
  source,
  settings,
  onToggleSource,
  onRenameSource,
  onResetProxy,
}: {
  source: NonMainstreamSource;
  settings: NonMainstreamSettings;
  onToggleSource: (source: NonMainstreamSource, enabled: boolean) => Promise<void>;
  onRenameSource: (source: NonMainstreamSource, displayName: string) => Promise<void>;
  onResetProxy: (source: NonMainstreamSource) => Promise<void>;
}) {
  const [displayName, setDisplayName] = useState(source.display_name);
  const effectiveInterval = source.interval_seconds ?? settings.global_interval_seconds;
  const discoveryLabel =
    source.discovery_mode === 'telegram_primary_direct_fallback' ? 'Telegram 优先 · 直抓兜底' : '站点直抓';
  const failureRateText = formatFailureRateText(source.total_runs, source.failed_runs, source.consecutive_failures);
  const proxyBadgeText = source.proxy_enabled
    ? source.proxy_recovered === true
      ? '代理IP运行中 · 已恢复'
      : source.proxy_recovered === false
        ? '代理IP运行中 · 未恢复'
        : '代理IP运行中'
    : null;

  return (
    <article className={source.enabled ? 'sourceRow' : 'sourceRow disabled'}>
      <div className="sourceIdentity">
        <div className="statusDot" />
        <div>
          <div className="sourceNameEditor">
            <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} aria-label={`${source.site_key}标准名称`} />
            <button
              className="iconButton"
              type="button"
              onClick={() => void onRenameSource(source, displayName)}
              disabled={!displayName.trim() || displayName.trim() === source.display_name}
              title="保存标准名称"
            >
              <Save size={15} />
            </button>
          </div>
          <div className="sourceIdentityMeta">
            <span>{source.site_key}</span>
            {source.pipeline_mode === 'write_flow' && ['fortune_crypto', 'bloomberg_news'].includes(source.site_key) && (
              <span>全文优先，缺正文时提醒</span>
            )}
            {proxyBadgeText && (
              <span className={source.proxy_recovered === false ? 'sourceProxyBadge warn' : 'sourceProxyBadge'}>
                {proxyBadgeText}
              </span>
            )}
          </div>
        </div>
      </div>
      <div className="sourceMeta">
        <strong>{source.capture_method === 'html_request' ? 'HTML 直抓' : '浏览器模拟'}</strong>
        <span>{source.seeded_at ? '已 seed' : '待 seed'} · {effectiveInterval}s · {discoveryLabel}</span>
        {failureRateText && <span>{failureRateText}</span>}
      </div>
      <a className="sourceLink" href={source.homepage_url} target="_blank" rel="noreferrer">
        {source.homepage_url}
      </a>
      <div className="sourceStatus">
        <strong>{fmtTime(source.last_polled_at)}</strong>
        <span>
          {source.last_error || (source.last_success_at ? `上次成功 ${fmtTime(source.last_success_at)}` : '暂无执行记录')}
          {source.proxy_enabled && source.last_proxy_used ? ` · 代理 ${source.last_proxy_used}` : ''}
        </span>
      </div>
      <div className="rowActions">
        {source.proxy_enabled && (
          <button
            className="secondaryButton compactButton"
            type="button"
            onClick={() => void onResetProxy(source)}
            title="重置为直连抓取"
          >
            切回直连
          </button>
        )}
        <button
          className="iconButton"
          type="button"
          onClick={() => onToggleSource(source, !source.enabled)}
          title={source.enabled ? '停用' : '启用'}
        >
          {source.enabled ? <Pause size={17} /> : <Zap size={17} />}
        </button>
      </div>
    </article>
  );
}

function SourceHealthOverviewPanel({
  nonMainstreamSources,
  xAccounts,
  binanceSquareAccounts,
  proxyPoolState,
  loading,
  onRefresh,
  onResetProxy,
  onOpenView,
}: {
  nonMainstreamSources: NonMainstreamSource[];
  xAccounts: Account[];
  binanceSquareAccounts: BinanceSquareAccount[];
  proxyPoolState: ProxyPoolState | null;
  loading: boolean;
  onRefresh: () => void;
  onResetProxy: (source: NonMainstreamSource) => Promise<void>;
  onOpenView: (view: SourceManagementView) => void;
}) {
  const [scope, setScope] = useState<'all' | 'failed_or_proxy' | 'website' | 'x' | 'binance_square'>('failed_or_proxy');

  type OverviewRow = {
    key: string;
    kind: 'website' | 'x' | 'binance_square';
    kindLabel: string;
    name: string;
    identifier: string;
    enabled: boolean;
    hasError: boolean;
    proxyEnabled: boolean;
    proxyRecovered: boolean | null;
    lastProxyUsed: string | null;
    totalRuns: number;
    failedRuns: number;
    consecutiveFailures: number;
    lastPolledAt: string | null;
    lastSuccessAt: string | null;
    lastError: string | null;
    targetView: SourceManagementView;
    websiteSource?: NonMainstreamSource;
  };

  const allRows: OverviewRow[] = [
    ...nonMainstreamSources.map((s): OverviewRow => ({
      key: `web-${s.id}`,
      kind: 'website',
      kindLabel: s.source_group === 'ai_source' ? 'AI网站' : s.source_group === 'mixed_source' ? '混合网站' : 'Crypto网站',
      name: s.display_name,
      identifier: s.site_key,
      enabled: s.enabled,
      hasError: Boolean(s.last_error),
      proxyEnabled: Boolean(s.proxy_enabled),
      proxyRecovered: s.proxy_recovered ?? null,
      lastProxyUsed: s.last_proxy_used ?? null,
      totalRuns: s.total_runs ?? 0,
      failedRuns: s.failed_runs ?? 0,
      consecutiveFailures: s.consecutive_failures ?? 0,
      lastPolledAt: s.last_polled_at,
      lastSuccessAt: s.last_success_at,
      lastError: s.last_error,
      targetView: s.source_group === 'ai_source' ? 'ai_source' : s.source_group === 'mixed_source' ? 'mixed_source' : 'non_mainstream',
      websiteSource: s,
    })),
    ...xAccounts.map((a): OverviewRow => ({
      key: `x-${a.id}`,
      kind: 'x',
      kindLabel: 'X 账号',
      name: a.write_name || a.display_name || `@${a.username}`,
      identifier: `@${a.username}`,
      enabled: a.enabled,
      hasError: Boolean(a.last_error),
      proxyEnabled: false,
      proxyRecovered: null,
      lastProxyUsed: null,
      totalRuns: 0,
      failedRuns: 0,
      consecutiveFailures: 0,
      lastPolledAt: a.last_polled_at,
      lastSuccessAt: a.last_success_at,
      lastError: a.last_error,
      targetView: 'x',
    })),
    ...binanceSquareAccounts.map((b): OverviewRow => ({
      key: `bs-${b.id}`,
      kind: 'binance_square',
      kindLabel: '币安广场',
      name: b.write_name || b.display_name || b.slug,
      identifier: b.slug,
      enabled: b.enabled,
      hasError: Boolean(b.last_error),
      proxyEnabled: false,
      proxyRecovered: null,
      lastProxyUsed: null,
      totalRuns: 0,
      failedRuns: 0,
      consecutiveFailures: 0,
      lastPolledAt: b.last_polled_at,
      lastSuccessAt: b.last_success_at,
      lastError: b.last_error,
      targetView: 'binance_square',
    })),
  ];

  const sortedRows = [...allRows].sort((a, b) => {
    const score = (r: OverviewRow) => (r.hasError ? 4 : 0) + (r.proxyEnabled ? 2 : 0) + (r.enabled ? 1 : 0);
    return score(b) - score(a) || b.failedRuns - a.failedRuns;
  });

  const filteredRows = sortedRows.filter((row) => {
    if (scope === 'failed_or_proxy') return row.hasError || row.proxyEnabled || row.failedRuns > 0;
    if (scope === 'website') return row.kind === 'website';
    if (scope === 'x') return row.kind === 'x';
    if (scope === 'binance_square') return row.kind === 'binance_square';
    return true;
  });

  const enabledTotal = allRows.filter((r) => r.enabled).length;
  const failingCount = allRows.filter((r) => r.enabled && r.hasError).length;
  const proxyActiveCount = allRows.filter((r) => r.proxyEnabled).length;
  const proxyRecoveredCount = allRows.filter((r) => r.proxyEnabled && r.proxyRecovered === true).length;

  return (
    <section className="nonMainstreamLayout">
      <div className="sourceOverviewSummaryGrid">
        <div className="sourceOverviewCard">
          <span>启用信源总数</span>
          <strong>{enabledTotal}</strong>
          <small>网站 {nonMainstreamSources.length} · X {xAccounts.length} · 币安广场 {binanceSquareAccounts.length}</small>
        </div>
        <div className="sourceOverviewCard">
          <span>当前失效信源</span>
          <strong className={failingCount > 0 ? 'warnText' : ''}>{failingCount}</strong>
          <small>最近一次轮询存在报错</small>
        </div>
        <div className="sourceOverviewCard">
          <span>代理IP池接入中</span>
          <strong>{proxyActiveCount}</strong>
          <small>已恢复成功 {proxyRecoveredCount} 个</small>
        </div>
        <div className="sourceOverviewCard">
          <span>代理IP池自动更新</span>
          <strong>{proxyPoolState ? `${proxyPoolState.healthy_count}/${proxyPoolState.total_count}` : '待触发'}</strong>
          <small>
            {proxyPoolState?.last_refreshed_at
              ? `上次更新 ${fmtTime(proxyPoolState.last_refreshed_at)} · 每 ${Math.round(proxyPoolState.refresh_interval_seconds / 60)} 分钟`
              : '来源 proxifly/free-proxy-list · 失效时自动拉取并每 30 分钟刷新'}
          </small>
        </div>
      </div>

      <div className="sourceOverviewToolbar">
        <div className="sourceOverviewFilters">
          {[
            { key: 'failed_or_proxy' as const, label: '仅看失效与代理' },
            { key: 'all' as const, label: `全部 (${allRows.length})` },
            { key: 'website' as const, label: `网站 (${nonMainstreamSources.length})` },
            { key: 'x' as const, label: `X 账号 (${xAccounts.length})` },
            { key: 'binance_square' as const, label: `币安广场 (${binanceSquareAccounts.length})` },
          ].map((item) => (
            <button
              key={item.key}
              type="button"
              className={scope === item.key ? 'promptTab active' : 'promptTab'}
              onClick={() => setScope(item.key)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <button className="secondaryButton" type="button" onClick={onRefresh} disabled={loading}>
          <RefreshCcw size={15} /> 刷新一览
        </button>
      </div>

      <div className="nonMainstreamList">
        {filteredRows.length === 0 ? (
          <div className="emptyState">当前筛选条件下暂无失效或代理运行中的信源。</div>
        ) : (
          filteredRows.map((row) => {
            const failureRate =
              row.totalRuns > 0 ? `${((row.failedRuns / row.totalRuns) * 100).toFixed(1)}% (${row.failedRuns}/${row.totalRuns})` : '-';
            const statusText = row.proxyEnabled
              ? row.proxyRecovered === true
                ? '代理IP已恢复'
                : row.proxyRecovered === false
                  ? '代理IP尝试失败'
                  : '代理IP运行中'
              : row.hasError
                ? '抓取失效'
                : row.enabled
                  ? '正常'
                  : '已停用';
            return (
              <article key={row.key} className={row.enabled ? 'sourceRow' : 'sourceRow disabled'}>
                <div className="sourceIdentity">
                  <div className="statusDot" />
                  <div>
                    <strong>{row.name}</strong>
                    <div className="sourceIdentityMeta">
                      <span>{row.kindLabel} · {row.identifier}</span>
                      {row.proxyEnabled && (
                        <span className={row.proxyRecovered === false ? 'sourceProxyBadge warn' : 'sourceProxyBadge'}>
                          已启用代理IP
                        </span>
                      )}
                    </div>
                  </div>
                </div>
                <div className="sourceMeta">
                  <strong className={row.hasError && row.proxyRecovered !== true ? 'warnText' : ''}>{statusText}</strong>
                  <span>失败率：{failureRate}{row.consecutiveFailures > 0 ? ` · 连败 ${row.consecutiveFailures}` : ''}</span>
                  {row.lastProxyUsed && <span>代理节点：{row.lastProxyUsed}</span>}
                </div>
                <div className="sourceStatus">
                  <strong>轮询 {fmtTime(row.lastPolledAt)}</strong>
                  <span>{row.lastError || (row.lastSuccessAt ? `上次成功 ${fmtTime(row.lastSuccessAt)}` : '暂无执行记录')}</span>
                </div>
                <div className="rowActions">
                  {row.websiteSource && row.proxyEnabled && (
                    <button
                      className="secondaryButton compactButton"
                      type="button"
                      onClick={() => void onResetProxy(row.websiteSource!)}
                    >
                      切回直连
                    </button>
                  )}
                  <button
                    className="secondaryButton compactButton"
                    type="button"
                    onClick={() => onOpenView(row.targetView)}
                  >
                    前往源表
                  </button>
                </div>
              </article>
            );
          })
        )}
      </div>
    </section>
  );
}

function PromptPanel({
  templates,
  runtimeRules,
  selectedKey,
  versions,
  content,
  note,
  featureModeText,
  knownTitleSubjectsDraft,
  saving,
  featureModeSaving,
  knownTitleSubjectsSaving,
  deletingVersionId,
  onSelect,
  onContentChange,
  onNoteChange,
  onFeatureModeTextChange,
  onKnownTitleSubjectsChange,
  onSave,
  onToggleFeatureMode,
  onSaveFeatureModeText,
  onSaveKnownTitleSubjects,
  onPublish,
  onDeleteVersion,
  onRefresh,
}: {
  templates: PromptTemplate[];
  runtimeRules: RuntimeRulesPayload;
  selectedKey: string;
  versions: PromptVersion[];
  content: string;
  note: string;
  featureModeText: string;
  knownTitleSubjectsDraft: string;
  saving: boolean;
  featureModeSaving: boolean;
  knownTitleSubjectsSaving: boolean;
  deletingVersionId: number | null;
  onSelect: (templateKey: string) => Promise<void>;
  onContentChange: (value: string) => void;
  onNoteChange: (value: string) => void;
  onFeatureModeTextChange: (value: string) => void;
  onKnownTitleSubjectsChange: (value: string) => void;
  onSave: (event: FormEvent<HTMLFormElement>) => Promise<void>;
  onToggleFeatureMode: (enabled: boolean) => Promise<void>;
  onSaveFeatureModeText: () => Promise<void>;
  onSaveKnownTitleSubjects: () => Promise<void>;
  onPublish: (version: PromptVersion) => Promise<void>;
  onDeleteVersion: (version: PromptVersion) => Promise<void>;
  onRefresh: () => Promise<void>;
}) {
  const [panelMode, setPanelMode] = useState<'editable' | 'runtime' | 'known'>('editable');
  const selected = templates.find((template) => template.template_key === selectedKey);
  const activeVersion = versions.find((version) => version.id === selected?.active_version_id);

  return (
    <>
      <div className="workflowModeSwitch promptModeSwitch" aria-label="Prompt 展示模式">
        <button className={panelMode === 'editable' ? 'active' : ''} type="button" onClick={() => setPanelMode('editable')}>
          可编辑 Prompt
        </button>
        <button className={panelMode === 'runtime' ? 'active' : ''} type="button" onClick={() => setPanelMode('runtime')}>
          内置规则
        </button>
        <button className={panelMode === 'known' ? 'active' : ''} type="button" onClick={() => setPanelMode('known')}>
          知名人物
        </button>
      </div>
      {panelMode === 'runtime' ? (
        <RuntimeRulesPanel payload={runtimeRules} />
      ) : panelMode === 'known' ? (
        <KnownTitleSubjectsPanel
          draft={knownTitleSubjectsDraft}
          saving={knownTitleSubjectsSaving}
          onDraftChange={onKnownTitleSubjectsChange}
          onSave={onSaveKnownTitleSubjects}
        />
      ) : (
      <section className="promptLayout">
      <aside className="promptList">
        <div className="sectionHeader">
          <h2>模板</h2>
          <button className="iconButton" type="button" onClick={() => onRefresh()} title="刷新 Prompt">
            <RefreshCcw size={17} />
          </button>
        </div>
        {templates.length === 0 && <div className="emptyState">暂无 Prompt 模板，请先运行 x-process-init-db。</div>}
        {templates.map((template) => (
          <button
            key={template.template_key}
            className={template.template_key === selectedKey ? 'promptTab active' : 'promptTab'}
            type="button"
            onClick={() => onSelect(template.template_key)}
          >
            <strong>{template.display_name}</strong>
            <span>{template.template_key}</span>
          </button>
        ))}
      </aside>

      <form className="promptEditor" onSubmit={onSave}>
        <div className="sectionHeader">
          <div>
            <h2>{selected?.display_name || '选择模板'}</h2>
            <span>当前版本 {activeVersion ? `v${activeVersion.version_number}` : '-'}</span>
          </div>
          <button className="primaryButton" type="submit" disabled={!selectedKey || saving}>
            <Save size={17} /> 发布新版本
          </button>
        </div>
        <div className="featureModeBox">
          <label className="featureModeToggle">
            <input
              type="checkbox"
              checked={Boolean(selected?.feature_mode_enabled)}
              disabled={!selected || featureModeSaving}
              onChange={(event) => void onToggleFeatureMode(event.target.checked)}
            />
            <span>特色模式</span>
          </label>
          <textarea
            className="featureModeTextarea"
            value={featureModeText}
            onChange={(event) => onFeatureModeTextChange(event.target.value)}
            placeholder="特色模式文本"
            spellCheck={false}
          />
          <button
            className="secondaryButton"
            type="button"
            disabled={!selected || featureModeSaving}
            onClick={() => void onSaveFeatureModeText()}
          >
            <Save size={15} /> 保存特色文本
          </button>
        </div>
        <textarea
          value={content}
          onChange={(event) => onContentChange(event.target.value)}
          placeholder="Prompt 内容"
          spellCheck={false}
        />
        <input value={note} onChange={(event) => onNoteChange(event.target.value)} placeholder="版本备注" />
      </form>

      <aside className="versionList">
        <h2>版本</h2>
        {versions.length === 0 && <div className="emptyState compact">暂无版本。</div>}
        {versions.map((version) => (
          <article className="versionItem" key={version.id}>
            <div>
              <strong>v{version.version_number}</strong>
              {version.id === selected?.active_version_id && <span className="ok">当前</span>}
            </div>
            <p>{version.note || '无备注'}</p>
            <small>{fmtTime(version.created_at)}</small>
            <div className="versionActions">
              <button className="iconButton" type="button" onClick={() => onPublish(version)} title="发布此版本">
                <Zap size={16} />
              </button>
              <button
                className="iconButton danger"
                type="button"
                disabled={deletingVersionId === version.id}
                onClick={() => onDeleteVersion(version)}
                title="删除此版本"
              >
                <Trash2 size={16} />
              </button>
            </div>
          </article>
        ))}
      </aside>
    </section>
      )}
    </>
  );
}

function KnownTitleSubjectsPanel({
  draft,
  saving,
  onDraftChange,
  onSave,
}: {
  draft: string;
  saving: boolean;
  onDraftChange: (value: string) => void;
  onSave: () => Promise<void>;
}) {
  const normalized = normalizeKnownTitleSubjectDraft(draft);
  return (
    <section className="section knownTitleSubjectsSection">
      <div className="sectionHeader">
        <div>
          <h2>知名人物</h2>
          <span>{normalized.length} 个名称 · 顿号、逗号或换行分隔</span>
        </div>
        <button className="primaryButton" type="button" disabled={saving} onClick={() => void onSave()}>
          <Save size={17} /> 保存名单
        </button>
      </div>
      <textarea
        className="knownTitleSubjectsTextarea"
        value={draft}
        onChange={(event) => onDraftChange(event.target.value)}
        placeholder="Rune、Cobie、Vitalik、CZ"
        spellCheck={false}
      />
      <div className="traceBadgeRow">
        {normalized.map((name) => (
          <span className="traceBadge" key={name}>{name}</span>
        ))}
      </div>
    </section>
  );
}

function blockbeatsStatusLabel(status: BlockbeatsKeyConfig['status']): string {
  switch (status) {
    case 'ok':
      return '可用';
    case 'quota_exhausted':
      return '额度不足';
    case 'request_failed':
      return '请求失败';
    case 'missing_key':
      return '缺少 Key';
    case 'unknown':
    default:
      return '未检查';
  }
}

function blockbeatsStatusTone(status: BlockbeatsKeyConfig['status']): string {
  if (status === 'quota_exhausted' || status === 'missing_key') return 'bad';
  if (status === 'request_failed') return 'warn';
  return '';
}

function BlockbeatsKeyPanel({
  config,
  draft,
  saving,
  onDraftChange,
  onSave,
}: {
  config: BlockbeatsKeyConfig;
  draft: string;
  saving: boolean;
  onDraftChange: (value: string) => void;
  onSave: (event: FormEvent<HTMLFormElement>) => Promise<void>;
}) {
  const statusTone = blockbeatsStatusTone(config.status);
  const payloadText = config.last_error_payload ? JSON.stringify(config.last_error_payload) : '';

  return (
    <section className="section blockbeatsKeySection">
      <form className="blockbeatsKeyForm" onSubmit={onSave}>
        <div className="sectionHeader">
          <div>
            <h2>律动 API Key</h2>
            <span>Linux 本地配置 · 明文保存</span>
          </div>
          <button className="primaryButton" type="submit" disabled={saving}>
            <Save size={17} /> 保存
          </button>
        </div>
        <input
          value={draft}
          onChange={(event) => onDraftChange(event.target.value)}
          placeholder="BlockBeats api-key"
          spellCheck={false}
        />
        <div className="blockbeatsStatus">
          <span className={statusTone ? `statusPill ${statusTone}` : 'statusPill'}>
            {blockbeatsStatusLabel(config.status)}
          </span>
          <span>最近检查 {fmtTime(config.last_checked_at)}</span>
          <span>最近成功 {fmtTime(config.last_success_at)}</span>
          <span>自动换 key {blockbeatsAutoRegisterStatusLabel(config.auto_register_status)} · {fmtTime(config.last_auto_register_at)}</span>
          {config.last_quota_error_at && <span className="bad">额度不足 {fmtTime(config.last_quota_error_at)}</span>}
          {config.last_error && <span className="bad">{config.last_error}</span>}
          {config.last_auto_register_error && <span className="bad">自动申请失败：{config.last_auto_register_error}</span>}
          {payloadText && <code>{payloadText}</code>}
        </div>
      </form>
    </section>
  );
}

function blockbeatsAutoRegisterStatusLabel(status: BlockbeatsKeyConfig['auto_register_status']): string {
  switch (status) {
    case 'running':
      return '申请中';
    case 'succeeded':
      return '已完成';
    case 'failed':
      return '失败';
    default:
      return '未触发';
  }
}

function RuntimeRulesPanel({ payload }: { payload: RuntimeRulesPayload }) {
  const [sectionKey, setSectionKey] = useState('all');
  const [query, setQuery] = useState('');
  const normalized = query.trim().toLocaleLowerCase();
  const entries = payload.sections
    .filter((section) => sectionKey === 'all' || section.key === sectionKey)
    .flatMap((section) => section.entries.map((entry) => ({ ...entry, sectionLabel: section.label })))
    .filter((entry) => !normalized || `${entry.title}\n${entry.summary}\n${entry.content}`.toLocaleLowerCase().includes(normalized));

  return (
    <section className="runtimeRulesLayout">
      <div className="filterBar">
        <button className={sectionKey === 'all' ? 'filterButton active' : 'filterButton'} type="button" onClick={() => setSectionKey('all')}>
          全部
        </button>
        {payload.sections.map((section) => (
          <button className={sectionKey === section.key ? 'filterButton active' : 'filterButton'} type="button" key={section.key} onClick={() => setSectionKey(section.key)}>
            {section.label}
          </button>
        ))}
        <input className="taskSearchInput" type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索规则内容" />
      </div>
      <div className="runtimeRuleList">
        {entries.map((entry) => (
          <RuntimeRuleItem entry={entry} key={entry.key} />
        ))}
        {entries.length === 0 && <div className="emptyState">没有匹配的内置规则。</div>}
      </div>
    </section>
  );
}

function RuntimeRuleItem({ entry }: { entry: RuntimeRuleEntry & { sectionLabel: string } }) {
  const [open, setOpen] = useState(false);
  return (
    <article className="runtimeRuleItem">
      <button className="runtimeRuleSummary" type="button" onClick={() => setOpen((current) => !current)}>
        <div>
          <strong>{entry.title}</strong>
          <span>{entry.sectionLabel} · {entry.kind} · {entry.editable ? `可在${entry.editable_at || '控制台'}编辑` : '代码内置，只读'}</span>
        </div>
        <small>{entry.summary}</small>
        {open ? <ChevronDown size={17} /> : <ChevronRight size={17} />}
      </button>
      {open && (
        <div className="runtimeRuleBody">
          <div className="traceBadgeRow">{entry.scopes.map((scope) => <span className="traceBadge" key={scope}>{scope}</span>)}</div>
          <pre>{entry.content}</pre>
          <code>{entry.source_location}</code>
        </div>
      )}
    </article>
  );
}

const exclusionScopeOptions: { key: SourceExclusionScope; label: string }[] = [
  { key: 'x', label: 'X' },
  { key: 'competitor', label: '竞品' },
  { key: 'crypto_source', label: 'Crypto信源' },
  { key: 'ai_source', label: 'AI信源' },
  { key: 'mixed_source', label: '混合信源' },
  { key: 'jin10', label: '金十' },
  { key: 'fact_auditor', label: '事实审核者' },
];

const exclusionMatchTargetOptions: { key: SourceExclusionMatchTarget; label: string }[] = [
  { key: 'title', label: '仅标题' },
  { key: 'all', label: '标题+摘要+正文' },
];

type ExclusionGroupDraft = SourceExclusionRuleGroupInput & { termsText: string };

const emptyExclusionDraft: ExclusionGroupDraft = {
  name: '',
  description: '',
  scopes: ['crypto_source'],
  terms: [],
  termsText: '',
  match_target: 'title',
  enabled: true,
};

const emptyFactAuditorExclusionDraft: ExclusionGroupDraft = {
  ...emptyExclusionDraft,
  scopes: ['fact_auditor'],
};

function CompetitorPanel({
  groups,
  saving,
  onSave,
  onDelete,
}: {
  groups: SourceExclusionRuleGroup[];
  saving: boolean;
  onSave: (id: number | null, input: SourceExclusionRuleGroupInput) => Promise<number>;
  onDelete: (group: SourceExclusionRuleGroup) => Promise<void>;
}) {
  const [area, setArea] = useState<'sources' | 'fact_auditor'>('sources');
  const areaGroups = groups.filter((group) => area === 'fact_auditor'
    ? group.scopes.includes('fact_auditor')
    : !group.scopes.includes('fact_auditor'));
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<ExclusionGroupDraft>(emptyExclusionDraft);
  const [query, setQuery] = useState('');
  const [scopeFilter, setScopeFilter] = useState<'all' | SourceExclusionScope>('all');
  const [testTitleText, setTestTitleText] = useState('');
  const [testBodyText, setTestBodyText] = useState('');
  const availableScopes = area === 'fact_auditor'
    ? exclusionScopeOptions.filter((scope) => scope.key === 'fact_auditor')
    : exclusionScopeOptions.filter((scope) => scope.key !== 'fact_auditor');
  const emptyDraft = area === 'fact_auditor' ? emptyFactAuditorExclusionDraft : emptyExclusionDraft;

  useEffect(() => {
    const selected = areaGroups.find((group) => group.id === selectedId);
    if (!selected) {
      if (!creating && areaGroups.length > 0) {
        setSelectedId(areaGroups[0].id);
        return;
      }
      setDraft(emptyDraft);
      return;
    }
    setDraft({
      name: selected.name,
      description: selected.description,
      scopes: selected.scopes,
      terms: selected.terms,
      termsText: selected.terms.join('\n'),
      match_target: selected.match_target || 'title',
      enabled: selected.enabled,
    });
  }, [area, creating, groups, selectedId]);

  const visibleGroups = areaGroups.filter((group) => {
    const matchesScope = scopeFilter === 'all' || group.scopes.includes(scopeFilter);
    const normalized = query.trim().toLocaleLowerCase();
    const matchesQuery = !normalized || `${group.name}\n${group.description}\n${group.terms.join('\n')}`.toLocaleLowerCase().includes(normalized);
    return matchesScope && matchesQuery;
  });
  const normalizedTestTitle = testTitleText.normalize('NFKC').toLocaleLowerCase();
  const normalizedTestBody = testBodyText.normalize('NFKC').toLocaleLowerCase();
  const hasTestText = Boolean(normalizedTestTitle || normalizedTestBody);
  const testMatches = hasTestText
    ? areaGroups.filter((group) => {
      if (!group.enabled) return false;
      const haystack = group.match_target === 'all'
        ? `${normalizedTestTitle}\n${normalizedTestBody}`
        : normalizedTestTitle;
      return group.terms.some((term) => haystack.includes(term.normalize('NFKC').toLocaleLowerCase()));
    })
    : [];

  function toggleScope(scope: SourceExclusionScope) {
    setDraft((current) => ({
      ...current,
      scopes: current.scopes.includes(scope) ? current.scopes.filter((item) => item !== scope) : [...current.scopes, scope],
    }));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const terms = draft.termsText.split(/\r?\n/).map((term) => term.trim()).filter(Boolean);
    const scopes = area === 'fact_auditor' ? ['fact_auditor'] as SourceExclusionScope[] : draft.scopes;
    if (!draft.name.trim() || scopes.length === 0 || terms.length === 0) return;
    const savedId = await onSave(selectedId, {
      name: draft.name.trim(),
      description: draft.description.trim(),
      scopes: [...scopes],
      terms,
      match_target: draft.match_target,
      enabled: draft.enabled,
    });
    if (savedId > 0) {
      setCreating(false);
      setSelectedId(savedId);
    }
  }

  return (
    <>
    <div className="segmentedControl exclusionAreaTabs" role="tablist" aria-label="排除词类别">
      <button type="button" role="tab" aria-selected={area === 'sources'} className={area === 'sources' ? 'active' : ''} onClick={() => { setArea('sources'); setCreating(false); setSelectedId(null); setDraft(emptyExclusionDraft); setScopeFilter('all'); }}>
        信源与竞品
      </button>
      <button type="button" role="tab" aria-selected={area === 'fact_auditor'} className={area === 'fact_auditor' ? 'active' : ''} onClick={() => { setArea('fact_auditor'); setCreating(false); setSelectedId(null); setDraft(emptyFactAuditorExclusionDraft); setScopeFilter('all'); }}>
        事实审核者
      </button>
    </div>
    <section className="exclusionLayout">
      <aside className="exclusionGroupList">
        <div className="sectionHeader">
          <h2>{area === 'fact_auditor' ? '事实审核者规则' : '信源与竞品规则'}</h2>
          <button className="iconButton" type="button" title="新建规则组" onClick={() => { setCreating(true); setSelectedId(null); setDraft(emptyDraft); }}>
            <Plus size={17} />
          </button>
        </div>
        <input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索规则组或词" />
        <select value={scopeFilter} onChange={(event) => setScopeFilter(event.target.value as 'all' | SourceExclusionScope)}>
          <option value="all">全部路径</option>
          {availableScopes.map((scope) => <option value={scope.key} key={scope.key}>{scope.label}</option>)}
        </select>
        <div className="exclusionGroupRows">
          {visibleGroups.map((group) => (
            <button className={selectedId === group.id ? 'exclusionGroupRow active' : 'exclusionGroupRow'} type="button" key={group.id} onClick={() => { setCreating(false); setSelectedId(group.id); }}>
              <strong>{group.name}</strong>
              <span>{group.enabled ? '启用' : '停用'} · {group.terms.length} 个词 · {exclusionMatchTargetOptions.find((item) => item.key === group.match_target)?.label || '仅标题'}</span>
              <small>{group.scopes.map((scope) => exclusionScopeOptions.find((item) => item.key === scope)?.label || scope).join('、')}</small>
            </button>
          ))}
          {visibleGroups.length === 0 && <div className="emptyState compact">没有匹配的规则组。</div>}
        </div>
      </aside>

      <form className="exclusionEditor" onSubmit={submit}>
        <div className="sectionHeader">
          <div>
            <h2>{selectedId === null ? '新建规则组' : draft.name || '规则组'}</h2>
            <span>{selectedId === null ? '整组配置路径和词表' : `最近更新 ${fmtTime(groups.find((group) => group.id === selectedId)?.updated_at || null)}`}</span>
          </div>
          <div className="rowActions">
            {selectedId !== null && (
              <button className="iconButton danger" type="button" title="删除规则组" onClick={() => { const group = groups.find((item) => item.id === selectedId); if (group) void onDelete(group); }}>
                <Trash2 size={17} />
              </button>
            )}
            <button className="primaryButton" type="submit" disabled={saving || !draft.name.trim() || draft.scopes.length === 0 || !draft.termsText.trim()}>
              <Save size={17} /> 保存
            </button>
          </div>
        </div>
        <label><span>名称</span><input value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /></label>
        <label><span>说明</span><textarea rows={3} value={draft.description} onChange={(event) => setDraft({ ...draft, description: event.target.value })} /></label>
        <div className="exclusionScopeField">
          <span>适用路径</span>
          <div className="scopeChecks">
            {availableScopes.map((scope) => (
              <label key={scope.key}><input type="checkbox" checked={draft.scopes.includes(scope.key)} onChange={() => toggleScope(scope.key)} /><span>{scope.label}</span></label>
            ))}
          </div>
        </div>
        <div className="exclusionScopeField">
          <span>适用范围</span>
          <div className="scopeChecks">
            {exclusionMatchTargetOptions.map((option) => (
              <label key={option.key}>
                <input
                  type="radio"
                  name="exclusion-match-target"
                  checked={draft.match_target === option.key}
                  onChange={() => setDraft({ ...draft, match_target: option.key })}
                />
                <span>{option.label}</span>
              </label>
            ))}
          </div>
        </div>
        <label><span>词表</span><textarea className="keywordTextarea" rows={12} value={draft.termsText} onChange={(event) => setDraft({ ...draft, termsText: event.target.value })} placeholder={'每行一个词\nRipple\nXRP\nRLUSD'} spellCheck={false} /></label>
        <label className="inlineToggle"><input type="checkbox" checked={draft.enabled} onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })} /><span>启用规则组</span></label>
      </form>

      <aside className="exclusionTester">
        <div className="sectionHeader"><h2>测试文本</h2><span>仅本地预览</span></div>
        <label><span>测试标题</span><textarea rows={4} value={testTitleText} onChange={(event) => setTestTitleText(event.target.value)} placeholder="粘贴标题" /></label>
        <label><span>测试摘要 / 正文</span><textarea rows={5} value={testBodyText} onChange={(event) => setTestBodyText(event.target.value)} placeholder="粘贴摘要或正文" /></label>
        <div className="testMatchList">
          {hasTestText && testMatches.length === 0 && <span className="ok">未命中启用规则组</span>}
          {testMatches.map((group) => <span className="statusPill warn" key={group.id}>{group.name} · {exclusionMatchTargetOptions.find((item) => item.key === group.match_target)?.label || '仅标题'}</span>)}
        </div>
      </aside>
    </section>
    </>
  );
}

function AccountRow({
  account,
  settings,
  onPatch,
  onDelete,
}: {
  account: Account;
  settings: Settings;
  onPatch: (account: Account, patch: AccountPatch) => Promise<void>;
  onDelete: (account: Account) => Promise<void>;
}) {
  const [displayName, setDisplayName] = useState(account.display_name ?? '');
  const [writeName, setWriteName] = useState(account.write_name ?? '');
  const [interval, setIntervalValue] = useState(account.interval_seconds?.toString() ?? '');

  useEffect(() => {
    setDisplayName(account.display_name ?? '');
    setWriteName(account.write_name ?? '');
    setIntervalValue(account.interval_seconds?.toString() ?? '');
  }, [account.display_name, account.write_name, account.interval_seconds]);

  const effectiveInterval = account.interval_seconds ?? settings.global_interval_seconds;

  return (
    <article className={account.enabled ? 'accountRow' : 'accountRow disabled'}>
      <div className="accountIdentity">
        <div className="statusDot" />
        <div>
          <strong>@{account.username}</strong>
          <span>
            {account.seeded_at ? '已 seed' : '待 seed'} · {effectiveInterval}s
            {account.is_ai_source ? ' · AI信源' : ''}
          </span>
        </div>
      </div>
      <input
        value={displayName}
        placeholder="显示名"
        onChange={(event) => setDisplayName(event.target.value)}
        onBlur={() => onPatch(account, { display_name: displayName || null })}
      />
      <input
        value={writeName}
        placeholder="写作名"
        onChange={(event) => setWriteName(event.target.value)}
        onBlur={() => onPatch(account, { write_name: writeName || null })}
      />
      <input
        value={interval}
        placeholder="继承全局"
        type="number"
        min="5"
        max="3600"
        onChange={(event) => setIntervalValue(event.target.value)}
        onBlur={() => onPatch(account, { interval_seconds: interval ? Number(interval) : null })}
      />
      <span className="lastPoll">{fmtTime(account.last_polled_at)}</span>
      <div className="rowActions">
        <button
          className={account.is_ai_source ? 'textIconButton active' : 'textIconButton'}
          type="button"
          onClick={() => onPatch(account, { is_ai_source: !account.is_ai_source })}
          title={account.is_ai_source ? '取消 AI信源标记' : '标记为 AI信源'}
        >
          AI
        </button>
        <button
          className="iconButton"
          type="button"
          onClick={() => onPatch(account, { monitor_group: account.monitor_group === 'low' ? 'high' : 'low' })}
          title={`移至${account.monitor_group === 'low' ? '高频区' : '低频区'}`}
          aria-label={`移至${account.monitor_group === 'low' ? '高频区' : '低频区'}`}
        >
          <ArrowLeftRight size={17} />
        </button>
        <button
          className="iconButton"
          type="button"
          onClick={() => onPatch(account, { enabled: !account.enabled })}
          title={account.enabled ? '暂停' : '启用'}
        >
          {account.enabled ? <Pause size={17} /> : <Zap size={17} />}
        </button>
        <button className="iconButton danger" type="button" onClick={() => onDelete(account)} title="删除">
          <Trash2 size={17} />
        </button>
      </div>
    </article>
  );
}

function BinanceSquareAccountRow({
  account,
  onPatch,
  onDelete,
}: {
  account: BinanceSquareAccount;
  onPatch: (account: BinanceSquareAccount, patch: BinanceSquareAccountPatch) => Promise<void>;
  onDelete: (account: BinanceSquareAccount) => Promise<void>;
}) {
  const [displayName, setDisplayName] = useState(account.display_name ?? '');
  const [writeName, setWriteName] = useState(account.write_name ?? '');

  useEffect(() => {
    setDisplayName(account.display_name ?? '');
    setWriteName(account.write_name ?? '');
  }, [account.display_name, account.write_name]);

  return (
    <article className={account.enabled ? 'accountRow' : 'accountRow disabled'}>
      <div className="accountIdentity">
        <div className="statusDot" />
        <div>
          <a href={account.profile_url} target="_blank" rel="noreferrer"><strong>{account.slug}</strong></a>
          <span>{account.seeded_at ? '已建立基线' : '待建立基线'} · 180s</span>
          {account.last_error && <span className="errorText">{account.last_error}</span>}
        </div>
      </div>
      <input
        value={displayName}
        placeholder="显示名"
        onChange={(event) => setDisplayName(event.target.value)}
        onBlur={() => void onPatch(account, { display_name: displayName || null })}
      />
      <input
        value={writeName}
        placeholder="写作名"
        onChange={(event) => setWriteName(event.target.value)}
        onBlur={() => void onPatch(account, { write_name: writeName || null })}
      />
      <span className="lastPoll">{fmtTime(account.last_polled_at)}</span>
      <div className="rowActions">
        <button className="iconButton" type="button" onClick={() => void onPatch(account, { enabled: !account.enabled })} title={account.enabled ? '暂停账号' : '启用账号'}>
          {account.enabled ? <Pause size={17} /> : <Zap size={17} />}
        </button>
        <button className="iconButton danger" type="button" onClick={() => void onDelete(account)} title="删除">
          <Trash2 size={17} />
        </button>
      </div>
    </article>
  );
}
