"""Search features for PostgreSQL investment event recall."""

import re
import unicodedata
from collections.abc import Mapping
from hashlib import sha256
from urllib.parse import parse_qsl, urlencode, urlsplit


MATERIAL_RECALL_HOURS = 12
LEAD_RECALL_DAYS = 30
MATERIAL_RECALL_LIMIT = 20
LEAD_RECALL_LIMIT = 8

_URL_RE = re.compile(r"https?://[^\s<>\"，。；）]+", re.I)
_WORD_RE = re.compile(r"[a-z0-9]{3,}")
_HAN_RE = re.compile(r"[\u3400-\u9fff]+")
_STOP_WORDS = set("the and for from with that this into will has have says said reportedly report reports source".split())
_ENTITY_ALIASES = {"nvidia": ("nvidia", "nvda", "英伟达", "英偉達", "辉达", "輝達")}
_EVENT_ALIASES = {
    "board": ("董事会", "董事會", "board", "directors"),
    "board_change": ("改选", "改選", "改组", "改組", "换届", "換屆", "更换董事", "更換董事", "board shakeup",
                     "board shake-up", "replacing board", "replacing current board", "changes to its board"),
    "export_control": ("出口管制", "出口限制", "export control", "export restriction"),
}


def _normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _article_key(value: str) -> str:
    try:
        url = urlsplit(value.rstrip(".,;!?)]"))
        host = (url.hostname or "").removeprefix("www.")
        path = url.path.rstrip("/")
        if (url.scheme not in {"http", "https"} or not host or not path
                or host in {"x.com", "twitter.com", "t.co"} or url.username is not None):
            return ""
        query = [(key, val) for key, val in parse_qsl(url.query)
                 if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid", "mc_cid", "mc_eid"}]
        identity = host + path + ("?" + urlencode(sorted(query)) if query else "")
        return "url:" + sha256(identity.encode()).hexdigest()
    except ValueError:
        return ""


def _has_alias(haystack: str, alias: str) -> bool:
    if alias.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", haystack) is not None
    return alias in haystack


def recall_keys(event: Mapping, material: Mapping) -> list[str]:
    """Prioritize subject and action, with source URLs as strong lookup signals."""
    subject = _normalize(str(event.get("subject") or ""))[:240]
    summary = " ".join(str(event.get(field) or "") for field in ("action", "change_object", "summary"))
    raw_text = str(material.get("text") or "")[:4000]
    evidence = _normalize(_URL_RE.sub(" ", f"{summary[:1600]} {raw_text[:1600]}"))
    keys = set()
    links = material.get("links")
    raw_links = [*list(_URL_RE.findall(raw_text))]
    if isinstance(links, list):
        for link in links[:15]:
            val = link.get("expanded_url") or link.get("url") if isinstance(link, dict) else link
            if isinstance(val, str):
                raw_links.append(val)
    keys.update(key for link in raw_links[:30] if (key := _article_key(link)))
    for entity, aliases in _ENTITY_ALIASES.items():
        if any(_has_alias(subject + " " + evidence, alias) for alias in aliases):
            keys.add("entity:" + entity)
    for event_key, aliases in _EVENT_ALIASES.items():
        if any(_has_alias(evidence, alias) for alias in aliases):
            keys.add("event:" + event_key)
    normalized_subject = " ".join(part for part in _WORD_RE.findall(subject) if part not in _STOP_WORDS)
    if len(normalized_subject) >= 3:
        keys.add("subject:" + normalized_subject)
    if subject and _HAN_RE.search(subject):
        keys.add("subject:" + subject)
    words = dict.fromkeys(_WORD_RE.findall(subject + " " + evidence))
    keys.update("word:" + word for word in list(word for word in words if word not in _STOP_WORDS)[:70])
    pairs = dict.fromkeys(run[i:i + 2] for run in _HAN_RE.findall(subject + " " + evidence)
                          for i in range(len(run) - 1))
    keys.update("han:" + pair for pair in list(pairs)[:120])
    return sorted(keys)
