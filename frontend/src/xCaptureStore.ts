import { createLocalClient, type LocalApiClient, type Session } from './localApiClient';

export type TelegramChannelName = { channel_key: string; write_name: string };

export async function listTelegramChannelNames(): Promise<TelegramChannelName[]> {
  const { data, error } = await localApi().from('telegram_channel_names').select('*').order('channel_key');
  if (error) throw error;
  return (data || []) as TelegramChannelName[];
}

export async function updateTelegramChannelName(channelKey: string, writeName: string): Promise<void> {
  const { error } = await localApi().from('telegram_channel_names').update({ write_name: writeName }).eq('channel_key', channelKey);
  if (error) throw error;
}

export type Settings = {
  global_interval_seconds: number;
  max_concurrency: number;
  jitter_seconds: number;
  updated_at: string | null;
};

export type NonMainstreamSettings = {
  global_interval_seconds: number;
  jitter_seconds: number;
  updated_at: string | null;
};

export type PublisherChannelKey = 'external_media' | 'x' | 'competitor' | 'jin10';

export type PublisherSettings = {
  enabled: boolean;
  timezone: string;
  window_start_local: string;
  window_end_local: string;
  updated_at: string | null;
};

export type PublisherChannel = {
  channel_key: PublisherChannelKey;
  display_name: string;
  enabled: boolean;
  updated_at: string | null;
};

export type PublisherRule = {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  examples: string[];
};

export type PublisherRuleProfileKey = 'regular' | 'ai_source';

export type PublisherRuleProfile = {
  key: PublisherRuleProfileKey;
  label: string;
  enabled: boolean;
  note: string;
  allow_rules: PublisherRule[];
  deny_rules: PublisherRule[];
};

export type PublisherRuleConfig = {
  version: number;
  regular: PublisherRuleProfile;
  ai_source: PublisherRuleProfile;
  updated_at: string | null;
  updated_by: string | null;
};

export type PublisherRuleConfigPayload = {
  config: PublisherRuleConfig;
  prompt_text: string;
};

export type BlockbeatsKeyStatus = 'unknown' | 'ok' | 'quota_exhausted' | 'request_failed' | 'missing_key';

export type BlockbeatsKeyConfig = {
  api_key: string;
  status: BlockbeatsKeyStatus;
  last_checked_at: string | null;
  last_success_at: string | null;
  last_quota_error_at: string | null;
  last_error: string | null;
  last_error_payload: Record<string, unknown> | null;
  updated_at: string | null;
  updated_by: string | null;
  auto_register_status: 'idle' | 'running' | 'succeeded' | 'failed';
  last_auto_register_at: string | null;
  last_auto_register_error: string | null;
  last_auto_register_error_payload: Record<string, unknown> | null;
};

export type PipelineTimingMetric = {
  count: number;
  mean_seconds: number | null;
  median_seconds: number | null;
};

export type PipelineTimingSummary = PipelineTimingMetric & {
  sample_count: number;
  completed_count: number;
  completion_rate: number;
};

export type PipelineTimingStage = PipelineTimingMetric & {
  stage_key: string;
  stage_name: string;
};

export type PipelineTimingFlow = PipelineTimingSummary & {
  flow_key: string;
  flow_name: string;
  by_stage: PipelineTimingStage[];
};

export type PipelineTimingStatus = {
  status: string;
  count: number;
};

export type PipelineTimingWindow = {
  hours: number;
  label: string;
  overall: PipelineTimingSummary;
  by_stage: PipelineTimingStage[];
  by_flow: PipelineTimingFlow[];
  status_breakdown: PipelineTimingStatus[];
};

export type PipelineTimingDashboard = {
  generated_at: string | null;
  windows: PipelineTimingWindow[];
  last_error?: string | null;
};

export type BusinessNewsGroup = {
  chat_id: string;
  chat_title: string;
  chat_username: string | null;
  customer_name: string;
  is_enabled: number | boolean;
  discovered_at: string;
  updated_at: string;
  last_message_at: string | null;
};

export type BusinessNewsItem = {
  id: number;
  chat_id: string;
  chat_title: string;
  customer_name: string;
  sender_id: string;
  sender_name: string;
  received_at: string;
  message_date: string | null;
  is_text: number;
  raw_text: string | null;
  classification: 'newsflash' | 'activity' | 'article' | 'long_content' | 'other' | 'uncertain' | 'publish_request' | 'follow_up' | null;
  classification_reason: string | null;
  writing_style: 'plain' | 'promotional' | null;
  writer4_title: string | null;
  writer4_content: string | null;
  writer2_title: string | null;
  writer2_content: string | null;
  source_url: string | null;
  status: string;
  status_reason: string | null;
  push_result: string | null;
  plugin_notice_result: string | null;
  reply_to_message_id?: number | null;
  reply_to_excerpt?: string | null;
  related_message_id?: number | null;
  document_name?: string | null;
  document_size?: number | null;
  forwarded_at?: string | null;
  forward_note?: string | null;
  article_ack_status?: string | null;
  article_ack_at?: string | null;
  article_ack_message_id?: number | null;
};

export type BusinessNewsDashboard = {
  items: BusinessNewsItem[];
  groups: BusinessNewsGroup[];
  total: number;
  page: number;
  page_size: number;
};

export type Jin10Settings = {
  enabled: boolean;
  interval_seconds: number;
  endpoint_url: string;
  channel: string | null;
  request_headers: Record<string, string>;
  last_polled_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  updated_at: string | null;
};

export type HotTopicCard = {
  id: string;
  title: string;
  brief: string;
  firstSeenAt: string;
  firstGeneratedAt: string;
  lastEvidenceAt: string | null;
  lastUpdatedAt: string;
  hotness: number;
  participants: { oneHour: number; sixHours: number; twentyFourHours: number; velocity: number };
};

export type HotTopicDashboard = {
  generatedAt: string;
  health: {
    deploymentStartedAt: string;
    accounts: { total: number; followed: number; unfollowed: number; blacklisted: number; errors: number };
    inboxPending: number;
    topics: Record<string, number>;
  };
  topics: HotTopicCard[];
  yesterdayHotDiscussion?: {
    localDate: string;
    topicId?: string | null;
    status: 'scheduled' | 'waiting' | 'processing' | 'no_candidate' | 'backstage_created' | 'push_failed' | 'format_failed' | string;
    title?: string | null;
    error?: string | null;
    candidateCount: number;
    excludedAnalysisCount: number;
    excludedNoActionCount: number;
    attemptedAt?: string | null;
    completedAt?: string | null;
  };
};

export type HotTopicDetail = {
  id: string;
  title: string;
  brief: string;
  firstGeneratedAt: string;
  lastUpdatedAt: string;
  hotness: number;
  participants: { oneHour: number; sixHours: number; twentyFourHours: number };
  autoNewsflashAssessment: {
    status: 'not_observed' | 'pending' | 'judging' | 'tracked' | 'not_tracked' | 'failed' | string;
    reason: string;
    firstEligibleAt: string | null;
    firstQueuedAt: string | null;
    lastAttemptAt: string | null;
    judgedAt: string | null;
    delaySeconds: number | null;
    queueDelaySeconds: number | null;
    attempts: number;
    nextAttemptAt: string | null;
  };
  speakers: Array<{ account: string; lastParticipationAt: string; sourceUrl: string | null }>;
};

export type AutoNewsflashPrompt = {
  id: number;
  key: string;
  version: number;
  createdAt: string;
  callCount: number;
  content?: string;
};

export type AutoNewsflashEventCycle = {
  id: string;
  status: string;
  startedAt: string;
  expiresAt: string;
  hardExpiresAt: string;
  lastMaterialProgressAt: string | null;
  endReason: string | null;
  remainingSeconds?: number | null;
  activeAccountCount?: number;
  materialProgressCount?: number;
};

export type AutoNewsflashEventCard = {
  id: string;
  title: string;
  trackingType: string;
  readerValue: string;
  status: string;
  createdAt: string;
  updatedAt: string;
  lastHotTopicAt: string | null;
  lastMaterialProgressAt: string | null;
  endReason: string | null;
  cycle: AutoNewsflashEventCycle | null;
};

export type AutoNewsflashDashboard = {
  generatedAt: string;
  enabled: boolean;
  summary: {
    eventsByStatus: Record<string, number>;
    activeAccounts: number;
    maxActiveAccounts: number;
    pendingUpdates: number;
    pendingOutbox: number;
  };
  prompts: AutoNewsflashPrompt[];
  events: AutoNewsflashEventCard[];
};

export type AutoNewsflashEventDetail = {
  event: {
    id: string;
    title: string;
    identityKey: string;
    trackingType: string;
    readerValue: string;
    status: string;
    confirmedFacts: string[];
    unconfirmedClaims: string[];
    rationale: string;
    officialResponseHypothesis: { entities?: string[]; why_likely?: string; next_information?: string };
    createdAt: string;
    updatedAt: string;
    endReason: string | null;
  };
  cycles: AutoNewsflashEventCycle[];
  topics: Array<{ topicId: string; linkedAt: string; updatedAt: string; snapshot: { title?: string; brief?: string } }>;
  accounts: Array<{
    handle: string;
    displayName: string;
    candidateName: string;
    verificationStatus: string;
    identitySummary?: string;
    identityEntity?: string;
    identityEvidence?: string[];
    identityError?: string;
    identityProfile?: {
      bio?: string;
      profile_url?: string;
      posts?: Array<{ tweet_id?: string; created_at?: string; url?: string; text?: string }>;
    };
    status: string;
    lastPolledAt: string | null;
    lastError: string | null;
  }>;
  updates: Array<{
    id: string;
    cycleId: string;
    tweetId: string;
    handle: string;
    status: string;
    classification: string | null;
    newsType: string | null;
    factSummary: string | null;
    difference: string | null;
    confirmedFacts: string[];
    unconfirmedClaims: string[];
    reason: string | null;
    classifiedAt: string | null;
    post: { url?: string; expanded_text?: string; text?: string };
  }>;
  outbox: Array<{
    id: string;
    updateId: string;
    tweetId: string;
    status: string;
    taskId: number | null;
    attempts: number;
    error: string | null;
    submittedAt: string | null;
    taskStatus: string | null;
    sourceUrl: string | null;
    title: string | null;
    content: string | null;
    contentStage: 'draft' | 'final' | null;
    publisherDecision: string | null;
    publisherReasonCode: string | null;
    publishedAt: string | null;
    updatedAt: string | null;
  }>;
  discoveries: Array<{
    id: string;
    cycleId: string;
    status: string;
    citations: string[];
    result: {
      accounts?: unknown[];
      identity_pending?: boolean;
      identity_verification?: {
        candidates?: Array<{
          handle: string;
          status: string;
          error?: string;
          identity?: { decision?: string; reason?: string; evidence?: string[] };
          profile?: {
            bio?: string;
            profile_url?: string;
            posts?: Array<{ created_at?: string; url?: string; text?: string }>;
          };
        }>;
      };
    };
    error: string | null;
    completedAt: string;
  }>;
  promptVersions: AutoNewsflashPrompt[];
};

export type AutoNewsflashDismissResult = {
  eventId: string;
  dismissed: boolean;
  alreadyDismissed: boolean;
  dismissedAt: string;
  cancelledOutbox: number;
  cancelledTasks: number;
};

export type XAgentDashboard = {
  accounts: {
    total: number;
    hotTopicEnabled: number;
    marketSentimentEnabled: number;
    projectPromotionEnabled: number;
    investmentLeadsEnabled: number;
    errors: number;
  };
  jobs: {
    pending: number;
    failed: number;
  };
  investmentLeads?: XAgentInvestmentLeadsStatus;
  topics?: unknown;
};

export type XAgentAccountModule = 'hot_topic' | 'market_sentiment' | 'project_promotion' | 'investment_leads';

export type XAgentAccountAuditModuleAction = 'disable' | 'enable' | 'keep';

export type XAgentAccountAuditEvidencePost = {
  tweetId: string;
  createdAt: string;
  activityType: string;
  authorText: string;
  quotedText?: string;
  url: string;
};

export type XAgentAccountAudit = {
  status: string;
  recommendation: 'disable_modules' | 'switch_modules' | 'keep' | 'insufficient_data' | 'failed';
  styleLabel: string;
  reason: string;
  moduleRecommendations: Record<XAgentAccountModule, XAgentAccountAuditModuleAction>;
  evidencePosts: XAgentAccountAuditEvidencePost[];
  sampleCount: number;
  snapshotContentCount: number;
  snapshotHotTopicCount: number;
  snapshotLeadCount: number;
  promptVersion: string;
  actualModel: string;
  fallbackReason: string | null;
  lastError: string | null;
  humanDecision: 'pending' | 'applied' | 'dismissed';
  humanDecidedAt: string | null;
  humanDecidedBy: string;
  auditedAt: string | null;
};

export type XAgentAccountAuditRun = {
  runId: string;
  triggerKind: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed';
  force: boolean;
  candidateCount: number;
  processedCount: number;
  succeededCount: number;
  failedCount: number;
  disableCount: number;
  switchCount: number;
  keepCount: number;
  insufficientCount: number;
  requestedBy: string;
  error: string | null;
  startedAt: string | null;
  completedAt: string | null;
  updatedAt: string | null;
};

export type XAgentAccountAuditSummary = {
  minContentCount: number;
  eligibleCount: number;
  auditedCount: number;
  actionableCount: number;
  disableCount: number;
  switchCount: number;
  keepCount: number;
  insufficientCount: number;
  dismissedCount: number;
  latestRun: XAgentAccountAuditRun | null;
  nextScheduledAt: string | null;
};

export type XAgentReviewScope = 'bottom_decile' | 'low_efficiency_pool';
export type XAgentAuditFilter =
  | 'all'
  | 'actionable'
  | 'disable_modules'
  | 'switch_modules'
  | 'keep'
  | 'insufficient_data'
  | 'dismissed'
  | 'unaudited';

export type XAgentAccount = {
  screenName: string;
  displayName: string | null;
  profileUrl: string | null;
  hotTopicEnabled: boolean;
  marketSentimentEnabled: boolean;
  projectPromotionEnabled: boolean;
  investmentLeadsEnabled: boolean;
  cumulativeContentCount: number;
  cumulativeHotTopicCount: number;
  investmentLeadCount: number;
  lastPolledAt: string | null;
  lastSuccessAt: string | null;
  lastAnalyzedAt: string | null;
  lastError: string | null;
  lastAnalysisError: string | null;
  consecutiveNotFoundCount: number;
  suspectedInvalid: boolean;
  audit: XAgentAccountAudit | null;
};

