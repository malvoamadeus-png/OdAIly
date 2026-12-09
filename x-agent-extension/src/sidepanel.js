import { initialState, mergePage, migrateState, visibleItems, unreadCounts } from "./feed-state.js";

const STORAGE_KEY = "xAgentFeedV1";
const POLL_INTERVAL = 2000;
const feed = document.getElementById("feed");
const connectionDot = document.getElementById("connection-dot");
const connectionStatus = document.getElementById("connection-status");
const open = new Set();
const sourceCache = new Map();
let state = initialState();
let config;
let running = false;
let timer;
let failures = 0;
let connected = false;
let renderedMinute = -1;

function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function link(label, url) {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:") return null;
    const anchor = element("a", "", label);
    anchor.href = parsed.href;
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    return anchor;
  } catch { return null; }
}

function sameTarget(target, name, ticker) {
  const keys = [name, ticker].filter(Boolean).flatMap(value => {
    const label = String(value).trim().toLocaleLowerCase();
    const base = label.split("(", 1)[0].trim();
    const code = label.match(/(?:^|:|\()\s*([a-z0-9.\-]+)\)?$/)?.[1];
    return [label, base, code].filter(Boolean);
  });
  const label = String(target || "").trim().toLocaleLowerCase();
  const base = label.split("(", 1)[0].trim();
  const code = label.match(/(?:^|:|\()\s*([a-z0-9.\-]+)\)?$/)?.[1];
  return keys.includes(label) || keys.includes(base) || Boolean(code && keys.includes(code));
}

function timeLabel(value) {
  if (!value) return "";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  const mins = Math.max(0, Math.floor((Date.now() - date.getTime()) / 60000));
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(date);
}

function section(parent, title, value) {
  if (!value || (Array.isArray(value) && !value.length)) return;
  const block = element("section");
  block.append(element("h3", "", title), element("p", "detail-line", Array.isArray(value) ? value.join("\n") : String(value)));
  parent.append(block);
}

function badge(label, direction = "") {
  const tone = /偏多|受益|做多|看多|买入/.test(direction) ? " up" : /偏空|受损|做空|看空/.test(direction) ? " down" : "";
  return element("span", `asset${tone}`, label);
}

function assetSummary(card, item) {
  const assets = element("div", "assets");
  if (item.kind === "lead") {
    const primary = item.playbook?.mode === "deep_playbook" ? item.playbook.primary_bet : null;
    if (primary?.target || primary?.ticker) {
      const primaryName = primary.ticker || primary.target;
      assets.append(badge(`${primaryName} ${primary.direction || ""}`.trim(), primary.direction));
    }
    let shown = 0;
    for (const asset of item.assets || []) {
      const name = asset.ticker || asset.name;
      const matchesPrimary = primary && [asset.ticker, asset.name].some(value =>
        value && sameTarget(String(value), primary.target || "", primary.ticker || "")
      );
      if (name && !matchesPrimary && shown < 2) {
        assets.append(badge(`${name} ${asset.direction || ""}`.trim(), asset.direction));
        shown += 1;
      }
    }
  } else if (item.kind === "call") {
    if (item.ticker) assets.append(badge(item.ticker));
    if (item.directPromotion?.stance) assets.append(badge(item.directPromotion.stance, item.directPromotion.stance));
    if (item.operationAdvice) assets.append(badge("操作建议"));
    if (item.chain) assets.append(badge(item.chain));
  }
  if (assets.childElementCount) card.append(assets);
}

