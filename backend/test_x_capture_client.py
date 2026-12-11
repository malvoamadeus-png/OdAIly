import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from packages.common.fxtwitter_fallback import FxTwitterPrimaryCircuit, XUserIdCache, XUserLookupResult
from packages.x_capture.client import FXTwitterClient, is_link_only_candidate
from packages.x_capture.models import TweetCandidate, XCaptureAccount
from packages.x_capture.sqlite_repository import SQLiteXCaptureRepository
from packages.x_capture.worker import XCaptureWorker
from packages.common.storage import connect_sqlite
from packages.x_capture.token_identity import (
    resolve_solana_token_symbol_with_gmgn,
    resolve_token_symbol_with_gmgn,
)


def _candidate(text: str = "Outer post") -> TweetCandidate:
    return TweetCandidate(
        tweet_id="123",
        author_username="tradexyz",
        author_display_name="trade.xyz",
        text=text,
    )


def _article(*, article_id: str = "article-1") -> dict:
    return {
        "id": article_id,
        "title": "Article title",
        "content": {
            "blocks": [
                {"type": "header-two", "text": "First heading"},
                {"type": "unstyled", "text": "First paragraph."},
                {"type": "unordered-list-item", "text": "A point"},
            ]
        },
    }


def test_build_record_merges_top_level_article_into_post_text() -> None:
    record = FXTwitterClient().build_record(
        "tradexyz",
        _candidate(),
        detail={"text": "Outer post", "article": _article()},
    )

    assert record.text == (
        "【普通帖子】\n"
        "Outer post\n"
        "【X文章】\n"
        "标题：Article title\n"
        "正文：## First heading\n"
        "First paragraph.\n"
        "- A point"
    )
    assert record.metadata["content_format"] == "x_post_with_article"
    assert record.metadata["article_count"] == 1
    assert record.metadata["article_titles"] == ["Article title"]


def test_build_record_keeps_quoted_article_out_of_current_content() -> None:
    record = FXTwitterClient().build_record(
        "tradexyz",
        _candidate("Outer post with quoted article"),
        detail={
            "text": "Outer post with quoted article",
            "quote": {
                "id": "122",
                "text": "https://x.com/i/article/1",
                "article": _article(article_id="article-2"),
            },
        },
        context_chain=[{"id": "122", "text": "【X文章】\n标题：Article title\n正文：First paragraph."}],
    )

    assert record.text == "Outer post with quoted article"
    assert record.metadata["context_chain"][0]["id"] == "122"
    assert "Article title" in record.metadata["context_chain"][0]["text"]
    assert "content_format" not in record.metadata


def test_collect_context_chain_fetches_each_predecessor_until_the_earliest() -> None:
    client = FXTwitterClient()
    calls = []
    posts = {
        "2": {"id": "2", "text": "麻吉再次减仓 1 万枚 ETH", "author": {"screen_name": "ai_9684xtpa", "name": "Ai 姨"}, "quote": {"id": "1", "author": {"screen_name": "ai_9684xtpa"}}},
        "1": {"id": "1", "text": "麻吉持有 ETH 多单", "author": {"screen_name": "ai_9684xtpa", "name": "Ai 姨"}},
    }

    def fetch(username: str, tweet_id: str) -> dict:
        calls.append((username, tweet_id))
        return posts[tweet_id]

    client.fetch_detail = fetch
    chain, status, error = client.collect_context_chain(
        {"id": "3", "text": "更新：只剩 1 万枚，实质性亏损 262.8 万美元", "quote": {"id": "2", "author": {"screen_name": "ai_9684xtpa"}}},
        root_id="3",
    )

    assert [item["id"] for item in chain] == ["2", "1"]
    assert chain[0]["text"] == "麻吉再次减仓 1 万枚 ETH"
    assert calls == [("ai_9684xtpa", "2"), ("ai_9684xtpa", "1")]
    assert (status, error) == ("complete", None)


def test_collect_context_chain_without_reference_keeps_single_post_path() -> None:
    client = FXTwitterClient()
    client.fetch_detail = lambda *_args: (_ for _ in ()).throw(AssertionError("unexpected fetch"))

    chain, status, error = client.collect_context_chain({"id": "3", "text": "独立快讯"}, root_id="3")

    assert (chain, status, error) == ([], "complete", None)


def test_collect_context_chain_keeps_embedded_post_on_fetch_failure() -> None:
    client = FXTwitterClient()
    client.fetch_detail = lambda _username, _id: (_ for _ in ()).throw(TimeoutError("upstream timeout"))

    chain, status, error = client.collect_context_chain(
        {"id": "3", "quote": {"id": "2", "text": "麻吉减仓 ETH", "author": {"screen_name": "ai_9684xtpa"}}},
        root_id="3",
    )

    assert [item["text"] for item in chain] == ["麻吉减仓 ETH"]
    assert status == "partial"
    assert "upstream timeout" in error