export type XAgentPage<T> = {
  items: T[];
  total: number;
};

export type XAgentAccountPage = XAgentPage<XAgentAccount> & {
  hotTopicRatioReviewCohortCount?: number;
  auditSummary?: XAgentAccountAuditSummary;
};

export type XAgentSubscriptionPatch = Partial<Pick<XAgentAccount,
  'hotTopicEnabled' | 'marketSentimentEnabled' | 'projectPromotionEnabled' | 'investmentLeadsEnabled'
>>;

export type XAgentInvestmentLeadPlaybookStage = {
  stage: string;
  opportunity: string;
  direction: '做空' | '做多' | '反向套利' | '观察' | string;
  targets: string[];
  logic: string;
  current_status: '已发生' | '部分发生' | '重点验证' | '等待开市' | '尚未确认' | '等待机会' | string;
};

export type XAgentInvestmentLeadPlaybook = {
  mode: 'deep_playbook';
  trigger_type: 'anomaly_behavior' | 'major_catalyst' | string;
  event_title?: string;
  event_summary?: string;
  headline_call: string;
  primary_bet?: {
    target?: string;
    ticker?: string;
    market?: string;
    direction?: string;
    asymmetry_pitch?: string;
  };
  hidden_motive?: {
    most_lethal_hypothesis?: string;
    why_not_normal?: string;
  };
  counterparty_simulation?: {
    crowd_blindspot?: string;
    market_maker_reaction?: string;
    short_hunter_angle?: string;
  };
  staged_playbook: XAgentInvestmentLeadPlaybookStage[];
  assumption_boundary?: string;
  risk_and_invalidation?: {
    trade_nature?: string;
    confirming_signals?: string[];
    thesis_stop_loss?: string;
    time_stop_loss?: string;
  };
  research_citations?: Array<{ url: string; title: string }>;
  research_summary?: string;
};

export type XAgentInvestmentLeadPlaybookSummary = {
  mode: 'deep_playbook';
  trigger_type: 'anomaly_behavior' | 'major_catalyst' | string;
  event_title?: string;
  event_summary?: string;
  headline_call: string;
  primary_bet?: {
    target?: string;
    ticker?: string;
    direction?: string;
    asymmetry_pitch?: string;
  };
  hidden_motive?: { most_lethal_hypothesis?: string };
  counterparty_simulation?: { market_maker_reaction?: string };
  staged_playbook: Array<Pick<XAgentInvestmentLeadPlaybookStage, 'stage' | 'direction' | 'targets' | 'current_status'>>;
  risk_and_invalidation?: {
    trade_nature?: string;
    time_stop_loss?: string;
  };
  research_citation_count: number;
};

export type XAgentInvestmentLeadsStatus = {
  generatedAt: string;
  captureStartedAt: string;
  workerLastSeenAt: string | null;
  modelError: string | null;
  accounts: { total: number; investmentLeadsEnabled: number };
  tasks: {
    pendingScan: number;
    processingScan: number;
    pendingDerive: number;
    processingDerive: number;
    pendingPlaybook?: number;
    processingPlaybook?: number;
    pendingSupplement: number;
    processingSupplement: number;
    pendingIdentitySearch: number;
    processingIdentitySearch: number;
    failed: number;
    budgetPaused: number;
    identitySearchFailures: number;
    identitySearchUnresolved: number;
    incomplete: number;
    oldestPendingAt: string | null;
  };
  results: { active: number; unlocated: number; playbooks?: number; scannedNoCandidate: number };
  usage: {
    inputTokens: number;
    inputTokenBudget: number | null;
    scanCalls: number;
    deriveCalls: number;
    deriveCallBudget: number | null;
    playbookCalls?: number;
    supplementReads: number;
    supplementReadBudget: number | null;
    searchCalls: number;
    searchCallBudget: number | null;
    outputTokens: number;
  };
};

export type XAgentInvestmentLeadAsset = {
  name: string;
  ticker: string;
  market: string;
  direction: string;
  relation: string;
  driver_type?: 'operating' | 'theme';
  catalyst?: string;
  premise_type?: 'observed' | 'event_conditional';
  assessment?: {
    impact: 'high' | 'medium' | 'low' | 'unknown';
    confidence: 'high' | 'medium' | 'low' | 'unknown';
    expectation_change: string;
    market_acceptance: string;
    key_uncertainty: string;
    reconsider_if: string;
  };
};

export type XAgentInvestmentLeadClaim = { material_id: string; kind: 'post' | 'inference'; text: string };

export type XAgentInvestmentLead = {
  id: string;
  subject: string;
  driverLogic: string;
  assets: Array<Pick<XAgentInvestmentLeadAsset, 'name' | 'ticker' | 'direction' | 'driver_type'> & {
    assessment?: Pick<NonNullable<XAgentInvestmentLeadAsset['assessment']>, 'impact' | 'confidence'>;
  }>;
  replay?: { label?: string; sourcePostedAt?: string; importedAt?: string };
  playbook?: XAgentInvestmentLeadPlaybookSummary | null;
  playbookFeedback?: string;
  playbookFeedbackAt?: string | null;
  firstSeenAt: string;
  lastSubstantiveAt: string;
  revision: number;
  status: 'active' | 'unlocated';
  accounts: string;
};

type XAgentInvestmentLeadDetailBase = Omit<XAgentInvestmentLead, 'assets' | 'playbook'> & {
  conditions: string;
  assets: XAgentInvestmentLeadAsset[];
  playbook?: XAgentInvestmentLeadPlaybook | null;
  sourceClaims: XAgentInvestmentLeadClaim[];
};

export type XAgentInvestmentLeadSource = {
  materialId: string;
  account: string;
  author: string;
  authorName: string;
  url: string;
  text: string;
  postedAt: string | null;
  activityAt: string | null;
  activityTimeComplete: boolean;
  relation: string;
  role: string;
  relatedMaterials: Array<{ material_id: string; author_screen_name: string; role: string; relation: string; created_at_iso: string | null; url: string; text: string }>;
  supplementMaterials: Array<{ url: string; text: string }>;
};

export type XAgentInvestmentLeadRevision = {
  revision: number;
  subject: string;
  driverLogic: string;
  conditions: string;
  assets: XAgentInvestmentLeadAsset[];
  sourceClaims: XAgentInvestmentLeadClaim[];
  actualModel: string;
  createdAt: string;
};

export type XAgentInvestmentLeadDetail = XAgentInvestmentLeadDetailBase & {
  sources: XAgentInvestmentLeadSource[];
  revisions: XAgentInvestmentLeadRevision[];
  identitySearches: Array<{
    assetName: string;
    status: 'pending' | 'processing' | 'succeeded' | 'unresolved' | 'budget_paused' | 'ignored' | 'failed' | 'expired';
    identity: { name?: string; ticker?: string; market?: string; summary?: string };
    summaries: Array<{ url: string; text: string }>;
    citations: Array<{ url: string; title: string }>;
    error: string | null;
    updatedAt: string;
  }>;
};

export type XAgentMarketSentimentItem = {
  instrumentKey: string;
  instrumentName: string;
  ticker: string | null;
  scope: string;
  sentiment: string;
  score: number;
  mentionCount: number;
  latestAt: string | null;
  reason: string | null;
};

export type XAgentMarketSentimentSnapshot = {
  snapshotAt: string;
  sentiment: string;
  score: number;
  mentionCount: number;
  sourceCount: number;
};

export type XAgentMarketSentimentHistory = {
  instrumentKey: string;
  instrumentName: string;
  ticker: string | null;
  items: XAgentMarketSentimentSnapshot[];
};

export type XAgentDirectPromotion = {
  stance: '看多' | '建议关注' | '建议买入';
  logic: string;
};

export type XAgentOperationAdvice = {
  action: string;
  route: string;
  profitSource: string;
  claimedReturn: string;
  fees: string;
  constraints: string;
  risks: string;
  validUntil: string;
};

export type XAgentProjectPromotionItem = {
  identityKey: string;
  projectName: string;
  ticker: string | null;
  chainName: string | null;
  contractAddress: string | null;
  officialUrl: string | null;
  directPromotion: XAgentDirectPromotion | null;
  operationAdvice: XAgentOperationAdvice | null;
  legacyLogic: string | null;
  logic?: string | null;
  lastMentionedAt: string | null;
};

export type XAgentMarketSentimentDetailItem = {
  tweetId: string;
  account: string;
  sourceUrl: string | null;
  sourceText: string;
  postedAt: string | null;
  sentiment: string;
  reason: string | null;
};

export type XAgentProjectPromotionDetailItem = {
  id: string | number;
  account: string;
  sourceUrl: string | null;
  sourceText: string;
  legacyLogic: string | null;
  directPromotions?: XAgentDirectPromotion[];
  operationAdvices?: XAgentOperationAdvice[];
  logic?: string | null;
  lastMentionedAt: string | null;
};

export type AccountMonitorGroup = 'high' | 'low';

export type Account = {
  id: number;
  username: string;
  username_lower: string;
  display_name: string | null;
  write_name: string | null;
  profile_url: string | null;
  enabled: boolean;
  is_ai_source: boolean;
  monitor_group: AccountMonitorGroup;
  interval_seconds: number | null;
  seeded_at: string | null;
  last_polled_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
};

export type BinanceSquareSettings = {
  enabled: boolean;
  interval_seconds: number;
  worker_status: string;
  worker_last_seen_at: string | null;
  updated_at: string | null;
};

export type BinanceSquareAccount = {
  id: number;
  slug: string;
  slug_lower: string;
  profile_url: string;
  square_uid: string | null;
  display_name: string | null;
  write_name: string | null;
  enabled: boolean;
  seeded_at: string | null;
  last_polled_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
};

export type BinanceSquareAttempt = {
  id: number;
  slug_lower: string;
  status: string;
  candidate_count: number;
  seeded_count: number;
  new_count: number;
  saved_count: number;
  error: string | null;
  started_at: string;
  finished_at: string;
};

export type BinanceSquareDashboardPayload = {
  settings: BinanceSquareSettings;
  accounts: BinanceSquareAccount[];
  attempts: BinanceSquareAttempt[];
};

export type BinanceSquareAccountPatch = {
  display_name?: string | null;
  write_name?: string | null;
  enabled?: boolean;
};

export type Attempt = {
  id: number;
  username_lower: string;
  status: string;
  candidate_count: number;
  seeded_count: number;
  new_count: number;
  saved_count: number;
  error: string | null;
  started_at: string;
  finished_at: string;
};

export type NonMainstreamSource = {
  id: number;
  site_key: string;
  display_name: string;
  homepage_url: string;
  capture_method: 'html_request' | 'browser_render';
  pipeline_mode: 'write_flow' | 'alert_only';
  source_group: 'external_media' | 'ai_source' | 'mixed_source';
  discovery_mode: 'direct' | 'telegram_primary_direct_fallback';
  interval_seconds: number | null;
  enabled: boolean;
  seeded_at: string | null;
  last_polled_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  total_runs?: number;
  failed_runs?: number;
  consecutive_failures?: number;
  proxy_enabled?: boolean;
  proxy_recovered?: boolean | null;
  last_proxy_used?: string | null;
  last_proxy_at?: string | null;
};

export type ProxyPoolState = {
  singleton_key: string;
  source_url: string;
  total_count: number;
  healthy_count: number;
  refresh_interval_seconds: number;
  last_refreshed_at: string | null;
  last_refresh_error: string | null;
  updated_at: string;
};

export type WhaleWatchAddress = {
  id: number;
  address: string;
  address_lower: string;
  label: string;
  enabled: boolean;
  created_at: string;
  updated_at: string;
};

export type WhaleWatchChainState = {
  address_id: number;
  chain_key: string;
  seeded_at: string | null;
  last_polled_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  last_seen_block: number | null;
};

export type WhaleWatchActivity = {
  id: number;
  address_id: number;
  chain_key: string;
  tx_hash: string;
  activity_type: 'transfer' | 'swap';
  direction: 'in' | 'out' | null;
  summary: string;
  telegram_text: string;
  tx_url: string;
  created_at: string;
};

export type WhaleWatchDashboardPayload = {
  addresses: WhaleWatchAddress[];
  states: WhaleWatchChainState[];
  activities: WhaleWatchActivity[];
};

export type TaskItem = {
  id: number;
  source: string;
  source_item_id: string;
  source_url: string | null;
  title: string | null;
  content: string;
  status: string;
  created_at: string;
  metadata: Record<string, unknown> | null;
  pipeline: TaskPipelineSummary | null;
};

export type TaskPipelineSummary = {
  task_id: number;
  news_type: string | null;
  final_title: string | null;
  final_content: string | null;
  judge_output: Record<string, unknown>;
  prompt_template_key: string | null;
  prompt_version_id: number | null;
  writer_feature_mode_enabled: boolean | null;
  writer_model: string | null;
  writer_output: Record<string, unknown>;
  search_result: Record<string, unknown>;
  judge_completed_at: string | null;
  search_completed_at: string | null;
  write_completed_at: string | null;
  format_completed_at: string | null;
  publisher_channel: string | null;
  publisher_model: string | null;
  publisher_decision: string | null;
  publisher_reason_code: string | null;
  publisher_output: Record<string, unknown>;
  publisher_decided_at: string | null;
  publish_completed_at: string | null;
  push_result: Record<string, unknown>;
  last_error: string | null;
};

export type TaskReviewRow = {
  task: Record<string, unknown>;
  pipeline: Record<string, unknown> | null;
  external_pipeline?: Record<string, unknown> | null;
};

export async function listTaskReview(limit = 100): Promise<{ items: TaskReviewRow[] }> {
  return consoleApiPost<{ items: TaskReviewRow[] }>('/console/task-review', { limit });
}

export type DuplicateTargetSnapshot = {
  target_type: string;
  target_id: string | null;
  candidate_id: number | null;
  title: string | null;
  source_url: string | null;
  similarity: number | null;
};

export type TaskFailureDiagnostics = {
  available: boolean;
  task: {
    id: number;
    source: string;
    source_item_id: string;
    title: string | null;
    status: string;
    created_at: string;
    updated_at: string;
    attempt_count: number;
    locked_by: string | null;
    locked_until: string | null;
  };
  diagnosis: {
    kind: 'failure' | 'processing' | 'none';
    stage: string;
    stage_label: string;
    code: string | null;
    category: string | null;
    category_label: string | null;
    reason: string | null;
    action_hint: string | null;
    raw_error: string | null;
    evidence: Record<string, string>;
    retryable: boolean | null;
  };
  queue: {
    id: number;
    job_type: string;
    source: string;
    source_item_id: string;
    status: string;
    attempt_count: number;
    last_error: string | null;
    next_attempt_at: string | null;
    created_at: string;
    updated_at: string;
  } | null;
  worker: {
    component: string;
    worker_id: string;
    status: string;
    last_seen_at: string;
    last_success_at: string | null;
    last_error: string | null;
    stale: boolean;
  } | null;
  handoff_summary: string;
};