function leadDetails(details, item) {
  const playbook = item.playbook;
  const isDeepPlaybook = playbook?.mode === "deep_playbook";
  if (isDeepPlaybook) {
    const primary = playbook.primary_bet || {};
    const stage = (playbook.staged_playbook || []).find(row =>
      !(primary.target && row.targets?.every(target => sameTarget(target, primary.target, primary.ticker || "")))
    );
    if (stage) section(details, "下一步观察", [stage.current_status, stage.targets?.join("、"), stage.logic].filter(Boolean));
  } else {
    section(details, "驱动逻辑", item.logic);
    section(details, "必要条件", item.conditions);
    const asset = (item.assets || [])[0];
    if (asset) section(details, "直接标的", [asset.name, asset.ticker, asset.direction, asset.relation].filter(Boolean));
  }
  const sources = element("section");
  sources.append(element("h3", "", "原始来源"));
  const cached = sourceCache.get(item.id);
  if (cached?.revision === item.revision && cached.error) {
    const retry = element("button", "quiet", "来源加载失败，点击重试");
    retry.addEventListener("click", () => { sourceCache.delete(item.id); loadSources(item); });
    sources.append(retry);
  } else if (cached?.revision === item.revision && cached.sources) {
    for (const source of cached.sources.slice(0, 3)) {
      const block = element("div", "source");
      const label = [source.author ? `@${source.author}` : "原帖", timeLabel(source.postedAt)].filter(Boolean).join(" · ");
      block.append(link(label, source.url) || element("span", "muted", label));
      if (source.text) {
        const original = element("details");
        original.append(element("summary", "", "查看原帖内容"), element("p", "", source.text));
        block.append(original);
      }
      sources.append(block);
    }
    if (!cached.sources.length) sources.append(element("p", "muted", "暂无原帖链接"));
  } else {
    sources.append(element("p", "muted", "正在加载来源…"));
    if (cached?.revision !== item.revision) loadSources(item);
  }
  details.append(sources);
}

function callDetails(details, item) {
  const operation = item.operationAdvice;
  section(details, "作者观点", item.directPromotion?.logic);
  if (operation) {
    for (const [label, key] of [["操作建议", "action"], ["操作路径", "route"], ["获利来源", "profit_source"], ["作者声称收益（未核实）", "claimed_return"], ["费用", "fees"], ["限制", "constraints"], ["风险", "risks"], ["有效时段", "valid_until"]]) section(details, label, operation[key]);
  }
  section(details, "合约地址", item.contractAddress);
  const official = link("项目官网", item.officialUrl);
  if (official) details.append(official);
  section(details, "原帖内容", item.sourceText);
  const source = link("打开 X 原帖 ↗", item.sourceUrl);
  if (source) details.append(source);
}

function playbookTrigger(item) {
  const playbook = item.kind === "lead" && item.playbook?.mode === "deep_playbook" ? item.playbook : null;
  if (!playbook) return null;
  const summary = playbook.event_summary?.trim() || item.sourceClaims?.find(claim => claim.kind === "post" && claim.text?.trim())?.text.trim() || "";
  const title = playbook.event_title?.trim();
  if (title) return { title, summary: summary === title ? "" : summary };
  return { title: summary.split(/[。！？；;\n]/, 1)[0].trim() || "深度剧本", summary: "" };
}

