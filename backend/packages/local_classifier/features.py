"""Shared text normalization, tokenization, TF-IDF, and meta-feature extraction.

Used identically at offline training time and production inference time so feature
vectors never drift between training and serving.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any
from urllib.parse import urlsplit

import numpy as np

URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
CASHTAG_RE = re.compile(r"\$[A-Za-z][A-Za-z0-9_]{1,14}")
HEX_ADDR_RE = re.compile(r"\b0x[a-fA-F0-9]{10,}\b")
SOL_ADDR_RE = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
PERCENT_RE = re.compile(r"\d+(?:\.\d+)?\s*%")
MONEY_RE = re.compile(
    r"(?:\$\s*\d|\d+(?:\.\d+)?\s*(?:亿|万|百万|千万|billion|million|bn|mn|m\b|b\b|k\b|usd|usdt|usdc|btc|eth|sol))",
    re.IGNORECASE,
)
MENTION_RE = re.compile(r"@[A-Za-z0-9_]{1,15}")
HASHTAG_RE = re.compile(r"#[A-Za-z0-9_\u4e00-\u9fff]+")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")
# Token pattern matching both English words/tickers and Chinese 2-char/1-char n-grams.
WORD_TOKEN_RE = re.compile(r"\$[a-z][a-z0-9_]{0,14}|[a-z][a-z0-9_+#.-]{1,}|[\u4e00-\u9fff]{1}")

CRYPTO_HINT_RE = re.compile(
    r"(?:\b(?:btc|bitcoin|eth|ethereum|sol|solana|xrp|bnb|doge|usdt|usdc|tether|circle|stablecoin|"
    r"crypto|cryptocurrency|blockchain|web3|defi|dex|cex|nft|dao|airdrop|token|memecoin|onchain|"
    r"binance|coinbase|okx|bybit|kraken|hyperliquid|polymarket|sec|cftc|etf|staking|validator|"
    r"exploit|hack|hacked|drain|rug|bridge|wallet|whale|liquidat\w*|mainnet|testnet|tge|fdv|tvl)\b|"
    r"比特币|以太坊|加密|稳定币|区块链|链上|代币|空投|钱包|巨鲸|清算|被盗|攻击|漏洞|融资|"
    r"上线|币安|欧易|质押|主网|合约|交易所)",
    re.IGNORECASE,
)
FUNDING_HINT_RE = re.compile(
    r"(?:\b(?:raise[sd]?|raising|funding|round|seed|series\s+[a-d]|invest(?:ed|ment|ors?)|led\s+by|"
    r"acquir(?:e[sd]?|ition)|merger|valuation|fund|venture|vc|ipo|backed)\b|"
    r"融资|领投|参投|完成.*轮|种子轮|收购|估值|基金|投资|领衔)",
    re.IGNORECASE,
)
ONCHAIN_HINT_RE = re.compile(
    r"(?:0x[a-f0-9]{8,}|\b(?:whale|transfer(?:red)?|deposit(?:ed)?|withdraw(?:n|s)?|mint(?:ed)?|"
    r"burn(?:ed)?|liquidat(?:ed|ion)|exploit(?:ed)?|hack(?:ed)?|drain(?:ed)?|stolen|attack|"
    r"on-?chain|etherscan|arkham|lookonchain|peckshield|certik|slowmist|nansen|hyperliquid|"
    r"smart\s+money|address|wallet|treasury|unlock(?:ed)?|bridge|tvl)\b|"
    r"链上|地址|巨鲸|转入|转出|清算|被盗|攻击|漏洞|黑客|铸造|销毁|解锁|监测|监控|某地址|某巨鲸)",
    re.IGNORECASE,
)
TRUMP_HINT_RE = re.compile(
    r"(?:\b(?:trump|donald\s+trump|white\s+house|maga|tariff|tariffs|potus|mar-a-lago|trump\s+media|djt|wlfi)\b|"
    r"特朗普|川普|白宫|关税)",
    re.IGNORECASE,
)
AI_HINT_RE = re.compile(
    r"(?:\b(?:ai|artificial\s+intelligence|openai|anthropic|claude|chatgpt|gpt|gemini|deepseek|"
    r"nvidia|nvda|amd|tsmc|asml|broadcom|avgo|micron|intel|hbm|gpu|chip|chips|semiconductor|"
    r"data\s*center|llm|model|agent|inference|compute|robot|robotics|cuda|blackwell|foundry|wafer)\b|"
    r"人工智能|大模型|芯片|半导体|算力|晶圆|光刻|数据中心|英伟达|台积电|建厂|扩产|量产|财报|出口管制)",
    re.IGNORECASE,
)
EMOTION_HINT_RE = re.compile(
    r"(?:\b(?:gm|gn|wagmi|lfg|bullish|bearish|moon|pump|dump|rekt|fud|fomo|lol|lmao|haha|imo|ngmi)\b|"
    r"早安|晚安|起飞|冲啊|太牛|哈哈哈|笑死|无语|卧槽|暴富|梭哈)",
    re.IGNORECASE,
)
ACTION_VERB_RE = re.compile(
    r"(?:\b(?:launch(?:ed|es|ing)?|announce[sd]?|approv(?:e[sd]?|al)|file[sd]?|list(?:ed|s|ing)?|"
    r"partner(?:ed|s|ship)?|integrat(?:e[sd]?|ion)|report(?:ed|s)?|surge[sd]?|drop(?:ped|s)?|"
    r"ban(?:ned|s)?|sue[sd]?|settle[sd]?|charge[sd]?|fine[sd]?|arrest(?:ed)?|raise[sd]?|buy|sold|bought|"
    r"acquir(?:e[sd]?)|release[sd]?|open(?:ed|s)?|close[sd]?|halt(?:ed|s)?|suspend(?:ed|s)?)\b|"
    r"宣布|发布|推出|上线|获批|批准|提交|起诉|罚款|暂停|停止|收购|融资|上涨|下跌|增持|减持|回购|销毁|合作)",
    re.IGNORECASE,
)

META_FEATURE_NAMES: tuple[str, ...] = (
    "log_title_len",
    "log_content_len",
    "log_total_len",
    "cjk_ratio",
    "latin_ratio",
    "url_count",
    "cashtag_count",
    "hex_addr_count",
    "sol_addr_count",
    "number_count",
    "percent_count",
    "money_count",
    "mention_count",
    "hashtag_count",
    "exclamation_ratio",
    "question_mark",
    "has_crypto_hint",
    "has_funding_hint",
    "has_onchain_hint",
    "has_trump_hint",
    "has_ai_hint",
    "has_emotion_hint",
    "has_action_verb",
    "has_title",
    "is_x_article",
    "is_source_x",
    "is_source_blockbeats",
    "is_source_panews",
    "is_source_jinse",
    "is_source_nmm",
    "is_source_ai",
    "is_bloomberg",
)


def build_model_text(record: dict[str, Any], *, max_chars: int = 1800) -> str:
    """Build a compact bilingual text string matching training and serving."""
    title = " ".join(str(record.get("title") or "").split())
    content = " ".join(str(record.get("content") or "").split())
    source = str(record.get("source") or "").strip()
    site_name = str(record.get("site_display_name") or "").strip()
    author = str(record.get("author") or "").strip()
    parts: list[str] = []
    header_bits = [bit for bit in (source, site_name, author) if bit]
    if header_bits:
        parts.append(" | ".join(header_bits))
    if title:
        parts.append(title)
    if content:
        parts.append(content)
    return "\n".join(parts)[:max_chars]


def _extract_domain(url: str) -> str:
    if not url:
        return ""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def extract_meta_features(record: dict[str, Any]) -> np.ndarray:
    title = str(record.get("title") or "")
    content = str(record.get("content") or "")
    source = str(record.get("source") or "").strip().lower()
    site_key = str(record.get("site_key") or "").strip().lower()
    content_format = str(record.get("content_format") or "").strip().lower()
    combined = f"{title}\n{content}".strip()
    total_len = len(combined)
    denom = float(max(total_len, 1))
    cjk_count = len(CJK_RE.findall(combined))
    latin_count = len(LATIN_RE.findall(combined))
    excl_count = combined.count("!") + combined.count("！")

    vals = [
        math.log1p(len(title)),
        math.log1p(len(content)),
        math.log1p(total_len),
        cjk_count / denom,
        latin_count / denom,
        min(len(URL_RE.findall(combined)), 10) / 10.0,
        min(len(CASHTAG_RE.findall(combined)), 10) / 5.0,
        1.0 if HEX_ADDR_RE.search(combined) else 0.0,
        1.0 if SOL_ADDR_RE.search(combined) else 0.0,
        min(len(NUMBER_RE.findall(combined)), 20) / 10.0,
        min(len(PERCENT_RE.findall(combined)), 10) / 5.0,
        min(len(MONEY_RE.findall(combined)), 10) / 5.0,
        min(len(MENTION_RE.findall(combined)), 10) / 5.0,
        min(len(HASHTAG_RE.findall(combined)), 10) / 5.0,
        min(excl_count / denom * 10.0, 1.0),
        1.0 if ("?" in title or "？" in title) else 0.0,
        1.0 if CRYPTO_HINT_RE.search(combined) else 0.0,
        1.0 if FUNDING_HINT_RE.search(combined) else 0.0,
        1.0 if ONCHAIN_HINT_RE.search(combined) else 0.0,
        1.0 if TRUMP_HINT_RE.search(combined) else 0.0,
        1.0 if AI_HINT_RE.search(combined) else 0.0,
        1.0 if EMOTION_HINT_RE.search(combined) else 0.0,
        1.0 if ACTION_VERB_RE.search(combined) else 0.0,
        1.0 if title.strip() else 0.0,
        1.0 if content_format in {"x_article", "x_post_with_article"} else 0.0,
        1.0 if source == "x" else 0.0,
        1.0 if source == "blockbeats" else 0.0,
        1.0 if source == "panews" else 0.0,
        1.0 if source == "jinse" else 0.0,
        1.0 if source == "non_mainstream_media" else 0.0,
        1.0 if source == "ai_source" else 0.0,
        1.0 if site_key == "bloomberg_news" else 0.0,
    ]
    return np.asarray(vals, dtype=np.float32)


def tokenize_for_tfidf(record: dict[str, Any]) -> list[str]:
    """Produce deterministic bilingual tokens (unigrams + bigrams + domain/site tags)."""
    text = build_model_text(record, max_chars=1800).lower()
    text = URL_RE.sub(" ", text)
    raw_tokens = WORD_TOKEN_RE.findall(text)
    tokens: list[str] = []
    # Merge adjacent single CJK characters into bigrams while keeping English words.
    prev_cjk: str | None = None
    prev_word: str | None = None
    for tok in raw_tokens:
        is_cjk = len(tok) == 1 and "\u4e00" <= tok <= "\u9fff"
        if is_cjk:
            tokens.append(tok)
            if prev_cjk is not None:
                tokens.append(prev_cjk + tok)
            prev_cjk = tok
            prev_word = None
        else:
            tokens.append(tok)
            if prev_word is not None:
                tokens.append(f"{prev_word}_{tok}")
            prev_word = tok
            prev_cjk = None
    site_key = str(record.get("site_key") or "").strip().lower()
    if site_key:
        tokens.append(f"__site:{site_key}")
    source = str(record.get("source") or "").strip().lower()
    if source:
        tokens.append(f"__src:{source}")
    domain = _extract_domain(str(record.get("source_url") or ""))
    if domain:
        tokens.append(f"__dom:{domain}")
    return tokens


def compute_tfidf_dot(
    tokens: list[str],
    vocab: dict[str, int],
    idf: np.ndarray,
    weights: np.ndarray,
) -> np.ndarray:
    """Compute exact L2-normalized TF-IDF linear projection `weights @ x` with zero scipy dependency."""
    counts = Counter(t for t in tokens if t in vocab)
    if not counts:
        return np.zeros(weights.shape[0], dtype=np.float32)
    indices: list[int] = []
    values: list[float] = []
    sq_norm = 0.0
    for term, cnt in counts.items():
        idx = vocab[term]
        # sublinear_tf = 1 + log(tf)
        val = (1.0 + math.log(cnt)) * float(idf[idx])
        indices.append(idx)
        values.append(val)
        sq_norm += val * val
    if sq_norm <= 0.0:
        return np.zeros(weights.shape[0], dtype=np.float32)
    inv_norm = 1.0 / math.sqrt(sq_norm)
    idx_arr = np.asarray(indices, dtype=np.int32)
    val_arr = np.asarray(values, dtype=np.float32) * inv_norm
    return (weights[:, idx_arr] @ val_arr).astype(np.float32)