export type PromptTemplate = {
  template_key: string;
  display_name: string;
  active_version_id: number | null;
  feature_mode_enabled: boolean;
  feature_mode_text: string;
  updated_at: string;
};

export type PromptVersion = {
  id: number;
  template_key: string;
  version_number: number;
  content: string;
  note: string | null;
  created_at: string;
  published_at: string | null;
};

export type KnownTitleSubjectsPayload = {
  names: string[];
};

export type SourceExclusionScope = 'x' | 'competitor' | 'crypto_source' | 'ai_source' | 'mixed_source' | 'jin10' | 'fact_auditor';
export type SourceExclusionMatchTarget = 'title' | 'all';

export type SourceExclusionRuleGroup = {
  id: number;
  rule_key: string;
  name: string;
  description: string;
  scopes: SourceExclusionScope[];
  terms: string[];
  match_target: SourceExclusionMatchTarget;
  enabled: boolean;
  created_at: string;
  updated_at: string;
};

export type SourceExclusionRuleGroupInput = {
  name: string;
  description: string;
  scopes: SourceExclusionScope[];
  terms: string[];
  match_target: SourceExclusionMatchTarget;
  enabled: boolean;
};

export type RuntimeRuleEntry = {
  key: string;
  title: string;
  kind: string;
  scopes: string[];
  summary: string;
  content: string;
  source_location: string;
  editable: boolean;
  editable_at?: string;
};

export type RuntimeRuleSection = {
  key: string;
  label: string;
  entries: RuntimeRuleEntry[];
};

export type RuntimeRulesPayload = {
  schema_version: number;
  sections: RuntimeRuleSection[];
};

export type ConsoleAdmin = {
  email: string;
  created_at: string;
  updated_at: string;
};

export type DuplicateSearchCandidate = {
  target_type: 'odaily_published' | 'inflight_candidate' | string;
  candidate_status?: 'active' | 'ready_review' | 'auto_published' | 'recent_processed';
  target_id: string;
  title: string;
  published_at: string | null;
  source_url: string | null;
  similarity: number;
};

export type DuplicateSearchResult = {
  kind: 'search';
  is_duplicate: boolean;
  reason: string;
  summary: string;
  top_candidates: DuplicateSearchCandidate[];
};

export type DashboardPayload = {
  settings: Settings;
  accounts: Account[];
  attempts: Attempt[];
};

export type NonMainstreamDashboardPayload = {
  settings: NonMainstreamSettings;
  sources: NonMainstreamSource[];
  proxyPool: ProxyPoolState | null;
};

export type AccountPatch = {
  display_name?: string | null;
  write_name?: string | null;
  interval_seconds?: number | null;
  enabled?: boolean;
  is_ai_source?: boolean;
  monitor_group?: AccountMonitorGroup;
};

export type NonMainstreamSourcePatch = {
  display_name?: string;
  enabled?: boolean;
  proxy_enabled?: boolean;
};

type AccountCreateInput = {
  username_or_url: string;
  display_name: string | null;
  write_name: string | null;
  interval_seconds: number | null;
  enabled: boolean;
  is_ai_source?: boolean;
  monitor_group: AccountMonitorGroup;
};

type WhaleWatchAddressCreateInput = {
  address: string;
  label: string;
  enabled: boolean;
};

export type WhaleWatchAddressPatch = {
  label?: string;
  enabled?: boolean;
};

type TaskRowWithPipeline = Omit<TaskItem, 'pipeline'> & {
  x_task_pipeline?: TaskPipelineSummary | TaskPipelineSummary[] | null;
};

const taskSelectFields = 'id,source,source_item_id,source_url,title,content,status,created_at,metadata';

const taskPipelineSelectFields = [
  'task_id',
  'news_type',
  'final_title',
  'final_content',
  'judge_output',
  'prompt_template_key',
  'prompt_version_id',
  'writer_feature_mode_enabled',
  'writer_model',
  'writer_output',
  'search_result',
  'judge_completed_at',
  'search_completed_at',
  'write_completed_at',
  'format_completed_at',
  'publisher_channel',
  'publisher_model',
  'publisher_decision',
  'publisher_reason_code',
  'publisher_output',
  'publisher_decided_at',
  'publish_completed_at',
  'push_result',
  'last_error',
].join(',');

export const processingTaskSources = [
  'x',
  'binance_square',
  'telegram_channel',
  'non_mainstream_media',
  'mainstream_media',
  'ai_source',
  'external_media_alert',
  'ai_source_alert',
  'blockbeats',
  'panews',
  'jinse',
  'jin10',
] as const;

const defaultSettings: Settings = {
  global_interval_seconds: 30,
  max_concurrency: 2,
  jitter_seconds: 5,
  updated_at: null,
};

const defaultNonMainstreamSettings: NonMainstreamSettings = {
  global_interval_seconds: 60,
  jitter_seconds: 5,
  updated_at: null,
};

const defaultPublisherSettings: PublisherSettings = {
  enabled: true,
  timezone: 'Asia/Shanghai',
  window_start_local: '00:01',
  window_end_local: '07:30',
  updated_at: null,
};

const defaultPublisherChannels: PublisherChannel[] = [
  { channel_key: 'external_media', display_name: 'Crypto信源', enabled: true, updated_at: null },
  { channel_key: 'x', display_name: 'X', enabled: false, updated_at: null },
  { channel_key: 'competitor', display_name: '竞品', enabled: false, updated_at: null },
  { channel_key: 'jin10', display_name: '金十', enabled: false, updated_at: null },
];

const defaultJin10Settings: Jin10Settings = {
  enabled: false,
  interval_seconds: 60,
  endpoint_url: 'https://www.jin10.com/flash_newest.js',
  channel: null,
  request_headers: {
    'x-app-id': 'bVBF4FyRTn5NJF5n',
    'x-version': '1.0.0',
    referer: 'https://www.jin10.com/',
    origin: 'https://www.jin10.com',
    'user-agent':
      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
  },
  last_polled_at: null,
  last_success_at: null,
  last_error: null,
  updated_at: null,
};

const usernamePattern = /^[A-Za-z0-9_]{1,15}$/;
const reservedPaths = new Set([
  'home',
  'explore',
  'i',
  'search',
  'messages',
  'notifications',
  'settings',
  'tos',
  'privacy',
  'compose',
]);

let client: LocalApiClient | null = null;

function localApi(): LocalApiClient {
  if (client) {
    return client;
  }
  client = createLocalClient();
  return client;
}

export async function getCurrentSession(): Promise<Session | null> {
  const { data, error } = await localApi().auth.getSession();
  raise(error);
  return data.session;
}

async function consoleApiPost<T>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  const session = await getCurrentSession();
  if (!session?.access_token) {
    throw new Error('登录状态已失效，请重新登录');
  }
  const baseUrl = String(
    import.meta.env.VITE_CONSOLE_API_BASE_URL || import.meta.env.VITE_EDITOR_PLUGIN_API_BASE_URL || 'https://api.odaily.uk',
  ).replace(/\/+$/, '');
  const response = await fetch(`${baseUrl}${path}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${session.access_token}`,
    },
    body: JSON.stringify(body),
  });
  const payload = (await response.json().catch(() => null)) as { ok?: boolean; data?: T; message?: string } | null;
  if (!response.ok || !payload?.ok) {
    throw new Error(payload?.message || `控制台服务请求失败：${response.status}`);
  }
  return payload.data as T;
}

export type AIReviewStatus = 'pending' | 'accepted' | 'rejected' | 'deferred';
export type AIReviewRecommendation = 'priority' | 'consider' | 'drop';

export type AIReviewEvidence = {
  source?: string;
  title?: string;
  url?: string;
  publishedAt?: string | null;
  text?: string;
  originSources?: AIReviewOriginSource[];
};

export type AIReviewOriginSource = {
  identity?: string;
  url: string;
  urls?: string[];
  sourceDomain?: string | null;
  sourceAccount?: string | null;
  tracked?: boolean | null;
  discoveryOutlet?: string;
};

export type AIReviewItem = {
  id: number;
  itemKey: string;
  type: 'event';
  category: string;
  status: AIReviewStatus;
  analysisStatus: 'queued' | 'completed' | 'failed';
  title: string;
  recommendation: AIReviewRecommendation;
  recommendationLabel: string;
  reason: string;
  evidence: AIReviewEvidence[];
  clues: { xAccounts?: string[]; domains?: string[] };
  analysisModel?: string | null;
  inputTokens: number;
  outputTokens: number;
  analysisError?: string | null;
  humanDecision?: string | null;
  feedbackNote?: string | null;
  sourceUpdatedAt?: string | null;
  createdAt: string;
  updatedAt: string;
};

export type AIReviewPage = {
  items: AIReviewItem[];
  total: number;
  offset: number;
  limit: number;
  usage: { event: { usedTokens: number; reservedTokens: number; calls: number } };
  weekly: {
    candidates: number;
    accepted: number;
    rejected: number;
    deferred: number;
    acceptanceRate: number;
    rejectionRate: number;
    inputTokens: number;
    outputTokens: number;
  };
};

export async function listAIReviewItems(filters: {
  status?: 'all' | AIReviewStatus;
  category?: string;
  offset?: number;
  limit?: number;
} = {}): Promise<AIReviewPage> {
  return consoleApiPost<AIReviewPage>('/console/ai-review', { action: 'list', ...filters });
}

export async function getAIReviewItem(itemKey: string): Promise<AIReviewItem> {
  const result = await consoleApiPost<{ item: AIReviewItem }>('/console/ai-review', { action: 'detail', item_key: itemKey });
  return result.item;
}

export async function decideAIReviewItem(
  itemKey: string,
  decision: 'accepted' | 'rejected' | 'deferred',
  note = '',
): Promise<AIReviewItem> {
  const result = await consoleApiPost<{ item: AIReviewItem }>('/console/ai-review', {
    action: 'decide', item_key: itemKey, decision, note,
  });
  return result.item;
}

export type EmergencyPublishResult = {
  title: string;
  content: string;
  dry_run: boolean;
  status_code: number | null;
  response_text: string | null;
};

export async function publishEmergencyBrief(title: string, content: string): Promise<EmergencyPublishResult> {
  return consoleApiPost<EmergencyPublishResult>('/console/emergency-publish', { title, content });
}

export type SystemInformationItem = {
  item_id: string;
  business_key: string;
  source: string;
  source_id: string | null;
  task_id: number | null;
  title: string;
  summary: string;
  source_url: string | null;
  stage: string;
  status: string;
  result: string;
  failure_category: string | null;
  admission: string;
  source_name: string;
  source_updated_at_ms: number | null;
  duplicate_target: { title?: string; target_title?: string; source_url?: string; target_id?: string; [key: string]: unknown } | null;
  created_at_ms: number | null;
  updated_at_ms: number | null;
  observed_at_ms: number;
  evidence_ref: string | null;
  legacy_history: number;
};

export type SystemInformationPage = {
  items: SystemInformationItem[];
  total: number;
  limit: number;
  next_cursor: { time: number | null; id: string } | null;
  index: { generated_at_ms: number | null; lag: number | null };
};

export type SystemInformationEvidence = {
  task?: Record<string, unknown>;
  pipeline?: Record<string, unknown>;
  history_note?: string;
  recorded_scope?: string;
  [key: string]: unknown;
};

export type SystemInformationDetail = SystemInformationItem & {
  evidence: SystemInformationEvidence | null;
  timeline: Array<{
    event_id: string;
    event_type: string;
    stage: string;
    status: string;
    result: string;
    happened_at_ms: number | null;
    observed_at_ms: number;
    summary: string;
    reason: string | null;
    error_code: string | null;
    evidence: SystemInformationEvidence | null;
    details: Record<string, unknown>;
  }>;
};

export type SystemInformationRegistry = {
  sources: Array<{ business_key: string; source: string; items: number }>;
  unmapped_sources: string[];
  projection: { watermark: number; lag: number; last_success_ms: number | null; last_error: string | null };
  adapters: Array<{ name: string; status: string; audit_tables?: number; audit_skipped?: number; audit_watermark?: number }>;
  registry: Array<{
    key: string;
    label: string;
    kind: string;
    sources: string[];
    entry: string;
    scenarios: Array<{ key: string; label: string; steps: string[]; choices?: Array<{ label: string; next: number }> }>;
  }>;
};

export async function listSystemInformation(filters: {
  view?: 'news' | 'diagnostic';
  business?: string;
  source?: string;
  stage?: string;
  status?: string;
  result?: string;
  failure_category?: string;
  since?: string;
  until?: string;
  sort?: 'created' | 'activity';
  cursor?: { time: number | null; id: string } | null;
  limit?: number;
} = {}): Promise<SystemInformationPage> {
  return consoleApiPost<SystemInformationPage>('/console/system-information', { action: 'list', ...filters });
}

export async function resetSystemInformationHistory() {
  return consoleApiPost<{ reset: { items_removed: number; pending_events_skipped: number } }>(
    '/console/system-information', { action: 'reset_history' },
  );
}

export async function getSystemInformationDetail(itemId: string): Promise<SystemInformationDetail> {
  const result = await consoleApiPost<{ item: SystemInformationDetail }>('/console/system-information', {
    action: 'detail', item_id: itemId,
  });
  return result.item;
}

export async function getSystemInformationRegistry(): Promise<SystemInformationRegistry> {
  return consoleApiPost<SystemInformationRegistry>('/console/system-information', { action: 'registry' });
}