def test_collect_context_chain_continues_through_embedded_post_after_fetch_failure() -> None:
    client = FXTwitterClient()
    raw_layers = []
    client.fetch_detail = lambda _username, _id: (_ for _ in ()).throw(TimeoutError("upstream timeout"))
    chain, status, error = client.collect_context_chain(
        {"id": "3", "quote": {
            "id": "2", "text": "麻吉减仓 ETH", "author": {"screen_name": "ai_9684xtpa"},
            "quote": {"id": "1", "text": "麻吉持有 ETH 多单", "author": {"screen_name": "ai_9684xtpa"}},
        }},
        root_id="3", raw_layers=raw_layers,
    )

    assert [item["id"] for item in chain] == ["2", "1"]
    assert [item["id"] for item in raw_layers] == ["2", "1"]
    assert status == "partial"
    assert "upstream timeout" in error


def test_collect_context_chain_stops_at_cycle() -> None:
    client = FXTwitterClient()
    client.fetch_detail = lambda _username, _id: {
        "id": "2", "text": "previous", "author": {"screen_name": "ai_9684xtpa"},
        "quote": {"id": "3", "author": {"screen_name": "ai_9684xtpa"}},
    }

    chain, status, error = client.collect_context_chain(
        {"id": "3", "quote": {"id": "2", "author": {"screen_name": "ai_9684xtpa"}}},
        root_id="3",
    )

    assert [item["id"] for item in chain] == ["2"]
    assert status == "partial"
    assert "cycle" in error


def test_collect_context_chain_follows_id_only_reference() -> None:
    client = FXTwitterClient()
    calls = []

    def fetch(username: str, tweet_id: str) -> dict:
        calls.append((username, tweet_id))
        return {"id": tweet_id, "text": "麻吉 ETH 多单", "author": {"screen_name": "ai_9684xtpa"}}

    client.fetch_detail = fetch
    chain, status, error = client.collect_context_chain(
        {"id": "3", "author": {"screen_name": "ai_9684xtpa"}, "quote_id": "2"},
        root_id="3",
    )

    assert [item["id"] for item in chain] == ["2"]
    assert calls == [("ai_9684xtpa", "2")]
    assert (status, error) == ("complete", None)


def test_collect_context_chain_follows_production_reply_shape() -> None:
    client = FXTwitterClient()
    fetched = []

    def fetch(username: str, tweet_id: str) -> dict:
        fetched.append((username, tweet_id))
        return {
            "id": tweet_id,
            "text": "麻吉再次减仓 1 万枚 ETH",
            "author": {"screen_name": "ai_9684xtpa"},
            "quote": {"id": "2108193057229455562", "author": {"screen_name": "ai_9684xtpa"}},
        } if tweet_id == "2108218549844250691" else {
            "id": tweet_id, "text": "麻吉又濒临清算", "author": {"screen_name": "ai_9684xtpa"},
        }

    client.fetch_detail = fetch
    chain, status, error = client.collect_context_chain(
        {
            "id": "2108221765877133461",
            "author": {"screen_name": "ai_9684xtpa"},
            "replying_to": "ai_9684xtpa",
            "replying_to_status": "2108218549844250691",
        },
        root_id="2108221765877133461",
    )

    assert [item["id"] for item in chain] == ["2108218549844250691", "2108193057229455562"]
    assert [item["relation"] for item in chain] == ["reply", "quote"]
    assert fetched == [("ai_9684xtpa", "2108218549844250691"), ("ai_9684xtpa", "2108193057229455562")]
    assert (status, error) == ("complete", None)


def test_collect_context_chain_follows_timeline_reply_object() -> None:
    client = FXTwitterClient()
    client.fetch_detail = lambda _username, tweet_id: {
        "id": tweet_id, "text": "麻吉减仓 ETH", "author": {"screen_name": "ai_9684xtpa"},
    }
    chain, status, error = client.collect_context_chain(
        {"id": "3", "replying_to": {"screen_name": "ai_9684xtpa", "status": "2", "url": "https://x.com/ai_9684xtpa/status/2"}},
        root_id="3",
    )

    assert chain[0]["id"] == "2"
    assert chain[0]["relation"] == "reply"
    assert (status, error) == ("complete", None)


