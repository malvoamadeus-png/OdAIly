const BUTTON_SELECTOR = "[data-odaily-news-gen-button='true']";
const MESSAGE_TYPE = "ODAILY_NEWS_GEN_CAPTURED";
const LOGO_URL = "https://oss.odaily.top/image/logo-primary.svg";

function safeText(element) {
  return element?.textContent?.trim() || "";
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

function extractQuotedPosts(tweet) {
  const quoteCards = [...tweet.querySelectorAll("[data-testid='quoteTweet']")];
  return quoteCards.slice(0, 8).flatMap((card) => {
    const text = safeText(card.querySelector("div[data-testid='tweetText']"));
    if (!text) {
      return [];
    }

    const userNameRoot = card.querySelector("div[data-testid='User-Name']");
    const authorHandle = findHandle(userNameRoot).replace(/^@/, "");
    const timeLink = card.querySelector("time")?.closest("a");
    const postUrl = timeLink?.href || "";
    const postIdMatch = postUrl.match(/status\/(\d+)/);

    return [{
      relation: "quote",
      post_id: postIdMatch?.[1] || null,
      post_text: text,
      post_url: postUrl || null,
      author_display_name: safeText(userNameRoot?.querySelector("a[role='link'] span")) || null,
      author_handle: authorHandle || null,
      posted_at: card.querySelector("time")?.getAttribute("datetime") || null
    }];
  });
}

function parseStatusLink(value) {
  if (!value) {
    return null;
  }
  try {
    const url = new URL(value, window.location.href);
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

function findCurrentPostLink(tweet, authorHandle) {
  const candidates = [];
  const currentTimes = [...tweet.querySelectorAll("time")].filter((time) => {
    if (time.closest("[data-testid='quoteTweet']")) {
      return false;
    }
    const owner = time.closest("article[data-testid='tweet']");
    return !owner || owner === tweet;
  });
  for (const time of currentTimes) {
    const link = time.closest("a");
    if (link) {
      candidates.push(link.href || link.getAttribute("href"));
    }
  }
  for (const link of tweet.querySelectorAll("a[href*='/status/']")) {
    if (link.closest("[data-testid='quoteTweet']")) {
      continue;
    }
    const owner = link.closest("article[data-testid='tweet']");
    if (owner && owner !== tweet) {
      continue;
    }
    candidates.push(link.href || link.getAttribute("href"));
  }
  candidates.push(window.location.href);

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
  const text = safeText(tweet.querySelector("div[data-testid='tweetText']"));
  if (!text) {
    return null;
  }

  const userNameRoot = tweet.querySelector("div[data-testid='User-Name']");
  const authorDisplayName = safeText(userNameRoot?.querySelector("a[role='link'] span"));
  const authorHandle = findHandle(userNameRoot);
  const postLink = findCurrentPostLink(tweet, authorHandle);
  const currentTime = [...tweet.querySelectorAll("time")].find((time) => {
    if (time.closest("[data-testid='quoteTweet']")) {
      return false;
    }
    const owner = time.closest("article[data-testid='tweet']");
    return !owner || owner === tweet;
  });
  const postedAt = currentTime?.getAttribute("datetime") || "";

  return {
    source_type: "x_post",
    platform: "x",
    post_text: text,
    post_url: postLink?.url || null,
    post_id: postLink?.postId || null,
    author_display_name: authorDisplayName || null,
    author_handle: authorHandle || null,
    posted_at: postedAt || null,
    context_posts: extractQuotedPosts(tweet)
  };
}

function addButtonToTweet(tweet) {
  if (tweet.querySelector(BUTTON_SELECTOR)) {
    return;
  }
  const actions = tweet.querySelector("div[role='group']");
  if (!actions) {
    return;
  }

  const button = document.createElement("img");
  button.src = LOGO_URL;
  button.alt = "Odaily";
  button.title = "抽取到 OdAIly 快讯生成";
  button.setAttribute("data-odaily-news-gen-button", "true");
  button.style.width = "18.75px";
  button.style.height = "18.75px";
  button.style.margin = "auto 10px";
  button.style.border = "none";
  button.style.borderRadius = "50%";
  button.style.cursor = "pointer";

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

  actions.appendChild(button);
}

function scanTweets() {
  for (const tweet of document.querySelectorAll("article[data-testid='tweet']")) {
    addButtonToTweet(tweet);
  }
}

const observer = new MutationObserver(() => {
  scanTweets();
});

observer.observe(document.body, { childList: true, subtree: true });
scanTweets();