export type SystemHealthSnapshot = {
  generated_at_ms: number;
  storage: {
    filesystem_total_bytes: number;
    filesystem_free_bytes: number;
    required_free_bytes: number;
    space_ok: boolean;
    database_bytes: number;
    evidence_bytes: number;
    estimated_growth_bytes_per_day: number | null;
    estimated_growth_next_30d_bytes: number | null;
    samples: number;
    sampled_at_ms: number;
  };
  coverage: {
    projection: { watermark: number; lag: number; last_success_ms: number | null; last_error: string | null };
    adapters: Array<{ name: string; status: string; audit_tables?: number; audit_skipped?: number; audit_watermark?: number }>;
    sources: Array<{ business_key: string; source: string; items: number }>;
    unmapped_sources?: string[];
    worker_read_error?: string;
    schedule_read_error?: string;
  };
  workers: Array<{ component: string; worker_id: string; status: string; last_seen_at: string; last_success_at: string | null; last_error: string | null; metadata?: string }>;
  review_worker: { enabled: boolean; last_seen_at: string | null; last_error: string | null };
  inspection_runs: Array<{ run_key: string; task_kind: string; status: string; started_at: string; completed_at: string | null; items_created: number; error: string | null }>;
  scheduled_tasks: Array<{
    task_id: string; name: string; kinds: string[]; config: string | null;
    schedules: Array<{ kind: string; job_id: string; description: string; trigger: string }>;
  }>;
  recent_briefs: SystemInformationItem[];
  external_error_daily?: Array<{ error_date: string; source: string; stage: string; category: string; occurrences: number }>;
};

export async function getSystemHealth() {
  return consoleApiPost<SystemHealthSnapshot>('/console/system-information', { action: 'health' });
}

export type SystemReviewItem = {
  item_key: string;
  task_kind: string;
  category: string;
  status: 'pending' | 'accepted' | 'rejected' | 'deferred';
  analysis_status: 'queued' | 'completed' | 'failed' | 'budget_paused' | 'evidence_insufficient';
  title: string;
  summary: string;
  severity: string;
  scope: Record<string, unknown>;
  expected: string;
  actual: string;
  evidence: unknown[];
  counter_evidence: unknown[];
  certainty: string;
  suggestion: string;
  validation: string;
  first_seen_at: string;
  last_seen_at: string;
  recovered_at: string | null;
  affected_count: number;
  analysis_attempts: number;
  input_tokens: number;
  output_tokens: number;
  analysis_error: string | null;
  decision_by: string | null;
  decision_note: string | null;
  decisions?: Array<{ decision: string; actor: string; note: string; decided_at: string }>;
  analysis_history?: Array<{
    attempt_no: number;
    started_at: string;
    finished_at: string | null;
    status: string;
    request_id: string | null;
    input_tokens: number;
    error: string | null;
    raw_response: string | null;
  }>;
};

export type SystemReviewPage = {
  items: SystemReviewItem[];
  total: number;
  offset: number;
  limit: number;
  usage: { calls: number; input_tokens: number; reserved_tokens: number };
  analyses_incomplete: string[];
};

export async function listSystemReviewItems(filters: { status?: string; task_kind?: string; offset?: number; limit?: number } = {}) {
  return consoleApiPost<SystemReviewPage>('/console/system-review', { action: 'list', ...filters });
}

export async function getSystemReviewItem(itemKey: string) {
  const result = await consoleApiPost<{ item: SystemReviewItem }>('/console/system-review', { action: 'detail', item_key: itemKey });
  return result.item;
}

export async function decideSystemReviewItem(itemKey: string, decision: 'accepted' | 'rejected' | 'deferred', note: string) {
  const result = await consoleApiPost<{ item: SystemReviewItem }>('/console/system-review', { action: 'decide', item_key: itemKey, decision, note });
  return result.item;
}

export type AITextSelfUpgradeItem = {
  id: number;
  case_key: string;
  source_type: 'text_auditor' | 'fact_auditor';
  source_item_id: string;
  content_hash: string;
  fact_check_id: number | null;
  fact_policy_version: string | null;
  fact_model: string | null;
  fact_status: string | null;
  fact_reason: string;
  fact_summary: string;
  fact_result: {
    status?: string;
    summary?: string;
    reason?: string;
    questions?: Array<Record<string, unknown>>;
    stages?: Record<string, {
      status?: string;
      summary?: string;
      issues?: Array<Record<string, unknown>>;
      questions?: Array<Record<string, unknown>>;
      suggestions?: Array<Record<string, unknown>>;
      findings?: Array<Record<string, unknown>>;
      sources?: string[];
    }>;
  };
  fact_original_text: string;
  fact_original_url: string;
  fact_completed_at: string | null;
  audit_prompt_version: string | null;
  audit_model: string | null;
  audited_title: string | null;
  audited_content: string;
  audit_result: {
    summary?: string;
    issues?: Array<Record<string, unknown>>;
    manual_rejection?: {
      authoring_path?: 'manual_publication' | 'unknown_publication';
      authoring_basis?: string;
      writer1_snapshot?: string;
    };
  };
  published_at: string | null;
  source_url: string | null;
  source_title: string | null;
  source_content: string;
  task_id: number;
  writer_model: string | null;
  prompt_template_key: string | null;
  prompt_version_id: number | null;
  draft_title: string | null;
  draft_content: string | null;
  final_title: string | null;
  final_content: string | null;
  analysis_status: 'pending' | 'processing' | 'completed' | 'failed';
  analysis_model: string | null;
  analysis_prompt_version: string | null;
  verdict: 'writer1_error' | 'reviewer_correct_unattributed' | 'auditor_false_positive' | 'fact_auditor_error' | 'inconclusive' | null;
  confidence: 'low' | 'medium' | 'high' | null;
  rationale: string | null;
  evidence: Array<{ location: string; quote: string; explanation: string }>;
  analysis_error: string | null;
  attempt_count: number;
  human_decision: 'pending' | 'accepted' | 'rejected' | 'ignored';
  human_resolution: 'reviewer_correct' | 'writer_correct' | 'ignored' | null;
  decision_by: string | null;
  decision_note: string | null;
  decided_at: string | null;
  created_at: string;
  decisions?: Array<{ decision: string; actor: string; note: string; decided_at: string; legacy: number }>;
};

export type AITextSelfUpgradeListItem = Pick<AITextSelfUpgradeItem,
  'id' | 'case_key' | 'source_type' | 'audited_title' | 'published_at' | 'created_at' |
  'analysis_status' | 'verdict' | 'human_decision' | 'human_resolution' | 'audit_result'>;

export type AITextSelfUpgradePage = {
  items: AITextSelfUpgradeListItem[];
  total: number;
  offset: number;
  limit: number;
  confirmed_count: number;
  latest_run: {
    run_key: string;
    status: string;
    started_at: string;
    completed_at: string | null;
    cases_found: number;
    cases_completed: number;
    cases_failed: number;
    cases_unlinked: number;
    error: string | null;
  } | null;
};

export type AITextSelfUpgradePromptProposal = {
  id: number;
  proposal_key: string;
  run_key: string;
  target_prompt: string;
  title: string;
  general_rule: string;
  rationale: string;
  operation: 'insert_after' | 'replace' | 'delete';
  anchor?: string;
  replacement?: string;
  before_prompt?: string;
  after_prompt?: string;
  base_version?: string;
  case_keys: string[];
  case_summaries: Array<{
    case_key: string;
    source_item_id?: string;
    title: string;
    source_type: 'text_auditor' | 'fact_auditor';
    verdict: string;
    published_at: string | null;
    reviewer_summary?: string;
    faust_rationale?: string;
    faust_evidence?: Array<{ location: string; quote: string; explanation: string }>;
  }>;
  status: 'pending' | 'approved' | 'activated' | 'rejected' | 'stale' | 'failed';
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  activated_version?: string | null;
  error?: string | null;
  created_at: string;
};

export type AITextSelfUpgradeProposalPage = {
  items: AITextSelfUpgradePromptProposal[];
  total: number;
  offset: number;
  limit: number;
  schedule: { enabled_at: string; next_at: string };
  latest_run: {
    run_key: string;
    status: string;
    started_at: string;
    completed_at: string | null;
    cases_found: number;
    proposals_created: number;
    error: string | null;
  } | null;
};

export async function listAITextSelfUpgradeItems(filters: { scope?: 'manual_recent'; status?: string; offset?: number; limit?: number } = {}) {
  return consoleApiPost<AITextSelfUpgradePage>('/console/ai-text-self-upgrade', { action: 'list', ...filters });
}

export async function getAITextSelfUpgradeItem(caseKey: string) {
  const result = await consoleApiPost<{ item: AITextSelfUpgradeItem }>('/console/ai-text-self-upgrade', { action: 'detail', case_key: caseKey });
  return result.item;
}

export async function deleteAITextSelfUpgradeItem(caseKey: string) {
  return consoleApiPost<{ deleted: boolean }>('/console/ai-text-self-upgrade', {
    action: 'delete', case_key: caseKey,
  });
}

export async function listAITextSelfUpgradeProposals(filters: { status?: string; offset?: number; limit?: number } = {}) {
  return consoleApiPost<AITextSelfUpgradeProposalPage>('/console/ai-text-self-upgrade', { action: 'proposals', ...filters });
}

export async function getAITextSelfUpgradeProposal(proposalId: number) {
  const result = await consoleApiPost<{ proposal: AITextSelfUpgradePromptProposal }>('/console/ai-text-self-upgrade', {
    action: 'proposal_detail', proposal_id: proposalId,
  });
  return result.proposal;
}

export function onConsoleAuthStateChange(listener: (session: Session | null) => void): () => void {
  const {
    data: { subscription },
  } = localApi().auth.onAuthStateChange((_event, session) => {
    listener(session);
  });
  return () => subscription.unsubscribe();
}

export async function signInWithPassword(email: string, password: string): Promise<void> {
  const { error } = await localApi().auth.signInWithPassword({
    email: email.trim().toLowerCase(),
    password,
  });
  raise(error);
}

export async function signOut(): Promise<void> {
  const { error } = await localApi().auth.signOut();
  raise(error);
}

export async function getCurrentConsoleAdmin(): Promise<ConsoleAdmin | null> {
  const { data, error } = await localApi().from('console_admins').select('email,created_at,updated_at').limit(1).maybeSingle();
  raise(error);
  return (data ?? null) as ConsoleAdmin | null;
}

export async function searchNewsflashDuplicates(postText: string): Promise<DuplicateSearchResult> {
  return consoleApiPost<DuplicateSearchResult>('/plugin/news-gen/search', {
    source_type: 'x_post',
    platform: 'x',
    post_text: postText,
  });
}

function nowIso(): string {
  return new Date().toISOString();
}

function normalizeLocalTime(value: string | null | undefined, fallback: string): string {
  const text = (value ?? '').trim();
  if (!text) {
    return fallback;
  }
  return text.slice(0, 5);
}

function normalizePublisherSettings(row: PublisherSettings): PublisherSettings {
  return {
    ...row,
    timezone: row.timezone || defaultPublisherSettings.timezone,
    window_start_local: normalizeLocalTime(row.window_start_local, defaultPublisherSettings.window_start_local),
    window_end_local: normalizeLocalTime(row.window_end_local, defaultPublisherSettings.window_end_local),
  };
}

function assertData<T>(data: T | null, fallbackMessage: string): T {
  if (data === null) {
    throw new Error(fallbackMessage);
  }
  return data;
}

function raise(error: { message: string } | null): void {
  if (error) {
    throw new Error(error.message);
  }
}

function normalizeTaskRow(row: TaskRowWithPipeline): TaskItem {
  const relation = row.x_task_pipeline;
  const pipeline = Array.isArray(relation) ? relation[0] ?? null : relation ?? null;
  const { x_task_pipeline: _pipelineRelation, ...task } = row;
  return {
    ...task,
    pipeline,
  };
}

export function normalizeUsername(value: string): string {
  let raw = value.trim();
  if (!raw) {
    throw new Error('账号不能为空');
  }
  if (raw.startsWith('@')) {
    raw = raw.slice(1);
  }

  let username: string;
  if (!raw.includes('://') && !raw.includes('/')) {
    username = raw;
  } else {
    if (!raw.includes('://')) {
      raw = `https://${raw.replace(/^\/+/, '')}`;
    }
    const parsed = new URL(raw);
    const host = parsed.hostname.toLowerCase();
    if (!['x.com', 'www.x.com', 'twitter.com', 'www.twitter.com'].includes(host)) {
      throw new Error('只支持 x.com 或 twitter.com 用户主页');
    }
    const parts = parsed.pathname.split('/').filter(Boolean);
    if (parts.length !== 1) {
      throw new Error('请输入直接的 X 用户主页地址');
    }
    username = parts[0].replace(/^@/, '');
  }

  if (reservedPaths.has(username.toLowerCase()) || !usernamePattern.test(username)) {
    throw new Error(`无效的 X 用户名：${username}`);
  }
  return username;
}

export function normalizeBinanceSquareProfileUrl(value: string): { slug: string; profileUrl: string } {
  let raw = value.trim();
  if (!raw) throw new Error('币安广场主页链接不能为空');
  if (!raw.includes('://')) raw = `https://${raw.replace(/^\/+/, '')}`;
  const parsed = new URL(raw);
  if (!['binance.com', 'www.binance.com'].includes(parsed.hostname.toLowerCase())) {
    throw new Error('只支持 www.binance.com 的币安广场主页链接');
  }
  const parts = parsed.pathname.split('/').filter(Boolean);
  const squareIndex = parts.indexOf('square');
  if (squareIndex < 0 || parts.length !== squareIndex + 3 || parts[squareIndex + 1] !== 'profile') {
    throw new Error('请输入 /square/profile/{账号} 格式的币安广场主页');
  }
  const slug = parts[squareIndex + 2].trim();
  if (!slug) throw new Error('币安广场账号标识无效');
  return { slug, profileUrl: `https://www.binance.com/en/square/profile/${slug}` };
}

export async function loadBinanceSquareDashboard(): Promise<BinanceSquareDashboardPayload> {
  const [settingsResult, accountsResult, attemptsResult] = await Promise.all([
    localApi().from('binance_square_settings').select('*').eq('singleton_key', 'global').single(),
    localApi().from('binance_square_accounts').select('*').order('enabled', { ascending: false }).order('slug_lower'),
    localApi().from('binance_square_attempts').select('*').order('started_at', { ascending: false }).limit(30),
  ]);
  raise(settingsResult.error); raise(accountsResult.error); raise(attemptsResult.error);
  return {
    settings: assertData(settingsResult.data as BinanceSquareSettings | null, '币安广场配置尚未初始化'),
    accounts: (accountsResult.data ?? []) as unknown as BinanceSquareAccount[],
    attempts: (attemptsResult.data ?? []) as unknown as BinanceSquareAttempt[],
  };
}

export async function updateBinanceSquareEnabled(enabled: boolean): Promise<BinanceSquareSettings> {
  const { data, error } = await localApi().from('binance_square_settings')
    .update({ enabled, updated_at: nowIso() }).eq('singleton_key', 'global').select('*').single();
  raise(error);
  return assertData(data as BinanceSquareSettings | null, '保存币安广场总开关失败');
}