def test_capture_uses_timeline_quote_when_detail_omits_it_and_persists_context(tmp_path) -> None:
    client = FXTwitterClient()
    client.fetch_detail = lambda _username, tweet_id: (
        {"id": "3", "text": "更新：仅剩 1 万枚 ETH", "author": {"screen_name": "ai_9684xtpa"}}
        if tweet_id == "3" else
        {"id": "2", "text": "麻吉再次减仓 ETH 多单", "author": {"screen_name": "ai_9684xtpa"}}
    )
    worker = object.__new__(XCaptureWorker)
    worker.client = client
    account = XCaptureAccount(id=1, username="ai_9684xtpa", username_lower="ai_9684xtpa")
    candidate = TweetCandidate(
        tweet_id="3", author_username="ai_9684xtpa", author_display_name="Ai 姨",
        text="更新：仅剩 1 万枚 ETH", raw_payload={"quote_id": "2"},
    )

    record = worker._record_from_candidate(account, candidate, {})
    repository = SQLiteXCaptureRepository(tmp_path / "odaily.sqlite")
    task_id = repository.save_task(account, record)
    with connect_sqlite(tmp_path / "odaily.sqlite") as conn:
        task = conn.execute("SELECT content,metadata,raw_payload FROM tasks WHERE id=?", (task_id,)).fetchone()
    metadata = json.loads(task["metadata"])

    assert task["content"] == "更新：仅剩 1 万枚 ETH"
    assert metadata["context_chain"][0]["text"] == "麻吉再次减仓 ETH 多单"
    assert metadata["context_chain_status"] == "complete"
    assert json.loads(task["raw_payload"])["raw_payload"]["context_layers"][0]["detail"]["id"] == "2"


def test_build_record_keeps_plain_post_content_unchanged() -> None:
    record = FXTwitterClient().build_record("tradexyz", _candidate("Plain post"), detail={"text": "Plain post"})

    assert record.text == "Plain post"
    assert "content_format" not in record.metadata


def test_build_record_resolves_solana_ca_with_gmgn_symbol_resolver() -> None:
    address = "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN"
    calls: list[tuple[tuple[str, ...], str]] = []

    def resolve_symbol(chains: tuple[str, ...], value: str) -> str | None:
        calls.append((chains, value))
        return "TRUMP"

    client = FXTwitterClient(token_symbol_resolver=resolve_symbol)
    record = client.build_record(
        "lookonchain",
        _candidate(),
        detail={
            "text": f"The Official Trump Meme Team transferred out another 11.01M solana:{address} ($26.65M).",
        },
    )

    assert record.text == "The Official Trump Meme Team transferred out another 11.01M TRUMP ($26.65M)."
    assert calls == [(("solana",), address)]


def test_build_record_resolves_solana_ca_in_merged_article() -> None:
    address = "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN"
    client = FXTwitterClient(token_symbol_resolver=lambda _chains, _address: "TRUMP")
    record = client.build_record(
        "lookonchain",
        _candidate(),
        detail={
            "text": "Outer post",
            "article": {
                "title": "Token transfer",
                "content": {"blocks": [{"type": "unstyled", "text": f"solana:{address}"}]},
            },
        },
    )

    assert f"solana:{address}" not in record.text
    assert "TRUMP" in record.text


def test_build_record_caches_duplicate_solana_ca_and_keeps_unresolved_ca() -> None:
    address = "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN"
    calls: list[tuple[tuple[str, ...], str]] = []

    def resolve_symbol(chains: tuple[str, ...], value: str) -> str | None:
        calls.append((chains, value))
        return None

    client = FXTwitterClient(token_symbol_resolver=resolve_symbol)
    record = client.build_record(
        "lookonchain",
        _candidate(),
        detail={"text": f"solana:{address} then solana:{address}"},
    )

    assert record.text == f"solana:{address} then solana:{address}"
    assert calls == [(("solana",), address)]


def test_gmgn_symbol_resolver_uses_solana_identity_lookup() -> None:
    address = "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN"
    with patch(
        "packages.meme_scanner.scanner.fetch_gmgn_token_info",
        return_value=SimpleNamespace(symbol="$TRUMP"),
    ) as lookup:
        assert resolve_solana_token_symbol_with_gmgn(address) == "TRUMP"

    lookup.assert_called_once_with(
        address,
        "solana",
        allow_unknown_platform=True,
        identity_only=True,
    )


def test_build_record_resolves_ethereum_ca_in_priority_chain_order() -> None:
    address = "0x07f5b6823751c2e2cd4560f28af75ff887102241"
    calls: list[tuple[tuple[str, ...], str]] = []

    def resolve_symbol(chains: tuple[str, ...], value: str) -> str | None:
        calls.append((chains, value))
        return "PONS"

    client = FXTwitterClient(token_symbol_resolver=resolve_symbol)
    record = client.build_record(
        "lookonchain",
        _candidate(),
        detail={"text": f"Unipcs holds ethereum:{address}."},
    )

    assert record.text == "Unipcs holds PONS."
    assert calls == [(("robinhood", "bsc", "base", "eth"), address)]


