import { useEffect, useMemo, useState } from 'react';
import FactReviewDetailPanel, { factReviewLabels, factReviewUrl } from './FactReviewDetailPanel';
import PostDedupPanel from './PostDedupPanel';
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Database,
  ListFilter,
  Save,
  Search,
  Settings2,
  X,
} from 'lucide-react';
import {
  newsflashOperations,
  type ContributionsPayload,
  type ContributionsMonthlyPayload,
  type EventPage,
  type FirstPublication,
  type NewsflashPage,
  type NewsflashRow,
  type Person,
  type QualityItem,
  type QualityMonthlyPayload,
  type QualityOverride,
  type QualityPayload,
  type SchedulePayload,
  type SummaryPayload,
} from './newsflashOperations';

type TabKey = 'overview' | 'schedule' | 'summary' | 'quality' | 'contributions' | 'events' | 'post_dedup';
type MonthlyChartMetric = 'count' | 'total_score' | 'total_views' | 'average_views';

const tabs: Array<{ key: TabKey; label: string }> = [
  { key: 'overview', label: '快讯总览' },
  { key: 'post_dedup', label: '后查重' },
  { key: 'schedule', label: '排班表' },
  { key: 'summary', label: '数据总览' },
  { key: 'quality', label: '优质快讯' },
  { key: 'contributions', label: '贡献快讯' },
  { key: 'events', label: '事件与首发' },
];

const contributionLabels: Record<string, string> = { regular: '常规', night: '夜间', ppp: 'PPP', late_different_info: '晚发但信息量不同' };
const monthlyChartMetricLabels: Record<MonthlyChartMetric, string> = {
  count: '条数',
  total_score: '总分',
  total_views: '总浏览量',
  average_views: '平均浏览量',
};
const monthlyChartMetricOrder: MonthlyChartMetric[] = ['count', 'total_score', 'total_views', 'average_views'];
const publisherLabels: Record<string, string> = {
  human: '人类',
  human_unmapped: '未映射人员',
  odaily_ai: 'OdAIly',
  other_ai: '其他 AI',
  pending_ai: '识别中',
};
const shiftLabels: Record<string, string> = { morning: '早班', middle: '中班', late: '晚班' };
const qualityReasonLabels: Record<string, string> = {
  contribution: '贡献快讯',
  competitor_first: '晚于竞品',
  regular_source: '常规信源',
  automated_coverage: '自动覆盖',
  jin10_content: '正文含金十',
};
const qualityOverrideLabels: Record<QualityOverride, string> = {
  none: '自动判断',
  include: '直接入选',
  exclude: '直接排除',
};
const priorityLabels: Record<string, string> = { high: '高', medium: '中', low: '低' };

function priorityStatusLabel(row: NewsflashRow): string {
  if (row.priority_status === 'not_applicable') return '—';
  if (row.priority_status === 'historical') return '历史未记录';
  if (row.priority_status === 'pending') return '待评估';
  if (row.priority_status === 'failed') return '评估失败';
  return priorityLabels[row.priority_level || ''] || '评估失败';
}

function duplicateStatusLabel(row: NewsflashRow): string {
  if (row.duplicate_status === 'clear') return '—';
  if (row.duplicate_status === 'duplicate') return '重复';
  if (row.duplicate_status === 'pending') return '待关联';
  if (row.duplicate_status === 'historical') return '历史未记录';
  return '未查重';
}

function duplicateStatusTitle(row: NewsflashRow): string | undefined {
  if (row.duplicate_status !== 'duplicate') return undefined;
  const targetKinds: Record<string, string> = {
    odaily_published: 'Odaily 快讯',
    inflight_candidate: '处理中稿件',
    recent_processed: '近期处理稿件',
  };
  const target = [targetKinds[row.duplicate_target_type || ''] || row.duplicate_target_type, row.duplicate_target_id, row.duplicate_target_title].filter(Boolean).join(' · ');
  const reasons: Record<string, string> = {
    same_event: '核心事件相同',
    same_topic_different_event: '主题相近但事件不同',
    update_of_existing_event: '已有事件的后续进展',
    unrelated: '内容无关',
  };
  return [target && `目标：${target}`, reasons[row.duplicate_reason || ''] || row.duplicate_reason].filter(Boolean).join('；') || '搜索者判定为重复';
}

const personPalette = [
  '#2563eb', '#ea580c', '#059669', '#9333ea', '#ca8a04',
  '#0891b2', '#db2777', '#92400e', '#4f46e5', '#dc2626',
];

const personPaletteByKey: Record<string, string> = {
  zoey: '#2563eb',
  harbour: '#ea580c',
  shark: '#059669',
  leo: '#9333ea',
  malvo: '#ca8a04',
  golem: '#0891b2',
  wenser: '#db2777',
  asher: '#92400e',
  azuma: '#4f46e5',
  dc: '#dc2626',
  odaily_ai: '#0f766e',
};

function personColor(personKey: string) {
  let hash = 0;
  for (const character of personKey) {
    hash = (hash * 31 + character.charCodeAt(0)) >>> 0;
  }
  const color = personPaletteByKey[personKey] || personPalette[hash % personPalette.length];
  return {
    backgroundColor: `${color}18`,
    borderColor: `${color}80`,
    color,
  };
}

function localDate(value: string | null): string {
  if (!value) return '—';
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(value));
}

function currentMonth(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit' }).format(new Date()).slice(0, 7);
}

function mondayKey(value = new Date()): string {
  const shanghai = new Date(value.toLocaleString('en-US', { timeZone: 'Asia/Shanghai' }));
  const day = shanghai.getDay() || 7;
  shanghai.setDate(shanghai.getDate() - day + 1);
  return `${shanghai.getFullYear()}-${String(shanghai.getMonth() + 1).padStart(2, '0')}-${String(shanghai.getDate()).padStart(2, '0')}`;
}

