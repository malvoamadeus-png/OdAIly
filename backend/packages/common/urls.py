from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


X_HOSTS = frozenset({"x.com", "twitter.com"})
X_SUBDOMAIN_PREFIXES = ("www.", "m.", "mobile.")
X_STATUS_PATH_RE = re.compile(
    r"^/(?P<user>[A-Za-z0-9_]{1,15}|i/web|i)/status/(?P<tweet_id>\d+)(?:/(?:photo|video)/\d+)?/?$",
    re.IGNORECASE,
)
TELEGRAM_HOSTS = frozenset({"t.me", "telegram.me"})
TELEGRAM_POST_PATH_RE = re.compile(
    r"^/(?:s/)?[A-Za-z0-9_]{4,}/(?P<post_id>\d+)/?$",
    re.IGNORECASE,
)

INTERNAL_MEDIA_DOMAINS = (
    "odaily.news",
    "panewslab.com",
    "theblockbeats.info",
    "blockbeats.info",
    "jinse.cn",
    "jinse.com",
)
MUTABLE_IDENTITY_DOMAINS = (
    "hyperbot.network",
)
DATA_DASHBOARD_DOMAINS = (
    "defillama.com",
    "coingecko.com",
    "coinmarketcap.com",
    "dexscreener.com",
    "birdeye.so",
    "gmgn.ai",
    "geckoterminal.com",
    "dextools.io",
    "dune.com",
    "tokenterminal.com",
    "artemis.xyz",
    "rwa.xyz",
    "l2beat.com",
    "ultrasound.money",
    "growthepie.xyz",
    "sosovalue.com",
    "coinglass.com",
    "farside.co.uk",
    "debank.com",
    "zapper.xyz",
    "nansen.ai",
    "arkm.com",
    "arkhamintelligence.com",
)
BLOCK_EXPLORER_DOMAINS = (
    "etherscan.io",
    "bscscan.com",
    "arbiscan.io",
    "basescan.org",
    "polygonscan.com",
    "solscan.io",
    "explorer.solana.com",
    "tronscan.org",
    "snowtrace.io",
    "sonicscan.org",
    "blockscout.com",
)
EDITORIAL_PATH_PREFIXES = (
    "/blog/",
    "/news/",
    "/research/",
    "/article/",
    "/articles/",
    "/post/",
    "/posts/",
    "/learn/",
    "/insights/",
)
IMMUTABLE_EXPLORER_PATH_RE = re.compile(r"^/(?:tx|txs|block|blocks)/[^/]+", re.IGNORECASE)
GENERIC_SECTION_PATHS = frozenset(
    {
        "/",
        "/zh",
        "/en",
        "/zh-cn",
        "/zh-tw",
        "/zh-hk",
        "/ja",
        "/ko",
        "/home",
        "/index",
        "/index.html",
        "/news",
        "/newsflash",
        "/latest",
        "/markets",
        "/prices",
        "/live",
        "/lives",
        "/feed",
        "/rss",
        "/blog",
        "/research",
    }
)
COMMON_TRACKING_QUERY_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "yclid",
        "igshid",
        "spm",
    }
)
X_TRACKING_QUERY_PARAMS = frozenset(
    {
        "s",
        "t",
        "ref_src",
        "ref_url",
        "cxt",
        "lang",
    }
)


def _host_matches_any(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def _normalize_host(raw_host: str | None) -> str:
    host = (raw_host or "").strip().casefold().rstrip(".")
    if not host:
        return ""
    if host.startswith("www."):
        host = host[4:]
    for prefix in X_SUBDOMAIN_PREFIXES:
        candidate = host.removeprefix(prefix)
        if candidate in X_HOSTS:
            return "x.com"
    if host in X_HOSTS:
        return "x.com"
    return host


def extract_x_status_ref(value: str | None) -> tuple[str, str] | None:
    """Return (username_or_i, tweet_id) for single X/Twitter status URLs."""
    if not value:
        return None
    try:
        parsed = urlsplit(str(value).strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    host = _normalize_host(parsed.hostname)
    if host != "x.com":
        return None
    match = X_STATUS_PATH_RE.match(parsed.path or "")
    if match is None:
        return None
    raw_user = match.group("user")
    username = "i" if raw_user.lower() in {"i", "i/web"} else raw_user
    tweet_id = match.group("tweet_id")
    return username, tweet_id


def is_external_url(value: str | None, *, blocked_host_markers: tuple[str, ...]) -> bool:
    if not value:
        return False
    try:
        parsed = urlsplit(str(value).strip())
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return False
    host = (parsed.hostname or "").casefold()
    if not host:
        return False
    return not any(marker in host for marker in blocked_host_markers)


def canonicalize_source_url(value: str | None) -> str | None:
    """Normalize HTTP(S) URLs for consistent cross-source comparison."""
    if not value:
        return None
    try:
        parsed = urlsplit(str(value).strip())
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.netloc:
        return None
    host = _normalize_host(parsed.hostname)
    if not host:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None

    x_status = extract_x_status_ref(str(value).strip())
    if x_status is not None:
        _username, tweet_id = x_status
        return f"https://x.com/i/status/{tweet_id}"

    netloc = f"[{host}]" if ":" in host else host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{netloc}:{port}"

    path = (parsed.path or "/").rstrip("/") or "/"
    excluded_params = COMMON_TRACKING_QUERY_PARAMS | (X_TRACKING_QUERY_PARAMS if host == "x.com" else frozenset())
    query = [
        (key, item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in excluded_params
    ]
    return urlunsplit(("https", netloc, path, urlencode(sorted(query)), ""))


def canonicalize_event_identity_url(value: str | None) -> str | None:
    """Return canonical URL only when it identifies a single immutable-ish source item.

    Mutable dashboards, account/profile pages, homepages, section listings,
    Telegram bot/channel invite links, block-explorer address pages, and
    internal newsflash domains return None so they never cause false-positive
    exact-URL merges or duplicate blocks.
    """
    canonical = canonicalize_source_url(value)
    if not canonical:
        return None
    parsed = urlsplit(canonical)
    host = (parsed.hostname or "").casefold()
    path = (parsed.path or "/").rstrip("/") or "/"
    path_lower = path.casefold()

    if not host or path_lower in GENERIC_SECTION_PATHS:
        return None
    if _host_matches_any(host, INTERNAL_MEDIA_DOMAINS):
        return None
    if _host_matches_any(host, MUTABLE_IDENTITY_DOMAINS):
        return None
    if host == "x.com":
        return canonical if extract_x_status_ref(canonical) is not None else None
    if _host_matches_any(host, TELEGRAM_HOSTS):
        return canonical if TELEGRAM_POST_PATH_RE.match(path) is not None else None
    if _host_matches_any(host, DATA_DASHBOARD_DOMAINS):
        return canonical if any(path_lower.startswith(prefix) for prefix in EDITORIAL_PATH_PREFIXES) else None
    if _host_matches_any(host, BLOCK_EXPLORER_DOMAINS):
        return canonical if IMMUTABLE_EXPLORER_PATH_RE.match(path) is not None else None
    return canonical


def same_source_url(left: str | None, right: str | None) -> bool:
    left_url = canonicalize_event_identity_url(left)
    right_url = canonicalize_event_identity_url(right)
    return bool(left_url and right_url and left_url == right_url)