def test_build_record_resolves_solana_ca_without_evm_fallback() -> None:
    address = "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN"
    calls: list[tuple[tuple[str, ...], str]] = []

    def resolve_symbol(chains: tuple[str, ...], value: str) -> str | None:
        calls.append((chains, value))
        return "TRUMP"

    client = FXTwitterClient(token_symbol_resolver=resolve_symbol)
    record = client.build_record(
        "lookonchain",
        _candidate(),
        detail={"text": f"The token is solana:{address}."},
    )

    assert record.text == "The token is TRUMP."
    assert calls == [(("solana",), address)]


def test_gmgn_symbol_resolver_falls_back_across_evm_chains() -> None:
    address = "0x07f5b6823751c2e2cd4560f28af75ff887102241"
    responses = iter([None, None, None, SimpleNamespace(symbol="$PONS")])
    with patch(
        "packages.meme_scanner.scanner.fetch_gmgn_token_info",
        side_effect=lambda value, chain, **kwargs: next(responses),
    ) as lookup:
        assert resolve_token_symbol_with_gmgn(("robinhood", "bsc", "base", "eth"), address) == "PONS"

    assert [call.args[:2] for call in lookup.call_args_list] == [
        (address, "robinhood"),
        (address, "bsc"),
        (address, "base"),
        (address, "eth"),
    ]


def test_fetch_timeline_retries_404_once_and_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    paced: list[int] = []

    class NotFoundResponse:
        status_code = 404

        def raise_for_status(self) -> None:
            raise requests.HTTPError("404 Client Error: Not Found", response=self)

    class OkResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {
                "results": [
                    {
                        "id": "999",
                        "text": "Recovered post",
                        "created_at": "Thu Nov 26 08:21:22 +0000 2026",
                        "author": {"screen_name": "OnchainLens", "name": "Onchain Lens"},
                    }
                ]
            }

    def fake_get(url: str, **kwargs):
        calls.append(url)
        return NotFoundResponse() if len(calls) == 1 else OkResponse()

    monkeypatch.setattr("packages.x_capture.client.requests.get", fake_get)

    client = FXTwitterClient(timeline_retries=1, timeline_retry_delay_seconds=0.0)
    candidates, attempt = client.fetch_timeline("OnchainLens", before_request=lambda: paced.append(1))

    assert len(calls) == 2
    assert len(paced) == 2
    assert attempt.status == "success"
    assert [item.tweet_id for item in candidates] == ["999"]


