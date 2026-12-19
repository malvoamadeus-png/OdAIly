import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, ExternalLink, RefreshCcw, Trash2, FileDiff } from 'lucide-react';
import {
  deleteAITextSelfUpgradeItem,
  getAITextSelfUpgradeItem,
  getAITextSelfUpgradeProposal,
  listAITextSelfUpgradeProposals,
  listAITextSelfUpgradeItems,
  type AITextSelfUpgradeItem,
  type AITextSelfUpgradeListItem,
  type AITextSelfUpgradePage,
  type AITextSelfUpgradePromptProposal,
  type AITextSelfUpgradeProposalPage,
} from './xCaptureStore';
import {
  buildDisplayBlocks,
  computePromptDiff,
  type InlineDiffSegment,
  type LineDiffRow,
} from './promptDiff';
import './aiTextSelfUpgrade.css';

const PAGE_SIZE = 30;
const DECISION_LABELS: Record<string, string> = {
  pending: '不做逐案人工复核', accepted: '历史决定：接受AI判断', rejected: '历史决定：驳回AI判断', ignored: '历史决定：忽略',
  reviewer_correct: '审核者正确', writer_correct: '原文正确',
};
const VERDICT_LABELS: Record<string, string> = {
  writer1_error: '审核者意见成立，Writer1稿件有误',
  reviewer_correct_unattributed: '审核者意见成立，未归因 Writer1',
  auditor_false_positive: '审核者意见不成立',
  fact_auditor_error: '事实审查者意见不成立',
  inconclusive: '现有证据无法定论',
};
const EVIDENCE_LABELS: Record<string, string> = {
  published_text: '已发布稿件', writer_draft: '编写者1草稿',
  source_material: '原始素材', reviewer_record: '审核意见记录',
};
const REVIEWER_LABELS: Record<string, string> = {
  text_auditor: '文本审查者', fact_auditor: '事实审查者',
};