function card(item) {
  const trigger = playbookTrigger(item);
  const entry = element("article", `entry${item.unread ? " unread" : ""}`);
  entry.dataset.itemId = item.id;
  const meta = element("div", "meta");
  const category = element("div");
  const categoryLabel = item.kind === "lead" ? "投资线索" : item.kind === "call" ? "按头操作" : "聚合新闻";
  category.append(element("span", `category ${item.kind}`, categoryLabel));
  const tag = item.kind === "lead"
    ? (item.playbook?.mode === "deep_playbook" ? "深度剧本" : item.revision > 1 ? "线索更新" : "新线索")
    : item.kind === "call"
      ? [item.directPromotion ? "直接推介" : "", item.operationAdvice ? "操作建议" : ""].filter(Boolean).join(" / ")
      : (item.channel || "");
  if (tag) category.append(element("span", "tag", ` · ${tag}`));
  meta.append(category, element("time", "", timeLabel(item.occurredAt)));
  if (item.kind === "aggregate") {
    const headline = element("h2", "aggregate-title");
    const titleText = item.title || "聚合新闻";
    const titleLink = link(titleText, item.sourceUrl);
    if (titleLink) {
      titleLink.dataset.readOnClick = "true";
      headline.append(titleLink);
    } else {
      headline.textContent = titleText;
    }
    entry.append(meta, headline);
  } else {
    entry.append(meta, element("h2", "", trigger?.title || item.title || "未命名标的"));
    if (trigger?.summary) entry.append(element("p", "event-summary", trigger.summary));
    assetSummary(entry, item);
  }
  if (item.kind === "lead") {
    entry.append(element("p", "lead-call", item.playbook?.headline_call || item.logic || ""));
    if (!trigger) {
      const grades = {high:"高", medium:"中", low:"低", unknown:"待判断"};
      const judgments = [...new Set((item.assets || []).map(a => a.assessment).filter(Boolean).map(a => `影响${grades[a.impact] || "待判断"} · 把握${grades[a.confidence] || "待判断"}`))];
      const conditions = [...judgments, item.conditions].filter(Boolean);
      if (conditions.length) entry.append(element("div", "conditions", conditions.join("；")));
    }
  } else if (item.kind === "call") {
    if (item.directPromotion?.logic) entry.append(element("p", "", `作者观点 · ${item.directPromotion.logic}`));
    if (item.operationAdvice) {
      const op = item.operationAdvice;
      entry.append(element("p", "", [op.action, op.profit_source ? `获利来源 ${op.profit_source}` : ""].filter(Boolean).join("；")));
      if (op.claimed_return) entry.append(element("div", "conditions", `作者声称收益（未核实） ${op.claimed_return}`));
      if (op.valid_until || op.constraints || op.risks) entry.append(element("div", "conditions", [op.valid_until, op.constraints, op.risks].filter(Boolean).join("；")));
    }
  }
  const actions = element("div", "actions");
  if (item.kind === "aggregate") {
    const sourceLink = link("Telegram 原文 ↗", item.sourceUrl);
    if (sourceLink) sourceLink.dataset.readOnClick = "true";
    actions.append(sourceLink || element("span", "", item.channel || "聚合新闻"));
  } else {
    const sourceLabel = item.kind === "lead" ? "事件分析 · 原帖见详情" : `@${item.account || ""} · ${timeLabel(item.postedAt)}`;
    actions.append(item.kind === "call" ? (link(sourceLabel, item.sourceUrl) || element("span", "", sourceLabel)) : element("span", "", sourceLabel));
  }
  const buttons = element("div");
  if (item.kind === "aggregate") {
    if (item.unread) {
      const readButton = element("button", "", "标为已读");
      readButton.dataset.action = "mark-read";
      buttons.append(readButton);
    }
  } else {
    const detailButton = element("button", "", open.has(item.id) ? "收起 ▴" : "详情 ▾");
    detailButton.dataset.action = "detail";
    detailButton.setAttribute("aria-expanded", String(open.has(item.id)));
    buttons.append(detailButton);
  }
  const saveButton = element("button", `save${item.saved ? " saved" : ""}`, item.saved ? "★" : "☆");
  saveButton.dataset.action = "save";
  saveButton.setAttribute("aria-label", item.saved ? "取消收藏" : "收藏");
  buttons.append(saveButton);
  actions.append(buttons);
  entry.append(actions);
  if (item.kind !== "aggregate" && open.has(item.id)) {
    const details = element("div", "detail");
    if (item.kind === "lead") leadDetails(details, item); else callDetails(details, item);
    entry.append(details);
  }
  return entry;
}

function render() {
  renderedMinute = Math.floor(Date.now() / 60000);
  const counts = unreadCounts(state);
  for (const button of document.querySelectorAll("[data-tab]")) {
    button.setAttribute("aria-pressed", String(button.dataset.tab === state.tab));
    button.querySelector("span").textContent = counts[button.dataset.tab] || "";
  }
  for (const button of document.querySelectorAll("[data-filter]")) button.setAttribute("aria-pressed", String(button.dataset.filter === state.filter));
  const anchor = feed.scrollTop > 20 ? [...feed.children].find(node => node.getBoundingClientRect().bottom >= feed.getBoundingClientRect().top && node.dataset.itemId) : null;
  const anchorTop = anchor?.getBoundingClientRect().top;
  const items = visibleItems(state, open);
  feed.replaceChildren(...items.map(card));
  if (!items.length) feed.append(element("div", "empty", state.filter === "saved" ? "暂无收藏" : state.filter === "unread" ? "暂无未读消息" : connected ? "最近 24 小时暂无消息" : "等待连接…"));
  if (anchor) {
    const next = [...feed.children].find(node => node.dataset.itemId === anchor.dataset.itemId);
    if (next) feed.scrollTop += next.getBoundingClientRect().top - anchorTop;
  }
  chrome.action.setBadgeText({text: counts.all ? String(Math.min(99, counts.all)) : ""}).catch(console.error);
}

async function changeState(transform) {
  await navigator.locks.request(STORAGE_KEY, async () => {
    const stored = await chrome.storage.local.get(STORAGE_KEY);
    const current = stored[STORAGE_KEY] || initialState();
    const next = transform(current);
    if (next !== current) await chrome.storage.local.set({[STORAGE_KEY]: next});
    state = next;
  });
}

