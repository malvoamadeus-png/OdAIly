import {
  fetchEditorProfile,
  fetchFeedItems,
  fetchFeedState,
  markFeedItemSeen,
  submitFeedback
} from "./lib/feed.js";
import {
  generateNewsflash,
  quickGenerateNewsflash,
  searchNewsGeneration
} from "./lib/news-gen.js";
import { playNotificationSound, unlockNotificationSound } from "./lib/sound.js";
import {
  clearAuthSession,
  getActiveTopTab,
  getFeedLaneRatios,
  getNewsGenDraft,
  getNewsGenResult,
  getPanelSessionId,
  getSettings,
  saveActiveTopTab,
  saveFeedLaneRatios,
  saveNewsGenDraft,
  saveNewsGenResult,
  matchesTextLensHotkeyKeydown,
  matchesTextLensHotkeyKeyup
} from "./lib/storage.js";
import {
  ensureAuthSession,
  refreshAuthSession,
  signInWithPassword,
  signOut
} from "./lib/local-api.js";

const app = document.getElementById("app");
const FEED_TAB = "feed";
const NEWS_GEN_TAB = "news_gen";
const NEWS_GEN_TYPES = [
  { value: "regular", label: "常规" },
  { value: "funding", label: "融资" },
  { value: "onchain", label: "链上" }
];
const NEWS_GEN_ROUTE_LABELS = {
  regular: "常规",
  funding: "融资",
  onchain: "链上",
  external_media: "外媒"
};
const DEFAULT_FEED_LANE_RATIOS = { high: 75, ai: 25 };
const FEED_LANES = [
  { key: "high", title: "高频区", subtitle: "新快讯 / 文本审查者 / 链上 / 聚合新闻", empty: "暂无高频消息" },
  { key: "ai", title: "AI区", subtitle: "AI信源", empty: "暂无 AI 信源消息" }
];

const state = {
  settings: null,
  session: null,
  profile: null,
  activeTopTab: FEED_TAB,
  panelSessionId: null,
  loading: true,
  loginLoading: false,
  loginEmail: "",
  error: "",
  loginError: "",
  pollTimer: null,
  soundCooldownUntilByKey: {},
  lastFeedIds: new Set(),
  feedItems: [],
  feedLaneRatios: { ...DEFAULT_FEED_LANE_RATIOS },
  feedState: new Map(),
  seenFeedKeys: new Set(),
  expandedFeedKeys: new Set(),
  textLensActive: false,
  textLensHoverKey: null,
  textLensMessageId: 0,
  textLensLastVisibleMessage: null,
  newsGenDraft: null,
  newsGenResult: null,
  newsGenRequestState: {
    mode: null,
    loading: false,
    error: ""
  }
};

function sanitizeTopTab(value) {
  return value === NEWS_GEN_TAB ? NEWS_GEN_TAB : FEED_TAB;
}

function shanghaiTime(value) {
  if (!value) {
    return "--";
  }
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit"
  }).format(new Date(value));
}