export async function createBinanceSquareAccount(profileUrlInput: string): Promise<BinanceSquareAccount> {
  const normalized = normalizeBinanceSquareProfileUrl(profileUrlInput);
  const { data, error } = await localApi().from('binance_square_accounts').upsert({
    slug: normalized.slug,
    slug_lower: normalized.slug.toLowerCase(),
    profile_url: normalized.profileUrl,
    enabled: true,
    updated_at: nowIso(),
  }, { onConflict: 'slug_lower' }).select('*').single();
  raise(error);
  return assertData(data as BinanceSquareAccount | null, '保存币安广场账号失败');
}

export async function updateBinanceSquareAccount(
  accountId: number,
  patch: BinanceSquareAccountPatch,
): Promise<BinanceSquareAccount> {
  const payload: Record<string, string | boolean | null> = { updated_at: nowIso() };
  if ('display_name' in patch) payload.display_name = patch.display_name?.trim() || null;
  if ('write_name' in patch) payload.write_name = patch.write_name?.trim() || null;
  if ('enabled' in patch && patch.enabled !== undefined) payload.enabled = patch.enabled;
  const { data, error } = await localApi().from('binance_square_accounts')
    .update(payload).eq('id', accountId).select('*').single();
  raise(error);
  return assertData(data as BinanceSquareAccount | null, '更新币安广场账号失败');
}

export async function deleteBinanceSquareAccount(accountId: number): Promise<void> {
  const { error } = await localApi().from('binance_square_accounts').delete().eq('id', accountId);
  raise(error);
}

export async function loadDashboard(): Promise<DashboardPayload> {
  const [settings, accounts, attempts] = await Promise.all([
    getSettings(),
    listAccounts(),
    listRecentAttempts(30),
  ]);
  return { settings, accounts, attempts };
}

export async function getProxyPoolState(): Promise<ProxyPoolState | null> {
  const { data, error } = await localApi()
    .from('proxy_pool_state')
    .select('*')
    .eq('singleton_key', 'global')
    .maybeSingle();
  if (error) {
    return null;
  }
  return (data as ProxyPoolState | null) ?? null;
}

export async function loadNonMainstreamDashboard(): Promise<NonMainstreamDashboardPayload> {
  const [settings, sources, proxyPool] = await Promise.all([
    getNonMainstreamSettings(),
    listNonMainstreamSources(),
    getProxyPoolState(),
  ]);
  return { settings, sources, proxyPool };
}

export async function loadWhaleWatchDashboard(): Promise<WhaleWatchDashboardPayload> {
  const [addresses, states, activities] = await Promise.all([
    listWhaleWatchAddresses(), listWhaleWatchChainStates(), listWhaleWatchActivities(30),
  ]);
  return { addresses, states, activities };
}

export async function getSettings(): Promise<Settings> {
  const { data, error } = await localApi()
    .from('x_capture_settings')
    .select('global_interval_seconds,max_concurrency,jitter_seconds,updated_at')
    .eq('singleton_key', 'global')
    .maybeSingle();
  raise(error);
  if (data) {
    return data as Settings;
  }

  const created = await localApi()
    .from('x_capture_settings')
    .upsert(
      {
        singleton_key: 'global',
        global_interval_seconds: defaultSettings.global_interval_seconds,
        max_concurrency: defaultSettings.max_concurrency,
        jitter_seconds: defaultSettings.jitter_seconds,
        updated_at: nowIso(),
      },
      { onConflict: 'singleton_key' },
    )
    .select('global_interval_seconds,max_concurrency,jitter_seconds,updated_at')
    .single();
  raise(created.error);
  return assertData(created.data as Settings | null, '无法初始化全局配置');
}

export async function updateSettings(payload: Omit<Settings, 'updated_at'>): Promise<Settings> {
  const { data, error } = await localApi()
    .from('x_capture_settings')
    .upsert(
      {
        singleton_key: 'global',
        global_interval_seconds: payload.global_interval_seconds,
        max_concurrency: payload.max_concurrency,
        jitter_seconds: payload.jitter_seconds,
        updated_at: nowIso(),
      },
      { onConflict: 'singleton_key' },
    )
    .select('global_interval_seconds,max_concurrency,jitter_seconds,updated_at')
    .single();
  raise(error);
  return assertData(data as Settings | null, '保存全局配置失败');
}

export async function getNonMainstreamSettings(): Promise<NonMainstreamSettings> {
  const { data, error } = await localApi()
    .from('non_mainstream_media_settings')
    .select('global_interval_seconds,jitter_seconds,updated_at')
    .eq('singleton_key', 'global')
    .maybeSingle();
  raise(error);
  if (data) {
    return data as NonMainstreamSettings;
  }

  const created = await localApi()
    .from('non_mainstream_media_settings')
    .upsert(
      {
        singleton_key: 'global',
        global_interval_seconds: defaultNonMainstreamSettings.global_interval_seconds,
        jitter_seconds: defaultNonMainstreamSettings.jitter_seconds,
        updated_at: nowIso(),
      },
      { onConflict: 'singleton_key' },
    )
    .select('global_interval_seconds,jitter_seconds,updated_at')
    .single();
  raise(created.error);
  return assertData(created.data as NonMainstreamSettings | null, '无法初始化非主流媒体全局配置');
}

export async function updateNonMainstreamSettings(
  payload: Omit<NonMainstreamSettings, 'updated_at'>,
): Promise<NonMainstreamSettings> {
  const { data, error } = await localApi()
    .from('non_mainstream_media_settings')
    .upsert(
      {
        singleton_key: 'global',
        global_interval_seconds: payload.global_interval_seconds,
        jitter_seconds: payload.jitter_seconds,
        updated_at: nowIso(),
      },
      { onConflict: 'singleton_key' },
    )
    .select('global_interval_seconds,jitter_seconds,updated_at')
    .single();
  raise(error);
  return assertData(data as NonMainstreamSettings | null, '保存非主流媒体全局配置失败');
}

export async function getPublisherSettings(): Promise<PublisherSettings> {
  const selectFields = 'enabled,timezone,window_start_local,window_end_local,updated_at';
  const { data, error } = await localApi()
    .from('publisher_settings')
    .select(selectFields)
    .eq('singleton_key', 'global')
    .maybeSingle();
  raise(error);
  if (data) {
    return normalizePublisherSettings(data as PublisherSettings);
  }

  const created = await localApi()
    .from('publisher_settings')
    .upsert(
      {
        singleton_key: 'global',
        enabled: defaultPublisherSettings.enabled,
        timezone: defaultPublisherSettings.timezone,
        window_start_local: defaultPublisherSettings.window_start_local,
        window_end_local: defaultPublisherSettings.window_end_local,
        updated_at: nowIso(),
      },
      { onConflict: 'singleton_key' },
    )
    .select(selectFields)
    .single();
  raise(created.error);
  return normalizePublisherSettings(assertData(created.data as PublisherSettings | null, '无法初始化发布者配置'));
}

async function seedPublisherChannels(): Promise<void> {
  const { error } = await localApi()
    .from('publisher_channels')
    .upsert(
      defaultPublisherChannels.map((item) => ({
        channel_key: item.channel_key,
        display_name: item.display_name,
        enabled: item.enabled,
        updated_at: nowIso(),
      })),
      { onConflict: 'channel_key' },
    );
  raise(error);
}

export async function listPublisherChannels(): Promise<PublisherChannel[]> {
  const selectFields = 'channel_key,display_name,enabled,updated_at';
  const { data, error } = await localApi()
    .from('publisher_channels')
    .select(selectFields)
    .order('channel_key', { ascending: true });
  raise(error);
  if ((data ?? []).length > 0) {
    return (data ?? []) as PublisherChannel[];
  }

  await seedPublisherChannels();
  const seeded = await localApi()
    .from('publisher_channels')
    .select(selectFields)
    .order('channel_key', { ascending: true });
  raise(seeded.error);
  return (seeded.data ?? []) as PublisherChannel[];
}

export async function updatePublisherSettings(
  payload: Pick<PublisherSettings, 'enabled' | 'window_start_local' | 'window_end_local'>,
): Promise<PublisherSettings> {
  const { data, error } = await localApi()
    .from('publisher_settings')
    .upsert(
      {
        singleton_key: 'global',
        enabled: payload.enabled,
        timezone: defaultPublisherSettings.timezone,
        window_start_local: payload.window_start_local,
        window_end_local: payload.window_end_local,
        updated_at: nowIso(),
      },
      { onConflict: 'singleton_key' },
    )
    .select('enabled,timezone,window_start_local,window_end_local,updated_at')
    .single();
  raise(error);
  return normalizePublisherSettings(assertData(data as PublisherSettings | null, '保存发布者配置失败'));
}

export async function updatePublisherChannel(channelKey: PublisherChannelKey, enabled: boolean): Promise<PublisherChannel> {
  const { data, error } = await localApi()
    .from('publisher_channels')
    .update({
      enabled,
      updated_at: nowIso(),
    })
    .eq('channel_key', channelKey)
    .select('channel_key,display_name,enabled,updated_at')
    .single();
  raise(error);
  return assertData(data as PublisherChannel | null, '保存发布渠道失败');
}

export async function getPublisherRuleConfig(): Promise<PublisherRuleConfigPayload> {
  return consoleApiPost<PublisherRuleConfigPayload>('/console/publisher-rules/get');
}

async function consoleApiGet<T>(path: string): Promise<T> {
  const session = await getCurrentSession();
  if (!session?.access_token) {
    throw new Error('登录状态已失效，请重新登录');
  }
  const baseUrl = String(
    import.meta.env.VITE_CONSOLE_API_BASE_URL || import.meta.env.VITE_EDITOR_PLUGIN_API_BASE_URL || 'https://api.odaily.uk',
  ).replace(/\/+$/, '');
  const response = await fetch(`${baseUrl}${path}`, {
    method: 'GET',
    headers: { Authorization: `Bearer ${session.access_token}` },
  });
  const payload = (await response.json().catch(() => null)) as { ok?: boolean; data?: T; message?: string } | null;
  if (!response.ok || !payload?.ok) {
    throw new Error(payload?.message || `控制台服务请求失败：${response.status}`);
  }
  return payload.data as T;
}

export async function getPipelineTimingDashboard(): Promise<PipelineTimingDashboard> {
  return consoleApiPost<PipelineTimingDashboard>('/console/pipeline-timing/get');
}

export async function getBusinessNewsDashboard(filters: {
  page?: number;
  page_size?: number;
  chat_id?: string;
  classification?: string;
  status?: string;
  query?: string;
  date_from?: string;
  date_to?: string;
} = {}): Promise<BusinessNewsDashboard> {
  return consoleApiPost<BusinessNewsDashboard>('/console/business-news/get', filters);
}

export async function saveBusinessNewsGroup(input: {
  chat_id: string;
  customer_name: string;
  enabled: boolean;
}): Promise<BusinessNewsGroup> {
  return consoleApiPost<BusinessNewsGroup>('/console/business-news/groups/save', input);
}

export async function getTaskFailureDiagnostics(taskId: number): Promise<TaskFailureDiagnostics> {
  return consoleApiGet<TaskFailureDiagnostics>(`/console/failure-diagnostics/get?id=${encodeURIComponent(taskId)}`);
}

export type GateMarketMode = 'backend' | 'live';

export type GateMarketSymbol = {
  symbol: string;
  display_name: string;
  threshold: string;
  price_precision: number;
  unit: string;
  enabled: boolean;
  initialized: boolean;
  last_price: string | null;
  last_quote_at: string | null;
  disarmed_levels: string | null;
  market_status: string | null;
  next_open_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
};

export type GateMarketTemplate = {
  template_key: string;
  label: string;
  title_template: string;
  body_template: string;
  updated_at: string | null;
};

export type GateMarketEvent = {
  id: number;
  mode: GateMarketMode;
  symbol: string;
  direction: 'up' | 'down';
  trigger_level: string;
  current_price: string;
  reference_kind: string | null;
  change_percent: string | null;
  status: string;
  title: string | null;
  content: string | null;
  error: string | null;
  observed_at: string;
  created_at: string;
};

export type GateMarketDashboard = {
  mode: GateMarketMode;
  poll_interval_seconds: number;
  database_path: string;
  symbols: GateMarketSymbol[];
  templates: GateMarketTemplate[];
  recent_events: GateMarketEvent[];
  generated_at: string;
};

export async function getGateMarketDashboard(): Promise<GateMarketDashboard> {
  return consoleApiGet<GateMarketDashboard>('/console/gate-market/get');
}

export type StockMarketPriceLock = {
  anchor_price: string;
  extreme_price: string;
  tier: 'backend' | 'live' | null;
  locked_until: string;
};

export type StockMarketContract = {
  symbol: string;
  market: 'us' | 'cn' | 'hk' | 'kr' | 'jp';
  price_precision: number;
  last_price: string | null;
  observed_at: string | null;
  change_1h: string | null;
  change_24h: string | null;
  asset_name?: string;
  resume_price?: string | null;
  resumed_at?: string | null;
  price_locks?: Partial<Record<'up' | 'down', StockMarketPriceLock>>;
  last_error: string | null;
};

export type StockMarketEvent = {
  members?: {
    symbol: string;
    asset_name: string;
    changes: Partial<Record<'1h' | '24h', string>>;
    current_price: string;
    observed_at: string;
  }[];
  headline?: {
    status: 'generated' | 'fallback';
    concepts: {
      label: string;
      members: { symbol: string; confidence: number }[];
    }[];
    unclassified_symbols: string[];
    fallback_reason?: string;
  } | null;
  id: number;
  symbol: string;
  market: StockMarketContract['market'];
  window: '1h' | '24h';
  tier: 'backend' | 'live';
  direction: 'up' | 'down';
  change_percent: string;
  current_price: string;
  title: string;
  content: string;
  status: string;
  error: string | null;
  observed_at: string;
  created_at: string;
};

export type StockMarketDashboard = {
  poll_interval_seconds: number;
  instrument_refresh_seconds: number;
  aggregation_seconds?: number;
  followup_seconds?: number;
  price_lock_seconds?: number;
  price_step_percent?: string;
  pending_groups?: {
    market: StockMarketContract['market'];
    direction: 'up' | 'down';
    due_at: string | null;
    next_at: string | null;
    assets: string[];
  }[];
  contract_count: number;
  contracts: StockMarketContract[];
  recent_events: StockMarketEvent[];
  last_cycle_at: string | null;
  last_cycle_status: string;
  last_cycle_error: string | null;
  last_discovery_at: string | null;
  last_discovery_error: string | null;
  generated_at: string;
};