export default function AITextSelfUpgradePanel({ refreshToken = 0 }: { refreshToken?: number }) {
  const [activeTab, setActiveTab] = useState<'proposals' | 'cases'>('proposals');
  const [page, setPage] = useState<AITextSelfUpgradePage | null>(null);
  const [selected, setSelected] = useState<AITextSelfUpgradeItem | null>(null);
  const [status, setStatus] = useState('pending');
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const requestVersion = useRef(0);

  async function load() {
    const version = ++requestVersion.current;
    setLoading(true);
    setError('');
    try {
      const result = await listAITextSelfUpgradeItems({ status, offset, limit: PAGE_SIZE });
      if (version === requestVersion.current) setPage(result);
    } catch (err) {
      if (version === requestVersion.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }

  useEffect(() => { void load(); return () => { requestVersion.current += 1; }; }, [refreshToken, status, offset]);

  async function openItem(item: AITextSelfUpgradeListItem) {
    try {
      const detail = await getAITextSelfUpgradeItem(item.case_key);
      setSelected(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function openCase(caseKey: string) {
    try {
      setSelected(await getAITextSelfUpgradeItem(caseKey));
      setActiveTab('cases');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function removeSelected() {
    if (!selected || saving) return;
    setSaving(true);
    setError('');
    try {
      await deleteAITextSelfUpgradeItem(selected.case_key);
      setSelected(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  const latestRun = page?.latest_run;
  const auditedUrl = selected ? `https://www.odaily.news/zh-CN/newsflash/${encodeURIComponent(selected.source_item_id)}` : '';

  return (
    <section className="aiTextUpgrade">
      <div className="aiTextUpgradeTabs">
        <button className={activeTab === 'proposals' ? 'selected' : ''} type="button" onClick={() => setActiveTab('proposals')}><FileDiff size={16} /> Prompt 修订记录</button>
        <button className={activeTab === 'cases' ? 'selected' : ''} type="button" onClick={() => setActiveTab('cases')}>逐案审核记录</button>
      </div>
      {activeTab === 'proposals' ? <PromptProposalPanel refreshToken={refreshToken} onOpenCase={openCase} /> : <>
      <div className="aiTextUpgradeToolbar">
        <label><span>案例状态</span><select value={status} onChange={(event) => { setStatus(event.target.value); setOffset(0); }}>
          <option value="pending">未记录历史人工结论</option>
          <option value="legacy">历史决定</option>
          <option value="all">全部</option>
        </select></label>
        <span className="aiTextUpgradeRun">
          {latestRun
            ? `上次批次 ${formatDate(latestRun.started_at)} · 新增 ${latestRun.cases_found} · 完成 ${latestRun.cases_completed} · 待重试 ${latestRun.cases_failed} · 未关联 ${latestRun.cases_unlinked}`
            : '等待首次批次'}
        </span>
        <button className="iconButton" type="button" title="刷新案例" onClick={() => void load()}><RefreshCcw size={16} /></button>
      </div>
      {error && <div className="notice error" role="alert">{error}</div>}
      {latestRun?.error && <div className="notice error" role="status">最近批次失败：{latestRun.error}</div>}

      <div className="aiTextUpgradeColumns">
        <div className="aiTextUpgradeList" aria-busy={loading}>
          {page?.items.map((item) => (
            <button
              className={selected?.case_key === item.case_key ? 'aiTextUpgradeRow selected' : 'aiTextUpgradeRow'}
              type="button"
              key={item.case_key}
              onClick={() => void openItem(item)}
            >
              <span className="aiTextUpgradeRowTitle"><strong>{item.audited_title || '无标题'}</strong><span className={`aiTextUpgradeStatus ${item.human_resolution || item.human_decision}`}>{decisionLabel(item)}</span></span>
              <span className="aiTextUpgradeRowMeta">
                <span>#{item.id} · {item.analysis_status === 'completed' ? verdictLabel(item) : analysisLabel(item.analysis_status)}</span>
                <time>{formatDate(item.published_at || item.created_at)}</time>
              </span>
              <span className="aiTextUpgradeSummary">{item.audit_result.summary || `${REVIEWER_LABELS[item.source_type]}标记待复核问题`}</span>
            </button>
          ))}
          {!loading && !page?.items.length && <div className="aiTextUpgradeEmpty">当前筛选没有案例。</div>}
          <div className="aiTextUpgradePagination">
            <button className="secondaryButton" type="button" disabled={offset === 0 || loading} onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}><ChevronLeft size={16} /> 上一页</button>
            <span>{page?.total || 0} 条案例</span>
            <button className="secondaryButton" type="button" disabled={!page || offset + PAGE_SIZE >= page.total || loading} onClick={() => setOffset((value) => value + PAGE_SIZE)}>下一页 <ChevronRight size={16} /></button>
          </div>
        </div>

        <aside className="aiTextUpgradeDetail">
          {!selected ? <div className="aiTextUpgradeEmpty">选择一条案例查看稿件和审核意见。</div> : <>
            <header className="aiTextUpgradeDetailHeader">
              <div><span>#{selected.id} · {REVIEWER_LABELS[selected.source_type]} · {formatDate(selected.published_at || selected.created_at)} · {decisionLabel(selected)}</span><h2>{selected.audited_title || '无标题'}</h2></div>
              <a href={auditedUrl} target="_blank" rel="noreferrer" title="打开已发布快讯"><ExternalLink size={16} /></a>
            </header>
            <button className="secondaryButton" type="button" disabled={saving} onClick={() => void removeSelected()}><Trash2 size={16} /> 删除此案例</button>
            {selected.analysis_status === 'completed' ? (
              <section className="aiTextUpgradeVerdict">
                <div><strong>{verdictLabel(selected) || '判断完成'}</strong><span>置信度：{confidenceLabel(selected.confidence)}</span><span>{selected.analysis_model || 'gpt-6-luna'} · {selected.analysis_prompt_version || '未知Prompt版本'}</span></div>
                {isManualPublication(selected) && selected.analysis_prompt_version !== 'ai_text_self_upgrade_v4' ? <>
                  <p>本案为人工稿，Writer1 归因不适用。以下保留旧版模型理由。</p>
                  <details className="aiTextUpgradeSection aiTextUpgradeSource"><summary>旧版模型理由</summary><p>{selected.rationale}</p></details>
                </> : <p>{selected.rationale}</p>}
                {uniqueEvidence(selected.evidence).map((item, index) => <blockquote key={`${item.location}-${index}`}>
                  <span>{EVIDENCE_LABELS[item.location] || item.location}</span>
                  <q>{item.quote}</q>
                  <p>{item.explanation}</p>
                </blockquote>)}
              </section>
            ) : (
              <div className={`aiTextUpgradeAnalysis ${selected.analysis_status}`}>
                {analysisLabel(selected.analysis_status)}{selected.analysis_error ? `：${selected.analysis_error}` : ''}
              </div>
            )}

            {selected.source_type === 'text_auditor' ? <section className="aiTextUpgradeSection">
              <h3>文本审查者意见</h3>
              <p>{selected.audit_result.summary || '文本审查者标记了待复核问题。'}</p>
              {(selected.audit_result.issues || []).map((issue, index) => (
                <article className="aiTextUpgradeIssue" key={index}>
                  <div><span>{String(issue.type || '文本问题')}</span><span>{String(issue.location || '正文')}</span></div>
                  <p><strong>原文</strong>{String(issue.original || '')}</p>
                  <p><strong>建议</strong>{String(issue.suggested || '')}</p>
                  <p><strong>理由</strong>{String(issue.reason || '')}</p>
                </article>
              ))}
              <small>文本审核版本 {selected.audit_prompt_version || '未知'} · {selected.audit_model || '未知模型'}</small>
            </section> : <section className="aiTextUpgradeSection">
              <h3>事实审查者意见</h3>
              <p>{selected.fact_summary || selected.fact_reason || '未提供摘要'}</p>
              {(selected.fact_result.stages?.comparison?.issues || []).map((issue, index) => (
                <article className="aiTextUpgradeIssue" key={index}>
                  <div><span>快讯原句</span><span>事实疑点</span></div>
                  <p><strong>原文</strong>{String(issue.original || '')}</p>
                  <p><strong>理由</strong>{String(issue.reason || '')}</p>
                  {issue.evidence ? <p><strong>原文依据</strong>{String(issue.evidence)}</p> : null}
                </article>
              ))}
              {(selected.fact_result.questions || selected.fact_result.stages?.comparison?.questions || []).map((question, index) => (
                <article className="aiTextUpgradeIssue" key={`question-${index}`}>
                  <div><span>待核问题</span><span>{String(question.kind || '事实疑点')}</span></div>
                  <p><strong>稿件主张</strong>{String(question.claim || '')}</p>
                  <p><strong>问题</strong>{String(question.question || '')}</p>
                  {question.source_evidence ? <p><strong>素材依据</strong>{String(question.source_evidence)}</p> : null}
                </article>
              ))}
              {(selected.fact_result.stages?.external?.findings || []).map((finding, index) => (
                <article className="aiTextUpgradeIssue" key={`finding-${index}`}>
                  <div><span>外部核查</span><span>{String(finding.verdict || 'unverified')}</span></div>
                  <p><strong>主张</strong>{String(finding.claim || '')}</p>
                  <p><strong>判断</strong>{String(finding.reason || '')}</p>
                  {Array.isArray(finding.evidence) ? finding.evidence.map((evidence, evidenceIndex) => {
                    const entry = evidence as Record<string, unknown>;
                    const href = safeExternalUrl(entry.url);
                    return <p key={`evidence-${evidenceIndex}`}><strong>证据</strong>{String(entry.quote || '')}{href ? <> · <a href={href} target="_blank" rel="noreferrer">来源</a></> : null}</p>;
                  }) : null}
                </article>
              ))}
              <small>事实审核版本 {selected.fact_policy_version || '未知'} · {selected.fact_model || '未知模型'} · {selected.fact_status || '未知状态'}</small>
            </section>}

            <TextBlock title="已审核稿件" titleText={selected.audited_title} content={selected.audited_content} />
            {selected.source_type === 'fact_auditor' ? <details className="aiTextUpgradeSection aiTextUpgradeSource">
              <summary>事实审查者核对的原文</summary>
              <div>{selected.fact_original_url && <a href={safeExternalUrl(selected.fact_original_url) || undefined} target="_blank" rel="noreferrer">打开事实核查原文 <ExternalLink size={13} /></a>}
                <pre>{selected.fact_original_text || '事实审核者未保存可用原文'}</pre>
              </div>
            </details> : null}
            <details className="aiTextUpgradeSection aiTextUpgradeSource">
              <summary>编写者1写作素材</summary>
              <div>{selected.source_url && <a href={safeExternalUrl(selected.source_url) || undefined} target="_blank" rel="noreferrer">打开原始信源 <ExternalLink size={13} /></a>}
                <p className="aiTextUpgradeSourceTitle">{selected.source_title || '无素材标题'}</p>
                <pre>{selected.source_content || '无写作素材正文'}</pre>
              </div>
            </details>
            <div className="aiTextUpgradeDecisionMeaning">
              浮士德逐案结论按正确处理；归纳出的通用规则将自动锁定到对应 Prompt 版本，页面仅用于查看修改了什么。
            </div>
            {selected.decisions?.length ? <section className="aiTextUpgradeHistory"><h3>历史人工决定（只读）</h3>{selected.decisions.map((decision, index) => <article key={`${decision.decided_at}-${index}`}>
              <time>{formatDate(decision.decided_at)}</time><strong>{decision.actor} · {decision.legacy && decision.decision === 'ignored' ? '历史决定：忽略' : DECISION_LABELS[decision.decision] || decision.decision}</strong><p>{decision.note || '无备注'}</p>
            </article>)}</section> : null}
          </>}
        </aside>
      </div>
      </>}
    </section>
  );
}

function decisionLabel(item: AITextSelfUpgradeListItem): string {
  if (item.human_resolution) return DECISION_LABELS[item.human_resolution];
  if (item.human_decision === 'ignored') return '历史决定：忽略';
  return DECISION_LABELS[item.human_decision];
}

function PromptProposalPanel({ refreshToken, onOpenCase }: { refreshToken: number; onOpenCase: (caseKey: string) => void }) {
  const [page, setPage] = useState<AITextSelfUpgradeProposalPage | null>(null);
  const [selected, setSelected] = useState<AITextSelfUpgradePromptProposal | null>(null);
  const [status, setStatus] = useState('all');
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const requestVersion = useRef(0);

  async function load() {
    const version = ++requestVersion.current;
    setLoading(true);
    setError('');
    try {
      const result = await listAITextSelfUpgradeProposals({ status, offset, limit: PAGE_SIZE });
      if (version === requestVersion.current) setPage(result);
    } catch (err) {
      if (version === requestVersion.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }

  useEffect(() => { void load(); return () => { requestVersion.current += 1; }; }, [refreshToken, status, offset]);

  async function openProposal(item: AITextSelfUpgradePromptProposal) {
    try {
      setSelected(await getAITextSelfUpgradeProposal(item.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  const latest = page?.latest_run;
  return <>
    <div className="aiTextUpgradeToolbar">
      <label><span>修订状态</span><select value={status} onChange={(event) => { setStatus(event.target.value); setOffset(0); }}>
        <option value="all">全部</option>
        <option value="activated">已自动生效</option>
        <option value="approved">自动生效中</option>
        <option value="stale">Prompt 已变化</option>
        <option value="failed">生效失败</option>
        <option value="rejected">已拒绝（历史）</option>
        <option value="pending">待确认（历史）</option>
      </select></label>
      <span>每 48 小时归纳并自动锁定一次 · 下次归纳 {page?.schedule ? formatDate(page.schedule.next_at) : '—'}</span>
      <span className="aiTextUpgradeRun">{latest ? `上次归纳：处理 ${latest.cases_found} 条案例 · 自动修订 ${latest.proposals_created} 条` : '等待首次归纳'}</span>
      <button className="iconButton" type="button" title="刷新修订记录" onClick={() => void load()}><RefreshCcw size={16} /></button>
    </div>
    {error && <div className="notice error" role="alert">{error}</div>}
    {latest?.error && <div className="notice error" role="status">最近归纳失败：{latest.error}</div>}
    <div className="aiTextUpgradeColumns">
      <div className="aiTextUpgradeList" aria-busy={loading}>
        {page?.items.map((item) => (
          <button className={selected?.id === item.id ? 'aiTextUpgradeRow selected' : 'aiTextUpgradeRow'} type="button" key={item.id} onClick={() => void openProposal(item)}>
            <span className="aiTextUpgradeRowTitle"><strong>{item.title}</strong><span className={`aiTextUpgradeStatus ${item.status}`}>{proposalStatusLabel(item.status)}</span></span>
            <span className="aiTextUpgradeRowMeta"><span>{targetPromptLabel(item.target_prompt)} · {item.case_keys.length} 个案例</span><time>{formatDate(item.created_at)}</time></span>
            <span className="aiTextUpgradeSummary">{item.general_rule}</span>
          </button>
        ))}
        {!loading && !page?.items.length && <div className="aiTextUpgradeEmpty">当前没有符合筛选条件的修订记录。</div>}
        <div className="aiTextUpgradePagination">
          <button className="secondaryButton" type="button" disabled={offset === 0 || loading} onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}><ChevronLeft size={16} /> 上一页</button>
          <span>{page?.total || 0} 条修订</span>
          <button className="secondaryButton" type="button" disabled={!page || offset + PAGE_SIZE >= page.total || loading} onClick={() => setOffset((value) => value + PAGE_SIZE)}>下一页 <ChevronRight size={16} /></button>
        </div>
      </div>
      <aside className="aiTextUpgradeDetail">
        {!selected ? <div className="aiTextUpgradeEmpty">选择一条修订记录，查看修改了什么和来源案例。</div> : <>
          <header className="aiTextUpgradeDetailHeader"><div><span>#{selected.id} · {targetPromptLabel(selected.target_prompt)} · {proposalStatusLabel(selected.status)}{selected.activated_version ? ` · 版本 ${selected.activated_version}` : ''}</span><h2>{selected.title}</h2></div></header>
          <section className="aiTextUpgradeSection"><h3>通用规则</h3><p>{selected.general_rule}</p><h3>归纳理由</h3><p>{selected.rationale}</p></section>
          <section className="aiTextUpgradeSection">
            <h3>具体修改操作 · {proposalOperationLabel(selected.operation)}</h3>
            <div className="aiTextUpgradePatch">
              <strong>{selected.operation === 'insert_after' ? '定位锚点（保持不变）' : selected.operation === 'delete' ? '将被删除的原文' : '匹配并修改的原文'}</strong>
              <pre className={selected.operation === 'delete' ? 'is-del' : selected.operation === 'replace' ? 'is-anchor-replace' : ''}>{selected.anchor || '无'}</pre>
              {selected.operation === 'delete' ? <p className="aiTextUpgradePatchHint">确认后删除以上内容。</p> : <>
                <strong>{selected.operation === 'insert_after' ? '在锚点后新增' : '替换为'}</strong>
                <pre className="is-add">{selected.replacement || '无'}</pre>
              </>}
            </div>
          </section>
          <section className="aiTextUpgradeSection">
            <PromptDiffViewer
              key={selected.id}
              before={selected.before_prompt ?? selected.anchor ?? ''}
              after={selected.after_prompt ?? selected.replacement ?? ''}
            />
          </section>
          <section className="aiTextUpgradeSection"><h3>来源案例（{selected.case_summaries.length}）</h3>
            {selected.case_summaries.map((source) => {
              const href = source.source_item_id ? `https://www.odaily.news/zh-CN/newsflash/${encodeURIComponent(source.source_item_id)}` : null;
              return <article className="aiTextUpgradeProposalSource" key={source.case_key}>
                <div>
                  <strong>{source.title || source.case_key}</strong>
                  <span>案例 {source.case_key.slice(0, 12)} · {REVIEWER_LABELS[source.source_type]} · {VERDICT_LABELS[source.verdict] || source.verdict} · {formatDate(source.published_at)}</span>
                  {source.reviewer_summary && <p>{source.reviewer_summary}</p>}
                  {source.faust_rationale && <p>浮士德理由：{source.faust_rationale}</p>}
                  {source.faust_evidence?.map((evidence, index) => <blockquote key={`${evidence.location}-${index}`}>
                    <span>{EVIDENCE_LABELS[evidence.location] || evidence.location}</span><q>{evidence.quote}</q><p>{evidence.explanation}</p>
                  </blockquote>)}
                  <button className="aiTextUpgradeCaseLink" type="button" onClick={() => onOpenCase(source.case_key)}>查看浮士德案例</button>
                </div>
                {href && <a href={href} target="_blank" rel="noreferrer" title="打开来源快讯"><ExternalLink size={15} /></a>}
              </article>;
            })}
          </section>
          {selected.error && <div className="notice error" role="status">{selected.error}</div>}
          <div className="aiTextUpgradeDecisionMeaning">
            {selected.reviewed_by === 'system:faust_auto'
              ? (selected.status === 'activated'
                ? `浮士德于 ${formatDate(selected.reviewed_at || selected.created_at)} 自动锁定版本${selected.activated_version ? `（目标版本 ${selected.activated_version}）` : ''}；此页面仅用于查看修改了什么。`
                : `浮士德于 ${formatDate(selected.reviewed_at || selected.created_at)} 尝试自动锁定（当前状态：${proposalStatusLabel(selected.status)}）。`)
              : selected.reviewed_by
                ? `由 ${selected.reviewed_by} 于 ${formatDate(selected.reviewed_at || null)} 处理${selected.activated_version ? `（目标版本 ${selected.activated_version}）` : ''}。`
                : '本记录仅展示修订内容与来源案例，不提供人工接受或拒绝操作。'}
          </div>
        </>}
      </aside>
    </div>
  </>;
}

function PromptDiffViewer({ before, after }: { before: string; after: string }) {
  const [viewMode, setViewMode] = useState<'inline' | 'split'>('inline');
  const [showAll, setShowAll] = useState(false);
  const [expandedFolds, setExpandedFolds] = useState<Set<string>>(() => new Set());

  const diff = useMemo(() => computePromptDiff(before, after), [before, after]);
  const hasChanges = diff.addedLines > 0 || diff.deletedLines > 0 || diff.modifiedLines > 0;
  const blocks = useMemo(
    () => buildDisplayBlocks(diff.rows, { showAll, expandedFolds, contextLines: 3 }),
    [diff.rows, showAll, expandedFolds],
  );
  const hasFolded = useMemo(() => blocks.some((block) => block.kind === 'fold'), [blocks]);

  function expandFold(id: string) {
    setExpandedFolds((prev) => {
      const next = new Set(prev);
      next.add(id);
      return next;
    });
  }

  return (
    <div className="aiTextUpgradeDiffBox">
      <div className="aiTextUpgradeDiffHeader">
        <div className="aiTextUpgradeDiffTitle">
          <h3>修订对比</h3>
          <div className="aiTextUpgradeDiffStats" aria-label="修订统计">
            {hasChanges ? <>
              {diff.modifiedLines > 0 && <span className="diffStat mod">修改 {diff.modifiedLines} 行</span>}
              {diff.addedLines > 0 && <span className="diffStat add">新增 {diff.addedLines} 行</span>}
              {diff.deletedLines > 0 && <span className="diffStat del">删除 {diff.deletedLines} 行</span>}
              {diff.addedChars > 0 && <span className="diffStat add">+{diff.addedChars} 字</span>}
              {diff.deletedChars > 0 && <span className="diffStat del">-{diff.deletedChars} 字</span>}
            </> : <span className="diffStat neutral">内容无差异</span>}
          </div>
        </div>
        <div className="aiTextUpgradeDiffControls">
          {hasChanges && (hasFolded || showAll) && (
            <button
              className="diffToggleBtn"
              type="button"
              onClick={() => {
                if (showAll) {
                  setShowAll(false);
                  setExpandedFolds(new Set());
                } else {
                  setShowAll(true);
                }
              }}
            >
              {showAll ? '仅看变动' : '展开全文'}
            </button>
          )}
          <div className="diffModeGroup" role="tablist" aria-label="对比视图">
            <button
              className={viewMode === 'inline' ? 'selected' : ''}
              type="button"
              role="tab"
              aria-selected={viewMode === 'inline'}
              onClick={() => setViewMode('inline')}
            >
              修订模式
            </button>
            <button
              className={viewMode === 'split' ? 'selected' : ''}
              type="button"
              role="tab"
              aria-selected={viewMode === 'split'}
              onClick={() => setViewMode('split')}
            >
              左右对照
            </button>
          </div>
        </div>
      </div>

      {hasChanges && (
        <div className="aiTextUpgradeDiffLegend">
          <span><del className="diffDel">删除线</del> 表示删除</span>
          <span><ins className="diffAdd">绿色下划线</ins> 表示新增</span>
        </div>
      )}

      {!diff.rows.length ? (
        <div className="aiTextUpgradeDiffEmpty">无内容</div>
      ) : viewMode === 'inline' ? (
        <div className="aiTextUpgradeDiffSurface" role="region" aria-label="Word风格修订模式">
          {blocks.map((block) => {
            if (block.kind === 'fold') {
              return (
                <button
                  key={block.id}
                  className="diffFoldBar"
                  type="button"
                  onClick={() => expandFold(block.id)}
                >
                  ⋯ 展开 {block.count} 行未修改内容 ⋯
                </button>
              );
            }
            const { row } = block;
            return <InlineDiffLine key={block.index} row={row} />;
          })}
        </div>
      ) : (
        <div className="aiTextUpgradeDiffSplit" role="region" aria-label="左右对照修订">
          <div className="diffSplitHead">
            <span>修改前</span>
            <span>修改后</span>
          </div>
          {blocks.map((block) => {
            if (block.kind === 'fold') {
              return (
                <button
                  key={block.id}
                  className="diffFoldBar diffFoldBarSplit"
                  type="button"
                  onClick={() => expandFold(block.id)}
                >
                  ⋯ 展开 {block.count} 行未修改内容 ⋯
                </button>
              );
            }
            const { row } = block;
            return <SplitDiffLine key={block.index} row={row} />;
          })}
        </div>
      )}
    </div>
  );
}

function InlineDiffLine({ row }: { row: LineDiffRow }) {
  if (row.kind === 'equal') {
    return (
      <div className="diffLine equal">
        <span className="diffGutter">{row.newLine}</span>
        <span className="diffSign" aria-hidden="true"> </span>
        <span className="diffContent">{row.text || ' '}</span>
      </div>
    );
  }
  if (row.kind === 'add') {
    return (
      <div className="diffLine add">
        <span className="diffGutter">{row.newLine}</span>
        <span className="diffSign" aria-hidden="true">+</span>
        <span className="diffContent"><ins className="diffAdd">{row.text || ' '}</ins></span>
      </div>
    );
  }
  if (row.kind === 'del') {
    return (
      <div className="diffLine del">
        <span className="diffGutter">{row.oldLine}</span>
        <span className="diffSign" aria-hidden="true">−</span>
        <span className="diffContent"><del className="diffDel">{row.text || ' '}</del></span>
      </div>
    );
  }
  return (
    <div className="diffLine mod">
      <span className="diffGutter">{row.newLine}</span>
      <span className="diffSign" aria-hidden="true">~</span>
      <span className="diffContent">{renderSegments(row.inline)}</span>
    </div>
  );
}

function SplitDiffLine({ row }: { row: LineDiffRow }) {
  if (row.kind === 'equal') {
    return (
      <div className="diffSplitRow">
        <div className="diffSplitCell equal">
          <span className="diffGutter">{row.oldLine}</span>
          <span className="diffContent">{row.text || ' '}</span>
        </div>
        <div className="diffSplitCell equal">
          <span className="diffGutter">{row.newLine}</span>
          <span className="diffContent">{row.text || ' '}</span>
        </div>
      </div>
    );
  }
  if (row.kind === 'add') {
    return (
      <div className="diffSplitRow">
        <div className="diffSplitCell empty">
          <span className="diffGutter" />
          <span className="diffContent" />
        </div>
        <div className="diffSplitCell add">
          <span className="diffGutter">{row.newLine}</span>
          <span className="diffContent"><ins className="diffAdd">{row.text || ' '}</ins></span>
        </div>
      </div>
    );
  }
  if (row.kind === 'del') {
    return (
      <div className="diffSplitRow">
        <div className="diffSplitCell del">
          <span className="diffGutter">{row.oldLine}</span>
          <span className="diffContent"><del className="diffDel">{row.text || ' '}</del></span>
        </div>
        <div className="diffSplitCell empty">
          <span className="diffGutter" />
          <span className="diffContent" />
        </div>
      </div>
    );
  }
  return (
    <div className="diffSplitRow">
      <div className="diffSplitCell del">
        <span className="diffGutter">{row.oldLine}</span>
        <span className="diffContent">{renderSegments(row.oldInline)}</span>
      </div>
      <div className="diffSplitCell add">
        <span className="diffGutter">{row.newLine}</span>
        <span className="diffContent">{renderSegments(row.newInline)}</span>
      </div>
    </div>
  );
}

function renderSegments(segments: InlineDiffSegment[]) {
  if (!segments.length) return ' ';
  return segments.map((segment, index) => {
    if (segment.kind === 'add') {
      return <ins className="diffAdd" key={index}>{segment.text}</ins>;
    }
    if (segment.kind === 'del') {
      return <del className="diffDel" key={index}>{segment.text}</del>;
    }
    return <span key={index}>{segment.text}</span>;
  });
}

function targetPromptLabel(target: string): string {
  if (target.startsWith('writer1:')) return `编写者1 · ${target.slice('writer1:'.length)}`;
  return ({
    'auditor.text': '文本审查者',
    'fact_auditor.screening': '事实审查者 · 范围筛选',
    'fact_auditor.comparison': '事实审查者 · 原文比对',
    'fact_auditor.search': '事实审查者 · 外部搜索',
  } as Record<string, string>)[target] || target;
}

function proposalStatusLabel(status: string): string {
  return ({ pending: '待确认（历史）', approved: '自动生效中', activated: '已自动生效', rejected: '已拒绝（历史）', stale: '已过期', failed: '生效失败' } as Record<string, string>)[status] || status;
}

function proposalOperationLabel(operation: AITextSelfUpgradePromptProposal['operation']): string {
  return ({ insert_after: '在指定位置添加规则', replace: '替换指定内容', delete: '删除指定内容' })[operation];
}

function verdictLabel(item: AITextSelfUpgradeListItem): string {
  if (item.verdict === 'reviewer_correct_unattributed') {
    const path = effectiveAuthoringPath(item);
    if (path === 'manual_publication') return '审核者意见成立，人工稿，Writer1不适用';
    if (path === 'unknown_publication') return '审核者意见成立，来源未知，未归因 Writer1';
  }
  return VERDICT_LABELS[item.verdict || ''] || (item.verdict ? '已完成' : '判断完成');
}

function effectiveAuthoringPath(item: AITextSelfUpgradeListItem): string | undefined {
  const rejection = item.audit_result.manual_rejection;
  if (rejection?.authoring_path === 'unknown_publication'
      && rejection.writer1_snapshot === 'unavailable'
      && rejection.authoring_basis !== 'writer1_snapshot_unavailable'
      && rejection.authoring_basis !== 'explicit_non_manual_metadata'
      && rejection.authoring_basis !== 'ambiguous_writer1_mapping') {
    return 'manual_publication';
  }
  return rejection?.authoring_path;
}

function isManualPublication(item: AITextSelfUpgradeItem): boolean {
  return effectiveAuthoringPath(item) === 'manual_publication';
}

function uniqueEvidence(evidence: AITextSelfUpgradeItem['evidence']) {
  const seen = new Set<string>();
  return evidence.filter((item) => {
    if (item.location !== 'writer_draft' && item.location !== 'published_text') return true;
    const quote = item.location === 'published_text' ? item.quote.replace(/[（(][A-Za-z][A-Za-z0-9 ._-]{0,40}[）)]\s*[。.]?\s*$/, '') : item.quote;
    const key = quote.normalize('NFKC').replace(/\s+/g, '').replace(/[。.!！?？]+$/, '').toLowerCase();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function TextBlock({ title, titleText, content }: { title: string; titleText: string | null; content: string | null }) {
  return <section className="aiTextUpgradeSection"><h3>{title}</h3>{titleText && <strong className="aiTextUpgradeTextTitle">{titleText}</strong>}<pre>{content || '无正文'}</pre></section>;
}

function analysisLabel(status: string): string {
  return ({ pending: '等待第三方审核', processing: '第三方审核中', failed: '第三方审核失败' } as Record<string, string>)[status] || status;
}

function confidenceLabel(value: string | null): string {
  return ({ high: '高', medium: '中', low: '低' } as Record<string, string>)[value || ''] || '未知';
}

function formatDate(value: string | null): string {
  if (!value) return '时间未知';
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return '时间未知';
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(date);
}

function safeExternalUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : null;
  } catch {
    return null;
  }
}