def test_fetch_timeline_does_not_retry_429(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class RateLimitedResponse:
        status_code = 429

        def raise_for_status(self) -> None:
            raise requests.HTTPError("429 Too Many Requests", response=self)

    def fake_get(url: str, **kwargs):
        calls.append(url)
        return RateLimitedResponse()

    monkeypatch.setattr("packages.x_capture.client.requests.get", fake_get)

    candidates, attempt = FXTwitterClient(timeline_retries=2, timeline_retry_delay_seconds=0.0).fetch_timeline("OnchainLens")

    assert len(calls) == 1
    assert candidates == []
    assert attempt.status == "fetch_failed"
    assert "429" in (attempt.error or "")


def test_client_reuses_thread_local_session_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    created_sessions: list[object] = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {"results": []}

    class FakeSession:
        def __init__(self) -> None:
            self.closed = False
            self.mounts: list[str] = []
            self.calls = 0
            created_sessions.append(self)

        def mount(self, prefix: str, adapter: object) -> None:
            self.mounts.append(prefix)

        def get(self, url: str, **kwargs):
            self.calls += 1
            return FakeResponse()

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr("packages.x_capture.client.requests.Session", FakeSession)

    client = FXTwitterClient()
    client.fetch_timeline("OnchainLens")
    client.fetch_timeline("lookonchain")
    assert len(created_sessions) == 1
    assert created_sessions[0].calls == 2
    assert "https://" in created_sessions[0].mounts

    client.close()
    assert created_sessions[0].closed is True


def test_fetch_timeline_learns_userid_and_falls_back_to_id_with_replies(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict | None]] = []
    lookup_calls: list[str] = []

    class FakeLookup:
        def lookup(self, screen_name: str) -> XUserLookupResult:
            lookup_calls.append(screen_name)
            return XUserLookupResult(status="found", user_id="888999")

        def close(self) -> None:
            return None

    class ServerErrorResponse:
        status_code = 500

        def raise_for_status(self) -> None:
            raise requests.HTTPError("500 Server Error", response=self)

    class OkResponse:
        def __init__(self, payload: dict) -> None:
            self.status_code = 200
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._payload

    phase = {"step": 1}

    def fake_get(url: str, **kwargs):
        calls.append((url, kwargs.get("params")))
        if phase["step"] == 1:
            return OkResponse(
                {
                    "results": [
                        {
                            "id": "100",
                            "text": "Initial post",
                            "created_at": "Thu Nov 26 08:21:22 +0000 2026",
                            "author": {"id": "123456", "screen_name": "OnchainLens", "name": "Onchain Lens"},
                        }
                    ]
                }
            )
        if "/2/profile/OnchainLens/statuses" in url:
            return ServerErrorResponse()
        assert "/2/profile/id:123456/statuses" in url
        assert kwargs.get("params", {}).get("with_replies") == 1
        return OkResponse(
            {
                "results": [
                    {
                        "id": "101",
                        "text": "Stranger parent",
                        "created_at": "Thu Nov 26 08:25:00 +0000 2026",
                        "author": {"id": "999", "screen_name": "stranger", "name": "Stranger"},
                    },
                    {
                        "id": "102",
                        "text": "Reply to stranger",
                        "created_at": "Thu Nov 26 08:26:00 +0000 2026",
                        "author": {"id": "123456", "screen_name": "OnchainLens", "name": "Onchain Lens"},
                        "replying_to": {"screen_name": "stranger", "status": "101"},
                    },
                    {
                        "id": "103",
                        "text": "Self thread continuation",
                        "created_at": "Thu Nov 26 08:27:00 +0000 2026",
                        "author": {"id": "123456", "screen_name": "OnchainLens", "name": "Onchain Lens"},
                        "replying_to": {"screen_name": "OnchainLens", "status": "100"},
                    },
                    {
                        "id": "104",
                        "text": "Original signal",
                        "created_at": "Thu Nov 26 08:28:00 +0000 2026",
                        "author": {"id": "123456", "screen_name": "OnchainLens", "name": "Onchain Lens"},
                    },
                ]
            }
        )

    monkeypatch.setattr("packages.x_capture.client.requests.get", fake_get)

    cache = XUserIdCache()
    client = FXTwitterClient(
        timeline_retries=0,
        timeline_retry_delay_seconds=0.0,
        user_id_cache=cache,
        user_lookup=FakeLookup(),  # type: ignore[arg-type]
    )
    candidates1, attempt1 = client.fetch_timeline("OnchainLens")
    assert attempt1.status == "success"
    assert [c.tweet_id for c in candidates1] == ["100"]
    assert cache.get("onchainlens") == "123456"

    phase["step"] = 2
    candidates2, attempt2 = client.fetch_timeline("OnchainLens")
    assert attempt2.status == "success"
    assert "id:123456" in attempt2.url
    assert [c.tweet_id for c in candidates2] == ["103", "104"]
    assert lookup_calls == []


def test_fetch_timeline_404_verifies_with_anonymous_lookup_before_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class FakeLookup:
        def __init__(self, result: XUserLookupResult) -> None:
            self.result = result
            self.called: list[str] = []

        def lookup(self, screen_name: str) -> XUserLookupResult:
            self.called.append(screen_name)
            return self.result

        def close(self) -> None:
            return None

    class NotFoundResponse:
        status_code = 404

        def raise_for_status(self) -> None:
            raise requests.HTTPError("404 Not Found", response=self)

    class OkResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "results": [
                    {
                        "id": "501",
                        "text": "Recovered post",
                        "created_at": "Thu Nov 26 08:21:22 +0000 2026",
                        "author": {"id": "777", "screen_name": "tradexyz", "name": "trade.xyz"},
                    }
                ]
            }

    def fake_get(url: str, **kwargs):
        calls.append(url)
        if "/2/profile/id:777/statuses" in url:
            return OkResponse()
        return NotFoundResponse()

    monkeypatch.setattr("packages.x_capture.client.requests.get", fake_get)

    # Case 1: Fake 404 -> X says found -> caches ID and recovers via id:777?with_replies=1
    active_lookup = FakeLookup(XUserLookupResult(status="found", user_id="777"))
    client1 = FXTwitterClient(timeline_retries=0, user_id_cache=XUserIdCache(), user_lookup=active_lookup)  # type: ignore[arg-type]
    candidates, attempt = client1.fetch_timeline("tradexyz")
    assert attempt.status == "success"
    assert [c.tweet_id for c in candidates] == ["501"]
    assert active_lookup.called == ["tradexyz"]
    assert client1.user_id_cache.get("tradexyz") == "777"

    # Case 2: Genuine 404 -> X says not_found -> stops without calling fallback URL
    calls.clear()
    missing_lookup = FakeLookup(XUserLookupResult(status="not_found", reason="user_missing"))
    client2 = FXTwitterClient(timeline_retries=0, user_id_cache=XUserIdCache(), user_lookup=missing_lookup)  # type: ignore[arg-type]
    candidates2, attempt2 = client2.fetch_timeline("ghostacct")
    assert candidates2 == []
    assert attempt2.status == "fetch_failed"
    assert missing_lookup.called == ["ghostacct"]
    assert calls == ["https://api.fxtwitter.com/2/profile/ghostacct/statuses"]


