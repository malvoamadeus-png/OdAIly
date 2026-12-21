const BUTTON_SELECTOR = "[data-odaily-news-gen-button='true']";
const MESSAGE_TYPE = "ODAILY_NEWS_GEN_CAPTURED";
const LOGO_URL = "https://oss.odaily.top/image/logo-primary.svg";
const QUOTE_CARD_SELECTOR = "[data-testid='quoteTweet'], [data-slot='embedded-tweet-frame'], .embedded-tweet";
const TEXT_CONTAINER_SELECTOR = "div[data-testid='tweetText'], [id$='-text'], .letterforms-chirp";
const AUTHOR_CONTAINER_SELECTOR = "div[data-testid='User-Name'], [id$='-author']";
const ACTION_GROUP_MARKER_SELECTOR = "[data-engagement-action], [data-testid='reply'], [data-testid='retweet'], [data-testid='like']";
const RESERVED_PROFILE_SEGMENTS = new Set([
  "compose",
  "explore",
  "hashtag",
  "home",
  "i",
  "messages",
  "notifications",
  "privacy",
  "search",
  "settings",
  "tos"
]);
const TWITTER_EPOCH_MS = 1288834974657n;

function safeText(element) {
  return element?.textContent?.trim() || "";
}

function isInsideQuoteCard(element, root) {
  if (!element) {
    return false;
  }
  const quoteCard = element.closest(QUOTE_CARD_SELECTOR);
  return Boolean(quoteCard && (!root || root.contains(quoteCard)) && quoteCard !== root);
}

function extractTextFromContainer(element) {
  if (!element) {
    return "";
  }
  if (!element.querySelector("button")) {
    return safeText(element);
  }
  const clone = element.cloneNode(true);
  for (const button of clone.querySelectorAll("button")) {
    button.remove();
  }
  return safeText(clone);
}

function findPostTextElement(root) {
  for (const candidate of root.querySelectorAll(TEXT_CONTAINER_SELECTOR)) {
    if (isInsideQuoteCard(candidate, root)) {
      continue;
    }
    if (extractTextFromContainer(candidate)) {
      return candidate;
    }
  }
  for (const candidate of root.querySelectorAll("div.whitespace-pre-wrap[dir]")) {
    if (isInsideQuoteCard(candidate, root) || candidate.closest(AUTHOR_CONTAINER_SELECTOR)) {
      continue;
    }
    if (extractTextFromContainer(candidate)) {
      return candidate;
    }
  }
  return null;
}

function parseProfileHandle(href) {
  if (!href) {
    return null;
  }
  try {
    const baseHref = typeof window !== "undefined" ? window.location.href : "https://x.com/";
    const url = new URL(href, baseHref);
    if (!/^(?:www\.)?(?:x\.com|twitter\.com)$/i.test(url.hostname)) {
      return null;
    }
    const match = url.pathname.match(/^\/([A-Za-z0-9_]{1,15})\/?$/);
    if (!match || RESERVED_PROFILE_SEGMENTS.has(match[1].toLowerCase())) {
      return null;
    }
    return match[1];
  } catch {
    return null;
  }
}

function findHandle(userNameRoot) {
  if (!userNameRoot) {
    return "";
  }
  for (const span of userNameRoot.querySelectorAll("span")) {
    const text = safeText(span);
    if (text.startsWith("@")) {
      return text;
    }
  }
  return "";
}

function extractAuthorInfo(root) {
  const authorRoots = [...root.querySelectorAll(AUTHOR_CONTAINER_SELECTOR)].filter(
    (node) => !isInsideQuoteCard(node, root)
  );
  if (authorRoots.length > 0) {
    const userNameRoot = authorRoots[0];
    const authorHandle = findHandle(userNameRoot);
    let authorDisplayName = safeText(userNameRoot.querySelector("a[role='link'] span"));
    if (!authorDisplayName) {
      for (const link of userNameRoot.querySelectorAll("a[href]")) {
        const text = safeText(link);
        if (text && !text.startsWith("@")) {
          authorDisplayName = text;
          break;
        }
      }
    }
    return {
      authorDisplayName,
      authorHandle
    };
  }

  let handleAnchor = null;
  let parsedHandle = "";
  for (const link of root.querySelectorAll("a[href]")) {
    if (isInsideQuoteCard(link, root) || link.closest(TEXT_CONTAINER_SELECTOR)) {
      continue;
    }
    const candidateHandle = parseProfileHandle(link.getAttribute("href") || link.href);
    const linkText = safeText(link);
    if (candidateHandle && linkText.startsWith("@")) {
      handleAnchor = link;
      parsedHandle = candidateHandle;
      break;
    }
  }

  if (!handleAnchor) {
    return {
      authorDisplayName: "",
      authorHandle: ""
    };
  }

  const authorHandle = safeText(handleAnchor);
  const expectedLower = parsedHandle.toLowerCase();
  const headerScope =
    handleAnchor.closest("div.flex.flex-col, div.flex.items-center")?.parentElement || root;

  let authorDisplayName = "";
  for (const link of headerScope.querySelectorAll("a[href]")) {
    if (
      link === handleAnchor ||
      isInsideQuoteCard(link, root) ||
      link.closest(TEXT_CONTAINER_SELECTOR)
    ) {
      continue;
    }
    const linkHandle = parseProfileHandle(link.getAttribute("href") || link.href);
    const linkText = safeText(link);
    if (linkHandle && linkHandle.toLowerCase() === expectedLower && linkText && !linkText.startsWith("@")) {
      authorDisplayName = linkText;
      break;
    }
  }

  return {
    authorDisplayName,
    authorHandle
  };
}

