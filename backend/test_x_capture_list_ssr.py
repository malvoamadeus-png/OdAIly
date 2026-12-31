from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packages.common.config import load_x_capture_worker_settings
from packages.x_capture.client import FXTwitterClient, is_link_only_candidate
from packages.x_capture.list_ssr import (
    XListCircuitBreaker,
    XListPollResult,
    XListSSRClient,
    load_x_list_member_handles,
    parse_x_list_ssr_html,
    parse_x_status_ssr_html,
)
from packages.x_capture.models import TimelineAttempt, TweetCandidate
from packages.x_capture.sqlite_repository import SQLiteXCaptureRepository
from packages.x_capture.worker import XCaptureWorker


def _wrap_stream(chunks: list[dict[str, Any]]) -> str:
    return (
        "<html><head></head><body>"
        f'<script type="application/json" data-graphql-request-stream>{json.dumps(chunks)}</script>'
        "</body></html>"
    )


def _ssr_tweet(
    rest_id: str,
    screen_name: str,
    text: str,
    *,
    created_at_ms: int = 1798695260000,
    note_text: str | None = None,
    media_url: str | None = None,
    is_rt: bool = False,
    reply_to_id: str | None = None,
    reply_to_user: str | None = None,
    reply_parent_tweet: dict[str, Any] | None = None,
    quoted_tweet: dict[str, Any] | None = None,
    article: dict[str, Any] | None = None,
) -> dict[str, Any]:
    legacy: dict[str, Any] = {"conversation_id_str": rest_id, "entities": {}, "lang": "en"}
    if is_rt:
        legacy["retweeted_status_results"] = {"rest_id": "9999", "result": {"__typename": "Tweet", "rest_id": "9999"}}
    node: dict[str, Any] = {
        "__typename": "Tweet",
        "rest_id": rest_id,
        "core": {
            "user_results": {
                "result": {
                    "__typename": "User",
                    "rest_id": "12345",
                    "core": {"screen_name": screen_name, "name": f"{screen_name} Display"},
                }
            }
        },
        "details": {"created_at_ms": created_at_ms, "full_text": text},
        "legacy": legacy,
        "counts": {"reply_count": 2, "retweet_count": 3, "favorite_count": 10, "bookmark_count": 1},
        "views": {"count": "500"},
    }
    if note_text is not None:
        node["note_tweet"] = {"note_tweet_results": {"result": {"text": note_text}}}
    if media_url is not None:
        node["media_entities2"] = [{"media_url_https": media_url, "type": "photo"}]
    if reply_to_id or reply_to_user:
        if reply_to_id:
            node["reply_to_results"] = {"rest_id": reply_to_id}
            if reply_parent_tweet is not None:
                node["reply_to_results"]["result"] = reply_parent_tweet
        if reply_to_user:
            node["reply_to_user_results"] = {
                "result": {"core": {"screen_name": reply_to_user}}
            }
    if quoted_tweet is not None:
        node["quoted_tweet_results"] = {"result": quoted_tweet}
    if article is not None:
        node["article"] = article
    return node