export async function getStockMarketDashboard(): Promise<StockMarketDashboard> {
  return consoleApiGet<StockMarketDashboard>('/console/stock-market/get');
}

export type ScheduledJin10Event = {
  id: number;
  topic: string;
  scheduled_at: string;
  tracking_start_at: string;
  expected_stop_at: string | null;
  finished_at: string | null;
  stop_reason: string | null;
  allow_auto_publish: boolean;
  last_match_at: string | null;
  last_poll_at: string | null;
  last_poll_error: string | null;
  poll_interval_seconds: number | null;
};

export type ScheduledJin10Dashboard = {
  events: ScheduledJin10Event[];
  matches: {
    event_id: number;
    source_item_id: string;
    title: string;
    source_url: string | null;
    source_at: string;
    decision: string;
    reason: string | null;
    task_id: number | null;
    status: string | null;
    error: string | null;
  }[];
};

export async function getScheduledJin10Dashboard(): Promise<ScheduledJin10Dashboard> {
  return consoleApiPost<ScheduledJin10Dashboard>('/console/jin10-scheduled', { action: 'list' });
}

type ScheduledJin10Mutation =
  | { action: 'create'; topic: string; scheduled_at: string; allow_auto_publish: boolean }
  | { action: 'stop' | 'extend'; event_id: number };

export async function updateScheduledJin10(mutation: ScheduledJin10Mutation): Promise<void> {
  await consoleApiPost('/console/jin10-scheduled', mutation);
}

export type MacroNewsflashMetricState = {
  metric_id: string;
  last_reference_period: string;
  last_observed_at: string;
  source_name: string;
  source_url: string;
  actual: string | null;
  previous: string | null;
  expected: string | null;
  rate_action: string | null;
};

export type MacroNewsflashEvent = {
  event_key: string;
  metric_id: string;
  reference_period: string;
  actual: string;
  previous: string;
  expected: string;
  release_id: string | null;
  title: string;
  status: string;
  error: string | null;
  created_at: string;
  published_at: string | null;
};

export type MacroNewsflashRelease = {
  release_id: string;
  source_name: string;
  title: string;
  metric_ids: string[];
  scheduled_at: string;
  scheduled_at_eastern: string;
  scheduled_at_beijing: string;
  source_url: string;
  is_estimate: boolean;
};

export type MacroNewsflashDashboard = {
  available: boolean;
  database_path: string;
  metrics: MacroNewsflashMetricState[];
  events: MacroNewsflashEvent[];
  scheduled_releases: MacroNewsflashRelease[];
  schedule_refreshed_at: string | null;
  schedule_errors: Record<string, string>;
  source_checked_at: string | null;
  source_errors: Record<string, string>;
};

export async function getMacroNewsflashDashboard(): Promise<MacroNewsflashDashboard> {
  return consoleApiGet<MacroNewsflashDashboard>('/console/macro-newsflash/get');
}

export type MemeDashboardItem = {
  id: number;
  address: string;
  chain: 'bsc' | 'robinhood' | 'solana' | 'base' | 'eth';
  platform: string;
  name: string;
  symbol: string;
  market_cap: number | null;
  volume_24h: number | null;
  market_observed_at: string | null;
  market_verification?: {
    status: 'passed' | 'suspect' | 'unavailable';
    dexscreener_market_cap: number | null;
    checked_at: string;
    providers: Record<string, { status: string; market_cap: number | null; deviation?: number }>;
  } | null;
  trigger_kind: 'market_cap_milestone' | 'tg_burst' | 'manual_replay' | 'startup_seen' | string;
  trigger_level: number | null;
  mention_count: number | null;
  chat_count: number | null;
  sender_count: number | null;
  status: string;
  delivery_reconciliation_available?: boolean;
  reason: string;
  title: string;
  content: string;
  queued_at: string;
  updated_at: string;
  narrative_available: boolean;
  narrative_status: string | null;
  failure_stage: string | null;
  failure_code: string | null;
  primary_type: string | null;
  type_hypothesis: string | null;
  timing: {
    queued_at: string;
    processing_started_at: string | null;
    publishing_started_at: string | null;
    completed_at: string | null;
    queue_duration_ms: number | null;
    narrative_duration_ms: number | null;
    publishing_duration_ms: number | null;
    total_duration_ms: number | null;
  };
};

export type MemeDashboard = {
  available: boolean;
  generated_at: string;
  items: MemeDashboardItem[];
  last_error: string | null;
};

export async function getMemeDashboard(column: 'digest' | 'daily_hot' | 'kol_zero' = 'digest'): Promise<MemeDashboard> {
  return consoleApiGet<MemeDashboard>(`/console/meme/get?column=${column}`);
}

export type PredictHtmlDashboard = {
  available: boolean;
  message: string;
  scans: Array<{feed: string; scanned_at: string; status: string; returned_count: number | null; total_count: number | null; new_count: number; error: string | null}>;
  items: Array<{category_id: string; slug: string; title: string; created_at: string | null; first_seen_at: string; first_feed: string; status: string; reason: string | null; last_error: string | null; final_title: string | null; final_content: string | null; detail_json: {description?: string} | null}>;
};

export async function getPredictHtmlDashboard(): Promise<PredictHtmlDashboard> {
  return consoleApiGet<PredictHtmlDashboard>('/console/predict-html/get');
}

export type MemeNarrativeMaterial = Record<string, unknown>;

export type MemeNarrativeDetail = {
  available: boolean;
  job: MemeDashboardItem;
  narrative: {
    status?: string;
    failure_stage?: string | null;
    failure_code?: string | null;
    failure_message?: string | null;
    material_counts?: Record<string, number>;
    decision_code?: string | null;
    decision_reason?: string | null;
    grok_routine?: Record<string, unknown>;
    discovery?: Record<string, unknown>;
    telegram_contexts?: MemeNarrativeMaterial[];
    telegram_messages?: MemeNarrativeMaterial[];
    x_posts?: MemeNarrativeMaterial[];
    gmgn_x_posts?: MemeNarrativeMaterial[];
    gmgn_website_pages?: MemeNarrativeMaterial[];
    fomo_materials?: MemeNarrativeMaterial[];
    fast_evidence?: Record<string, unknown>;
    x_excluded_posts?: MemeNarrativeMaterial[];
    gmgn_supplement?: MemeNarrativeMaterial[];
    gmgn_diagnostic?: MemeNarrativeMaterial;
    grok_research?: {
      source_actions?: MemeNarrativeMaterial[];
      narrative_materials?: MemeNarrativeMaterial[];
      supplemental_information?: MemeNarrativeMaterial[];
      type_hypothesis?: string | null;
    };
    entity_supplements?: MemeNarrativeMaterial[];
    grok_diagnostics?: MemeNarrativeMaterial[];
    performance?: Record<string, unknown>;
    type_hypothesis?: string | null;
    primary_type?: string | null;
    source_materials?: MemeNarrativeMaterial[];
    angle_materials?: MemeNarrativeMaterial[];
    supplemental_information?: MemeNarrativeMaterial[];
    core_logic_material_ids?: string[];
    used_material_ids?: string[];
    discarded_material_ids?: string[];
    reader_text?: string | null;
    [key: string]: unknown;
  } | null;
};

export async function getMemeNarrativeDetail(jobId: number): Promise<MemeNarrativeDetail> {
  return consoleApiGet<MemeNarrativeDetail>(`/console/meme/detail?id=${encodeURIComponent(jobId)}`);
}

export async function reconcileMemeDelivery(jobId: number, resolution: 'confirmed_published' | 'confirmed_not_published'): Promise<{job_id: number; resolution: string; updated: boolean}> {
  return consoleApiPost('/console/meme/reconcile-delivery', { job_id: jobId, resolution });
}

export async function getRuntimeRules(): Promise<RuntimeRulesPayload> {
  return consoleApiGet<RuntimeRulesPayload>('/console/runtime-rules/get');
}

export async function getKnownTitleSubjects(): Promise<KnownTitleSubjectsPayload> {
  return consoleApiGet<KnownTitleSubjectsPayload>('/console/known-title-subjects/get');
}

export async function saveKnownTitleSubjects(names: string[]): Promise<KnownTitleSubjectsPayload> {
  return consoleApiPost<KnownTitleSubjectsPayload>('/console/known-title-subjects/save', { names });
}

export async function savePublisherRuleConfig(config: PublisherRuleConfig): Promise<PublisherRuleConfigPayload> {
  return consoleApiPost<PublisherRuleConfigPayload>('/console/publisher-rules/save', { config });
}

export async function getBlockbeatsKeyConfig(): Promise<BlockbeatsKeyConfig> {
  return consoleApiPost<BlockbeatsKeyConfig>('/console/blockbeats-key/get');
}

export async function getHotTopicDashboard(): Promise<HotTopicDashboard> {
  return consoleApiPost<HotTopicDashboard>('/console/hottopic/dashboard');
}

export async function getHotTopicDetail(topicId: string): Promise<HotTopicDetail | null> {
  return consoleApiPost<HotTopicDetail | null>('/console/hottopic/topic', { topic_id: topicId });
}

export async function getAutoNewsflashDashboard(): Promise<AutoNewsflashDashboard> {
  return consoleApiPost<AutoNewsflashDashboard>('/console/auto-newsflash/dashboard');
}

export async function getAutoNewsflashEvent(eventId: string): Promise<AutoNewsflashEventDetail | null> {
  return consoleApiPost<AutoNewsflashEventDetail | null>('/console/auto-newsflash/event', { event_id: eventId });
}

export async function getAutoNewsflashPrompts(): Promise<AutoNewsflashPrompt[]> {
  return consoleApiPost<AutoNewsflashPrompt[]>('/console/auto-newsflash/prompts');
}

export async function dismissAutoNewsflashEvent(eventId: string): Promise<AutoNewsflashDismissResult> {
  return consoleApiPost<AutoNewsflashDismissResult>('/console/auto-newsflash/dismiss', { event_id: eventId });
}

export async function getXAgentDashboard(): Promise<XAgentDashboard> {
  return consoleApiPost<XAgentDashboard>('/console/x-agent/dashboard');
}

export type HotspotSourceCandidate = {
  request_id: string;
  handle_lower: string;
  working_title: string;
  state: 'review' | 'retry';
  evidence_json: { handle: string; url: string; posted_at: string; reason: string };
  profile_json: {
    reason: string;
    posts?: { url: string; posted_at: string; text: string }[];
    sample_count?: number;
    oldest_at?: string;
    newest_at?: string;
  } | null;
};

export async function listHotspotSources() {
  return consoleApiPost<{ items: HotspotSourceCandidate[] }>('/console/x-agent/hotspot-sources');
}

export async function decideHotspotSource(item: HotspotSourceCandidate, action: 'approve' | 'reject' | 'retry') {
  return consoleApiPost<{ updated: boolean }>('/console/x-agent/hotspot-sources/decide', {
    request_id: item.request_id, handle: item.handle_lower, action,
  });
}

export async function listXAgentAccounts({
  query = '',
  module,
  enabled,
  availability = 'all',
  hotTopicRatioReview = false,
  reviewScope,
  auditFilter = 'all',
  offset = 0,
  limit = 50,
}: {
  query?: string;
  module?: XAgentAccountModule;
  enabled?: boolean;
  availability?: 'all' | 'suspected_invalid';
  hotTopicRatioReview?: boolean;
  reviewScope?: XAgentReviewScope;
  auditFilter?: XAgentAuditFilter;
  offset?: number;
  limit?: number;
} = {}): Promise<XAgentAccountPage> {
  return consoleApiPost<XAgentAccountPage>('/console/x-agent/accounts', {
    query,
    module,
    enabled,
    availability,
    hot_topic_ratio_review: hotTopicRatioReview,
    review_scope: reviewScope || '',
    audit_filter: auditFilter,
    offset,
    limit,
  });
}

export async function triggerXAgentAccountAudit(
  force = false,
): Promise<{ run: XAgentAccountAuditRun; alreadyActive: boolean; summary: XAgentAccountAuditSummary }> {
  return consoleApiPost<{ run: XAgentAccountAuditRun; alreadyActive: boolean; summary: XAgentAccountAuditSummary }>(
    '/console/x-agent/account-audits/run',
    { force },
  );
}

export async function decideXAgentAccountAudit(
  screenName: string,
  action: 'apply' | 'dismiss',
): Promise<{ item: XAgentAccount; summary: XAgentAccountAuditSummary }> {
  return consoleApiPost<{ item: XAgentAccount; summary: XAgentAccountAuditSummary }>(
    '/console/x-agent/account-audits/decide',
    { screen_name: screenName, action },
  );
}

export async function addXAgentAccount(screenName: string, displayName = ''): Promise<XAgentAccount> {
  return consoleApiPost<XAgentAccount>('/console/x-agent/account', {
    action: 'add',
    screen_name: screenName,
    display_name: displayName,
  });
}

export async function updateXAgentSubscriptions(
  screenNames: string[],
  patch: XAgentSubscriptionPatch,
): Promise<{ items: XAgentAccount[] }> {
  const payload: Record<string, boolean> = {};
  if (patch.hotTopicEnabled !== undefined) payload.hot_topic_enabled = patch.hotTopicEnabled;
  if (patch.marketSentimentEnabled !== undefined) payload.market_sentiment_enabled = patch.marketSentimentEnabled;
  if (patch.projectPromotionEnabled !== undefined) payload.project_promotion_enabled = patch.projectPromotionEnabled;
  if (patch.investmentLeadsEnabled !== undefined) payload.investment_leads_enabled = patch.investmentLeadsEnabled;
  return consoleApiPost<{ items: XAgentAccount[] }>('/console/x-agent/subscriptions', {
    screen_names: screenNames,
    patch: payload,
  });
}

export async function retryXAgentFailedJobs(
  module: 'market_sentiment' | 'project_promotion' | '' = '',
  limit = 100,
): Promise<{ requeued: number }> {
  return consoleApiPost<{ requeued: number }>('/console/x-agent/retry-failed', {
    module,
    limit: Math.min(100, Math.max(1, limit)),
  });
}

export async function listXAgentMarketSentiment({
  window,
  query = '',
  sentiment,
  offset = 0,
  limit = 50,
}: {
  window: string;
  query?: string;
  sentiment?: string;
  offset?: number;
  limit?: number;
}): Promise<XAgentPage<XAgentMarketSentimentItem>> {
  return consoleApiPost<XAgentPage<XAgentMarketSentimentItem>>('/console/x-agent/market-sentiment', {
    window,
    query,
    sentiment,
    offset,
    limit,
  });
}