function parseStatusLink(value) {
  if (!value) {
    return null;
  }
  try {
    const baseHref = typeof window !== "undefined" ? window.location.href : "https://x.com/";
    const url = new URL(value, baseHref);
    if (!/^(?:www\.)?(?:x\.com|twitter\.com)$/i.test(url.hostname)) {
      return null;
    }
    const match = url.pathname.match(/^\/([A-Za-z0-9_]+)\/status\/(\d+)\/?$/);
    if (!match) {
      return null;
    }
    return {
      url: `https://x.com/${match[1]}/status/${match[2]}`,
      authorHandle: match[1],
      postId: match[2]
    };
  } catch {
    return null;
  }
}

function resolvePostedAt(root, postId) {
  for (const time of root.querySelectorAll("time")) {
    if (isInsideQuoteCard(time, root)) {
      continue;
    }
    const datetime = time.getAttribute("datetime");
    if (datetime) {
      return datetime;
    }
  }
  if (postId && /^\d{15,22}$/.test(postId)) {
    try {
      const ms = Number((BigInt(postId) >> 22n) + TWITTER_EPOCH_MS);
      if (Number.isFinite(ms) && ms > 1288834974657 && ms < 4102444800000) {
        return new Date(ms).toISOString();
      }
    } catch {
      return null;
    }
  }
  return null;
}

function extractQuotedPosts(tweet) {
  const quoteCards = [...tweet.querySelectorAll(QUOTE_CARD_SELECTOR)].filter(
    (card) => !card.parentElement?.closest(QUOTE_CARD_SELECTOR)
  );
  return quoteCards.slice(0, 8).flatMap((card) => {
    const text = extractTextFromContainer(findPostTextElement(card));
    if (!text) {
      return [];
    }

    const { authorDisplayName, authorHandle } = extractAuthorInfo(card);
    const normalizedHandle = authorHandle.replace(/^@/, "");
    const rawUrl =
      card.getAttribute("data-href") ||
      card.querySelector("time")?.closest("a")?.getAttribute("href") ||
      card.querySelector("a[href*='/status/']")?.getAttribute("href") ||
      "";
    const parsedLink = parseStatusLink(rawUrl);
    const postId = parsedLink?.postId || rawUrl.match(/status\/(\d+)/)?.[1] || null;
    const postUrl = parsedLink?.url || null;

    return [{
      relation: "quote",
      post_id: postId,
      post_text: text,
      post_url: postUrl,
      author_display_name: authorDisplayName || null,
      author_handle: normalizedHandle || null,
      posted_at: resolvePostedAt(card, postId)
    }];
  });
}

function findCurrentPostLink(tweet, authorHandle) {
  const candidates = [];
  const wrapperDataHref = tweet.closest("[role='article'][data-href]")?.getAttribute("data-href");
  if (wrapperDataHref) {
    candidates.push(wrapperDataHref);
  }

  for (const time of tweet.querySelectorAll("time")) {
    if (isInsideQuoteCard(time, tweet)) {
      continue;
    }
    const link = time.closest("a");
    if (link) {
      candidates.push(link.getAttribute("href") || link.href);
    }
  }

  for (const link of tweet.querySelectorAll("a[id$='-time'], a[aria-current='page'][href*='/status/'], a[data-base-ui-tooltip-trigger][href*='/status/']")) {
    if (isInsideQuoteCard(link, tweet) || link.closest(TEXT_CONTAINER_SELECTOR)) {
      continue;
    }
    candidates.push(link.getAttribute("href") || link.href);
  }

  for (const link of tweet.querySelectorAll("a[href*='/status/']")) {
    if (isInsideQuoteCard(link, tweet) || link.closest(TEXT_CONTAINER_SELECTOR)) {
      continue;
    }
    candidates.push(link.getAttribute("href") || link.href);
  }

  if (typeof window !== "undefined") {
    candidates.push(window.location.href);
  }

  const expectedHandle = authorHandle.replace(/^@/, "").toLowerCase();
  for (const candidate of candidates) {
    const parsed = parseStatusLink(candidate);
    if (parsed && (!expectedHandle || parsed.authorHandle.toLowerCase() === expectedHandle)) {
      return parsed;
    }
  }
  return null;
}