def test_fetch_timeline_auto_circuit_opens_after_three_failures_and_probes_after_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    now = {"t": 1000.0}
    primary_state = {"ok": False}

    class FakeLookup:
        def lookup(self, screen_name: str) -> XUserLookupResult:
            raise AssertionError(f"unexpected lookup for cached {screen_name}")

        def close(self) -> None:
            return None

    class NotFoundResponse:
        status_code = 404

        def raise_for_status(self) -> None:
            raise requests.HTTPError("404 Not Found", response=self)

    class OkResponse:
        def __init__(self, payload: dict) -> None:
            self.status_code = 200
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._payload

    def fake_get(url: str, **kwargs):
        calls.append(url)
        if "/2/profile/id:101/statuses" in url:
            assert kwargs.get("params", {}).get("with_replies") == 1
            return OkResponse(
                {
                    "results": [
                        {
                            "id": "9001",
                            "text": "Bypass post",
                            "created_at": "Thu Nov 26 08:21:22 +0000 2026",
                            "author": {"id": "101", "screen_name": "acct1", "name": "Acct 1"},
                        }
                    ]
                }
            )
        if primary_state["ok"]:
            return OkResponse(
                {
                    "results": [
                        {
                            "id": "9002",
                            "text": "Primary recovered",
                            "created_at": "Thu Nov 26 08:25:00 +0000 2026",
                            "author": {"id": "101", "screen_name": "acct1", "name": "Acct 1"},
                        }
                    ]
                }
            )
        return NotFoundResponse()

    monkeypatch.setattr("packages.x_capture.client.requests.get", fake_get)

    cache = XUserIdCache()
    cache.remember("acct1", "101")
    circuit = FxTwitterPrimaryCircuit(failure_threshold=3, cooldown_seconds=300.0, monotonic=lambda: now["t"])
    client = FXTwitterClient(
        timeline_retries=0,
        timeline_retry_delay_seconds=0.0,
        user_id_cache=cache,
        user_lookup=FakeLookup(),  # type: ignore[arg-type]
        timeline_mode="auto",
        primary_circuit=circuit,
    )

    # First 3 calls hit primary -> 404 -> fallback to id:101
    for _ in range(3):
        calls.clear()
        candidates, attempt = client.fetch_timeline("acct1")
        assert attempt.status == "success"
        assert [c.tweet_id for c in candidates] == ["9001"]
        assert calls == [
            "https://api.fxtwitter.com/2/profile/acct1/statuses",
            "https://api.fxtwitter.com/2/profile/id:101/statuses",
        ]

    # 4th call goes directly to bypass with 1 HTTP request
    calls.clear()
    candidates4, attempt4 = client.fetch_timeline("acct1")
    assert attempt4.status == "success"
    assert [c.tweet_id for c in candidates4] == ["9001"]
    assert calls == ["https://api.fxtwitter.com/2/profile/id:101/statuses"]

    # After cooldown, failed probe still succeeds via fallback and re-opens circuit
    now["t"] += 300.0
    calls.clear()
    candidates5, attempt5 = client.fetch_timeline("acct1")
    assert attempt5.status == "success"
    assert calls == [
        "https://api.fxtwitter.com/2/profile/acct1/statuses",
        "https://api.fxtwitter.com/2/profile/id:101/statuses",
    ]
    assert circuit.is_open()

    # Next call during re-opened cooldown uses 1 HTTP request again
    calls.clear()
    client.fetch_timeline("acct1")
    assert calls == ["https://api.fxtwitter.com/2/profile/id:101/statuses"]

    # After cooldown again, successful probe closes circuit and resumes primary
    now["t"] += 300.0
    primary_state["ok"] = True
    calls.clear()
    candidates6, attempt6 = client.fetch_timeline("acct1")
    assert attempt6.status == "success"
    assert [c.tweet_id for c in candidates6] == ["9002"]
    assert calls == ["https://api.fxtwitter.com/2/profile/acct1/statuses"]
    assert not circuit.is_open()