export async function getXAgentMarketSentimentDetail({
  instrumentKey,
  window,
  offset = 0,
  limit = 50,
}: {
  instrumentKey: string;
  window: string;
  offset?: number;
  limit?: number;
}): Promise<XAgentPage<XAgentMarketSentimentDetailItem>> {
  return consoleApiPost<XAgentPage<XAgentMarketSentimentDetailItem>>('/console/x-agent/market-sentiment/detail', {
    instrument_key: instrumentKey,
    window,
    offset,
    limit,
  });
}

export async function getXAgentMarketSentimentHistory({
  instrumentKey,
  limit = 120,
}: {
  instrumentKey: string;
  limit?: number;
}): Promise<XAgentMarketSentimentHistory> {
  return consoleApiPost<XAgentMarketSentimentHistory>('/console/x-agent/market-sentiment/history', {
    instrument_key: instrumentKey,
    limit,
  });
}

export async function listXAgentProjectPromotion({
  window,
  query = '',
  offset = 0,
  limit = 50,
}: {
  window: string;
  query?: string;
  offset?: number;
  limit?: number;
}): Promise<XAgentPage<XAgentProjectPromotionItem>> {
  return consoleApiPost<XAgentPage<XAgentProjectPromotionItem>>('/console/x-agent/project-promotion', {
    window,
    query,
    offset,
    limit,
  });
}

export async function getXAgentProjectPromotionDetail({
  identityKey,
  window,
  offset = 0,
  limit = 50,
}: {
  identityKey: string;
  window: string;
  offset?: number;
  limit?: number;
}): Promise<XAgentPage<XAgentProjectPromotionDetailItem>> {
  return consoleApiPost<XAgentPage<XAgentProjectPromotionDetailItem>>('/console/x-agent/project-promotion/detail', {
    identity_key: identityKey,
    window,
    offset,
    limit,
  });
}

export async function getXAgentInvestmentLeadsStatus(): Promise<XAgentInvestmentLeadsStatus> {
  return consoleApiPost<XAgentInvestmentLeadsStatus>('/console/x-agent/investment-leads/status');
}

export async function listXAgentInvestmentLeads({
  window,
  query = '',
  account = '',
  unlocatedOnly = false,
  impact = '',
  mode = '',
  offset = 0,
  limit = 15,
}: {
  window: '24h' | '7d' | '30d';
  query?: string;
  account?: string;
  unlocatedOnly?: boolean;
  impact?: string;
  mode?: '' | 'all' | 'playbook' | 'standard';
  offset?: number;
  limit?: number;
}): Promise<XAgentPage<XAgentInvestmentLead>> {
  return consoleApiPost<XAgentPage<XAgentInvestmentLead>>('/console/x-agent/investment-leads', {
    window,
    query,
    account,
    unlocated_only: unlocatedOnly,
    impact,
    mode,
    offset,
    limit,
  });
}

export async function getXAgentInvestmentLeadDetail(leadId: string): Promise<XAgentInvestmentLeadDetail | null> {
  const result = await consoleApiPost<{ item: XAgentInvestmentLeadDetail | null }>(
    '/console/x-agent/investment-leads/detail', { lead_id: leadId },
  );
  return result.item;
}

export async function retryXAgentInvestmentLeadJobs(
  stage: 'scan' | 'derive' | 'playbook' | '' = '',
  limit = 100,
): Promise<{ requeued: number }> {
  return consoleApiPost<{ requeued: number }>('/console/x-agent/investment-leads/retry-failed', {
    stage,
    limit: Math.min(500, Math.max(1, limit)),
  });
}

export async function setXAgentInvestmentLeadPlaybookFeedback(
  leadId: string,
  feedback: '' | '没必要深度剧本',
): Promise<{ leadId: string; playbookFeedback: string; playbookFeedbackAt: string | null; updatedMaterials: number }> {
  return consoleApiPost<{ leadId: string; playbookFeedback: string; playbookFeedbackAt: string | null; updatedMaterials: number }>(
    '/console/x-agent/investment-leads/playbook-feedback',
    { lead_id: leadId, feedback },
  );
}

export async function saveBlockbeatsKey(apiKey: string): Promise<BlockbeatsKeyConfig> {
  return consoleApiPost<BlockbeatsKeyConfig>('/console/blockbeats-key/save', { api_key: apiKey });
}

export async function getPublisherRuleConfigSnapshot(): Promise<PublisherRuleConfigPayload | null> {
  const { data, error } = await localApi()
    .from('publisher_rule_config')
    .select('config_json,prompt_text')
    .eq('singleton_key', 'global')
    .maybeSingle();
  raise(error);
  if (!data || typeof data !== 'object') {
    return null;
  }
  const row = data as { config_json?: PublisherRuleConfig | null; prompt_text?: string | null };
  if (!row.config_json || typeof row.config_json !== 'object') {
    return null;
  }
  return {
    config: row.config_json,
    prompt_text: row.prompt_text || '',
  };
}

function normalizeJin10Settings(row: Jin10Settings): Jin10Settings {
  return {
    ...defaultJin10Settings,
    ...row,
    request_headers: row.request_headers && typeof row.request_headers === 'object' ? row.request_headers : defaultJin10Settings.request_headers,
  };
}

export async function getJin10Settings(): Promise<Jin10Settings> {
  const selectFields = [
    'enabled',
    'interval_seconds',
    'endpoint_url',
    'channel',
    'request_headers',
    'last_polled_at',
    'last_success_at',
    'last_error',
    'updated_at',
  ].join(',');
  const { data, error } = await localApi().from('jin10_settings').select(selectFields).eq('singleton_key', 'global').maybeSingle();
  raise(error);
  if (data) {
    return normalizeJin10Settings(data as unknown as Jin10Settings);
  }
  const created = await localApi()
    .from('jin10_settings')
    .upsert(
      {
        singleton_key: 'global',
        enabled: defaultJin10Settings.enabled,
        interval_seconds: defaultJin10Settings.interval_seconds,
        endpoint_url: defaultJin10Settings.endpoint_url,
        channel: defaultJin10Settings.channel,
        request_headers: defaultJin10Settings.request_headers,
        updated_at: nowIso(),
      },
      { onConflict: 'singleton_key' },
    )
    .select(selectFields)
    .single();
  raise(created.error);
  return normalizeJin10Settings(assertData(created.data as Jin10Settings | null, '无法初始化金十配置'));
}

export async function updateJin10Settings(
  patch: Pick<Jin10Settings, 'enabled' | 'interval_seconds' | 'endpoint_url' | 'channel' | 'request_headers'>,
): Promise<Jin10Settings> {
  const { data, error } = await localApi()
    .from('jin10_settings')
    .upsert(
      {
        singleton_key: 'global',
        enabled: patch.enabled,
        interval_seconds: patch.interval_seconds,
        endpoint_url: patch.endpoint_url,
        channel: patch.channel?.trim() || null,
        request_headers: patch.request_headers,
        updated_at: nowIso(),
      },
      { onConflict: 'singleton_key' },
    )
    .select(
      [
        'enabled',
        'interval_seconds',
        'endpoint_url',
        'channel',
        'request_headers',
        'last_polled_at',
        'last_success_at',
        'last_error',
        'updated_at',
      ].join(','),
    )
    .single();
  raise(error);
  return normalizeJin10Settings(assertData(data as Jin10Settings | null, '保存金十配置失败'));
}

export async function listAccounts(): Promise<Account[]> {
  const { data, error } = await localApi()
    .from('x_capture_accounts')
    .select(
      [
        'id',
        'username',
        'username_lower',
        'display_name',
        'write_name',
        'profile_url',
        'enabled',
        'is_ai_source',
        'monitor_group',
        'interval_seconds',
        'seeded_at',
        'last_polled_at',
        'last_success_at',
        'last_error',
      ].join(','),
    )
    .order('enabled', { ascending: false })
    .order('username_lower', { ascending: true });
  raise(error);
  return (data ?? []) as unknown as Account[];
}

export async function listNonMainstreamSources(): Promise<NonMainstreamSource[]> {
  const { data, error } = await localApi()
    .from('non_mainstream_media_sources')
    .select(
      [
        'id',
        'site_key',
        'display_name',
        'homepage_url',
        'capture_method',
        'pipeline_mode',
        'source_group',
        'discovery_mode',
        'interval_seconds',
        'enabled',
        'seeded_at',
        'last_polled_at',
        'last_success_at',
        'last_error',
        'total_runs',
        'failed_runs',
        'consecutive_failures',
        'proxy_enabled',
        'proxy_recovered',
        'last_proxy_used',
        'last_proxy_at',
      ].join(','),
    )
    .order('enabled', { ascending: false })
    .order('display_name', { ascending: true });
  raise(error);
  return (data ?? []) as unknown as NonMainstreamSource[];
}

export async function createAccount(input: AccountCreateInput): Promise<Account> {
  const username = normalizeUsername(input.username_or_url);
  const displayName = input.display_name?.trim() || null;
  const writeName = input.write_name?.trim() || null;
  const { data, error } = await localApi()
    .from('x_capture_accounts')
    .upsert(
      {
        username,
        username_lower: username.toLowerCase(),
        display_name: displayName,
        write_name: writeName,
        profile_url: `https://x.com/${username}`,
        enabled: input.enabled,
        is_ai_source: Boolean(input.is_ai_source),
        monitor_group: input.monitor_group,
        interval_seconds: input.interval_seconds,
        updated_at: nowIso(),
      },
      { onConflict: 'username_lower' },
    )
    .select('*')
    .single();
  raise(error);
  return assertData(data as Account | null, '保存账号失败');
}

export async function updateAccount(accountId: number, patch: AccountPatch): Promise<Account> {
  const payload: Record<string, string | number | boolean | null> = {
    updated_at: nowIso(),
  };
  if ('display_name' in patch) {
    payload.display_name = patch.display_name?.trim() || null;
  }
  if ('write_name' in patch) {
    payload.write_name = patch.write_name?.trim() || null;
  }
  if ('interval_seconds' in patch) {
    payload.interval_seconds = patch.interval_seconds ?? null;
  }
  if ('enabled' in patch && patch.enabled !== undefined) {
    payload.enabled = patch.enabled;
  }
  if ('is_ai_source' in patch && patch.is_ai_source !== undefined) {
    payload.is_ai_source = patch.is_ai_source;
  }
  if ('monitor_group' in patch && patch.monitor_group !== undefined) {
    payload.monitor_group = patch.monitor_group;
  }

  const { data, error } = await localApi().from('x_capture_accounts').update(payload).eq('id', accountId).select('*').single();
  raise(error);
  return assertData(data as Account | null, '更新账号失败');
}

export async function updateNonMainstreamSource(
  sourceId: number,
  patch: NonMainstreamSourcePatch,
): Promise<NonMainstreamSource> {
  const payload: Record<string, string | boolean | null> = {
    updated_at: nowIso(),
  };
  if ('display_name' in patch && patch.display_name !== undefined) {
    const displayName = patch.display_name.trim();
    if (!displayName) {
      throw new Error('站点标准名称不能为空');
    }
    payload.display_name = displayName;
  }
  if ('enabled' in patch && patch.enabled !== undefined) {
    payload.enabled = patch.enabled;
  }
  if ('proxy_enabled' in patch && patch.proxy_enabled !== undefined) {
    payload.proxy_enabled = patch.proxy_enabled;
    if (!patch.proxy_enabled) {
      payload.proxy_recovered = null;
    }
  }
  const { data, error } = await localApi()
    .from('non_mainstream_media_sources')
    .update(payload)
    .eq('id', sourceId)
    .select(
      [
        'id',
        'site_key',
        'display_name',
        'homepage_url',
        'capture_method',
        'pipeline_mode',
        'source_group',
        'discovery_mode',
        'interval_seconds',
        'enabled',
        'seeded_at',
        'last_polled_at',
        'last_success_at',
        'last_error',
        'total_runs',
        'failed_runs',
        'consecutive_failures',
        'proxy_enabled',
        'proxy_recovered',
        'last_proxy_used',
        'last_proxy_at',
      ].join(','),
    )
    .single();
  raise(error);
  return assertData(data as NonMainstreamSource | null, '更新非主流媒体站点失败');
}

export async function deleteAccount(accountId: number): Promise<void> {
  const { error } = await localApi().from('x_capture_accounts').delete().eq('id', accountId);
  raise(error);
}

export async function listWhaleWatchAddresses(): Promise<WhaleWatchAddress[]> {
  const { data, error } = await localApi()
    .from('whale_watch_addresses')
    .select('id,address,address_lower,label,enabled,created_at,updated_at')
    .order('enabled', { ascending: false })
    .order('label', { ascending: true });
  raise(error);
  return (data ?? []) as unknown as WhaleWatchAddress[];
}

export async function listWhaleWatchChainStates(): Promise<WhaleWatchChainState[]> {
  const { data, error } = await localApi()
    .from('whale_watch_chain_states')
    .select('address_id,chain_key,seeded_at,last_polled_at,last_success_at,last_error,last_seen_block')
    .order('chain_key', { ascending: true });
  raise(error);
  return (data ?? []) as unknown as WhaleWatchChainState[];
}

export async function listWhaleWatchActivities(limit: number): Promise<WhaleWatchActivity[]> {
  const { data, error } = await localApi()
    .from('whale_watch_activities')
    .select('id,address_id,chain_key,tx_hash,activity_type,direction,summary,telegram_text,tx_url,created_at')
    .order('created_at', { ascending: false })
    .limit(limit);
  raise(error);
  return (data ?? []) as unknown as WhaleWatchActivity[];
}

export async function createWhaleWatchAddress(input: WhaleWatchAddressCreateInput): Promise<WhaleWatchAddress> {
  const address = normalizeEvmAddress(input.address);
  const label = input.label.trim();
  if (!label) {
    throw new Error('自定义标签不能为空');
  }
  const { data, error } = await localApi()
    .from('whale_watch_addresses')
    .upsert(
      {
        address,
        address_lower: address.toLowerCase(),
        label,
        enabled: input.enabled,
        updated_at: nowIso(),
      },
      { onConflict: 'address_lower' },
    )
    .select('id,address,address_lower,label,enabled,created_at,updated_at')
    .single();
  raise(error);
  return assertData(data as WhaleWatchAddress | null, '保存巨鲸地址失败');
}