def test_parse_x_list_ssr_filters_retweets_and_cross_replies_and_preserves_articles() -> None:
    quoted = _ssr_tweet("100", "OtherAcct", "Original quoted post")
    normal = _ssr_tweet(
        "200",
        "AlphaNews",
        "Short text",
        note_text="Full expanded note text about BTC",
        media_url="https://pbs.twimg.com/media/abc.jpg",
        quoted_tweet=quoted,
    )
    pure_rt = _ssr_tweet("201", "AlphaNews", "RT @Someone: Retweeted", is_rt=True)
    cross_reply = _ssr_tweet(
        "202",
        "AlphaNews",
        "@OtherAcct nice post",
        reply_to_id="100",
        reply_to_user="OtherAcct",
    )
    self_reply = _ssr_tweet(
        "203",
        "AlphaNews",
        "2/ thread continuation",
        reply_to_id="200",
        reply_to_user="AlphaNews",
    )
    article_post = _ssr_tweet(
        "204",
        "IIICapital",
        "https://t.co/XZ64SkBLGR",
        article={
            "__typename": "ArticleEntityData",
            "article_results": {
                "result": {
                    "__typename": "ArticleEntity",
                    "id": "art-1",
                    "title": "Deep Dive",
                    "preview_text": "Preview...",
                }
            },
        },
    )

    html = _wrap_stream(
        [
            {
                "kind": 1,
                "requestId": 2,
                "result": {"value": {"data": {"list_by_rest_id_v2": {"name": "test"}}}},
            },
            {
                "kind": 1,
                "requestId": 5,
                "result": {
                    "value": {
                        "data": {
                            "timeline": {
                                "instructions": [
                                    {
                                        "__typename": "TimelineAddEntries",
                                        "entries": [
                                            {"content": {"itemContent": {"tweet_results": {"result": normal}}}},
                                            {"content": {"itemContent": {"tweet_results": {"result": pure_rt}}}},
                                            {"content": {"itemContent": {"tweet_results": {"result": cross_reply}}}},
                                            {
                                                "content": {
                                                    "items": [
                                                        {
                                                            "item": {
                                                                "itemContent": {
                                                                    "tweet_results": {"result": self_reply}
                                                                }
                                                            }
                                                        }
                                                    ]
                                                }
                                            },
                                            {"content": {"itemContent": {"tweet_results": {"result": article_post}}}},
                                        ],
                                    }
                                ]
                            }
                        }
                    }
                },
            },
        ]
    )

    parsed = parse_x_list_ssr_html(html)
    assert parsed.has_stream is True
    assert parsed.list_name == "test"
    assert parsed.entries_count == 5
    assert parsed.skipped_retweets == 1
    assert parsed.skipped_cross_replies == 1
    assert [c.tweet_id for c in parsed.candidates] == ["200", "203", "204"]

    by_id = {c.tweet_id: c for c in parsed.candidates}
    assert by_id["200"].text == "Full expanded note text about BTC"
    assert by_id["200"].media_urls == ["https://pbs.twimg.com/media/abc.jpg"]
    assert by_id["200"].source == "x_list_ssr"
    assert by_id["200"].raw_payload["quote"]["id"] == "100"
    assert by_id["203"].raw_payload["replying_to"] == {"status": "200", "screen_name": "AlphaNews"}
    assert is_link_only_candidate(by_id["204"]) is False


def test_parse_x_status_ssr_extracts_full_article_blocks_and_reply_parent() -> None:
    parent = _ssr_tweet("300", "Starknet", "Root post")
    child = _ssr_tweet(
        "301",
        "Starknet",
        "https://t.co/article",
        reply_to_id="300",
        reply_to_user="Starknet",
        article={
            "__typename": "ArticleEntityData",
            "article_results": {
                "result": {
                    "__typename": "ArticleEntity",
                    "id": "art-full-1",
                    "title": "Post-Quantum L1",
                    "preview_text": "Short preview",
                }
            },
        },
    )
    rich_article = {
        "__typename": "ArticleEntity",
        "id": "art-full-1",
        "title": "Post-Quantum L1",
        "plain_text": "Full plain text fallback",
        "content_state": {
            "blocks": [
                {"type": "header-one", "text": "Overview"},
                {"type": "unstyled", "text": "Starknet L1 architecture details."},
            ]
        },
    }
    html = _wrap_stream([{"data": {"tweets": [parent, child], "rich_article": rich_article}}])
    detail = parse_x_status_ssr_html(html, tweet_id="301")

    assert detail["id"] == "301"
    assert detail["replying_to_status"]["id"] == "300"
    assert detail["article"]["title"] == "Post-Quantum L1"
    assert len(detail["article"]["content"]["blocks"]) == 2

    client = FXTwitterClient(token_symbol_resolver=lambda _chains, _addr: None)
    candidate = TweetCandidate(
        tweet_id="301",
        author_username="Starknet",
        author_display_name="Starknet",
        text="https://t.co/article",
        raw_payload=detail,
    )
    record = client.build_record("Starknet", candidate, detail=detail)
    assert "【X文章】" in record.text
    assert "# Overview" in record.text
    assert "Starknet L1 architecture details." in record.text
    assert record.metadata["article_titles"] == ["Post-Quantum L1"]


def test_fxtwitter_fetch_detail_falls_back_to_x_status_ssr() -> None:
    fallback_calls: list[tuple[str, str]] = []

    def fake_fallback(username: str, tweet_id: str) -> dict[str, Any]:
        fallback_calls.append((username, tweet_id))
        return {"id": tweet_id, "text": "recovered via x ssr", "author": {"screen_name": username, "name": username}}

    client = FXTwitterClient(
        detail_fallback=fake_fallback,
        token_symbol_resolver=lambda _chains, _addr: None,
    )
    client._get_json = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("fxtwitter 500"))  # type: ignore[method-assign]

    detail = client.fetch_detail("Starknet", "301")
    assert detail["text"] == "recovered via x ssr"
    assert fallback_calls == [("Starknet", "301")]