async function request(path) {
  const response = await fetch(`${config.apiBase}${path}`, {
    headers: {Authorization: `Bearer ${config.token}`}, cache: "no-store", signal: AbortSignal.timeout(8000)
  });
  if (!response.ok) throw new Error(response.status === 401 ? "访问凭据无效" : `服务暂不可用（${response.status}）`);
  return response.json();
}

async function loadSources(item) {
  sourceCache.set(item.id, {revision: item.revision});
  try {
    const result = await request(`/sources?lead_id=${encodeURIComponent(item.leadId)}`);
    if (sourceCache.get(item.id)?.revision === item.revision) sourceCache.set(item.id, {revision: item.revision, sources: result.sources || []});
  } catch {
    if (sourceCache.get(item.id)?.revision === item.revision) sourceCache.set(item.id, {revision: item.revision, error: true});
  }
  if (open.has(item.id)) render();
}

async function poll() {
  if (running || !config) return;
  running = true;
  clearTimeout(timer);
  try {
    let page;
    do {
      const query = state.cursor === null ? "" : `?after=${encodeURIComponent(state.cursor)}`;
      page = await request(`/items${query}`);
      if (!Array.isArray(page.items) || !/^\d+$/.test(page.cursor)) throw new Error("响应格式错误");
      await changeState(current => mergePage(current, page));
      if (page.items.length || !connected || renderedMinute !== Math.floor(Date.now() / 60000)) render();
    } while (page.hasMore);
    connected = true;
    failures = 0;
    connectionDot.className = "dot ok";
    connectionStatus.textContent = "实时接收";
    document.getElementById("last-sync").textContent = "刚刚同步";
    if (!visibleItems(state, open).length) render();
  } catch (error) {
    connected = false;
    failures += 1;
    connectionDot.className = "dot error";
    connectionStatus.textContent = error.message === "访问凭据无效" ? "访问凭据无效" : "连接中断，自动重试";
    document.getElementById("last-sync").textContent = error.message;
  } finally {
    running = false;
    timer = setTimeout(poll, failures ? Math.min(30000, POLL_INTERVAL * 2 ** Math.min(failures, 4)) : POLL_INTERVAL);
  }
}

feed.addEventListener("click", async event => {
  const readLink = event.target.closest("a[data-read-on-click]");
  if (readLink) {
    const id = readLink.closest("[data-item-id]")?.dataset.itemId;
    if (id && state.items.some(item => item.id === id && item.unread)) {
      await changeState(current => ({...current, items: current.items.map(item => item.id === id ? {...item, unread: false} : item)}));
      render();
    }
    return;
  }
  const button = event.target.closest("button[data-action]");
  const id = button?.closest("[data-item-id]")?.dataset.itemId;
  if (!id) return;
  if (button.dataset.action === "detail") {
    if (open.has(id)) open.delete(id);
    else {
      open.add(id);
      await changeState(current => ({...current, items: current.items.map(item => item.id === id ? {...item, unread: false} : item)}));
    }
  } else if (button.dataset.action === "mark-read") {
    await changeState(current => ({...current, items: current.items.map(item => item.id === id ? {...item, unread: false} : item)}));
  } else if (button.dataset.action === "save") {
    await changeState(current => ({...current, items: current.items.map(item => item.id === id ? {...item, saved: !item.saved} : item)}));
  }
  render();
});

for (const button of document.querySelectorAll("[data-tab], [data-filter]")) button.addEventListener("click", async () => {
  await changeState(current => ({...current, ...(button.dataset.tab ? {tab: button.dataset.tab} : {filter: button.dataset.filter})}));
  feed.scrollTop = 0;
  render();
});
document.getElementById("mark-read").addEventListener("click", async () => {
  await changeState(current => ({...current, items: current.items.map(item => ({...item, unread: false}))}));
  open.clear();
  render();
});
document.getElementById("refresh").addEventListener("click", poll);
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes[STORAGE_KEY]?.newValue) {
    state = changes[STORAGE_KEY].newValue;
    render();
  }
});

async function start() {
  const stored = await chrome.storage.local.get(STORAGE_KEY);
  const previousState = stored[STORAGE_KEY] || initialState();
  state = migrateState(previousState);
  if (state !== previousState) await chrome.storage.local.set({[STORAGE_KEY]: state});
  render();
  try {
    config = (await import("./config.local.js")).config;
  } catch {
    connectionStatus.textContent = "安装包未初始化";
    document.getElementById("last-sync").textContent = "运行 prepare.py 后重新加载插件";
    return;
  }
  poll();
}

start().catch(error => { connectionStatus.textContent = error.message; });