export async function updateWhaleWatchAddress(
  addressId: number,
  patch: WhaleWatchAddressPatch,
): Promise<WhaleWatchAddress> {
  const payload: Record<string, string | boolean> = {
    updated_at: nowIso(),
  };
  if ('label' in patch && patch.label !== undefined) {
    const label = patch.label.trim();
    if (!label) {
      throw new Error('自定义标签不能为空');
    }
    payload.label = label;
  }
  if ('enabled' in patch && patch.enabled !== undefined) {
    payload.enabled = patch.enabled;
  }
  const { data, error } = await localApi()
    .from('whale_watch_addresses')
    .update(payload)
    .eq('id', addressId)
    .select('id,address,address_lower,label,enabled,created_at,updated_at')
    .single();
  raise(error);
  return assertData(data as WhaleWatchAddress | null, '更新巨鲸地址失败');
}

export async function deleteWhaleWatchAddress(addressId: number): Promise<void> {
  const { error } = await localApi().from('whale_watch_addresses').delete().eq('id', addressId);
  raise(error);
}

export function normalizeEvmAddress(value: string): string {
  const address = value.trim();
  if (!/^0x[0-9a-fA-F]{40}$/.test(address)) {
    throw new Error('请输入合法的 EVM 地址');
  }
  return address;
}

async function listRecentAttempts(limit: number): Promise<Attempt[]> {
  const { data, error } = await localApi()
    .from('x_capture_attempts')
    .select(
      [
        'id',
        'username_lower',
        'status',
        'candidate_count',
        'seeded_count',
        'new_count',
        'saved_count',
        'error',
        'started_at',
        'finished_at',
      ].join(','),
    )
    .order('started_at', { ascending: false })
    .limit(limit);
  raise(error);
  return (data ?? []) as unknown as Attempt[];
}

export async function listRecentJin10Tasks(limit = 30): Promise<TaskItem[]> {
  return listRecentTasksBySources(['jin10'], limit);
}

export type ProcessingTaskPage = {
  tasks: TaskItem[];
  hasNextPage: boolean;
};

export async function listProcessingTaskPage(
  sources: readonly string[],
  page: number,
  pageSize: number,
): Promise<ProcessingTaskPage> {
  const normalizedPage = Math.max(0, Math.trunc(page));
  const normalizedPageSize = Math.min(Math.max(Math.trunc(pageSize), 1), 50);
  const targetSources = sources.length > 0 ? [...sources] : [...processingTaskSources];
  const { data, error } = await localApi()
    .from('tasks')
    .select(`${taskSelectFields},x_task_pipeline(${taskPipelineSelectFields})`)
    .in('source', targetSources)
    .order('created_at', { ascending: false })
    .order('id', { ascending: false })
    .range(normalizedPage * normalizedPageSize, (normalizedPage + 1) * normalizedPageSize);
  raise(error);
  const rows = ((data ?? []) as unknown as TaskRowWithPipeline[]).map(normalizeTaskRow);
  return {
    tasks: rows.slice(0, normalizedPageSize),
    hasNextPage: rows.length > normalizedPageSize,
  };
}

export async function listRecentTasksBySources(sources: readonly string[], limit = 80): Promise<TaskItem[]> {
  const normalizedLimit = Math.min(Math.max(Math.trunc(limit), 1), 80);
  const targetSources = sources.length > 0 ? [...sources] : [...processingTaskSources];
  const fetchSourceTasks = async (source: string) => {
    const { data, error } = await localApi()
      .from('tasks')
      .select(`${taskSelectFields},x_task_pipeline(${taskPipelineSelectFields})`)
      .eq('source', source)
      .order('created_at', { ascending: false })
      .limit(normalizedLimit);
    raise(error);
    return ((data ?? []) as unknown as TaskRowWithPipeline[]).map(normalizeTaskRow);
  };

  const groups = await Promise.all(targetSources.map(fetchSourceTasks));
  return groups
    .flat()
    .sort((left, right) => Date.parse(right.created_at) - Date.parse(left.created_at));
}

export async function listPromptTemplates(): Promise<PromptTemplate[]> {
  const { data, error } = await localApi()
    .from('prompt_templates')
    .select('template_key,display_name,active_version_id,feature_mode_enabled,feature_mode_text,updated_at')
    .order('template_key', { ascending: true });
  raise(error);
  return (data ?? []) as unknown as PromptTemplate[];
}

export async function listPromptVersions(templateKey: string): Promise<PromptVersion[]> {
  const { data, error } = await localApi()
    .from('prompt_template_versions')
    .select('id,template_key,version_number,content,note,created_at,published_at')
    .eq('template_key', templateKey)
    .is('deleted_at', null)
    .order('version_number', { ascending: false });
  raise(error);
  return (data ?? []) as unknown as PromptVersion[];
}

export async function createPromptVersion(
  templateKey: string,
  content: string,
  note: string | null,
): Promise<PromptVersion> {
  const { data: latestVersionRow, error: latestVersionError } = await localApi()
    .from('prompt_template_versions')
    .select('version_number')
    .eq('template_key', templateKey)
    .order('version_number', { ascending: false })
    .limit(1)
    .maybeSingle();
  raise(latestVersionError);
  const nextVersion = Number(latestVersionRow?.version_number ?? 0) + 1;
  const { data, error } = await localApi()
    .from('prompt_template_versions')
    .insert({
      template_key: templateKey,
      version_number: nextVersion,
      content,
      note,
    })
    .select('id,template_key,version_number,content,note,created_at,published_at')
    .single();
  raise(error);
  return assertData(data as PromptVersion | null, '创建 Prompt 版本失败');
}

export async function publishPromptVersion(templateKey: string, versionId: number): Promise<PromptTemplate> {
  const published = await localApi()
    .from('prompt_template_versions')
    .update({ published_at: nowIso() })
    .eq('id', versionId);
  raise(published.error);

  const { data, error } = await localApi()
    .from('prompt_templates')
    .update({
      active_version_id: versionId,
      updated_at: nowIso(),
    })
    .eq('template_key', templateKey)
    .select('template_key,display_name,active_version_id,feature_mode_enabled,feature_mode_text,updated_at')
    .single();
  raise(error);
  return assertData(data as PromptTemplate | null, '发布 Prompt 版本失败');
}

export async function updatePromptTemplateFeatureMode(
  templateKey: string,
  enabled: boolean,
  featureModeText: string,
): Promise<PromptTemplate> {
  const { data, error } = await localApi()
    .from('prompt_templates')
    .update({
      feature_mode_enabled: enabled,
      feature_mode_text: featureModeText,
      updated_at: nowIso(),
    })
    .eq('template_key', templateKey)
    .select('template_key,display_name,active_version_id,feature_mode_enabled,feature_mode_text,updated_at')
    .single();
  raise(error);
  return assertData(data as PromptTemplate | null, 'failed to update prompt feature mode');
}

export async function deletePromptVersion(templateKey: string, versionId: number): Promise<void> {
  const [templates, versions] = await Promise.all([listPromptTemplates(), listPromptVersions(templateKey)]);
  const template = templates.find((item) => item.template_key === templateKey);
  const targetVersion = versions.find((item) => item.id === versionId);
  if (!template || !targetVersion) {
    throw new Error('prompt version not found');
  }
  if (versions.length <= 1) {
    throw new Error('at least one prompt version must remain');
  }

  if (template.active_version_id === versionId) {
    const fallback = versions.find((item) => item.id !== versionId);
    if (!fallback) {
      throw new Error('cannot delete the active prompt version');
    }
    const { error: updateError } = await localApi()
      .from('prompt_templates')
      .update({
        active_version_id: fallback.id,
        updated_at: nowIso(),
      })
      .eq('template_key', templateKey);
    raise(updateError);
  }

  const { error } = await localApi()
    .from('prompt_template_versions')
    .update({
      deleted_at: nowIso(),
    })
    .eq('id', versionId);
  raise(error);
}

export function normalizeSourceExclusionTerm(value: string): string {
  return value.normalize('NFKC').trim().replace(/\s+/g, ' ').toLocaleLowerCase();
}

export function normalizeSourceExclusionTerms(values: string[]): string[] {
  return values
    .map((term) => term.trim())
    .filter(Boolean)
    .filter((term, index, all) => {
      const normalized = normalizeSourceExclusionTerm(term);
      return normalized && all.findIndex((item) => normalizeSourceExclusionTerm(item) === normalized) === index;
    });
}

function normalizeSourceExclusionMatchTarget(value: unknown): SourceExclusionMatchTarget {
  return value === 'all' ? 'all' : 'title';
}

export async function listSourceExclusionRuleGroups(): Promise<SourceExclusionRuleGroup[]> {
  const { data, error } = await localApi()
    .from('source_exclusion_rule_groups')
    .select('id,rule_key,name,description,scopes,terms,match_target,enabled,created_at,updated_at')
    .order('enabled', { ascending: false })
    .order('name', { ascending: true });
  raise(error);
  return ((data ?? []) as Array<Record<string, unknown>>).map((row) => ({
    ...(row as unknown as SourceExclusionRuleGroup),
    match_target: normalizeSourceExclusionMatchTarget(row.match_target),
  }));
}

export async function createSourceExclusionRuleGroup(
  input: SourceExclusionRuleGroupInput,
): Promise<SourceExclusionRuleGroup> {
  const payload = {
    rule_key: crypto.randomUUID(),
    name: input.name,
    description: input.description,
    scopes: [...input.scopes],
    terms: normalizeSourceExclusionTerms(input.terms),
    match_target: normalizeSourceExclusionMatchTarget(input.match_target),
    enabled: input.enabled,
    updated_at: nowIso(),
  };
  const { data, error } = await localApi()
    .from('source_exclusion_rule_groups')
    .insert(payload)
    .select('id,rule_key,name,description,scopes,terms,match_target,enabled,created_at,updated_at')
    .single();
  raise(error);
  const group = assertData(data as SourceExclusionRuleGroup | null, '创建排除规则组失败');
  return { ...group, match_target: normalizeSourceExclusionMatchTarget(group.match_target) };
}

export async function updateSourceExclusionRuleGroup(
  id: number,
  input: SourceExclusionRuleGroupInput,
): Promise<SourceExclusionRuleGroup> {
  const payload = {
    name: input.name.trim(),
    description: input.description.trim(),
    scopes: [...input.scopes],
    terms: normalizeSourceExclusionTerms(input.terms),
    match_target: normalizeSourceExclusionMatchTarget(input.match_target),
    enabled: input.enabled,
    updated_at: nowIso(),
  };
  const { data, error } = await localApi()
    .from('source_exclusion_rule_groups')
    .update(payload)
    .eq('id', id)
    .select('id,rule_key,name,description,scopes,terms,match_target,enabled,created_at,updated_at')
    .single();
  raise(error);
  const group = assertData(data as SourceExclusionRuleGroup | null, '更新排除规则组失败');
  return { ...group, match_target: normalizeSourceExclusionMatchTarget(group.match_target) };
}

export async function deleteSourceExclusionRuleGroup(id: number): Promise<void> {
  const { error } = await localApi().from('source_exclusion_rule_groups').delete().eq('id', id);
  raise(error);
}

export type HyperliquidNewsEvent = {
  key: string; observed_ms: number; addresses: string[]; coin: string; kinds: string[];
  scenario_keys?: string[];
  evidence: Record<string, any>; source_url: string;
  news_eligibility?: { eligible: boolean; reason: string };
  editorial_preview?: { title: string; content: string; writer_model: string; prompt_version_number: number | null;
    prompt_template_key?: string; prompt_source?: 'active_prompt' | 'repository_template'; preview_mode?: 'manual_evidence_example'; generated_at: string };
  pipeline: { task_id?: number; task_status?: string; dispatch_status?: string; dispatch_error?: string;
    draft_title?: string; draft_content?: string; final_title?: string; final_content?: string;
    search_result?: Record<string, any>; search_completed_at?: string;
    writer_model?: string; prompt_template_key?: string; prompt_version_id?: number; prompt_version_number?: number; write_completed_at?: string; format_completed_at?: string;
    publish_completed_at?: string; last_error?: string; push_result?: Record<string, unknown> };
};
export type HyperliquidNewsDashboard = {
  initialized: boolean; events: HyperliquidNewsEvent[]; addresses: Array<Record<string, any>>;
  rules: Record<string, unknown>; labels: Record<string, string>; last_pass: Record<string, any>;
  counts: Record<string, number>; page: number; has_next: boolean; flow?: string[];
  view?: 'scenarios' | 'addresses' | 'rules' | 'timeline';
  production?: { enabled: boolean; started_ms: number; enabled_scenarios: string[]; publication_mode: string } | null;
  account_pool?: { tiers: Record<string, number>; qualified_due: number; max_qualified_delay_ms: number };
  scenarios: Array<{ key: string; name: string; description: string; rule_keys: string[]; count: number; prompt_key: string; prompt_name: string }>; scenario: string | null; dataset: 'live' | 'test';
};
const hyperliquidDashboardRequests = new Map<string, Promise<HyperliquidNewsDashboard>>();
export async function getHyperliquidNewsDashboard(page = 0, scenario = 'account_profit', dataset: 'live' | 'test' = 'live', view: 'scenarios' | 'addresses' | 'rules' | 'timeline' = 'scenarios', addressQuery = '', addressStatus = 'all'): Promise<HyperliquidNewsDashboard> {
  const session = await getCurrentSession();
  const key = JSON.stringify([session?.access_token, page, scenario, dataset, view, addressQuery, addressStatus]);
  const pending = hyperliquidDashboardRequests.get(key);
  if (pending) return pending;
  const request = consoleApiPost<HyperliquidNewsDashboard>('/console/hyperliquid-news/get', { page, scenario, dataset, view, address_query: addressQuery, address_status: addressStatus })
    .finally(() => hyperliquidDashboardRequests.delete(key));
  hyperliquidDashboardRequests.set(key, request);
  return request;
}

export async function saveHyperliquidAddressNote(address: string, note: string): Promise<{ address: string; note: string }> {
  return consoleApiPost('/console/hyperliquid-news/address-note/save', { address, note });
}
export async function getHyperliquidAddressNamingDetails(address: string): Promise<Record<string, any>> {
  return consoleApiPost('/console/hyperliquid-news/address-naming-details', { address });
}

export async function addHyperliquidAddress(address: string): Promise<{ address: string; created: boolean; already_manual: boolean }> {
  return consoleApiPost('/console/hyperliquid-news/address-add', { address });
}

export async function saveHyperliquidAddressBlock(address: string, blocked: boolean): Promise<{ address: string; blocked: boolean }> {
  return consoleApiPost('/console/hyperliquid-news/address-block/save', { address, blocked });
}