def test_x_list_circuit_breaker_auth_429_transient_and_probe() -> None:
    now = [100.0]
    cb = XListCircuitBreaker(
        transient_failure_threshold=3,
        transient_cooldown_seconds=300.0,
        auth_cooldown_seconds=1800.0,
        rate_limit_first_wait_seconds=60.0,
        monotonic=lambda: now[0],
    )

    assert cb.acquire_mode() == "primary"
    opened, wait_s = cb.record_transient_failure("http_500")
    assert (opened, wait_s, cb.is_open()) == (False, 0.0, False)
    cb.record_transient_failure("http_500")
    opened, wait_s = cb.record_transient_failure("http_500")
    assert (opened, wait_s, cb.is_open()) == (True, 300.0, True)
    assert cb.acquire_mode() == "open"

    now[0] += 301.0
    assert cb.acquire_mode() == "probe"
    assert cb.acquire_mode() == "open"
    assert cb.record_success(was_probe=True) is True
    assert cb.is_open() is False

    # First 429 waits 60s without opening; 2nd consecutive opens for 300s
    opened, wait_s = cb.record_rate_limit()
    assert (opened, wait_s, cb.is_open()) == (False, 60.0, False)
    opened, wait_s = cb.record_rate_limit()
    assert (opened, wait_s, cb.is_open()) == (True, 300.0, True)
    cb.reset()

    # Auth failure opens immediately for 1800s
    opened, wait_s = cb.record_auth_failure("http_403")
    assert (opened, wait_s, cb.is_open()) == (True, 1800.0, True)


def test_load_x_list_member_handles_supports_sync_state_and_list(tmp_path: Path) -> None:
    sync_file = tmp_path / "sync_state.json"
    sync_file.write_text(
        json.dumps({"existing_members": ["aave"], "added": ["Saylor"], "skipped_existing": ["@Coinbase"]}),
        encoding="utf-8",
    )
    assert load_x_list_member_handles(sync_file) == {"aave", "saylor", "coinbase"}

    list_file = tmp_path / "members.json"
    list_file.write_text(json.dumps(["@VitalikButerin", "sama"]), encoding="utf-8")
    assert load_x_list_member_handles(list_file) == {"vitalikbuterin", "sama"}