function extractTweetPayload(tweet) {
  const text = extractTextFromContainer(findPostTextElement(tweet));
  if (!text) {
    return null;
  }

  const { authorDisplayName, authorHandle } = extractAuthorInfo(tweet);
  const postLink = findCurrentPostLink(tweet, authorHandle);
  const postedAt = resolvePostedAt(tweet, postLink?.postId || null);

  return {
    source_type: "x_post",
    platform: "x",
    post_text: text,
    post_url: postLink?.url || null,
    post_id: postLink?.postId || null,
    author_display_name: authorDisplayName || null,
    author_handle: authorHandle || null,
    posted_at: postedAt,
    context_posts: extractQuotedPosts(tweet)
  };
}

function findActionBar(tweet) {
  const groups = [...tweet.querySelectorAll("div[role='group']")].filter(
    (group) => !isInsideQuoteCard(group, tweet)
  );
  if (groups.length === 0) {
    return null;
  }
  const matched = groups.find(
    (group) =>
      group.id.endsWith("-counts") || Boolean(group.querySelector(ACTION_GROUP_MARKER_SELECTOR))
  );
  return matched || groups[groups.length - 1];
}

function findActionBarMountTarget(actions) {
  for (const child of actions.children) {
    if (
      child.tagName === "DIV" &&
      (child.classList.contains("shrink-0") || child.querySelector("[data-engagement-action='share']"))
    ) {
      return child;
    }
  }
  return actions;
}

function addButtonToTweet(tweet) {
  const existing = [...tweet.querySelectorAll(BUTTON_SELECTOR)].some(
    (node) => !isInsideQuoteCard(node, tweet)
  );
  if (existing) {
    return;
  }
  const actions = findActionBar(tweet);
  if (!actions) {
    return;
  }

  const button = document.createElement("button");
  button.type = "button";
  button.title = "抽取到 OdAIly 快讯生成";
  button.setAttribute("aria-label", "抽取到 OdAIly 快讯生成");
  button.setAttribute("data-odaily-news-gen-button", "true");
  button.style.display = "inline-flex";
  button.style.alignItems = "center";
  button.style.justifyContent = "center";
  button.style.width = "28px";
  button.style.height = "28px";
  button.style.padding = "0";
  button.style.margin = "0 2px";
  button.style.border = "none";
  button.style.background = "transparent";
  button.style.borderRadius = "9999px";
  button.style.cursor = "pointer";
  button.style.flexShrink = "0";
  button.style.verticalAlign = "middle";

  const icon = document.createElement("img");
  icon.src = LOGO_URL;
  icon.alt = "Odaily";
  icon.style.width = "18.75px";
  icon.style.height = "18.75px";
  icon.style.borderRadius = "50%";
  icon.style.display = "block";
  icon.style.pointerEvents = "none";
  button.appendChild(icon);

  button.addEventListener("pointerdown", (event) => {
    event.stopPropagation();
  });

  button.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    const payload = extractTweetPayload(tweet);
    if (!payload) {
      return;
    }
    chrome.runtime.sendMessage({
      type: MESSAGE_TYPE,
      payload
    }).catch(() => undefined);
  });

  findActionBarMountTarget(actions).appendChild(button);
}

function findPostContainers(root = document) {
  return [...root.querySelectorAll("article[data-testid='tweet'], article")].filter((article) => {
    if (isInsideQuoteCard(article, null)) {
      return false;
    }
    if (article.parentElement?.closest("article")) {
      return false;
    }
    return Boolean(findActionBar(article));
  });
}

function scanTweets() {
  for (const tweet of findPostContainers(document)) {
    addButtonToTweet(tweet);
  }
}

if (typeof document !== "undefined" && document.body) {
  const observer = new MutationObserver(() => {
    scanTweets();
  });

  observer.observe(document.body, { childList: true, subtree: true });
  scanTweets();
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    addButtonToTweet,
    extractAuthorInfo,
    extractQuotedPosts,
    extractTweetPayload,
    findActionBar,
    findCurrentPostLink,
    findPostContainers,
    parseStatusLink,
    resolvePostedAt,
    scanTweets
  };
}