function relativeTime(value) {
  if (!value) {
    return "--";
  }
  const deltaMs = Date.now() - new Date(value).getTime();
  const deltaMinutes = Math.round(deltaMs / 60000);
  if (deltaMinutes < 1) {
    return "刚刚";
  }
  if (deltaMinutes < 60) {
    return `${deltaMinutes} 分钟前`;
  }
  const deltaHours = Math.round(deltaMinutes / 60);
  if (deltaHours < 24) {
    return `${deltaHours} 小时前`;
  }
  return shanghaiTime(value);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function linkifyText(value) {
  const text = String(value ?? "");
  const regex = /https?:\/\/[^\s]+/g;
  let lastIndex = 0;
  let html = "";
  for (const match of text.matchAll(regex)) {
    const url = match[0];
    const index = match.index ?? 0;
    html += escapeHtml(text.slice(lastIndex, index));
    html += `<a href="${escapeHtml(url)}" target="_blank" rel="noreferrer">${escapeHtml(url)}</a>`;
    lastIndex = index + url.length;
  }
  html += escapeHtml(text.slice(lastIndex));
  return html.replaceAll("\n", "<br />");
}

function sanitizeNewsGenDraft(value) {
  if (!value || typeof value !== "object") {
    return null;
  }
  const postText = String(value.post_text || "").trim();
  if (!postText) {
    return null;
  }
  return {
    source_type: "x_post",
    platform: "x",
    post_text: postText,
    post_url: value.post_url ? String(value.post_url).trim() : null,
    post_id: value.post_id ? String(value.post_id).trim() : null,
    author_display_name: value.author_display_name ? String(value.author_display_name).trim() : null,
    author_handle: value.author_handle ? String(value.author_handle).trim() : null,
    posted_at: value.posted_at ? String(value.posted_at).trim() : null,
    context_posts: (Array.isArray(value.context_posts) ? value.context_posts : []).slice(0, 8)
      .filter((item) => item && typeof item === "object" && String(item.post_text || "").trim())
      .map((item) => ({
        relation: item.relation === "reply" ? "reply" : "quote",
        post_id: item.post_id ? String(item.post_id).trim() : null,
        post_text: String(item.post_text).trim().slice(0, 20000),
        post_url: item.post_url ? String(item.post_url).trim() : null,
        author_display_name: item.author_display_name ? String(item.author_display_name).trim() : null,
        author_handle: item.author_handle ? String(item.author_handle).trim() : null,
        posted_at: item.posted_at ? String(item.posted_at).trim() : null
      }))
  };
}

function renderBadges(item) {
  return (Array.isArray(item.badges) ? item.badges : [])
    .filter((badge) => badge && badge.value)
    .map(
      (badge) =>
        `<span class="badge badge--${escapeHtml(badge.tone || "neutral")}" title="${escapeHtml(
          badge.label || ""
        )}">${escapeHtml(badge.value)}</span>`
    )
    .join("");
}

function newsGenTypeLabel(newsType) {
  return NEWS_GEN_TYPES.find((item) => item.value === newsType)?.label || NEWS_GEN_ROUTE_LABELS[newsType] || "常规";
}

function isWhaleFeedItem(item) {
  return item.feed_kind === "whale_onchain" || item.feed_kind === "whale_hyperliquid";
}

function normalizeFeedItemLane(item) {
  return isWhaleFeedItem(item) ? { ...item, lane: "high" } : item;
}

function feedTimeMs(item) {
  const value = new Date(item.occurred_at).getTime();
  return Number.isFinite(value) ? value : 0;
}

function compareFeedTimeline(left, right) {
  return feedTimeMs(right) - feedTimeMs(left);
}

function normalizeVisibleFeedItems(items) {
  return (Array.isArray(items) ? items : [])
    .map(normalizeFeedItemLane)
    .filter((item) => item.lane === "high" || item.lane === "ai");
}

function splitFeedItems() {
  const high = [];
  const ai = [];
  for (const item of state.feedItems) {
    if (item.lane === "ai") {
      ai.push(item);
    } else if (item.lane === "high") {
      high.push(item);
    }
  }
  high.sort(compareFeedTimeline);
  ai.sort(compareFeedTimeline);
  return { high, ai };
}

function feedKeyOf(feedKind, feedItemId) {
  return `${feedKind}:${feedItemId}`;
}

function feedKey(item) {
  return feedKeyOf(item.feed_kind, item.feed_item_id);
}

function feedIdentity(item) {
  return feedKey(item);
}

const SOUND_PRIORITY = {
  auditor_alert: 5,
  newsflash_direct: 4,
  newsflash_backstage: 3,
  writer3_context: 2,
  gate_market: 3.5,
  stock_market_breadth: 3.75,
  meme_digest: 3.25,
  whale: 1
};

function soundKeyForFeedItem(item) {
  if (item.feed_kind === "auditor_alert" || item.feed_kind === "post_dedup_alert") {
    return "auditor_alert";
  }
  if (item.feed_kind === "writer3_context") {
    return "writer3_context";
  }
  if (item.feed_kind === "gate_market" || item.feed_kind === "meme_digest" || item.feed_kind === "stock_market_breadth") {
    return item.feed_kind;
  }
  if (item.feed_kind === "whale_onchain" || item.feed_kind === "whale_hyperliquid") {
    return "whale";
  }
  if (item.feed_kind === "newsflash") {
    return item.status_label === "已直发" ? "newsflash_direct" : "newsflash_backstage";
  }
  if (item.feed_kind === "auto_newsflash_event") {
    return "newsflash_backstage";
  }
  if (item.feed_kind === "business_news") {
    return "newsflash_backstage";
  }
  return null;
}

function isFreshFeedItem(item) {
  if (!item.occurred_at) {
    return false;
  }
  const occurredAt = new Date(item.occurred_at).getTime();
  return Number.isFinite(occurredAt) && Date.now() - occurredAt < 120000;
}

function feedLaneGridStyle() {
  const ratios = state.feedLaneRatios || DEFAULT_FEED_LANE_RATIOS;
  return [
    `minmax(0, ${Number(ratios.high) || DEFAULT_FEED_LANE_RATIOS.high}fr)`,
    "7px",
    `minmax(0, ${Number(ratios.ai) || DEFAULT_FEED_LANE_RATIOS.ai}fr)`
  ].join(" ");
}

function feedSourceClass(item) {
  if (item.feed_kind === "gate_market") {
    return "feedCard--source-gate-market";
  }
  if (item.feed_kind === "meme_digest") {
    return "feedCard--source-meme";
  }
  if (item.feed_kind === "stock_market_breadth") {
    return "feedCard--source-stock-market";
  }
  const source = String(item.meta_json?.source || "").toLowerCase();
  if (source === "x") {
    return "feedCard--source-x";
  }
  if (source === "ai_source") {
    return "feedCard--source-ai-media";
  }
  if (["non_mainstream_media", "mainstream_media", "external_media_alert"].includes(source)) {
    return "feedCard--source-media";
  }
  if (["blockbeats", "panews", "jinse"].includes(source)) {
    return "feedCard--source-competitor";
  }
  return "feedCard--source-other";
}

function setExpandedFeedKey(itemKey) {
  state.expandedFeedKeys.clear();
  state.expandedFeedKeys.add(itemKey);
}

function toggleExpandedFeedKey(itemKey) {
  if (state.expandedFeedKeys.has(itemKey)) {
    state.expandedFeedKeys.delete(itemKey);
  } else {
    setExpandedFeedKey(itemKey);
  }
}

function hideTextLens() {
  state.textLensActive = false;
  state.textLensHoverKey = null;
  publishTextLensToActiveTab();
}

function textLensItem() {
  if (!state.textLensHoverKey) {
    return null;
  }
  return state.feedItems.find((item) => feedKey(item) === state.textLensHoverKey) || null;
}

async function sendTextLensToActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab?.id) {
    return;
  }
  const item = textLensItem();
  const message = {
    type: "ODAILY_TEXT_LENS_UPDATE",
    message_id: state.textLensMessageId += 1,
    visible: Boolean(state.textLensActive && item),
    item: item || null
  };
  state.textLensLastVisibleMessage = message.visible
    ? {
      message_id: message.message_id,
      feed_item_id: item.feed_item_id,
      feed_kind: item.feed_kind
    }
    : null;
  try {
    await chrome.tabs.sendMessage(tab.id, message);
  } catch {
    try {
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["src/content-lens.js"] });
      await chrome.tabs.sendMessage(tab.id, message);
    } catch {
      // Chrome restricted pages cannot receive extension content scripts.
    }
  }
}

function publishTextLensToActiveTab() {
  sendTextLensToActiveTab().catch(() => undefined);
}

function renderPreservingLaneScroll(laneList) {
  const laneId = laneList?.id || null;
  const scrollTop = laneList?.scrollTop || 0;
  renderAuthedShell();
  if (laneId) {
    const nextLane = document.getElementById(laneId);
    if (nextLane) {
      nextLane.scrollTop = scrollTop;
    }
  }
}

function feedbackKindLabel(item) {
  if (item.feed_kind === "auditor_alert") {
    return item.status_label || "文本审查者";
  }
  if (item.feed_kind === "writer3_context") {
    return "此前消息";
  }
  return item.status_label || "待处理";
}

function cardFeedbackStatus(item) {
  const row = state.feedState.get(feedKey(item));
  if (!row?.latest_feedback) {
    return null;
  }
  return {
    label: row.latest_feedback === "accept" ? "已接受" : "已拒绝",
    tone: row.latest_feedback === "accept" ? "success" : "danger"
  };
}