function dateKey(value: string, days = 0): string {
  const [year, month, day] = value.split('-').map(Number);
  const date = new Date(year, month - 1, day, 12);
  date.setDate(date.getDate() + days);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

function formatMonthLabel(value: string): string {
  const [year, month] = value.split('-').map(Number);
  return `${year}年${month}月`;
}

function formatWeekLabel(weekStart: string, weekEnd = dateKey(weekStart, 6)): string {
  const [year, month, day] = weekStart.split('-').map(Number);
  const firstDay = new Date(year, month - 1, 1, 12);
  const mondayOffset = (firstDay.getDay() + 6) % 7;
  const weekOfMonth = Math.floor((mondayOffset + day - 1) / 7) + 1;
  const [, endMonth, endDay] = weekEnd.split('-').map(Number);
  return `${year}年${month}月第${weekOfMonth}周（${month}月${day}日 - ${endMonth}月${endDay}日）`;
}

function coverage(value: { known: number; total: number } | undefined): string {
  if (!value || value.total === 0 || value.known === value.total) return '';
  return `${value.known}/${value.total}`;
}

function scoreValue(value: number | null | undefined): string {
  return value == null ? '—' : value.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
}

export default function NewsflashOperationsPanel({ refreshToken = 0 }: { refreshToken?: number }) {
  const [tab, setTab] = useState<TabKey>('overview');
  const [people, setPeople] = useState<Person[]>([]);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  useEffect(() => {
    newsflashOperations<{ people: Person[] }>('roster').then((result) => setPeople(result.people)).catch((reason) => setError(String(reason)));
  }, [refreshToken]);

  const query = new URLSearchParams(window.location.search);
  const factReviewId = query.get('fact_review');
  const checkIdValue = Number(query.get('check_id'));
  if (factReviewId) return <FactReviewDetailPanel sourceId={factReviewId} checkId={Number.isSafeInteger(checkIdValue) && checkIdValue > 0 ? checkIdValue : undefined} refreshToken={refreshToken} />;

  return (
    <div className="newsflashWorkspace">
      <div className="newsflashTabs" role="tablist" aria-label="快讯及数据总览子页">
        {tabs.map((item) => (
          <button key={item.key} type="button" className={tab === item.key ? 'active' : ''} onClick={() => setTab(item.key)}>
            {item.label}
          </button>
        ))}
      </div>
      {(error || message) && <div className={error ? 'notice error' : 'notice'}>{error || message}</div>}
      {tab === 'overview' && <Overview people={people} refreshToken={refreshToken} onError={setError} onMessage={setMessage} />}
      {tab === 'post_dedup' && <PostDedupPanel refreshToken={refreshToken} />}
      {tab === 'schedule' && <Schedule refreshToken={refreshToken} onPeople={setPeople} onError={setError} onMessage={setMessage} />}
      {tab === 'summary' && <Summary refreshToken={refreshToken} onError={setError} />}
      {tab === 'quality' && <Quality refreshToken={refreshToken} onError={setError} />}
      {tab === 'contributions' && <Contributions people={people} refreshToken={refreshToken} onError={setError} onMessage={setMessage} />}
      {tab === 'events' && <Events refreshToken={refreshToken} onError={setError} />}
    </div>
  );
}

function Overview({
  people,
  refreshToken,
  onError,
  onMessage,
}: {
  people: Person[];
  refreshToken: number;
  onError: (value: string) => void;
  onMessage: (value: string) => void;
}) {
  const [data, setData] = useState<NewsflashPage>({ items: [], page: 1, page_size: 50, total: 0, pages: 1 });
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [filters, setFilters] = useState({
    search: '', date_from: '', date_to: '', publisher_kind: '', publisher_person_key: '',
    is_pushed: '', contributor_person_key: '', contribution_type: '', first_status: '', first_source: '',
    fact_status: '',
  });

  async function load(nextPage = page) {
    setLoading(true);
    onError('');
    try {
      const payload = Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== ''));
      const result = await newsflashOperations<NewsflashPage>('list', { ...payload, page: nextPage });
      setData(result);
      setPage(result.page);
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void load(1); }, [refreshToken]);

  async function patchRow(row: NewsflashRow, patch: Record<string, unknown>) {
    onError('');
    try {
      const updated = await newsflashOperations<NewsflashRow>('update', { source_item_id: row.source_item_id, patch });
      setData((current) => ({ ...current, items: current.items.map((item) => item.source_item_id === updated.source_item_id ? updated : item) }));
      onMessage(`快讯 ${row.source_item_id} 已保存`);
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  const activePeople = people.filter((person) => person.active);
  const contributors = activePeople.filter((person) => person.contributor_enabled);

  return (
    <section className="newsflashSection">
      <form className="newsflashFilters" onSubmit={(event) => { event.preventDefault(); void load(1); }}>
        <label className="wideFilter"><span>标题或快讯 ID</span><div className="inputWithIcon"><Search size={15} /><input value={filters.search} onChange={(event) => setFilters({ ...filters, search: event.target.value })} /></div></label>
        <label><span>开始日期</span><input type="date" value={filters.date_from} onChange={(event) => setFilters({ ...filters, date_from: event.target.value })} /></label>
        <label><span>结束日期</span><input type="date" value={filters.date_to} onChange={(event) => setFilters({ ...filters, date_to: event.target.value })} /></label>
        <label><span>发布类型</span><select value={filters.publisher_kind} onChange={(event) => setFilters({ ...filters, publisher_kind: event.target.value })}><option value="">全部</option><option value="human">人类</option><option value="human_unmapped">未映射</option><option value="odaily_ai">OdAIly</option><option value="other_ai">其他 AI</option></select></label>
        <label><span>操作人</span><select value={filters.publisher_person_key} onChange={(event) => setFilters({ ...filters, publisher_person_key: event.target.value })}><option value="">全部</option>{activePeople.map((person) => <option key={person.person_key} value={person.person_key}>{person.display_name}</option>)}</select></label>
        <label><span>推送</span><select value={filters.is_pushed} onChange={(event) => setFilters({ ...filters, is_pushed: event.target.value })}><option value="">全部</option><option value="1">是</option><option value="0">否</option></select></label>
        <label><span>贡献者</span><select value={filters.contributor_person_key} onChange={(event) => setFilters({ ...filters, contributor_person_key: event.target.value })}><option value="">全部</option>{contributors.map((person) => <option key={person.person_key} value={person.person_key}>{person.display_name}</option>)}</select></label>
        <label><span>贡献类型</span><select value={filters.contribution_type} onChange={(event) => setFilters({ ...filters, contribution_type: event.target.value })}><option value="">全部</option><option value="regular">常规</option><option value="night">夜间</option><option value="ppp">PPP</option><option value="late_different_info">晚发但信息量不同</option></select></label>
        <label><span>首发状态</span><select value={filters.first_status} onChange={(event) => setFilters({ ...filters, first_status: event.target.value })}><option value="">全部</option><option value="ready">已计算</option><option value="unmatched">未匹配事件</option><option value="insufficient">数据不足</option><option value="excluded">事件已排除</option></select></label>
        <label><span>首发单位</span><select value={filters.first_source} onChange={(event) => setFilters({ ...filters, first_source: event.target.value })}><option value="">全部</option><option value="odaily">Odaily</option><option value="blockbeats">BlockBeats</option><option value="panews">PANews</option><option value="jinse">金色财经</option></select></label>
        <button className="primaryButton filterButton" type="submit"><ListFilter size={16} /> 筛选</button>
        <label><span>事实审查</span><select value={filters.fact_status} onChange={(event) => setFilters({ ...filters, fact_status: event.target.value })}><option value="">全部</option>{Object.entries(factReviewLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      </form>
      <div className="tableMeta"><span>{loading ? '加载中…' : `${data.total} 条快讯`}</span><span>每页 50 条</span></div>
      <div className="factReviewCounts" aria-label="当前筛选范围事实审查统计">{Object.entries(data.fact_review_counts || {}).map(([status, count]) => <span key={status} className={`factReview-${status}`}>{factReviewLabels[status as keyof typeof factReviewLabels]} {count}</span>)}</div>
      <div className="newsflashTableWrap">
        <table className="newsflashTable">
          <thead><tr><th>ID</th><th className="titleColumn">快讯标题</th><th>文本审查</th><th>事实审查</th><th>查重</th><th>阅读状态</th><th>产出来源</th><th>审阅优先级</th><th>发布时间</th><th>推送</th><th>操作人</th><th>浏览量</th><th>贡献者</th><th>类型</th><th>优质快讯</th><th>首发单位</th></tr></thead>
          <tbody>
            {data.items.map((row) => (
              <tr key={row.source_item_id}>
                <td className="monoCell">{row.source_item_id}</td>
                <td className="titleColumn">{row.source_url ? <a href={row.source_url} target="_blank" rel="noreferrer">{row.title || '无标题'}</a> : row.title || '无标题'}</td>
                <td><span className={`newsflashAuditStatus textReview-${row.text_review?.status || 'unreviewed'}`} title={row.text_review?.summary || undefined}>{row.text_review?.label || '未审查'}</span></td>
                <td><a className={`factReviewStatus factReview-${row.fact_review?.status || 'pending'}`} href={factReviewUrl(row.source_item_id, row.fact_review?.id)} title={row.fact_review?.summary || row.fact_review?.reason || '尚未完成当前稿件的审查'}>{row.fact_review?.status === 'skipped' ? '—' : row.fact_review?.label || '待查'}{row.fact_review?.id ? ' ↗' : ''}</a></td>
                <td><span className={`newsflashAuditStatus duplicate-${row.duplicate_status}`} title={duplicateStatusTitle(row)}>{row.duplicate_status === 'duplicate' ? '✕' : duplicateStatusLabel(row)}</span></td>
                <td><span className={`newsflashAuditStatus read-${row.read_status}`} title={row.read_status === 'not_synced' ? '当前没有来自 Odaily 官方后台的共享阅读状态数据' : undefined}>{row.read_status === 'read' ? '已读' : row.read_status === 'unread' ? '未读' : '未同步'}</span></td>
                <td><span className={`newsflashOrigin origin-${row.origin_status}`}>{row.origin_label}</span></td>
                <td><span className={`newsflashPriority priority-${row.priority_status}`} title={row.priority_reason || undefined}>{priorityStatusLabel(row)}</span>{row.priority_status === 'evaluated' && row.priority_reason && <small className="newsflashPriorityReason">{row.priority_reason}</small>}</td>
                <td>{localDate(row.published_at)}</td>
                <td>{row.is_pushed == null ? <Unavailable /> : row.is_pushed ? '是' : '否'}</td>
                <td>
                  <select className="inlineSelect" value={row.publisher_kind === 'human' && row.publisher_person_key ? `human:${row.publisher_person_key}` : row.publisher_kind || ''} onChange={(event) => {
                    const value = event.target.value;
                    if (value.startsWith('human:')) void patchRow(row, { publisher_kind: 'human', publisher_person_key: value.slice(6) });
                    else if (value) void patchRow(row, { publisher_kind: value });
                  }}>
                    <option value="">{row.operator_raw || '—'}</option>
                    {activePeople.filter((person) => person.duty_enabled).map((person) => <option key={person.person_key} value={`human:${person.person_key}`}>{person.display_name}</option>)}
                    <option value="odaily_ai">OdAIly</option><option value="other_ai">其他 AI</option>
                  </select>
                  {row.publisher_kind && row.publisher_kind !== 'human' && <small>{publisherLabels[row.publisher_kind] || row.publisher_kind}</small>}
                </td>
                <td className="numberCell">{row.view_count == null ? <Unavailable /> : row.view_count.toLocaleString()}</td>
                <td><select className="inlineSelect" value={row.contributor_person_key || ''} onChange={(event) => void patchRow(row, event.target.value ? { contributor_person_key: event.target.value, is_contribution: true } : { is_contribution: false })}><option value="">—</option>{contributors.map((person) => <option key={person.person_key} value={person.person_key}>{person.display_name}</option>)}</select></td>
                <td><select className="inlineSelect" value={row.contribution_type || 'regular'} onChange={(event) => void patchRow(row, { contribution_type: event.target.value })} disabled={!row.is_contribution}><option value="regular">常规</option><option value="night">夜间</option><option value="ppp">PPP</option><option value="late_different_info">晚发但信息量不同</option></select></td>
                <td><QualityOverrideSelect value={row.quality_override} disabled={row.publisher_kind !== 'human' || !row.publisher_person_key} onChange={(value) => void patchRow(row, { quality_override: value })} /></td>
                <td><span className={`statusText ${row.first_publication.status}`}>{row.first_publication.label}</span></td>
              </tr>
            ))}
            {!loading && data.items.length === 0 && <tr><td colSpan={16} className="emptyCell">没有符合条件的快讯</td></tr>}
          </tbody>
        </table>
      </div>
      <Pagination page={page} pages={data.pages} onChange={(next) => void load(next)} />
    </section>
  );
}

function Schedule({ refreshToken, onPeople, onError, onMessage }: { refreshToken: number; onPeople: (people: Person[]) => void; onError: (value: string) => void; onMessage: (value: string) => void }) {
  const [month, setMonth] = useState(currentMonth());
  const [data, setData] = useState<SchedulePayload | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  async function load() {
    onError('');
    try {
      const result = await newsflashOperations<SchedulePayload>('schedule', { month });
      setData(result); onPeople(result.people);
    } catch (reason) { onError(reason instanceof Error ? reason.message : String(reason)); }
  }
  useEffect(() => { void load(); }, [month, refreshToken]);

  async function saveMode(day: string, mode: 'two' | 'three') {
    if (data?.assignments.some((item) => item.duty_date === day) && !window.confirm('切换班制会清空当天已有排班，是否继续？')) return;
    try { const result = await newsflashOperations<SchedulePayload>('save_day_mode', { date: day, mode }); setData(result); onMessage(`${day} 班制已更新`); }
    catch (reason) { onError(reason instanceof Error ? reason.message : String(reason)); }
  }
  async function saveAssignment(day: string, shiftKey: string, personKey: string) {
    if (personKey && data?.assignments.some((item) => item.duty_date === day && item.shift_key !== shiftKey && item.person_key === personKey)) {
      if (!window.confirm('该人员当天已经排了其他班次，是否仍然保存？')) return;
    }
    try { const result = await newsflashOperations<SchedulePayload>('save_assignment', { date: day, shift_key: shiftKey, person_key: personKey || null }); setData(result); }
    catch (reason) { onError(reason instanceof Error ? reason.message : String(reason)); }
  }

  const assignmentMap = useMemo(() => new Map((data?.assignments || []).map((item) => [`${item.duty_date}:${item.shift_key}`, item.person_key || ''])), [data]);
  const days = data?.days || [];
  const leading = days.length ? (new Date(`${days[0].date}T12:00:00+08:00`).getDay() + 6) % 7 : 0;
  const dutyPeople = (data?.people || []).filter((person) => person.active && person.duty_enabled);

  return (
    <section className="newsflashSection">
      <div className="sectionCommandBar"><label><span>月份</span><input type="month" value={month} onChange={(event) => setMonth(event.target.value)} /></label><button className="iconTextButton" type="button" onClick={() => setSettingsOpen(true)}><Settings2 size={17} /> 人员设置</button></div>
      <div className="weekAssignmentBand">
        {(data?.weeks || []).map((week) => {
          const months = Array.from(new Set([week.week_start.slice(0, 7), week.week_end.slice(0, 7)]));
          return <label key={week.week_start}><span>{formatWeekLabel(week.week_start, week.week_end)}</span><select aria-label={`${formatWeekLabel(week.week_start, week.week_end)}归属月份`} value={week.report_month || ''} onChange={async (event) => { const result = await newsflashOperations<{ week_start: string; report_month: string }>('save_week_month', { week_start: week.week_start, report_month: event.target.value }); setData((current) => current ? { ...current, weeks: current.weeks.map((item) => item.week_start === result.week_start ? { ...item, report_month: result.report_month, report_month_manual: true } : item) } : current); }}><option value="">未归属</option>{months.map((value) => <option value={value} key={value}>{formatMonthLabel(value)}</option>)}</select></label>;
        })}
      </div>
      <div className="personColorLegend" aria-label="值班人员颜色图例">
        <span className="legendTitle">人员颜色</span>
        {dutyPeople.map((person) => <span className="personColorChip" style={personColor(person.person_key)} key={person.person_key}>{person.display_name}</span>)}
      </div>
      <div className="calendarHeader">{['周一','周二','周三','周四','周五','周六','周日'].map((label) => <span key={label}>{label}</span>)}</div>
      <div className="scheduleCalendar">
        {Array.from({ length: leading }, (_, index) => <div className="calendarSpacer" key={`spacer-${index}`} />)}
        {days.map((day) => {
          const shifts = day.mode === 'three' ? ['morning','middle','late'] : ['morning','late'];
          return <article className="scheduleDay" key={day.date}>
            <div className="scheduleDayHeader"><strong>{Number(day.date.slice(-2))}</strong><div className="modeToggle"><button type="button" className={day.mode === 'three' ? 'active' : ''} onClick={() => void saveMode(day.date, 'three')}>三班</button><button type="button" className={day.mode === 'two' ? 'active' : ''} onClick={() => void saveMode(day.date, 'two')}>两班</button></div></div>
            <div className="shiftList">{shifts.map((shift) => {
              const selected = assignmentMap.get(`${day.date}:${shift}`) || '';
              return <label key={shift}><span>{shiftLabels[shift]}</span><select className={selected ? 'personSelected' : ''} style={selected ? personColor(selected) : undefined} value={selected} onChange={(event) => void saveAssignment(day.date, shift, event.target.value)}><option value="">未排班</option>{dutyPeople.map((person) => <option key={person.person_key} value={person.person_key}>{person.display_name}</option>)}</select></label>;
            })}</div>
            <div className="aiDuty"><Database size={13} /> OdAIly 全天</div>
          </article>;
        })}
      </div>
      {settingsOpen && data && <RosterDrawer people={data.people} onClose={() => setSettingsOpen(false)} onSaved={(result) => { setData({ ...data, people: result.people }); onPeople(result.people); }} onError={onError} />}
    </section>
  );
}

function RosterDrawer({ people, onClose, onSaved, onError }: { people: Person[]; onClose: () => void; onSaved: (value: { people: Person[] }) => void; onError: (value: string) => void }) {
  const [drafts, setDrafts] = useState<Record<string, Person>>(Object.fromEntries(people.map((person) => [person.person_key, { ...person, aliases: [...person.aliases] }])));
  const [newKey, setNewKey] = useState('');
  function update(key: string, patch: Partial<Person>) { setDrafts((current) => ({ ...current, [key]: { ...current[key], ...patch } })); }
  async function save(person: Person) {
    try { onSaved(await newsflashOperations<{ people: Person[] }>('save_person', person)); }
    catch (reason) { onError(reason instanceof Error ? reason.message : String(reason)); }
  }
  return <div className="drawerBackdrop" onMouseDown={onClose}><aside className="rosterDrawer" onMouseDown={(event) => event.stopPropagation()}><div className="drawerHeader"><div><h2>人员与历史别名</h2><p>停用人员仍保留历史统计。</p></div><button className="iconButton" type="button" title="关闭" onClick={onClose}><X size={18} /></button></div><div className="rosterList">{Object.values(drafts).map((person) => <div className="rosterRow" key={person.person_key}><input value={person.display_name} onChange={(event) => update(person.person_key, { display_name: event.target.value })} /><input value={person.aliases.join(', ')} onChange={(event) => update(person.person_key, { aliases: event.target.value.split(',').map((value) => value.trim()).filter(Boolean) })} placeholder="别名，逗号分隔" /><label><input type="checkbox" checked={person.duty_enabled} onChange={(event) => update(person.person_key, { duty_enabled: event.target.checked })} />值班</label><label><input type="checkbox" checked={person.contributor_enabled} onChange={(event) => update(person.person_key, { contributor_enabled: event.target.checked })} />贡献</label><label><input type="checkbox" checked={person.active} onChange={(event) => update(person.person_key, { active: event.target.checked })} />启用</label><button className="iconButton" title="保存" type="button" onClick={() => void save(person)}><Save size={16} /></button></div>)}</div><div className="newPersonBar"><input placeholder="新人员 ID" value={newKey} onChange={(event) => setNewKey(event.target.value.toLowerCase().replace(/[^a-z0-9_]/g, ''))} /><button className="secondaryButton" type="button" disabled={!newKey} onClick={() => { const person: Person = { person_key: newKey, display_name: newKey, duty_enabled: false, contributor_enabled: true, active: true, aliases: [newKey] }; setDrafts((current) => ({ ...current, [newKey]: person })); setNewKey(''); }}>新增</button></div></aside></div>;
}

function Summary({ refreshToken, onError }: { refreshToken: number; onError: (value: string) => void }) {
  const [mode, setMode] = useState<'week' | 'month'>('week');
  const [week, setWeek] = useState(mondayKey());
  const [month, setMonth] = useState(currentMonth());
  const [data, setData] = useState<SummaryPayload | null>(null);
  async function load() { try { setData(await newsflashOperations<SummaryPayload>('summary', mode === 'week' ? { week_start: week } : { report_month: month })); } catch (reason) { onError(reason instanceof Error ? reason.message : String(reason)); } }
  useEffect(() => { void load(); }, [mode, week, month, refreshToken]);
  return <section className="newsflashSection"><div className="sectionCommandBar"><div className="segmentedControl"><button type="button" className={mode === 'week' ? 'active' : ''} onClick={() => setMode('week')}>按周</button><button type="button" className={mode === 'month' ? 'active' : ''} onClick={() => setMode('month')}>按月</button></div>{mode === 'week' ? <div className="weekPicker"><label><span>统计周</span><input type="date" value={week} onChange={(event) => setWeek(mondayKey(new Date(`${event.target.value}T12:00:00+08:00`)))} /></label><span className="periodHint">{formatWeekLabel(week)}</span></div> : <label><span>统计月份</span><input type="month" value={month} onChange={(event) => setMonth(event.target.value)} /></label>}</div>{data?.unassigned_count ? <div className="notice error">{data.unassigned_count} 条人类快讯未能归入排班。</div> : null}<h2 className="subsectionTitle">人员汇总</h2><MetricTable rows={data?.people || []} /><h2 className="subsectionTitle">班次明细</h2><div className="newsflashTableWrap"><table className="newsflashTable"><thead><tr><th>日期</th><th>班次</th><th>值班人</th><th>发布数量</th><th>推送数量</th><th>平均浏览量</th><th>推送浏览量</th></tr></thead><tbody>{(data?.rows || []).map((row) => <tr key={`${row.date}:${row.shift_key}:${row.person_key}`}><td>{row.date}</td><td>{row.shift_label}</td><td>{row.person_name}</td><MetricCells row={row} /></tr>)}</tbody></table></div></section>;
}

function MetricTable({ rows }: { rows: SummaryPayload['people'] }) { return <div className="newsflashTableWrap"><table className="newsflashTable"><thead><tr><th>人员</th><th>发布数量</th><th>推送数量</th><th>平均浏览量</th><th>推送浏览量</th></tr></thead><tbody>{rows.map((row) => <tr key={row.person_key}><td>{row.person_name}</td><MetricCells row={row} /></tr>)}</tbody></table></div>; }
function MetricCells({ row }: { row: SummaryPayload['people'][number] | SummaryPayload['rows'][number] }) { return <><td className="numberCell">{row.published_count}</td><td className="numberCell">{row.pushed_count}</td><td className="numberCell">{row.average_views == null ? '—' : row.average_views.toLocaleString()} <small>{coverage(row.view_coverage)}</small></td><td className="numberCell">{row.pushed_views == null ? '—' : row.pushed_views.toLocaleString()}</td></>; }

function Quality({ refreshToken, onError }: { refreshToken: number; onError: (value: string) => void }) {
  const [week, setWeek] = useState('');
  const [month, setMonth] = useState(currentMonth());
  const [view, setView] = useState<'week' | 'month'>('week');
  const [mode, setMode] = useState<'qualified' | 'excluded'>('qualified');
  const [data, setData] = useState<QualityPayload | null>(null);
  const [monthlyData, setMonthlyData] = useState<QualityMonthlyPayload | null>(null);
  const [loading, setLoading] = useState(false);

  async function loadWeek(nextWeek?: string) {
    setLoading(true);
    onError('');
    try {
      const result = await newsflashOperations<QualityPayload>('quality', nextWeek ? { week_start: nextWeek } : {});
      setData(result);
      setWeek(result.week_start);
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoading(false);
    }
  }

  async function loadMonth(nextMonth = month) {
    setLoading(true);
    onError('');
    try {
      setMonthlyData(await newsflashOperations<QualityMonthlyPayload>('quality_month', { report_month: nextMonth }));
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoading(false);
    }
  }

  async function patchOverride(sourceItemId: string, qualityOverride: QualityOverride) {
    onError('');
    try {
      await newsflashOperations('update', { source_item_id: sourceItemId, patch: { quality_override: qualityOverride } });
      await loadWeek(week);
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  useEffect(() => { void (view === 'week' ? loadWeek(week || undefined) : loadMonth()); }, [view, week, month, refreshToken]);

  const metric = (value: number | null, digits = 1) => value == null ? '—' : value.toLocaleString('zh-CN', { maximumFractionDigits: digits });
  return <section className="newsflashSection qualitySection">
    <div className="sectionCommandBar">
      <div className="segmentedControl" aria-label="优质快讯统计范围"><button type="button" className={view === 'week' ? 'active' : ''} onClick={() => setView('week')}>按周明细</button><button type="button" className={view === 'month' ? 'active' : ''} onClick={() => setView('month')}>月度总览</button></div>
      {view === 'week' ? <div className="weekPicker"><label><span>统计周</span><input type="date" min="2026-08-03" value={week} onChange={(event) => { const normalized = mondayKey(new Date(`${event.target.value}T12:00:00+08:00`)); setWeek(normalized); void loadWeek(normalized); }} /></label>{week && <span className="periodHint">{formatWeekLabel(week)}</span>}</div> : <label><span>统计月份</span><input type="month" min="2026-08" value={month} onChange={(event) => setMonth(event.target.value)} /></label>}
      {view === 'week' && <div className="segmentedControl" aria-label="优质快讯显示范围"><button type="button" className={mode === 'qualified' ? 'active' : ''} onClick={() => setMode('qualified')}>入选</button><button type="button" className={mode === 'excluded' ? 'active' : ''} onClick={() => setMode('excluded')}>达标但排除</button></div>}
    </div>
    {loading && <div className="emptyInline">正在计算{view === 'week' ? '当周' : '当月'}优质快讯…</div>}
    {!loading && view === 'month' && monthlyData && <QualityMonthlyOverview data={monthlyData} />}
    {!loading && view === 'week' && data?.status === 'insufficient' && <div className="qualityInsufficient"><strong>数据不足</strong><span>本周没有已知浏览量的推送快讯，无法计算周均值、门槛和 KPI。</span></div>}
    {!loading && view === 'week' && data?.status === 'ready' && <>
      <div className="qualityMetrics">
        <div><span>推送浏览量均值</span><strong>{metric(data.average_views)}</strong><small>{data.pushed_view_count}/{data.pushed_count} 条有浏览量</small></div>
        <div><span>1.5 倍门槛</span><strong>{metric(data.threshold_views)}</strong><small>严格大于才达标</small></div>
        <div><span>入选快讯</span><strong>{data.qualified_count}</strong><small>另有 {data.excluded_count} 条达标但排除</small></div>
        <div><span>总 KPI</span><strong>{metric(data.total_kpi, 10)}</strong><small>每条 {data.rules.kpi_per_item}，无上限</small></div>
      </div>
      {data.unassigned_count > 0 && <div className="notice error">{data.unassigned_count} 条人类快讯未能归入排班，不展示且不计 KPI。</div>}
      <div className="qualityGroups">{data.groups.map((group) => {
        const items = mode === 'qualified' ? group.qualified : group.excluded;
        return <section className="qualityGroup" key={group.person_key}>
          <div className="qualityGroupHeader"><span className="personColorChip" style={personColor(group.person_key)}>{group.person_name}</span><span>入选 <strong>{group.qualified_count}</strong> 条 · KPI <strong>{metric(group.kpi, 10)}</strong> · 排除 <strong>{group.excluded_count}</strong> 条</span></div>
          {items.length ? <QualityTable items={items} excluded={mode === 'excluded'} onOverride={(sourceItemId, value) => void patchOverride(sourceItemId, value)} /> : <div className="emptyInline">本周没有{mode === 'qualified' ? '入选' : '达标但排除的'}快讯</div>}
        </section>;
      })}</div>
    </>}
    {view === 'week' && data && <details className="qualityRules"><summary>查看判定规则与当周冻结信源范围</summary><div className="qualityRuleGrid"><section><h3>排除词组（{data.rules.keyword_groups.length}）</h3><div className="ruleTagList">{data.rules.keyword_groups.map((group) => <span key={group.key}>{group.label}</span>)}</div><p>组内词汇需同时出现，按词组标注的标题、正文或标题和正文范围匹配；任一词组命中即排除。</p></section><section><h3>固定常规信源（{data.rules.regular_source_accounts.length}）</h3><div className="ruleTagList">{data.rules.regular_source_accounts.map((account) => <a key={account} href={`https://x.com/${account}`} target="_blank" rel="noreferrer">@{account}</a>)}</div></section><section><h3>当周 X 自动覆盖（{data.rules.automated_x_accounts.length}）</h3><div className="ruleTagList">{data.rules.automated_x_accounts.length ? data.rules.automated_x_accounts.map((account) => <span key={account}>@{account}</span>) : <span>无</span>}</div></section><section><h3>当周媒体自动覆盖（{data.rules.automated_media_domains.length}）</h3><div className="ruleTagList">{data.rules.automated_media_domains.map((domain) => <span key={domain}>{domain}</span>)}</div></section></div><p>规则快照：{localDate(data.rules.snapshot_at)}。浏览量、贡献状态、首发、排班和人工覆盖仍按当前数据实时重算。</p></details>}
  </section>;
}

function QualityMonthlyOverview({ data }: { data: QualityMonthlyPayload }) {
  const metric = (value: number) => value.toLocaleString('zh-CN', { maximumFractionDigits: 10 });
  return <>
    <div className="contributionMonthlyMeta"><span>共 {data.weeks.length} 个归属周</span><span>入选 KPI = 入选条数 × 0.2</span><span>月度统计按完整自然周汇总</span></div>
    <div className="newsflashTableWrap contributionMonthlyTableWrap"><table className="newsflashTable contributionMonthlyTable qualityMonthlyTable"><thead><tr><th rowSpan={2}>人员</th>{data.weeks.map((week) => <th colSpan={3} key={week.week_start}><span>{formatWeekRange(week.week_start, week.week_end)}</span><small className={week.status === 'ready' ? 'monthlyWeekReady' : 'monthlyWeekInsufficient'}>{week.status === 'ready' ? 'A可用' : 'A不足'}</small></th>)}<th colSpan={3}>月份合计</th></tr><tr>{data.weeks.map((week) => [<th key={`${week.week_start}:qualified`}>入选</th>, <th key={`${week.week_start}:excluded`}>排除</th>, <th key={`${week.week_start}:kpi`}>KPI</th>])}<th>入选</th><th>排除</th><th>KPI</th></tr></thead><tbody>{data.people.map((person) => <tr key={person.person_key}><td className="monthlyPersonCell"><span className="personColorChip" style={personColor(person.person_key)}>{person.person_name}</span></td>{data.weeks.map((week) => { const metrics = person.weeks.find((item) => item.week_start === week.week_start); return [<td className="numberCell" key={`${person.person_key}:${week.week_start}:qualified`}>{metrics?.qualified_count ?? 0}</td>, <td className="numberCell" key={`${person.person_key}:${week.week_start}:excluded`}>{metrics?.excluded_count ?? 0}</td>, <td className="numberCell" key={`${person.person_key}:${week.week_start}:kpi`}>{metric(metrics?.kpi ?? 0)}</td>]; })}<td className="numberCell">{person.qualified_count}</td><td className="numberCell">{person.excluded_count}</td><td className="numberCell monthlyTotalScore">{metric(person.kpi)}</td></tr>)}</tbody></table>{!data.people.length && <div className="emptyInline">当前月份没有可统计的值班人员</div>}</div>
  </>;
}

function QualityTable({ items, excluded, onOverride }: { items: QualityItem[]; excluded: boolean; onOverride: (sourceItemId: string, value: QualityOverride) => void }) {
  return <div className="newsflashTableWrap"><table className="newsflashTable qualityTable"><thead><tr><th>ID</th><th className="titleColumn">快讯标题</th><th>发布时间</th><th>浏览量</th><th>推送</th><th>首发单位</th><th>原文</th><th>人工覆盖</th>{excluded && <th>排除原因</th>}</tr></thead><tbody>{items.map((item) => <tr key={item.source_item_id}><td className="monoCell">{item.source_item_id}</td><td className="titleColumn"><a href={item.odaily_url} target="_blank" rel="noreferrer">{item.title || '无标题'}</a></td><td>{localDate(item.published_at)}</td><td className="numberCell">{item.view_count == null ? '—' : item.view_count.toLocaleString()}</td><td>{item.is_pushed == null ? '—' : item.is_pushed ? '是' : '否'}</td><td>{item.first_publication.label}</td><td>{item.original_url ? <a href={item.original_url} target="_blank" rel="noreferrer">查看原文</a> : <span className="unavailable">无原文链接</span>}</td><td><QualityOverrideSelect value={item.quality_override} onChange={(value) => onOverride(item.source_item_id, value)} /></td>{excluded && <td><div className="reasonTags">{(item.exclusion_reason_labels?.length ? item.exclusion_reason_labels : item.exclusion_reasons.map((reason) => qualityReasonLabels[reason] || reason)).map((label, index) => <span key={`${label}-${index}`}>{label}</span>)}</div></td>}</tr>)}</tbody></table></div>;
}

function Contributions({ people, refreshToken, onError, onMessage }: { people: Person[]; refreshToken: number; onError: (value: string) => void; onMessage: (value: string) => void }) {
  const [mode, setMode] = useState<'week' | 'month'>('week');
  const [week, setWeek] = useState(mondayKey());
  const [month, setMonth] = useState(currentMonth());
  const [data, setData] = useState<ContributionsPayload | null>(null);
  const [monthlyData, setMonthlyData] = useState<ContributionsMonthlyPayload | null>(null);
  const [loading, setLoading] = useState(false);
  async function loadWeek() {
    setLoading(true);
    onError('');
    try { setData(await newsflashOperations<ContributionsPayload>('contributions', { week_start: week })); }
    catch (reason) { onError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setLoading(false); }
  }
  async function loadMonth() {
    setLoading(true);
    onError('');
    try { setMonthlyData(await newsflashOperations<ContributionsMonthlyPayload>('contributions_month', { report_month: month })); }
    catch (reason) { onError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setLoading(false); }
  }
  useEffect(() => { void (mode === 'week' ? loadWeek() : loadMonth()); }, [mode, week, month, refreshToken]);
  async function patch(sourceItemId: string, patchValue: Record<string, unknown>) { try { await newsflashOperations('update', { source_item_id: sourceItemId, patch: patchValue }); onMessage(`快讯 ${sourceItemId} 已保存`); await loadWeek(); } catch (reason) { onError(reason instanceof Error ? reason.message : String(reason)); } }
  const contributors = people.filter((person) => person.active && person.contributor_enabled);
  return <section className="newsflashSection">
    <div className="sectionCommandBar"><div className="segmentedControl" aria-label="贡献快讯显示范围"><button type="button" className={mode === 'week' ? 'active' : ''} onClick={() => setMode('week')}>按周明细</button><button type="button" className={mode === 'month' ? 'active' : ''} onClick={() => setMode('month')}>月度总览</button></div>{mode === 'week' ? <div className="weekPicker"><label><span>统计周</span><input type="date" value={week} onChange={(event) => setWeek(mondayKey(new Date(`${event.target.value}T12:00:00+08:00`)))} /></label><span className="periodHint">{formatWeekLabel(week)}</span></div> : <label><span>统计月份</span><input type="month" value={month} onChange={(event) => setMonth(event.target.value)} /></label>}{mode === 'week' && data?.in_progress && <span className="statusText ready">本周进行中</span>}{mode === 'month' && monthlyData?.in_progress && <span className="statusText ready">当月包含进行中的周</span>}</div>
    {loading && <div className="emptyInline">正在加载贡献快讯数据…</div>}
    {!loading && mode === 'month' && monthlyData && <ContributionMonthlyOverview data={monthlyData} />}
    {!loading && mode === 'week' && <>
      {data && <div className="contributionBaseline">
        <div><span>本周 A（推送浏览量均值）</span><strong>{scoreValue(data.baseline.average_views)}</strong><small>{data.baseline.known_view_count}/{data.baseline.pushed_count} 条推送快讯有浏览量</small></div>
        <div><span>基准样本</span><strong>{data.baseline.pushed_count}</strong><small>仅推送快讯进入 A</small></div>
        <div><span>计分方式</span><strong>基础分封顶 5</strong><small>常规 &gt;2A 每条额外 +0.5</small></div>
      </div>}
      {data?.status === 'insufficient' && <div className="notice error">本周没有已知浏览量的推送快讯，A 暂不可计算；常规贡献快讯记 0 分，夜间 / PPP 仍记 0.5 分。</div>}
      {data && <details className="qualityRules contributionRules"><summary>查看贡献快讯评分规则</summary><p>按北京时间自然周统计。常规快讯及“晚发但信息量不同”：低于 0.5A 为 0 分，0.5A（含）至 0.75A（不含）为 0.25 分，0.75A（含）至 2A（含）为 0.5 分，超过 2A 为基础分 1 分并额外奖励 0.5 分。</p><p>夜间 / PPP 固定 0.5 分，超过 2A 不额外奖励。每人基础分先封顶 5 分，再叠加常规超 2A 奖励；按浏览量计分的类型在浏览量未知时记 0 分。</p><p>命中优质快讯使用的 29 个固定常规信源时，基础分、超 2A 奖励和计入分数均为 0；竞品先发也归零，但“晚发但信息量不同”类型仍按浏览量计分。首发单位明细继续展示竞品先发信息。</p></details>}
      <div className="contributionGroups">{(data?.groups || []).map((group) => <section className="contributionGroup" key={group.person_key}>
        <div className="contributionGroupHeader"><h2>{group.display_name}</h2><div className="contributionStats"><span><strong>{group.count}</strong> 条</span><span><strong>{group.total_views.toLocaleString()}</strong> 总浏览量</span><span><strong>{group.average_views == null ? '—' : group.average_views.toLocaleString()}</strong> 平均</span><span>基础分 <strong>{scoreValue(group.base_score_capped)}</strong><small>（原始 {scoreValue(group.base_score_total)}）</small></span><span>超 2A 奖励 <strong>{scoreValue(group.high_view_bonus)}</strong><small>（{group.high_view_bonus_count} 条）</small></span><span className="contributionTotalScore">总分 <strong>{scoreValue(group.total_score)}</strong></span></div></div>
        {group.items.length ? <div className="newsflashTableWrap"><table className="newsflashTable contributionScoreTable"><thead><tr><th>ID</th><th className="titleColumn">快讯标题</th><th>浏览量</th><th>贡献者</th><th>类型</th><th>基础分</th><th>超2A奖励</th><th>计入分数</th><th>首发单位</th></tr></thead><tbody>{group.items.map((item) => <tr key={item.source_item_id} className={item.score_zeroed_by_rules ? 'contributionScoreExcluded' : undefined}><td>{item.source_item_id}</td><td className="titleColumn">{item.source_url ? <a href={item.source_url} target="_blank" rel="noreferrer">{item.title}</a> : item.title}</td><td className="numberCell">{item.view_count == null ? '—' : item.view_count.toLocaleString()}</td><td><select className="inlineSelect" value={item.contributor_person_key} onChange={(event) => void patch(item.source_item_id, event.target.value ? { contributor_person_key: event.target.value, is_contribution: true } : { is_contribution: false })}><option value="">—</option>{contributors.map((person) => <option key={person.person_key} value={person.person_key}>{person.display_name}</option>)}</select></td><td><select className="inlineSelect" value={item.contribution_type} onChange={(event) => void patch(item.source_item_id, { contribution_type: event.target.value })}><option value="regular">常规</option><option value="night">夜间</option><option value="ppp">PPP</option><option value="late_different_info">晚发但信息量不同</option></select></td><td className="numberCell">{scoreValue(item.base_score)}</td><td className="numberCell">{scoreValue(item.high_view_bonus)}</td><td className="numberCell contributionItemScore">{scoreValue(item.score)}{item.score_excluded && <small className="contributionScoreReason">{item.score_zeroed_by_rules ? `原本 ${scoreValue(item.score_before_exclusion)} 分` : '规则排除'}：{item.score_exclusion_reason_labels.join('、')}</small>}</td><td><FirstSourceSelect value={item.first_publication} onChange={(value) => void patch(item.source_item_id, { first_source_override: value })} /></td></tr>)}</tbody></table></div> : <div className="emptyInline">本周 0 条</div>}
      </section>)}</div>
    </>}
  </section>;
}

function formatWeekRange(weekStart: string, weekEnd: string): string {
  const [, startMonth, startDay] = weekStart.split('-').map(Number);
  const [, endMonth, endDay] = weekEnd.split('-').map(Number);
  return `${startMonth}月${startDay}日 - ${endMonth}月${endDay}日`;
}

function monthlyAverage(value: number | null, viewCoverage: { known: number; total: number }) {
  if (value == null) return '—';
  const known = coverage(viewCoverage);
  return <>{value.toLocaleString()} {known && <small>{known}</small>}</>;
}

function ContributionMonthlyOverview({ data }: { data: ContributionsMonthlyPayload }) {
  const [selectedPeriods, setSelectedPeriods] = useState<string[]>(['total']);
  const [selectedMetrics, setSelectedMetrics] = useState<MonthlyChartMetric[]>(['total_score']);
  const [selectedPeople, setSelectedPeople] = useState<string[]>([]);
  const [peopleInitialized, setPeopleInitialized] = useState(false);

  useEffect(() => {
    if (peopleInitialized) return;
    setSelectedPeople(data.people.filter((person) => person.person_key !== 'malvo' && person.display_name !== 'Malvo').map((person) => person.person_key));
    setPeopleInitialized(true);
  }, [data.people, peopleInitialized, setPeopleInitialized]);

  const periods = [
    ...data.weeks.map((week, index) => ({ key: `week-${index}`, label: `第${index + 1}周`, detail: formatWeekRange(week.week_start, week.week_end), index })),
    { key: 'total', label: '月份合计', detail: '月份合计', index: -1 },
  ];
  const visiblePeriods = periods.filter((period) => selectedPeriods.includes(period.key));
  const visiblePeople = data.people.filter((person) => selectedPeople.includes(person.person_key));
  const visibleMetrics = monthlyChartMetricOrder.filter((metric) => selectedMetrics.includes(metric));

  function toggleSelection<T extends string>(current: T[], value: T, update: (next: T[]) => void) {
    update(current.includes(value) ? current.filter((item) => item !== value) : [...current, value]);
  }

  return <>
    <div className="contributionMonthlyMeta"><span>共 {data.weeks.length} 个归属周</span><span>月度总分 = 各归属周人员总分相加</span><span>平均浏览量仅按已知浏览量计算</span></div>
    {data.insufficient_week_count > 0 && <div className="notice error">{data.insufficient_week_count} 个周没有可计算 A 的已知推送浏览量；这些周的常规贡献快讯记 0 分，夜间 / PPP 仍按 0.5 分计。</div>}
    <div className="newsflashTableWrap contributionMonthlyTableWrap"><table className="newsflashTable contributionMonthlyTable"><thead><tr><th rowSpan={2}>人员</th>{data.weeks.map((week) => <th colSpan={4} key={week.week_start}><span>{formatWeekRange(week.week_start, week.week_end)}</span><small className={week.status === 'ready' ? 'monthlyWeekReady' : 'monthlyWeekInsufficient'}>{week.status === 'ready' ? 'A可用' : 'A不足'}</small></th>)}<th colSpan={4}>月份合计</th></tr><tr>{data.weeks.map((week) => [<th key={`${week.week_start}:count`}>条数</th>, <th key={`${week.week_start}:score`}>总分</th>, <th key={`${week.week_start}:views`}>总浏览量</th>, <th key={`${week.week_start}:average`}>平均浏览量</th>])}<th>条数</th><th>总分</th><th>总浏览量</th><th>平均浏览量</th></tr></thead><tbody>{data.people.map((person) => <tr key={person.person_key}><td className="monthlyPersonCell"><span className="personColorChip" style={personColor(person.person_key)}>{person.display_name}</span></td>{data.weeks.map((week) => { const metrics = person.weeks.find((item) => item.week_start === week.week_start); return [<td className="numberCell" key={`${person.person_key}:${week.week_start}:count`}>{metrics?.count ?? 0}</td>, <td className="numberCell contributionItemScore" key={`${person.person_key}:${week.week_start}:score`}>{scoreValue(metrics?.total_score ?? 0)}</td>, <td className="numberCell" key={`${person.person_key}:${week.week_start}:views`}>{(metrics?.total_views ?? 0).toLocaleString()}</td>, <td className="numberCell" key={`${person.person_key}:${week.week_start}:average`}>{monthlyAverage(metrics?.average_views ?? null, metrics?.view_coverage || { known: 0, total: 0 })}</td>]; })}<td className="numberCell">{person.count}</td><td className="numberCell contributionItemScore monthlyTotalScore">{scoreValue(person.total_score)}</td><td className="numberCell">{person.total_views.toLocaleString()}</td><td className="numberCell">{monthlyAverage(person.average_views, person.view_coverage)}</td></tr>)}</tbody></table>{!data.people.length && <div className="emptyInline">当前月份没有启用的贡献者</div>}</div>
    <section className="monthlyChartPanel" aria-labelledby="monthly-chart-title">
      <div className="monthlyChartHeader">
        <div><h3 id="monthly-chart-title">月度贡献图表</h3><p>可同时选择多个周次、维度和人员；条数 / 总分使用左轴，浏览量使用右轴。</p></div>
        <div className="monthlyChartLegendHint"><span className="chartAxisDot chartAxisDotLeft" />左轴：条数、总分 <span className="chartAxisDot chartAxisDotRight" />右轴：浏览量</div>
      </div>
      <div className="monthlyChartControls">
        <div className="monthlyChartFilterGroup"><span className="monthlyChartFilterLabel">时间</span><div className="monthlyChartCheckboxes">{periods.map((period) => <label key={period.key} title={period.detail}><input type="checkbox" checked={selectedPeriods.includes(period.key)} onChange={() => toggleSelection(selectedPeriods, period.key, setSelectedPeriods)} /><span>{period.label}</span></label>)}</div></div>
        <div className="monthlyChartFilterGroup"><span className="monthlyChartFilterLabel">维度</span><div className="monthlyChartCheckboxes">{monthlyChartMetricOrder.map((metric) => <label key={metric}><input type="checkbox" checked={selectedMetrics.includes(metric)} onChange={() => toggleSelection(selectedMetrics, metric, setSelectedMetrics)} /><span>{monthlyChartMetricLabels[metric]}</span></label>)}</div></div>
        <div className="monthlyChartFilterGroup monthlyChartPeopleGroup"><span className="monthlyChartFilterLabel">人员</span><div className="monthlyChartCheckboxes monthlyChartPeople">{data.people.map((person) => <label key={person.person_key}><input type="checkbox" checked={selectedPeople.includes(person.person_key)} onChange={() => toggleSelection(selectedPeople, person.person_key, setSelectedPeople)} /><span className="personColorChip" style={personColor(person.person_key)}>{person.display_name}</span></label>)}</div></div>
      </div>
      <MonthlyContributionChart periods={visiblePeriods} people={visiblePeople} metrics={visibleMetrics} />
    </section>
    <div className="contributionMonthlyFootnote">周列按自然周展示，跨月周只有被排班表归属到本月时才会计入；月度总分不会把所有快讯跨周重新套用同一个 A。</div>
  </>;
}

type MonthlyChartPeriod = { key: string; label: string; detail: string; index: number };
type MonthlyChartPerson = ContributionsMonthlyPayload['people'][number];

function MonthlyContributionChart({ periods, people, metrics }: { periods: MonthlyChartPeriod[]; people: MonthlyChartPerson[]; metrics: MonthlyChartMetric[] }) {
  const width = 1080;
  const height = 430;
  const margin = { top: 28, right: 68, bottom: 64, left: 62 };
  const chartWidth = width - margin.left - margin.right;
  const chartHeight = height - margin.top - margin.bottom;
  const leftMetrics = metrics.filter((metric) => metric === 'count' || metric === 'total_score');
  const rightMetrics = metrics.filter((metric) => metric === 'total_views' || metric === 'average_views');
  const values = new Map<string, number | null>();

  function valueFor(person: MonthlyChartPerson, period: MonthlyChartPeriod, metric: MonthlyChartMetric): number | null {
    if (period.key === 'total') {
      if (metric === 'count') return person.count;
      if (metric === 'total_score') return person.total_score;
      if (metric === 'total_views') return person.total_views;
      return person.average_views;
    }
    const week = person.weeks[period.index];
    if (!week) return null;
    if (metric === 'count') return week.count;
    if (metric === 'total_score') return week.total_score;
    if (metric === 'total_views') return week.total_views;
    return week.average_views;
  }

  for (const person of people) {
    for (const period of periods) {
      for (const metric of metrics) values.set(`${person.person_key}:${period.key}:${metric}`, valueFor(person, period, metric));
    }
  }

  const leftMax = Math.max(1, ...Array.from(values.entries()).filter(([key]) => leftMetrics.some((metric) => key.endsWith(`:${metric}`))).map(([, value]) => value ?? 0));
  const rightMax = Math.max(1, ...Array.from(values.entries()).filter(([key]) => rightMetrics.some((metric) => key.endsWith(`:${metric}`))).map(([, value]) => value ?? 0));
  const leftScale = (value: number) => margin.top + chartHeight - (value / leftMax) * chartHeight;
  const rightScale = (value: number) => margin.top + chartHeight - (value / rightMax) * chartHeight;
  const periodWidth = periods.length ? chartWidth / periods.length : chartWidth;
  const series = people.flatMap((person) => metrics.map((metric) => ({ person, metric, key: `${person.person_key}:${metric}` })));
  const barWidth = series.length ? Math.min(24, Math.max(4, (periodWidth * 0.78) / series.length - 2)) : 0;
  const groupWidth = series.length * (barWidth + 2);
  const leftTicks = Array.from({ length: 6 }, (_, index) => leftMax * index / 5);
  const rightTicks = Array.from({ length: 6 }, (_, index) => rightMax * index / 5);

  if (!periods.length || !metrics.length || !people.length) {
    return <div className="monthlyChartEmpty">请选择至少一个时间、维度和人员后查看图表。</div>;
  }

  return <div className="monthlyChartCanvas">
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="月度贡献柱状图">
      {leftTicks.map((tick, index) => { const y = leftScale(tick); return <g key={`grid-${index}`}><line x1={margin.left} x2={width - margin.right} y1={y} y2={y} className="monthlyChartGrid" /><text x={margin.left - 10} y={y + 4} textAnchor="end" className="monthlyChartAxisLabel">{Math.round(tick).toLocaleString()}</text>{rightMetrics.length > 0 && <text x={width - margin.right + 10} y={y + 4} className="monthlyChartAxisLabel">{Math.round(rightTicks[index]).toLocaleString()}</text>}</g>; })}
      <line x1={margin.left} x2={margin.left} y1={margin.top} y2={margin.top + chartHeight} className="monthlyChartAxis" />
      <line x1={width - margin.right} x2={width - margin.right} y1={margin.top} y2={margin.top + chartHeight} className="monthlyChartAxis" />
      <line x1={margin.left} x2={width - margin.right} y1={margin.top + chartHeight} y2={margin.top + chartHeight} className="monthlyChartAxis" />
      <text x={margin.left} y={16} className="monthlyChartAxisTitle">条数 / 总分</text>
      {rightMetrics.length > 0 && <text x={width - margin.right} y={16} textAnchor="end" className="monthlyChartAxisTitle">浏览量</text>}
      {periods.map((period, periodIndex) => {
        const center = margin.left + periodWidth * (periodIndex + 0.5);
        const start = center - groupWidth / 2;
        return <g key={period.key}>
          {series.map((item, seriesIndex) => {
            const value = values.get(`${item.person.person_key}:${period.key}:${item.metric}`);
            if (value == null) return null;
            const isRight = item.metric === 'total_views' || item.metric === 'average_views';
            const y = isRight ? rightScale(value) : leftScale(value);
            const baseline = margin.top + chartHeight;
            const barHeight = Math.max(0, baseline - y);
            const x = start + seriesIndex * (barWidth + 2);
            return <rect key={`${period.key}:${item.key}`} x={x} y={barHeight ? y : baseline - 1} width={barWidth} height={barHeight || 1} rx={2} className={`monthlyChartBar monthlyChartBar--${item.metric}`} style={{ fill: personColor(item.person.person_key).color }}><title>{`${item.person.display_name} · ${monthlyChartMetricLabels[item.metric]} · ${period.label}：${item.metric === 'average_views' ? value.toLocaleString() : Math.round(value).toLocaleString()}`}</title></rect>;
          })}
          <text x={center} y={height - 36} textAnchor="middle" className="monthlyChartPeriodLabel">{period.label}</text>
          <text x={center} y={height - 20} textAnchor="middle" className="monthlyChartPeriodDetail">{period.detail}</text>
        </g>;
      })}
    </svg>
    <div className="monthlyChartLegend">{series.map((item) => <span key={item.key}><i style={{ backgroundColor: personColor(item.person.person_key).color }} />{item.person.display_name} · {monthlyChartMetricLabels[item.metric]}</span>)}</div>
  </div>;
}

function Events({ refreshToken, onError }: { refreshToken: number; onError: (value: string) => void }) {
  const [data, setData] = useState<EventPage>({ items: [], page: 1, pages: 1, total: 0, page_size: 50 });
  const [page, setPage] = useState(1);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [filters, setFilters] = useState({ search: '', date_from: '', date_to: '', has_odaily: '', first_source: '' });
  async function load(nextPage = page) { try { const payload = Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== '')); const result = await newsflashOperations<EventPage>('events', { ...payload, page: nextPage }); setData(result); setPage(result.page); } catch (reason) { onError(reason instanceof Error ? reason.message : String(reason)); } }
  useEffect(() => { void load(1); }, [refreshToken]);
  return <section className="newsflashSection"><form className="newsflashFilters eventFilters" onSubmit={(event) => { event.preventDefault(); void load(1); }}><label className="wideFilter"><span>事件或来源标题</span><div className="inputWithIcon"><Search size={15} /><input value={filters.search} onChange={(event) => setFilters({ ...filters, search: event.target.value })} placeholder="可搜索事件代表标题、来源标题或快讯 ID" /></div></label><label><span>开始日期</span><input type="date" value={filters.date_from} onChange={(event) => setFilters({ ...filters, date_from: event.target.value })} /></label><label><span>结束日期</span><input type="date" value={filters.date_to} onChange={(event) => setFilters({ ...filters, date_to: event.target.value })} /></label><label><span>包含 Odaily</span><select value={filters.has_odaily} onChange={(event) => setFilters({ ...filters, has_odaily: event.target.value })}><option value="">全部</option><option value="1">是</option><option value="0">否</option></select></label><label><span>首发单位</span><select value={filters.first_source} onChange={(event) => setFilters({ ...filters, first_source: event.target.value })}><option value="">全部</option><option value="odaily">Odaily</option><option value="blockbeats">BlockBeats</option><option value="panews">PANews</option><option value="jinse">金色财经</option></select></label><button className="primaryButton filterButton" type="submit"><ListFilter size={16} /> 筛选</button></form><div className="tableMeta"><span>{data.total} 个事件</span><span>每页 50 条</span></div><div className="eventList">{data.items.map((event) => <article className="eventRow" key={event.event_id}><button className="eventMain" type="button" onClick={() => setExpanded(expanded === event.event_id ? null : event.event_id)}><ChevronDown size={17} className={expanded === event.event_id ? 'rotated' : ''} /><span className="eventTitle">{event.representative_title || '无标题事件'}</span><span>{event.first_source_label}</span><span>{localDate(event.first_published_at)}</span><span>{event.source_count} 个来源</span></button>{expanded === event.event_id && <div className="eventSources">{event.sources.map((source) => <div key={`${source.source}:${source.source_item_id}`}><strong>{source.source}</strong>{source.media_url ? <a href={source.media_url} target="_blank" rel="noreferrer">{source.title}</a> : <span>{source.title}</span>}<time>{localDate(source.published_at)}</time></div>)}</div>}</article>)}</div><Pagination page={page} pages={data.pages} onChange={(next) => void load(next)} /></section>;
}

function Pagination({ page, pages, onChange }: { page: number; pages: number; onChange: (value: number) => void }) { return <div className="paginationBar"><button className="iconButton" type="button" title="上一页" disabled={page <= 1} onClick={() => onChange(page - 1)}><ChevronLeft size={17} /></button><span>第 {page} / {pages} 页</span><button className="iconButton" type="button" title="下一页" disabled={page >= pages} onClick={() => onChange(page + 1)}><ChevronRight size={17} /></button></div>; }
function Unavailable() { return <span className="unavailable" title="当前数据源暂未提供">—</span>; }

const firstSourceLabels: Record<string, string> = {
  odaily: 'Odaily',
  blockbeats: 'BlockBeats',
  panews: 'PANews',
  jinse: '金色财经',
};

function FirstSourceSelect({ value, onChange }: { value: FirstPublication; onChange: (value: string | null) => void }) {
  return <select className="inlineSelect firstSourceSelect" aria-label="首发单位" value={value.override_source || ""} onChange={(event) => onChange(event.target.value || null)}><option value="">自动（{value.label}）</option>{Object.entries(firstSourceLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>;
}

function QualityOverrideSelect({ value, disabled = false, onChange }: { value: QualityOverride | null | undefined; disabled?: boolean; onChange: (value: QualityOverride) => void }) {
  const normalized = value === 'include' || value === 'exclude' ? value : 'none';
  return <select className="inlineSelect qualityOverrideSelect" aria-label="优质快讯人工覆盖" value={normalized} disabled={disabled} onChange={(event) => onChange(event.target.value as QualityOverride)}>{(Object.keys(qualityOverrideLabels) as QualityOverride[]).map((key) => <option key={key} value={key}>{qualityOverrideLabels[key]}</option>)}</select>;
}