def test_fetch_timeline_id_with_replies_mode_retries_500_skips_429_and_refreshes_stale_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class FakeLookup:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.next_result = XUserLookupResult(status="found", user_id="202")

        def lookup(self, screen_name: str) -> XUserLookupResult:
            self.calls.append(screen_name)
            return self.next_result

        def close(self) -> None:
            return None

    class HttpErrorResponse:
        def __init__(self, code: int) -> None:
            self.status_code = code

        def raise_for_status(self) -> None:
            raise requests.HTTPError(f"{self.status_code} Error", response=self)

    class OkResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "results": [
                    {
                        "id": "777",
                        "text": "Fresh post",
                        "created_at": "Thu Nov 26 08:21:22 +0000 2026",
                        "author": {"id": "202", "screen_name": "acct2", "name": "Acct 2"},
                    }
                ]
            }

    mode = {"case": "retry_500"}

    def fake_get(url: str, **kwargs):
        calls.append(url)
        if mode["case"] == "retry_500":
            return HttpErrorResponse(500) if len(calls) == 1 else OkResponse()
        if mode["case"] == "rate_limit":
            return HttpErrorResponse(429)
        if mode["case"] == "stale_404_recheck":
            return HttpErrorResponse(404) if "id:101" in url else OkResponse()
        return HttpErrorResponse(404)

    monkeypatch.setattr("packages.x_capture.client.requests.get", fake_get)

    cache = XUserIdCache()
    cache.remember("acct2", "202")
    lookup = FakeLookup()
    client = FXTwitterClient(
        timeline_retries=1,
        timeline_retry_delay_seconds=0.0,
        user_id_cache=cache,
        user_lookup=lookup,  # type: ignore[arg-type]
        timeline_mode="id_with_replies",
    )

    # 1. Transient 500 on bypass path retries and succeeds
    candidates, attempt = client.fetch_timeline("acct2")
    assert attempt.status == "success"
    assert [c.tweet_id for c in candidates] == ["777"]
    assert calls == [
        "https://api.fxtwitter.com/2/profile/id:202/statuses",
        "https://api.fxtwitter.com/2/profile/id:202/statuses",
    ]

    # 2. 429 on bypass path does NOT retry
    calls.clear()
    mode["case"] = "rate_limit"
    candidates429, attempt429 = client.fetch_timeline("acct2")
    assert candidates429 == []
    assert attempt429.status == "fetch_failed"
    assert "429" in (attempt429.error or "")
    assert len(calls) == 1

    # 3. Stale cached ID (101) -> 404 -> re-lookup finds 202 -> succeeds and updates cache
    calls.clear()
    cache.remember("acct2", "101")
    mode["case"] = "stale_404_recheck"
    candidates_re, attempt_re = client.fetch_timeline("acct2", retries=0)
    assert attempt_re.status == "success"
    assert [c.tweet_id for c in candidates_re] == ["777"]
    assert cache.get("acct2") == "202"
    assert calls == [
        "https://api.fxtwitter.com/2/profile/id:101/statuses",
        "https://api.fxtwitter.com/2/profile/id:202/statuses",
    ]

    # 4. Genuine 404 -> re-lookup says not_found -> forgets cache
    calls.clear()
    mode["case"] = "dead_404"
    lookup.next_result = XUserLookupResult(status="not_found", reason="Suspended")
    candidates_dead, attempt_dead = client.fetch_timeline("acct2", retries=0)
    assert candidates_dead == []
    assert attempt_dead.status == "fetch_failed"
    assert "Suspended" in (attempt_dead.error or "")
    assert cache.get("acct2") is None


def test_fetch_profile_falls_back_to_userid_and_uses_id_directly_when_circuit_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    now = {"t": 100.0}

    class FakeLookup:
        def lookup(self, screen_name: str) -> XUserLookupResult:
            return XUserLookupResult(status="found", user_id="303")

        def close(self) -> None:
            return None

    class NotFoundResponse:
        status_code = 404

        def raise_for_status(self) -> None:
            raise requests.HTTPError("404 Not Found", response=self)

    class OkResponse:
        def __init__(self, screen_name: str, uid: str) -> None:
            self.status_code = 200
            self._screen_name = screen_name
            self._uid = uid

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"user": {"id": self._uid, "screen_name": self._screen_name, "description": "bio"}}

    def fake_get(url: str, **kwargs):
        calls.append(url)
        if "/2/profile/id:303" in url:
            return OkResponse("acct3", "303")
        if "/2/profile/id:404" in url:
            return OkResponse("acct4", "404")
        return NotFoundResponse()

    monkeypatch.setattr("packages.x_capture.client.requests.get", fake_get)

    cache = XUserIdCache()
    cache.remember("acct4", "404")
    circuit = FxTwitterPrimaryCircuit(failure_threshold=1, cooldown_seconds=300.0, monotonic=lambda: now["t"])
    client = FXTwitterClient(
        user_id_cache=cache,
        user_lookup=FakeLookup(),  # type: ignore[arg-type]
        primary_circuit=circuit,
    )

    # Primary profile returns 404 -> falls back to id:303 and learns cache
    user3 = client.fetch_profile("acct3")
    assert user3["id"] == "303"
    assert cache.get("acct3") == "303"
    assert calls == [
        "https://api.fxtwitter.com/2/profile/acct3",
        "https://api.fxtwitter.com/2/profile/id:303",
    ]

    # When circuit is open, fetch_profile hits id:404 directly
    calls.clear()
    circuit.record_primary_failure(was_probe=False, fallback_succeeded=True)
    user4 = client.fetch_profile("acct4")
    assert user4["id"] == "404"
    assert calls == ["https://api.fxtwitter.com/2/profile/id:404"]