function renderFeedCard(item) {
  const itemKey = feedKey(item);
  const sourceClass = feedSourceClass(item);
  const feedbackStatus = cardFeedbackStatus(item);
  const isFeedback = item.action_schema?.type === "feedback";
  const isWriter3 = item.feed_kind === "writer3_context";
  const isAutoNewsflashEvent = item.feed_kind === "auto_newsflash_event";
  const isBusinessNotice = item.feed_kind === "business_news";
  const isTelegramAggregate = item.feed_kind === "telegram_aggregate";
  const isPostDedup = item.feed_kind === "post_dedup_alert";
  const dedupMembers = isPostDedup && Array.isArray(item.meta_json?.members) ? item.meta_json.members : [];
  const dedupLinks = dedupMembers.map(member => `<li><a href="https://www.odaily.news/zh-CN/newsflash/${encodeURIComponent(String(member.id))}" target="_blank" rel="noreferrer">${escapeHtml(member.title)}</a></li>`).join("");
  const isFastLane = item.lane !== "low";
  const titleShouldLink = Boolean(detailUrlForItem(item)) && (!isFastLane || isTelegramAggregate);
  const isExpanded = state.expandedFeedKeys.has(itemKey);
  const isFresh = isFreshFeedItem(item);
  const safeTitle = String(item.title || item.summary || `${item.feed_kind} 消息`);
  const safeSummary = String(item.summary || item.title || "暂无摘要");
  const statusChipLabel = isFeedback
    ? feedbackStatus?.label || feedbackKindLabel(item)
    : item.status_label;
  const statusChipTone = isFeedback && feedbackStatus
    ? feedbackStatus.tone
    : item.status_tone || "neutral";
  const detailUrl = detailUrlForItem(item);
  const badgeHtml = renderBadges(item);
  const feedbackActionsHtml =
    isFeedback && !feedbackStatus
      ? `
        <button class="textButton actionButton" data-action="accept" data-feed-id="${escapeHtml(
          item.feed_item_id
        )}" data-feed-kind="${escapeHtml(item.feed_kind)}">接受</button>
        <button class="textButton actionButton rejectButton" data-action="reject" data-feed-id="${escapeHtml(
          item.feed_item_id
        )}" data-feed-kind="${escapeHtml(item.feed_kind)}">拒绝</button>
      `
      : "";
  const footerActionsHtml = isWriter3
    ? `
        <button class="textButton cardToolButton" data-action="toggle-expand" data-feed-id="${escapeHtml(
          item.feed_item_id
        )}" data-feed-kind="${escapeHtml(item.feed_kind)}">${isExpanded ? "收起" : "展开全文"}</button>
        <button class="textButton cardToolButton" data-action="copy-summary" data-feed-id="${escapeHtml(
          item.feed_item_id
        )}" data-feed-kind="${escapeHtml(item.feed_kind)}">复制全文</button>
      `
    : isAutoNewsflashEvent
      ? `<button class="textButton cardToolButton" data-action="open-url" data-feed-id="${escapeHtml(
          item.feed_item_id
        )}" data-feed-kind="${escapeHtml(item.feed_kind)}">进入后台</button>`
      : "";

  return `
    <article class="feedCard feedCard--${escapeHtml(item.feed_kind)} feedCard--lane-${escapeHtml(item.lane || "high")} ${escapeHtml(sourceClass)}${
      isExpanded ? " feedCard--expanded" : ""
    }" data-feed-id="${escapeHtml(item.feed_item_id)}" data-feed-kind="${escapeHtml(
      item.feed_kind
    )}">
      <div class="feedCard__rail feedCard__rail--${escapeHtml(item.feed_kind)}"></div>
      <div class="feedCard__body">
        <div class="feedCard__top">
        <div class="feedCard__meta">
            ${isBusinessNotice ? "" : `<span class="statusChip statusChip--${escapeHtml(statusChipTone)}">${escapeHtml(
              statusChipLabel
            )}</span>`}
            ${badgeHtml}
          </div>
          <div class="feedCard__quickActions">
            <span class="timeText" title="${escapeHtml(shanghaiTime(item.occurred_at))}">${escapeHtml(
              relativeTime(item.occurred_at)
            )}</span>
            ${feedbackActionsHtml}
          </div>
        </div>
        <h3 class="feedCard__title${isFastLane && !titleShouldLink ? " feedCard__title--toggle" : ""}${
          isFresh ? " feedCard__title--fresh" : ""
        }">
          ${
            titleShouldLink
              ? `<a href="${escapeHtml(detailUrl)}" target="_blank" rel="noreferrer">${escapeHtml(safeTitle)}</a>`
              : escapeHtml(safeTitle)
          }
        </h3>
        ${isPostDedup ? `<ul class="postDedupLinks">${dedupLinks}</ul>` : isBusinessNotice || isTelegramAggregate ? "" : `<p class="feedCard__summary${
          isExpanded ? " feedCard__summary--expanded" : ""
        }">${linkifyText(safeSummary)}</p>`}
        ${
          footerActionsHtml
            ? `
              <div class="feedCard__footer">
                <div class="feedCard__actions">${footerActionsHtml}</div>
              </div>
            `
            : ""
        }
      </div>
    </article>
  `;
}

function detailUrlForItem(item) {
  return item.detail_url || item.source_url || "";
}

function renderLanePanel(config, items) {
  return `
    <section class="lanePanel lanePanel--${escapeHtml(config.key)}">
      <div class="laneHeader">
        <h2>${escapeHtml(config.title)} · ${escapeHtml(config.subtitle)} · ${items.length}</h2>
      </div>
      <div class="laneList" id="${escapeHtml(config.key)}Lane">
        ${items.length ? items.map(renderFeedCard).join("") : `<div class="emptyState">${escapeHtml(config.empty)}</div>`}
      </div>
    </section>
  `;
}

function renderFeedSection() {
  const lanes = splitFeedItems();

  return `
    ${
      state.error
        ? `<div class="inlineError">${escapeHtml(state.error)}</div>`
        : ""
    }
    <div class="feedScrollLayout" style="grid-template-rows: ${escapeHtml(feedLaneGridStyle())}">
      ${renderLanePanel(FEED_LANES[0], lanes.high)}
      <div class="laneResizeHandle" data-resize-before="high" data-resize-after="ai" title="拖拽调整分区高度"></div>
      ${renderLanePanel(FEED_LANES[1], lanes.ai)}
    </div>
  `;
}

function renderSearchCandidates(candidates) {
  if (!Array.isArray(candidates) || candidates.length === 0) {
    return `<div class="emptyState">暂无候选历史项</div>`;
  }
  return candidates
    .map(
      (item) => `
        <article class="newsGenCandidate">
          <div class="newsGenCandidate__top">
            <span class="statusChip statusChip--neutral">${escapeHtml(
              item.target_type === "inflight_candidate" ? "运行中候选" : "Odaily 历史"
            )}</span>
            <span class="timeText">${escapeHtml(
              item.published_at ? shanghaiTime(item.published_at) : `相似度 ${Number(item.similarity || 0).toFixed(4)}`
            )}</span>
          </div>
          <h4>${escapeHtml(item.title || "无标题")}</h4>
          <p class="newsGenCandidate__meta">相似度 ${Number(item.similarity || 0).toFixed(4)}</p>
          ${
            item.source_url
              ? `<a class="newsGenLink" href="${escapeHtml(item.source_url)}" target="_blank" rel="noreferrer">打开链接</a>`
              : ""
          }
        </article>
      `
    )
    .join("");
}

function renderNewsGenResult() {
  const requestState = state.newsGenRequestState;
  if (requestState.loading) {
    const typeText = requestState.newsType ? `-${newsGenTypeLabel(requestState.newsType)}` : "";
    const loadingText =
      requestState.mode === "search"
        ? "执行 AI 查重"
        : requestState.mode === "quick_generate"
          ? `X快速生成${typeText}`
          : requestState.mode === "external_generate"
            ? "外媒常速生成"
            : `X常速生成${typeText}`;
    return `<div class="emptyState">正在${escapeHtml(loadingText)}...</div>`;
  }
  if (requestState.error) {
    return `<div class="inlineError">${escapeHtml(requestState.error)}</div>`;
  }
  if (!state.newsGenResult) {
    return `<div class="emptyState">点击上方按钮开始 AI 查重或生成快讯</div>`;
  }

  if (state.newsGenResult.kind === "search") {
    return `
      <div class="newsGenResultStack">
        <section class="panel newsGenResultPanel">
          <div class="newsGenResultPanel__head">
            <h3>AI查重结果</h3>
            <span class="statusChip statusChip--${
              state.newsGenResult.is_duplicate ? "warning" : "success"
            }">${escapeHtml(state.newsGenResult.is_duplicate ? "疑似重复" : "未发现明显重复")}</span>
          </div>
          <p class="helperText">${escapeHtml(state.newsGenResult.summary || "")}</p>
        </section>
        <section class="panel newsGenResultPanel">
          <div class="newsGenResultPanel__head">
            <h3>候选历史项</h3>
          </div>
          <div class="newsGenCandidates">
            ${renderSearchCandidates(state.newsGenResult.top_candidates)}
          </div>
        </section>
      </div>
    `;
  }

  return `
    <section class="panel newsGenResultPanel newsGenGeneratedResultPanel">
      <div class="newsGenResultPanel__head">
        <h3>${escapeHtml(
          state.newsGenResult.action === "quick_generate"
            ? "X快速生成结果"
            : state.newsGenResult.route === "external_media"
              ? "外媒常速生成结果"
              : "X常速生成结果"
        )}</h3>
        <span class="statusChip statusChip--info">${escapeHtml(newsGenTypeLabel(state.newsGenResult.route))}</span>
      </div>
      <div class="newsGenGenerated">
        <h4>${escapeHtml(state.newsGenResult.title || "未命名快讯")}</h4>
        <p class="newsGenGenerated__content">${linkifyText(state.newsGenResult.content || "")}</p>
      </div>
      <div class="formActions">
        <button id="copyGeneratedButton" class="primaryButton">复制</button>
      </div>
    </section>
  `;
}

function renderNewsGenTypeMenu({ id, label, mode, primary, disabled }) {
  const optionButtons = NEWS_GEN_TYPES.map(
    (item) => `
      <button
        type="button"
        class="newsGenTypeOption"
        data-news-gen-action="${escapeHtml(mode)}"
        data-news-type="${escapeHtml(item.value)}"
        ${disabled ? "disabled" : ""}
      >${escapeHtml(item.label)}</button>
    `
  ).join("");
  return `
    <div class="newsGenActionMenu">
      <button
        id="${escapeHtml(id)}"
        type="button"
        class="${primary ? "primaryButton" : "secondaryButton"} newsGenMenuButton"
        aria-haspopup="true"
        ${disabled ? "disabled" : ""}
      >${escapeHtml(label)}</button>
      <div class="newsGenActionMenu__options">
        ${optionButtons}
      </div>
    </div>
  `;
}

function renderNewsGenSection() {
  const draft = state.newsGenDraft;
  const hasDraft = Boolean(draft?.post_text?.trim());
  const actionDisabled = !hasDraft || state.newsGenRequestState.loading;
  return `
    ${
      state.error
        ? `<div class="inlineError">${escapeHtml(state.error)}</div>`
        : ""
    }
    <div class="newsGenLayout">
      <section class="panel newsGenSourcePanel">
        <div class="newsGenSection__head">
          <div>
            <h2>原文</h2>
          </div>
          <div class="formActions">
            <button id="newsGenSearchButton" class="secondaryButton" ${actionDisabled ? "disabled" : ""}>AI查重</button>
            ${renderNewsGenTypeMenu({
              id: "newsGenQuickGenerateButton",
              label: "X快速生成",
              mode: "quick_generate",
              primary: false,
              disabled: actionDisabled
            })}
            ${renderNewsGenTypeMenu({
              id: "newsGenGenerateButton",
              label: "X常速生成",
              mode: "generate",
              primary: false,
              disabled: actionDisabled
            })}
            <button
              id="newsGenExternalGenerateButton"
              type="button"
              class="secondaryButton"
              data-news-gen-action="external_generate"
              ${actionDisabled ? "disabled" : ""}
            >外媒常速生成</button>
          </div>
        </div>
        ${`
              <div class="newsGenMeta">
                <span>${escapeHtml(draft?.author_display_name || "手动输入")}</span>
                ${
                  draft?.author_handle
                    ? `<span class="subtleText">${escapeHtml(draft.author_handle)}</span>`
                    : ""
                }
                ${
                  draft?.posted_at
                    ? `<span class="subtleText">${escapeHtml(shanghaiTime(draft.posted_at))}</span>`
                    : ""
                }
                ${
                  draft?.post_url
                    ? `<a class="newsGenLink" href="${escapeHtml(draft.post_url)}" target="_blank" rel="noreferrer">打开 X 原文</a>`
                    : ""
                }
              </div>
              <textarea
                id="newsGenSourceInput"
                class="newsGenSourceText"
                placeholder="可直接输入或粘贴原文，也可以在 X 帖文操作区点击 Odaily 图标自动引入"
                spellcheck="false"
              >${escapeHtml(draft?.post_text || "")}</textarea>
            `}
      </section>
      <div class="newsGenResultArea">
        ${renderNewsGenResult()}
      </div>
    </div>
  `;
}

function renderAuthedShell() {
  const currentTitle = state.activeTopTab === NEWS_GEN_TAB ? "快讯生成" : "信息流";
  app.innerHTML = `
    <div class="appShell appShell--tabs">
      <header class="toolbar">
        <div class="toolbar__leading">
          <div class="toolbar__brand">
            <button id="openOdailyNewsflashButton" class="toolbarBrandButton" title="打开 Odaily 快讯页并点击重置">
              <p class="eyebrow">OdAIly</p>
            </button>
            <h1>${escapeHtml(currentTitle)}</h1>
          </div>
        </div>
        <div class="toolbar__cluster">
          <section class="tabBar">
            <button class="tabButton ${state.activeTopTab === FEED_TAB ? "tabButton--active" : ""}" data-top-tab="${FEED_TAB}">信息流</button>
            <button class="tabButton ${state.activeTopTab === NEWS_GEN_TAB ? "tabButton--active" : ""}" data-top-tab="${NEWS_GEN_TAB}">快讯生成</button>
          </section>
          <div class="toolbar__actions">
          ${
            state.activeTopTab === FEED_TAB
              ? `<button id="refreshButton" class="iconButton" title="刷新">刷新</button>`
              : ""
          }
            <button id="openOptionsButton" class="iconButton" title="设置">设置</button>
            <button id="logoutButton" class="iconButton" title="退出">退出</button>
          </div>
        </div>
      </header>

      <main class="mainView">
        ${state.activeTopTab === NEWS_GEN_TAB ? renderNewsGenSection() : renderFeedSection()}
      </main>
    </div>
  `;

  wireToolbar();
  wireTopTabs();
  if (state.activeTopTab === FEED_TAB) {
    wireFeedInteractions();
  } else {
    wireNewsGenInteractions();
  }
}

function renderConfigGate() {
  app.innerHTML = `
    <div class="centerPage">
      <section class="panel gatePanel">
        <p class="eyebrow">OdAIly</p>
        <h1>插件内置配置缺失</h1>
        <p class="helperText">当前包内没有可用的本地服务或快讯生成连接参数，请联系管理员重新打包插件。</p>
        ${state.error ? `<div class="inlineError">${escapeHtml(state.error)}</div>` : ""}
        <button id="openOptionsButton" class="primaryButton">打开设置</button>
      </section>
    </div>
  `;
  document.getElementById("openOptionsButton").addEventListener("click", () => {
    chrome.runtime.openOptionsPage();
  });
}

function renderLogin() {
  const disabledAttr = state.loginLoading ? "disabled" : "";
  app.innerHTML = `
    <div class="centerPage">
      <section class="panel loginPanel">
        <p class="eyebrow">OdAIly</p>
        <h1>登录 OdAIly 插件</h1>
        <p class="helperText">使用插件白名单中的邮箱密码登录。</p>
        <form id="loginForm" class="loginForm">
          <label class="field">
            <span>邮箱</span>
            <input id="email" type="email" autocomplete="username" value="${escapeHtml(
              state.loginEmail
            )}" required ${disabledAttr} />
          </label>
          <label class="field">
            <span>密码</span>
            <input id="password" type="password" autocomplete="current-password" required ${disabledAttr} />
          </label>
          ${state.loginLoading ? `<div id="loginStatus" class="inlineStatus">正在登录...</div>` : ""}
          ${
            state.loginError || state.error
              ? `<div class="inlineError">${escapeHtml(state.loginError || state.error)}</div>`
              : ""
          }
          <div class="formActions">
            <button id="loginSubmitButton" type="submit" class="primaryButton" ${disabledAttr}>${
              state.loginLoading ? "登录中..." : "登录"
            }</button>
            <button type="button" id="openOptionsButton" class="secondaryButton" ${disabledAttr}>设置</button>
          </div>
        </form>
      </section>
    </div>
  `;

  document.getElementById("openOptionsButton").addEventListener("click", () => {
    chrome.runtime.openOptionsPage();
  });
  document.getElementById("loginForm").addEventListener("submit", handleLogin);
}

function updateLoginFormLoading(loading) {
  document.getElementById("email")?.toggleAttribute("disabled", loading);
  document.getElementById("password")?.toggleAttribute("disabled", loading);
  document.getElementById("openOptionsButton")?.toggleAttribute("disabled", loading);
  const submitButton = document.getElementById("loginSubmitButton");
  if (submitButton) {
    submitButton.toggleAttribute("disabled", loading);
    submitButton.textContent = loading ? "登录中..." : "登录";
  }
  const form = document.getElementById("loginForm");
  const status = document.getElementById("loginStatus");
  if (loading && form && !status) {
    const node = document.createElement("div");
    node.id = "loginStatus";
    node.className = "inlineStatus";
    node.textContent = "正在登录...";
    form.insertBefore(node, form.querySelector(".inlineError") || form.querySelector(".formActions"));
  } else if (!loading) {
    status?.remove();
  }
}

function renderLoading() {
  app.innerHTML = `
    <div class="centerPage">
      <section class="panel gatePanel">
        <p class="eyebrow">OdAIly</p>
        <h1>正在加载</h1>
        <p class="helperText">正在同步登录状态和侧边栏数据。</p>
      </section>
    </div>
  `;
}

function wireToolbar() {
  document.getElementById("openOdailyNewsflashButton")?.addEventListener("click", async () => {
    unlockNotificationSound();
    try {
      const response = await chrome.runtime.sendMessage({ type: "ODAILY_OPEN_NEWSFLASH_AND_RESET" });
      if (!response?.ok) {
        throw new Error(response?.error || "Odaily 快讯页操作失败");
      }
      state.error = "";
      if (state.session) {
        renderAuthedShell();
      }
    } catch (error) {
      state.error = error instanceof Error ? error.message : "Odaily 快讯页操作失败";
      renderAuthedShell();
    }
  });
  document.getElementById("openOptionsButton")?.addEventListener("click", () => {
    unlockNotificationSound();
    chrome.runtime.openOptionsPage();
  });
  document.getElementById("refreshButton")?.addEventListener("click", async () => {
    unlockNotificationSound();
    await refreshFeed(true);
  });
  document.getElementById("logoutButton")?.addEventListener("click", async () => {
    unlockNotificationSound();
    await signOut(state.settings);
    await resetAuthState("");
  });
}

function wireTopTabs() {
  for (const button of app.querySelectorAll(".tabButton")) {
    button.addEventListener("click", async () => {
      unlockNotificationSound();
      const nextTab = sanitizeTopTab(button.dataset.topTab);
      if (nextTab === state.activeTopTab) {
        return;
      }
      hideTextLens();
      state.activeTopTab = nextTab;
      await saveActiveTopTab(nextTab);
      renderAuthedShell();
    });
  }
}

function findFeedItem(feedKind, feedItemId) {
  return state.feedItems.find(
    (item) => item.feed_kind === feedKind && item.feed_item_id === feedItemId
  );
}

async function copyText(value) {
  const text = String(value ?? "");
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const input = document.createElement("textarea");
  input.value = text;
  input.setAttribute("readonly", "true");
  input.style.position = "fixed";
  input.style.opacity = "0";
  document.body.append(input);
  input.select();
  document.execCommand("copy");
  input.remove();
}

function buildNewsGenCopyText(result) {
  if (!result?.content) {
    return "";
  }
  const title = String(result.title || "").trim();
  const content = String(result.content || "").trim();
  return title ? `${title}\n${content}` : content;
}

function wireCardToolButtons() {
  for (const button of app.querySelectorAll(".cardToolButton")) {
    button.addEventListener("click", async () => {
      unlockNotificationSound();
      const feedItemId = button.dataset.feedId;
      const feedKind = button.dataset.feedKind;
      const action = button.dataset.action;
      if (!feedItemId || !feedKind || !action) {
        return;
      }
      const itemKey = feedKeyOf(feedKind, feedItemId);
      if (action === "toggle-expand") {
        const summary = button.closest(".feedCard")?.querySelector(".feedCard__summary");
        if (!summary) {
          return;
        }
        const isOpening = !state.expandedFeedKeys.has(itemKey);
        const item = findFeedItem(feedKind, feedItemId);
        toggleExpandedFeedKey(itemKey);
        renderPreservingLaneScroll(button.closest(".laneList"));
        if (isOpening && item?.summary?.trim()) {
          markItemRead(item, "title_expand");
        }
        return;
      }

      if (action === "copy-summary") {
        const item = findFeedItem(feedKind, feedItemId);
        if (!item) {
          return;
        }
        const originalLabel = button.textContent;
        button.disabled = true;
        try {
          await copyText(item.summary || item.title || "");
          button.textContent = "已复制";
          window.setTimeout(() => {
            button.textContent = originalLabel;
            button.disabled = false;
          }, 1200);
        } catch (error) {
          state.error = error instanceof Error ? error.message : "复制失败";
          button.textContent = originalLabel;
          button.disabled = false;
          render();
        }
      }

      if (action === "open-url") {
        const item = findFeedItem(feedKind, feedItemId);
        const url = item?.action_schema?.url;
        if (!url) {
          state.error = "未配置控制台地址，请联系管理员设置 EDITOR_PLUGIN_CONSOLE_URL";
          renderAuthedShell();
          return;
        }
        try {
          await chrome.tabs.create({ url, active: true });
        } catch (error) {
          state.error = error instanceof Error ? error.message : "打开后台失败";
          renderAuthedShell();
        }
      }
    });
  }
}

function wireFastLaneToggles() {
  const feedLayout = app.querySelector(".feedScrollLayout");
  if (!feedLayout) {
    return;
  }
  for (const card of feedLayout.querySelectorAll(".lanePanel--high .feedCard, .lanePanel--ai .feedCard")) {
    const toggleTargets = card.querySelectorAll(".feedCard__title--toggle");
    for (const target of toggleTargets) {
      target.addEventListener("click", () => {
        unlockNotificationSound();
        const feedItemId = card.getAttribute("data-feed-id");
        const feedKind = card.getAttribute("data-feed-kind");
        if (!feedItemId || !feedKind) {
          return;
        }
        const itemKey = feedKeyOf(feedKind, feedItemId);
        const isOpening = !state.expandedFeedKeys.has(itemKey);
        const item = findFeedItem(feedKind, feedItemId);
        toggleExpandedFeedKey(itemKey);
        renderPreservingLaneScroll(card.closest(".laneList"));
        if (isOpening && item?.summary?.trim()) {
          markItemRead(item, "title_expand");
        }
      });
    }
  }
}

function wireTextLensHover() {
  for (const card of app.querySelectorAll(".feedCard")) {
    card.addEventListener("pointerenter", () => {
      state.textLensHoverKey = feedKeyOf(card.dataset.feedKind, card.dataset.feedId);
      publishTextLensToActiveTab();
    });
    card.addEventListener("pointerleave", () => {
      if (state.textLensHoverKey === feedKeyOf(card.dataset.feedKind, card.dataset.feedId)) {
        state.textLensHoverKey = null;
        publishTextLensToActiveTab();
      }
    });
  }
}

function isSessionExpiredError(error) {
  const message = error instanceof Error ? error.message : String(error ?? "");
  return /jwt expired|invalid jwt|token has expired|refresh token|登录状态已失效/i.test(message);
}

async function resetAuthState(message = "") {
  await clearAuthSession();
  hideTextLens();
  state.session = null;
  state.profile = null;
  state.loginLoading = false;
  state.feedItems = [];
  state.feedState = new Map();
  state.lastFeedIds = new Set();
  state.seenFeedKeys.clear();
  state.expandedFeedKeys.clear();
  state.error = "";
  state.loginError = message;
  state.newsGenRequestState = { mode: null, loading: false, error: "" };
  stopPolling();
  render();
}

async function ensureLiveSession(forceRefresh = false) {
  state.session = forceRefresh
    ? await refreshAuthSession(state.settings, state.session)
    : await ensureAuthSession(state.settings);
  if (!state.session) {
    await resetAuthState("登录状态已失效，请重新登录");
    throw new Error("登录状态已失效，请重新登录");
  }
  return state.session;
}

async function withSessionRetry(task) {
  await ensureLiveSession(false);
  try {
    return await task();
  } catch (error) {
    if (!isSessionExpiredError(error)) {
      throw error;
    }
  }
  await ensureLiveSession(true);
  return await task();
}

function markItemRead(item, method) {
  if (!item?.meta_json?.odaily_delivery_key || !item?.summary?.trim()) {
    return;
  }
  withSessionRetry(async () => {
    const result = await markFeedItemSeen(state.settings, state.session, {
      p_feed_item_id: item.feed_item_id,
      p_feed_kind: item.feed_kind,
      p_read_method: method
    });
    if (!result?.recorded) {
      return;
    }
    const key = feedKey(item);
    const current = state.feedState.get(key) || { feed_item_id: item.feed_item_id, feed_kind: item.feed_kind };
    state.feedState.set(key, { ...current, is_read: true, read_method: method });
    state.seenFeedKeys.add(key);
  }).catch((error) => {
    console.warn("failed to record feed read", error);
  });
}

function wireFeedbackButtons() {
  for (const button of app.querySelectorAll(".actionButton")) {
    button.addEventListener("click", async () => {
      unlockNotificationSound();
      const feedItemId = button.dataset.feedId;
      const feedKind = button.dataset.feedKind;
      const action = button.dataset.action;
      if (!feedItemId || !feedKind || !action) {
        return;
      }
      button.disabled = true;
      try {
        await withSessionRetry(async () => {
          await submitFeedback(state.settings, state.session, {
            p_feed_item_id: feedItemId,
            p_feed_kind: feedKind,
            p_feedback: action,
            p_session_id: state.panelSessionId,
            p_extra_json: {}
          });
        });
        await refreshFeed(false);
      } catch (error) {
        state.error = error instanceof Error ? error.message : "提交反馈失败";
        renderAuthedShell();
      } finally {
        button.disabled = false;
      }
    });
  }
}

function normalizeLaneRatios(value) {
  const high = Math.max(10, Number(value.high) || DEFAULT_FEED_LANE_RATIOS.high);
  const ai = Math.max(10, Number(value.ai) || DEFAULT_FEED_LANE_RATIOS.ai);
  const total = high + ai;
  return {
    high: Math.round((high / total) * 100),
    ai: Math.max(10, 100 - Math.round((high / total) * 100))
  };
}

function applyFeedLaneRatios(layout) {
  if (!layout) {
    return;
  }
  layout.style.gridTemplateRows = feedLaneGridStyle();
}

function wireLaneResizers() {
  const layout = app.querySelector(".feedScrollLayout");
  if (!layout) {
    return;
  }
  for (const handle of layout.querySelectorAll(".laneResizeHandle")) {
    handle.addEventListener("pointerdown", (event) => {
      unlockNotificationSound();
      event.preventDefault();
      const before = handle.dataset.resizeBefore;
      const after = handle.dataset.resizeAfter;
      if (!before || !after) {
        return;
      }
      const panels = [...layout.querySelectorAll(".lanePanel")];
      const totalHeight = panels.reduce((sum, panel) => sum + panel.getBoundingClientRect().height, 0);
      if (totalHeight <= 0) {
        return;
      }
      const startY = event.clientY;
      const startRatios = { ...state.feedLaneRatios };
      const pairTotal = startRatios[before] + startRatios[after];
      const onMove = (moveEvent) => {
        const deltaRatio = ((moveEvent.clientY - startY) / totalHeight) * 100;
        const nextBefore = Math.min(pairTotal - 10, Math.max(10, startRatios[before] + deltaRatio));
        state.feedLaneRatios = normalizeLaneRatios({
          ...startRatios,
          [before]: nextBefore,
          [after]: pairTotal - nextBefore
        });
        applyFeedLaneRatios(layout);
      };
      const onUp = async () => {
        document.removeEventListener("pointermove", onMove);
        document.removeEventListener("pointerup", onUp);
        await saveFeedLaneRatios(state.feedLaneRatios);
      };
      document.addEventListener("pointermove", onMove);
      document.addEventListener("pointerup", onUp, { once: true });
    });
  }
}

function wireSeenTracking() {
  state.seenFeedKeys.clear();
  for (const [key, value] of state.feedState) {
    if (value?.is_read) {
      state.seenFeedKeys.add(key);
    }
  }
}

function wireFeedInteractions() {
  wireFeedbackButtons();
  wireCardToolButtons();
  wireFastLaneToggles();
  wireTextLensHover();
  wireLaneResizers();
  wireSeenTracking();
}

function handleTextLensKeydown(event) {
  if (state.activeTopTab !== FEED_TAB || !state.settings?.textLensHotkey) {
    return;
  }
  if (!matchesTextLensHotkeyKeydown(event, state.settings.textLensHotkey)) {
    return;
  }
  event.preventDefault?.();
  if (!state.textLensActive) {
    state.textLensActive = true;
    publishTextLensToActiveTab();
  }
}

function handleTextLensKeyup(event) {
  if (!state.textLensActive || !state.settings?.textLensHotkey) {
    return;
  }
  if (!matchesTextLensHotkeyKeyup(event, state.settings.textLensHotkey)) {
    return;
  }
  event.preventDefault?.();
  hideTextLens();
}

document.addEventListener("keydown", handleTextLensKeydown, true);
document.addEventListener("keyup", handleTextLensKeyup, true);
window.addEventListener("blur", hideTextLens);

chrome.runtime.onMessage.addListener((message) => {
  if (message?.type === "ODAILY_TEXT_LENS_RENDERED") {
    const expected = state.textLensLastVisibleMessage;
    if (
      expected?.message_id === Number(message.message_id || 0) &&
      expected.feed_item_id === message.feed_item_id &&
      expected.feed_kind === message.feed_kind
    ) {
      const item = findFeedItem(message.feed_kind, message.feed_item_id);
      markItemRead(item, "alt_lens");
    }
    return;
  }
  if (message?.type !== "ODAILY_TEXT_LENS_KEY_STATE") {
    return;
  }
  const event = {
    key: message.key,
    code: message.code,
    ctrlKey: Boolean(message.ctrlKey),
    altKey: Boolean(message.altKey),
    shiftKey: Boolean(message.shiftKey),
    metaKey: Boolean(message.metaKey),
    preventDefault() {}
  };
  if (message.state === "down") {
    handleTextLensKeydown(event);
  } else if (message.state === "up") {
    handleTextLensKeyup(event);
  } else if (message.state === "blur") {
    hideTextLens();
  }
});

async function runNewsGenAction(mode, newsType = null) {
  const draft = state.newsGenDraft;
  if (!draft?.post_text?.trim() || state.newsGenRequestState.loading) {
    return;
  }
  state.newsGenRequestState = { mode, newsType, loading: true, error: "" };
  state.error = "";
  renderAuthedShell();
  try {
    const payload = sanitizeNewsGenDraft(draft);
    if (mode === "generate" || mode === "quick_generate") {
      payload.news_type = newsType;
    } else if (mode === "external_generate") {
      payload.generation_mode = "external_media";
      delete payload.news_type;
    }
    const result = await withSessionRetry(async () => {
      if (mode === "generate" || mode === "external_generate") {
        return await generateNewsflash(state.settings, state.session, payload);
      }
      if (mode === "quick_generate") {
        return await quickGenerateNewsflash(state.settings, state.session, payload);
      }
      return await searchNewsGeneration(state.settings, state.session, payload);
    });
    state.newsGenResult = result;
    await saveNewsGenResult(result);
    state.newsGenRequestState = { mode, newsType, loading: false, error: "" };
    renderAuthedShell();
  } catch (error) {
    state.newsGenRequestState = {
      mode,
      newsType,
      loading: false,
      error: error instanceof Error ? error.message : "请求失败"
    };
    renderAuthedShell();
  }
}

function wireNewsGenInteractions() {
  const sourceInput = document.getElementById("newsGenSourceInput");
  sourceInput?.addEventListener("input", (event) => {
    const postText = event.currentTarget.value;
    state.newsGenDraft = {
      ...(state.newsGenDraft || {
        source_type: "x_post",
        platform: "x",
        post_url: null,
        post_id: null,
        author_display_name: null,
        author_handle: null,
        posted_at: null
      }),
      post_text: postText
    };
  });
  sourceInput?.addEventListener("blur", async () => {
    try {
      await saveNewsGenDraft(state.newsGenDraft);
    } catch {
      state.error = "原文暂未保存，请稍后重试";
    }
  });
  document.getElementById("newsGenSearchButton")?.addEventListener("click", async () => {
    unlockNotificationSound();
    await runNewsGenAction("search");
  });
  for (const button of app.querySelectorAll("[data-news-gen-action]")) {
    button.addEventListener("click", async () => {
      unlockNotificationSound();
      await runNewsGenAction(button.dataset.newsGenAction, button.dataset.newsType || null);
    });
  }
  document.getElementById("copyGeneratedButton")?.addEventListener("click", async () => {
    unlockNotificationSound();
    if (!state.newsGenResult?.content) {
      return;
    }
    try {
      await copyText(buildNewsGenCopyText(state.newsGenResult));
      state.activeTopTab = FEED_TAB;
      state.newsGenRequestState = { mode: null, loading: false, error: "" };
      await saveActiveTopTab(FEED_TAB);
      renderAuthedShell();
    } catch (error) {
      state.newsGenRequestState = {
        mode: "generate",
        newsType: state.newsGenResult.route || null,
        loading: false,
        error: error instanceof Error ? error.message : "复制失败"
      };
      renderAuthedShell();
    }
  });
}

async function handleLogin(event) {
  event.preventDefault();
  if (state.loginLoading) {
    return;
  }
  unlockNotificationSound();
  const email = document.getElementById("email").value;
  const password = document.getElementById("password").value;
  state.loginEmail = email;
  state.loginError = "";
  state.error = "";
  state.loginLoading = true;
  document.querySelector(".inlineError")?.remove();
  updateLoginFormLoading(true);
  try {
    state.session = await signInWithPassword(state.settings, email, password);
    state.loginLoading = false;
    await loadProfileAndFeed();
  } catch (error) {
    state.loginLoading = false;
    state.loginError = error instanceof Error ? error.message : "登录失败";
    render();
  }
}

async function maybePlaySound(nextItems) {
  if (!state.settings?.soundEnabled) {
    return;
  }
  if (document.visibilityState !== "visible") {
    return;
  }
  const previousIds = state.lastFeedIds;
  const newItems = nextItems.filter((item) => !previousIds.has(feedIdentity(item)));
  const candidates = newItems
    .map((item) => ({ item, soundKey: soundKeyForFeedItem(item) }))
    .filter((entry) => entry.soundKey);
  if (!candidates.length) {
    return;
  }
  candidates.sort((left, right) => (SOUND_PRIORITY[right.soundKey] || 0) - (SOUND_PRIORITY[left.soundKey] || 0));
  const selected = candidates[0];
  const profile = state.settings.soundProfiles?.[selected.soundKey];
  if (!profile?.enabled) {
    return;
  }
  const cooldownUntil = Number(state.soundCooldownUntilByKey[selected.soundKey] || 0);
  if (Date.now() < cooldownUntil) {
    return;
  }
  state.soundCooldownUntilByKey[selected.soundKey] = Date.now() + Number(profile.cooldownMs || 4000);
  await playNotificationSound({
    preset: profile.preset,
    volume: profile.volume
  });
}

async function refreshFeed(shouldSound) {
  try {
    const { items, feedState } = await withSessionRetry(async () => {
      const nextItems = normalizeVisibleFeedItems(await fetchFeedItems(state.settings, state.session, 500));
      const nextFeedState = await fetchFeedState(
        state.settings,
        state.session,
        nextItems.map((item) => item.feed_item_id)
      );
      return { items: nextItems, feedState: nextFeedState };
    });
    const nextIds = new Set(items.map(feedIdentity));
    const validKeys = new Set(items.map(feedKey));
    if (shouldSound) {
      await maybePlaySound(items);
    }
    state.feedItems = items;
    state.lastFeedIds = nextIds;
    state.feedState = feedState;
    state.expandedFeedKeys = new Set(
      [...state.expandedFeedKeys].filter((itemKey) => validKeys.has(itemKey))
    );
    state.error = "";
    if (state.activeTopTab === FEED_TAB) {
      renderAuthedShell();
    }
  } catch (error) {
    state.error = error instanceof Error ? error.message : "信息流刷新失败";
    if (state.session) {
      renderAuthedShell();
    } else {
      render();
    }
  }
}

async function loadProfileAndFeed() {
  state.loading = true;
  render();
  state.profile = await withSessionRetry(async () =>
    await fetchEditorProfile(state.settings, state.session)
  );
  if (!state.profile?.enabled) {
    await resetAuthState("当前账号未加入插件白名单或已被停用");
    return;
  }
  state.lastFeedIds = new Set();
  state.seenFeedKeys.clear();
  state.expandedFeedKeys.clear();
  await refreshFeed(false);
  state.loading = false;
  startPolling();
  renderAuthedShell();
}

function stopPolling() {
  if (state.pollTimer) {
    window.clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function startPolling() {
  stopPolling();
  const intervalMs = Math.max(10, Number(state.settings?.pollIntervalSeconds || 15)) * 1000;
  state.pollTimer = window.setInterval(async () => {
    await refreshFeed(true);
  }, intervalMs);
}

function render() {
  if (!state.settings?.pluginApiBaseUrl) {
    renderConfigGate();
    return;
  }
  if (!state.session) {
    renderLogin();
    return;
  }
  if (state.loading && !state.profile) {
    renderLoading();
    return;
  }
  renderAuthedShell();
}

async function boot() {
  state.settings = await getSettings();
  state.feedLaneRatios = await getFeedLaneRatios();
  state.panelSessionId = await getPanelSessionId();
  state.activeTopTab = sanitizeTopTab(await getActiveTopTab());
  state.newsGenDraft = sanitizeNewsGenDraft(await getNewsGenDraft());
  state.newsGenResult = await getNewsGenResult();
  if (!state.settings.pluginApiBaseUrl) {
    render();
    return;
  }
  state.session = await ensureAuthSession(state.settings);
  state.loading = Boolean(state.session);
  render();
  if (state.session) {
    await loadProfileAndFeed();
  }
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.session) {
    refreshFeed(false).catch(() => undefined);
  }
});

chrome.storage.onChanged.addListener(async (changes, areaName) => {
  if (areaName !== "local") {
    return;
  }
  if (changes.activeTopTab) {
    state.activeTopTab = sanitizeTopTab(changes.activeTopTab.newValue);
  }
  if (changes.newsGenDraft) {
    state.newsGenDraft = sanitizeNewsGenDraft(changes.newsGenDraft.newValue);
    state.newsGenRequestState = { mode: null, loading: false, error: "" };
  }
  if (changes.newsGenResult) {
    state.newsGenResult = changes.newsGenResult.newValue ?? null;
  }
  if (changes.feedLaneRatios) {
    state.feedLaneRatios = await getFeedLaneRatios();
  }
  const authConfigChanged = Boolean(changes.pluginApiBaseUrl);
  if (
    authConfigChanged ||
    changes.pollIntervalSeconds ||
    changes.textLensHotkey ||
    changes.soundEnabled ||
    changes.soundProfiles
  ) {
    state.settings = await getSettings();
    if (changes.textLensHotkey) {
      hideTextLens();
    }
    state.error = "";
    state.loginError = "";
    if (authConfigChanged) {
      stopPolling();
      state.session = await ensureAuthSession(state.settings);
      state.profile = null;
      state.feedItems = [];
      state.feedState = new Map();
      state.lastFeedIds = new Set();
      state.seenFeedKeys.clear();
      state.expandedFeedKeys.clear();
      if (state.session) {
        await loadProfileAndFeed();
        return;
      }
    }
  }
  if (state.session) {
    if (changes.pollIntervalSeconds) {
      startPolling();
    }
    renderAuthedShell();
  } else {
    render();
  }
});

boot().catch((error) => {
  state.error = error instanceof Error ? error.message : "插件初始化失败";
  state.loading = false;
  render();
});