def test_worker_uses_list_primary_and_falls_back_to_fxtwitter_on_circuit_open(tmp_path: Path) -> None:
    repo = SQLiteXCaptureRepository(tmp_path / "x.sqlite3")
    repo.init_schema()
    repo.update_settings(global_interval_seconds=1, max_concurrency=4, jitter_seconds=0)
    covered_acct = repo.create_account(username_or_url="AlphaNews", interval_seconds=1)
    uncovered_acct = repo.create_account(username_or_url="BrandNewAcct", interval_seconds=1)
    repo.mark_account_seeded(covered_acct, ["10"])
    repo.mark_account_seeded(uncovered_acct, ["20"])

    members_file = tmp_path / "sync_state.json"
    members_file.write_text(json.dumps({"existing_members": ["alphanews"]}), encoding="utf-8")

    now_raw = datetime.now(UTC).strftime("%a %b %d %H:%M:%S +0000 %Y")

    class FakeFXClient(FXTwitterClient):
        def __init__(self) -> None:
            super().__init__(token_symbol_resolver=lambda _c, _a: None)
            self.timeline_calls: list[str] = []
            self.detail_calls: list[tuple[str, str]] = []

        def fetch_timeline(self, username: str, *, count: int = 20, retries=None, before_request=None):
            self.timeline_calls.append(username.lower())
            if username.lower() == "brandnewacct":
                cand = TweetCandidate(
                    tweet_id="21",
                    author_username="BrandNewAcct",
                    author_display_name="BrandNewAcct",
                    text="Brand new account post via fxtwitter",
                    created_at_raw=now_raw,
                )
                return [cand], TimelineAttempt("fxtwitter", "success", "https://api.fxtwitter.com/BrandNewAcct", None, 1)
            cand = TweetCandidate(
                tweet_id="12",
                author_username="AlphaNews",
                author_display_name="AlphaNews",
                text="Fallback post after list circuit opened",
                created_at_raw=now_raw,
            )
            return [cand], TimelineAttempt("fxtwitter", "success", "https://api.fxtwitter.com/AlphaNews", None, 1)

        def fetch_detail(self, username: str, tweet_id: str) -> dict[str, Any]:
            self.detail_calls.append((username.lower(), tweet_id))
            return {
                "id": tweet_id,
                "url": f"https://x.com/{username}/status/{tweet_id}",
                "text": f"Detailed text for {tweet_id}",
                "created_at": now_raw,
                "author": {"screen_name": username, "name": username},
            }

    class FakeListClient:
        def __init__(self) -> None:
            self.list_url = "https://x.com/i/lists/12345"
            self.circuit = XListCircuitBreaker(auth_cooldown_seconds=1800.0)
            self.calls = 0

        def reload_credentials_if_changed(self) -> bool:
            return False

        def close(self) -> None:
            pass

        def fetch_list_timeline(self) -> XListPollResult:
            self.calls += 1
            if self.calls == 1:
                cand = TweetCandidate(
                    tweet_id="11",
                    author_username="AlphaNews",
                    author_display_name="AlphaNews",
                    text="Fast post discovered via X List SSR",
                    created_at_raw=now_raw,
                    source="x_list_ssr",
                )
                return XListPollResult(
                    ok=True,
                    attempt_url=self.list_url,
                    candidates_by_author={"alphanews": [cand]},
                    entries_count=1,
                    total_candidates=1,
                    status_code=200,
                )
            opened, wait_s = self.circuit.record_auth_failure("http_403")
            return XListPollResult(
                ok=False,
                attempt_url=self.list_url,
                status_code=403,
                error="X List auth blocked",
                circuit_opened=opened,
                wait_seconds=wait_s,
            )

    fx_client = FakeFXClient()
    list_client = FakeListClient()
    worker = XCaptureWorker(
        repository=repo,
        client=fx_client,
        list_client=list_client,  # type: ignore[arg-type]
        list_poll_interval_seconds=1.0,
        list_poll_jitter_seconds=0.0,
        list_members_file=members_file,
        min_request_interval_seconds=0.0,
    )

    # Round 1: AlphaNews comes from X List SSR (detail enriched via FXTwitter), BrandNewAcct falls back to FXTwitter
    stats1 = worker.run_once()
    assert len(stats1) == 2
    assert "alphanews" not in fx_client.timeline_calls
    assert "brandnewacct" in fx_client.timeline_calls
    assert ("alphanews", "11") in fx_client.detail_calls

    attempts = repo.list_recent_attempts(limit=10)
    sources_by_user = {row["username_lower"]: row["source"] for row in attempts}
    assert sources_by_user["alphanews"] == "x_list_ssr"
    assert sources_by_user["brandnewacct"] == "fxtwitter"

    # Round 2: List fails with 403 -> circuit opens -> worker falls back to FXTwitter for AlphaNews too!
    stats2 = worker.run_once()
    assert list_client.circuit.is_open() is True
    assert "alphanews" in fx_client.timeline_calls
    assert ("alphanews", "12") in fx_client.detail_calls
    assert all(item.status == "success" for item in stats2)


def test_load_x_capture_worker_settings_reads_list_auth_env_file(monkeypatch, tmp_path: Path) -> None:
    env_file = tmp_path / "x-list-auth.env"
    env_file.write_text("X_LIST_ID=999\nX_AUTH_TOKEN=tok123\nX_CT0=ct0456\n", encoding="utf-8")
    monkeypatch.delenv("X_CAPTURE_LIST_ID", raising=False)
    monkeypatch.delenv("X_LIST_ID", raising=False)
    monkeypatch.delenv("X_CAPTURE_LIST_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("X_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("X_CAPTURE_LIST_CT0", raising=False)
    monkeypatch.delenv("X_CT0", raising=False)
    monkeypatch.setenv("X_CAPTURE_LIST_AUTH_ENV_FILE", str(env_file))
    monkeypatch.setenv("X_CAPTURE_LIST_POLL_INTERVAL_SECONDS", "12")

    settings = load_x_capture_worker_settings()
    assert settings.list_enabled is True
    assert settings.list_id == "999"
    assert settings.list_auth_token == "tok123"
    assert settings.list_ct0 == "ct0456"
    assert settings.list_poll_interval_seconds == 12.0