@pytest.mark.parametrize(
    "text",
    [
        "https://t.co/jWoyfkkQT7",
        "https://etherscan.io/token/0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d\nhttps://bscscan.com/token/0x8d0D000Ee44948FC98c9B98A4FA4921476f08B0d",
        "https://etherscan.io/token/0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d\nhttps://bscscan.com/token/0x8d0D000Ee44948FC98c9B98A4FA4921476f08B0d\npowered by @rainbetcom",
        "Address: https://hyperdash.com/address/0xf08193e61aedd3139bcb0c95c773e3c65de9e39e",
        "Addresses:\nhttps://blockstream.info/address/3HX6egtUnvcNk7UMbtHmUxMT2CJUNoucVU\nhttps://blockstream.info/address/35Uf66xQuAyha4HwACSLEWrjfANiQGvQub",
        "Entity: https://arkm.com/explorer/entity/vaneck",
        "Track: https://bitcoin.gob.sv/wallet/ONBTC",
        "Track this whale at: https://hyperdash.com/address/0x0ddf9bae2af4b874b96d287a5ad42eb47138a902",
        "Old Address: https://etherscan.io/address/0xFc0d081f330321143AEb5e4ab1729e195eB1e097\nNew Address: https://etherscan.io/address/0xeb32753b757e9CBf6c0eFA892DC2Ec37A85bFae2",
        "Buying address: https://etherscan.io/address/0xa6A18f6176C8158D7A7fC4f6B55b8e5df7F56b6d\nMain wallet: https://etherscan.io/address/0x3ce792BF89612a1B0D85E0e74B90C9c7B61a7dFe",
        "Tornado receiver: https://etherscan.io/address/0xA0100A62b8D3C247e263e9EF8472f1F4F8f9117C\nMultisig address: https://etherscan.io/address/0xA5f483E70564B49dC44927767578f45653d8dbfd",
        "27 early miner Addresses: https://pastebin.com/mxKGVNWJ",
        "SEC Filing: https://www.sec.gov/Archives/edgar/data/1326380/000132638026000075/gme-20261031.htm",
        "Link: https://app.pendle.finance/trade/markets",
        "Source: https://example.com/report",
        "Contract: https://etherscan.io/token/0x123",
        "CA: https://solscan.io/token/So11111111111111111111111111111111111111112",
    ],
)
def test_is_link_only_candidate_filters_pure_and_labeled_link_supplements(text: str) -> None:
    assert is_link_only_candidate(_candidate(text)) is True


@pytest.mark.parametrize(
    "text",
    [
        "powered by @rainbetcom",
        "Forward Industries unstaked and OTC sold 636K $SOL worth $36.65M on FalconX\nAddress: Gft3xmznZdiMeSDz9m6MpBZCs4Gghk6Vj5pm4HgcsuKb\npowered by @rainbetcom",
        "WHALES ARE ACCUMULATING BTC DURING DIP\nA whale bought 79.83 $BTC (~$4.74M) from BitGo\nAddress: https://blockstream.info/address/bc1qcaur07y5c2hdqh7aqwl8ywmke8yhgmhjnzudwvf7we7h26ay8l0sd62cl7\npowered by @rainbetcom",
        "BlackRock saw net outflows of 11,179 $BTC ($522M) and 42,341 $ETH ($62M).\nhttps://arkm.com/explorer/entity/blackrock",
        "DEX volume on #TRON surged 79.24% to $786.63M last week.\nhttps://defillama.com/chain/tron?dexsVolume=true",
        "Paid partnership w/ $DFDV. Not investment advice.\nDisclosures: https://bitcointreasuries.net/disclosures#dfdv",
        "Whale buys ETH wallet: https://etherscan.io/address/0x123",
    ],
)
def test_is_link_only_candidate_keeps_substantive_posts(text: str) -> None:
    assert is_link_only_candidate(_candidate(text)) is False


def test_is_link_only_candidate_keeps_posts_with_media_or_article() -> None:
    with_media = TweetCandidate(
        tweet_id="1",
        author_username="OnchainLens",
        author_display_name="Onchain Lens",
        text="Address: https://hyperdash.com/address/0x123",
        media_urls=["https://pbs.twimg.com/media/sample.jpg"],
    )
    with_article = TweetCandidate(
        tweet_id="2",
        author_username="OnchainLens",
        author_display_name="Onchain Lens",
        text="Address: https://hyperdash.com/address/0x123",
        raw_payload={"article": _article()},
    )
    assert is_link_only_candidate(with_media) is False
    assert is_link_only_candidate(with_article) is False
