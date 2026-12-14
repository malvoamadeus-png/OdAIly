from __future__ import annotations

import json
import gzip
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.client import HTTPConnection
from threading import Thread
from types import SimpleNamespace
import pytest

from packages.editor_plugin_api import (
    AuthenticatedEditor,
    EditorPluginApiError,
    EditorPluginApiServer,
    EditorPluginForbiddenError,
    EditorPluginNewsGenService,
    EditorPluginRequestModel,
    _build_plugin_author_bios_context,
    _collect_plugin_author_profiles,
)
from packages.x_processing.worker import build_writer_prompt
from packages.x_processing.models import PromptTemplateVersion, TaskRecord
from packages.x_capture.client import FXTwitterClient


@pytest.mark.parametrize("feed_item_id", ["auditor:41", "fact_auditor:41"])
def test_manual_reviewer_rejection_is_persisted_even_when_case_cannot_be_linked(feed_item_id):
    class LocalStore:
        def __init__(self):
            self.recorded = None

        def record_feedback(self, **kwargs):
            self.recorded = kwargs
            return {"ok": True, "local": True, "queued": True, "feedback_id": 9}

    class FeedSyncer:
        def wake(self):
            pass

    service = object.__new__(EditorPluginNewsGenService)
    local_store = LocalStore()
    service.local_store = local_store
    service.feed_syncer = FeedSyncer()
    service.ai_text_self_upgrade_repository = object()
    actor = AuthenticatedEditor("operator", "operator@example.com", "operator")
    result = service.submit_feedback(actor, {
        "p_feed_item_id": feed_item_id, "p_feed_kind": "auditor_alert", "p_feedback": "reject",
    })
    assert local_store.recorded["feed_item_id"] == feed_item_id
    assert result["feedback_id"] == 9
    assert result["queued"] is True
    assert result["queue_id"] == "manual-rejection-feedback:9"


@pytest.mark.parametrize('method,path', [('POST', '/console/system-information'),
    ('GET', '/console/meme/get?column=digest'), ('GET', '/console/meme/detail?id=1')])
def test_information_http_compresses_details_and_caches_preflight(method, path):
    class Service:
        api_settings = SimpleNamespace(cors_allow_origin='*')
        def authenticate_console_admin(self, authorization):
            return AuthenticatedEditor(user_id='operator', email='operator@example.com', display_name='operator')
        def execute_system_information(self, actor, payload):
            return {'item': {'evidence': {'content': '完整来源材料' * 10000}}}
        def get_meme_dashboard(self, actor, column='all'):
            return self.execute_system_information(actor, {})
        def get_meme_narrative_detail(self, actor, job_id):
            return self.execute_system_information(actor, {})
    server = EditorPluginApiServer(('127.0.0.1', 0), Service())
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for encoding in ('gzip', 'gzip;q=0', ''):
            connection = HTTPConnection(*server.server_address)
            connection.request(method, path,
                               json.dumps({'action': 'detail', 'item_id': 'news:1'}),
                               {'Content-Type': 'application/json', 'Authorization': 'Bearer fixture',
                                'Accept-Encoding': encoding})
            response = connection.getresponse()
            raw = response.read()
            assert response.status == 200
            assert response.getheader('Vary') == 'Accept-Encoding'
            if encoding == 'gzip':
                assert response.getheader('Content-Encoding') == 'gzip'
                assert len(raw) < 2000
                raw = gzip.decompress(raw)
            else:
                assert response.getheader('Content-Encoding') is None
            assert json.loads(raw)['data']['item']['evidence']['content'] == '完整来源材料' * 10000
            connection.close()
        connection = HTTPConnection(*server.server_address)
        connection.request('OPTIONS', path)
        response = connection.getresponse()
        response.read()
        assert response.status == 204
        assert response.getheader('Access-Control-Max-Age') == '600'
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_ai_text_self_upgrade_console_route_dispatches_authenticated_actions():
    class Service:
        api_settings = SimpleNamespace(cors_allow_origin="*")

        def authenticate_console_admin(self, _authorization):
            return AuthenticatedEditor(user_id="operator", email="operator@example.com", display_name="operator")

        def execute_ai_text_self_upgrade(self, actor, payload):
            return {"actor": actor.email, "action": payload.get("action"), "case_key": payload.get("case_key")}

    server = EditorPluginApiServer(("127.0.0.1", 0), Service())
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = HTTPConnection(*server.server_address)
        connection.request(
            "POST", "/console/ai-text-self-upgrade",
            json.dumps({"action": "detail", "case_key": "fixture-case"}),
            {"Content-Type": "application/json", "Authorization": "Bearer fixture"},
        )
        response = connection.getresponse()
        payload = json.loads(response.read())
        assert response.status == 200
        assert payload["data"] == {
            "actor": "operator@example.com", "action": "detail", "case_key": "fixture-case",
        }
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class UnusedService:
    api_settings = SimpleNamespace(cors_allow_origin="*")

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"removed route unexpectedly accessed service method: {name}")


class _AuthenticatedEditor:
    def __init__(self, actor: AuthenticatedEditor) -> None:
        self.actor = actor

    def authenticate(self, _authorization_header: str | None) -> AuthenticatedEditor:
        return self.actor


def test_plugin_generation_uses_context_chain_without_replacing_edited_current_text() -> None:
    service = object.__new__(EditorPluginNewsGenService)
    service.x_capture_repository = SimpleNamespace(resolve_effective_author_name=lambda **_kwargs: "链上分析师Ai姨")
    fetched = []
    client = FXTwitterClient()

    def fetch(username: str, tweet_id: str) -> dict:
        fetched.append((username, tweet_id))
        if tweet_id == "2108221765877133461":
            return {"id": tweet_id, "replying_to_status": "previous", "replying_to": "ai_9684xtpa"}
        return {"id": tweet_id, "text": "麻吉再次减仓 ETH 多单", "author": {"screen_name": "ai_9684xtpa"}}

    client.fetch_detail = fetch
    service.x_context_client = client
    request = EditorPluginRequestModel(
        post_text="编辑后的最新事实：仅剩 1 万枚，亏损 262.8 万美元",
        post_url="https://x.com/ai_9684xtpa/status/2108221765877133461",
        post_id="2108221765877133461",
        author_handle="@ai_9684xtpa",
    )

    task = service._build_task_record(request, route="onchain")
    prompt = build_writer_prompt(
        task=task,
        prompt=PromptTemplateVersion(id=1, template_key="x_onchain_writer", version_number=1, content="只写事实"),
    )

    assert fetched == [("ai_9684xtpa", "2108221765877133461"), ("ai_9684xtpa", "previous")]
    assert task.content == request.post_text
    assert prompt.index("编辑后的最新事实") < prompt.index("麻吉再次减仓")
    assert "插件讨论链成稿检查" not in prompt


def test_plugin_discussion_prompt_uses_explicit_chain_facts_without_inference() -> None:
    task = TaskRecord(
        id=1,
        source="x",
        source_item_id="elon-post",
        source_url="https://x.com/elonmusk/status/123",
        title=None,
        content="Your Bitcoin is safe (for now).",
        metadata={
            "author_username": "elonmusk",
            "author_display_name": "Elon Musk",
            "effective_author_name": "Elon Musk",
            "context_chain": [
                {
                    "relation": "reply",
                    "author_username": "grok",
                    "author_display_name": "Grok",
                    "created_at": "2026-12-03T05:00:00+00:00",
                    "url": "https://x.com/grok/status/3",
                    "text": "Bitcoin uses secp256k1 elliptic-curve signatures, so it falls under the RSA/ECC risk discussion.",
                },
                {
                    "relation": "reply",
                    "author_username": "eastdakota",
                    "author_display_name": "Matthew Prince",
                    "created_at": "2026-12-03T04:00:00+00:00",
                    "url": "https://x.com/eastdakota/status/2",
                    "text": "Assume anything that uses RSA or Elliptic Curve cryptography.",
                },
                {
                    "relation": "quote",
                    "author_username": "Cloudflare",
                    "author_display_name": "Cloudflare",
                    "created_at": "2026-12-03T03:00:00+00:00",
                    "url": "https://x.com/Cloudflare/status/1",
                    "text": "Joint statement on transition to post-quantum cryptography.",
                },
            ],
        },
    )

    prompt = build_writer_prompt(
        task=task,
        prompt=PromptTemplateVersion(id=1, template_key="x_regular_writer", version_number=1, content="只写事实"),
        context_chain_oldest_first=True,
        context_chain_discussion_flow=True,
    )

    cloudflare = prompt.index("1. quote @Cloudflare账号")
    matthew = prompt.index("2. reply Matthew Prince(@eastdakota)")
    grok = prompt.index("3. reply @grok账号")
    assert cloudflare < matthew < grok
    assert "如果链中明确提供了这三环，正文必须分别写出并按逻辑顺序归因" in prompt
    assert "不能只并列关系两端、让读者自行推导" in prompt
    assert "禁止的是模型补造链外推断" in prompt
    assert "人物首次提及时使用 FXTwitter Profile 姓名(@handle)" in prompt
    assert "【插件讨论链成稿检查】" in prompt
    assert prompt.index("【插件讨论链成稿检查】") > grok


def test_plugin_generation_uses_fxtwitter_profiles_for_names_and_identity_context() -> None:
    fetched: list[str] = []
    profiles = {
        "elonmusk": {"screen_name": "elonmusk", "name": "Elon Musk", "description": "X owner"},
        "eastdakota": {
            "screen_name": "eastdakota",
            "name": "Matthew Prince",
            "description": "Co-founder & CEO of Cloudflare.",
        },
    }

    class ProfileClient:
        def fetch_profile(self, handle: str) -> dict[str, str]:
            fetched.append(handle)
            return profiles[handle]

    task = TaskRecord(
        id=1,
        source="x",
        source_item_id="elon-post",
        source_url="https://x.com/elonmusk/status/123",
        title=None,
        content="Your Bitcoin is safe (for now).",
        metadata={
            "author_username": "elonmusk",
            "author_display_name": "@elonmusk",
            "effective_author_name": "@elonmusk",
            "context_chain": [{"author_username": "eastdakota", "author_display_name": "eastdakota", "text": "Assume RSA/ECC systems are affected."}],
        },
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        fetched_profiles = _collect_plugin_author_profiles(ProfileClient(), task, executor)  # type: ignore[arg-type]

    bios_context = _build_plugin_author_bios_context(fetched_profiles)
    assert set(fetched) == {"elonmusk", "eastdakota"}
    assert task.metadata["effective_author_name"] == "Elon Musk"
    assert task.metadata["context_chain"][0]["author_display_name"] == "Matthew Prince"
    assert bios_context is not None
    assert "Matthew Prince(@eastdakota)" in bios_context
    assert "Co-founder & CEO of Cloudflare." in bios_context
    assert "简介不是事件或技术事实的证据" in bios_context


def test_plugin_manual_text_without_post_url_does_not_fetch_quotes() -> None:
    service = object.__new__(EditorPluginNewsGenService)
    service.x_capture_repository = SimpleNamespace(resolve_effective_author_name=lambda **_kwargs: None)
    service.x_context_client = SimpleNamespace(fetch_detail=lambda *_args: (_ for _ in ()).throw(AssertionError("unexpected fetch")))

    task = service._build_task_record(EditorPluginRequestModel(post_text="手动输入正文"), route="regular")

    assert task.content == "手动输入正文"
    assert "context_chain" not in task.metadata


class _ConsoleAdminRepository:
    def __init__(self, allowed_email: str | None) -> None:
        self.allowed_email = allowed_email

    def get_admin(self, email: str) -> object | None:
        return object() if email == self.allowed_email else None


class _XAgentSubscriptionService:
    api_settings = SimpleNamespace(cors_allow_origin="*")

    def __init__(self, *, allowed: bool) -> None:
        self.allowed = allowed
        self.subscription_payloads: list[dict[str, object]] = []

    def authenticate_console_admin(self, _authorization_header: str | None) -> AuthenticatedEditor:
        if not self.allowed:
            raise EditorPluginForbiddenError("当前账号不是控制台管理员")
        return AuthenticatedEditor(user_id="operator", email="operator@example.com", display_name="operator")

    def update_x_agent_subscriptions(self, _actor: AuthenticatedEditor, payload: dict[str, object]) -> dict[str, object]:
        self.subscription_payloads.append(payload)
        return {"items": []}


class _AutoNewsflashReadOnlyService:
    api_settings = SimpleNamespace(cors_allow_origin="*")

    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def authenticate_console_admin(self, _authorization_header: str | None) -> AuthenticatedEditor:
        return AuthenticatedEditor(user_id="operator", email="operator@example.com", display_name="operator")

    def get_auto_newsflash_dashboard(self, _actor: AuthenticatedEditor) -> dict[str, object]:
        self.calls.append(("dashboard", None))
        return {"events": []}

    def get_auto_newsflash_event(self, _actor: AuthenticatedEditor, payload: dict[str, object]) -> dict[str, object]:
        self.calls.append(("event", payload.get("event_id")))
        if not payload.get("event_id"):
            raise EditorPluginApiError("event_id 不能为空")
        return {"event_id": payload["event_id"]}

    def get_auto_newsflash_prompts(self, _actor: AuthenticatedEditor) -> list[dict[str, object]]:
        self.calls.append(("prompts", None))
        return [{"prompt_key": "topic_judgment", "immutable": True}]

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"unexpected auto-newsflash mutation or route: {name}")


class _AutoNewsflashDismissService:
    api_settings = SimpleNamespace(cors_allow_origin="*")

    def __init__(self, *, allowed: bool) -> None:
        self.allowed = allowed
        self.dismissed: set[str] = set()

    def authenticate_console_admin(self, _authorization_header: str | None) -> AuthenticatedEditor:
        if not self.allowed:
            raise EditorPluginForbiddenError("当前账号不是控制台管理员")
        return AuthenticatedEditor(user_id="operator", email="operator@example.com", display_name="operator")

    def dismiss_auto_newsflash_event(
        self, _actor: AuthenticatedEditor, payload: dict[str, object]
    ) -> dict[str, object]:
        event_id = str(payload.get("event_id") or "").strip()
        if not event_id:
            raise EditorPluginApiError("event_id 不能为空")
        if event_id == "event:missing":
            error = EditorPluginApiError("自动快讯事件不存在")
            error.status_code = HTTPStatus.NOT_FOUND
            raise error
        already_dismissed = event_id in self.dismissed
        self.dismissed.add(event_id)
        return {
            "eventId": event_id,
            "dismissed": True,
            "alreadyDismissed": already_dismissed,
            "dismissedAt": "2026-09-30T00:00:00+00:00",
            "cancelledOutbox": 1 if not already_dismissed else 0,
            "cancelledTasks": 1 if not already_dismissed else 0,
        }


class _XAgentHistoryService:
    api_settings = SimpleNamespace(cors_allow_origin="*")

    def authenticate_console_admin(self, _authorization_header: str | None) -> AuthenticatedEditor:
        return AuthenticatedEditor(user_id="operator", email="operator@example.com", display_name="operator")

    def get_x_agent_market_sentiment_history(
        self, _actor: AuthenticatedEditor, payload: dict[str, object]
    ) -> dict[str, object]:
        return {"instrument_key": payload.get("instrument_key"), "items": []}


class _StockMarketReadOnlyService:
    api_settings = SimpleNamespace(cors_allow_origin="*")

    def __init__(self, *, allowed: bool) -> None:
        self.allowed = allowed
        self.calls = 0

    def authenticate_console_admin(self, _authorization_header: str | None) -> AuthenticatedEditor:
        if not self.allowed:
            raise EditorPluginForbiddenError("当前账号不是控制台管理员")
        return AuthenticatedEditor(user_id="operator", email="operator@example.com", display_name="operator")

    def get_stock_market(self, _actor: AuthenticatedEditor) -> dict[str, object]:
        self.calls += 1
        return {"contract_count": 1, "contracts": [{"symbol": "AAPLUSDT"}], "recent_events": []}


class _BusinessNewsService:
    api_settings = SimpleNamespace(cors_allow_origin="*")

    def __init__(self, *, allowed: bool) -> None:
        self.allowed = allowed
        self.saved_group: dict[str, object] | None = None

    def authenticate_console_admin(self, _authorization_header: str | None) -> AuthenticatedEditor:
        if not self.allowed:
            raise EditorPluginForbiddenError("当前账号不是控制台管理员")
        return AuthenticatedEditor(user_id="operator", email="operator@example.com", display_name="operator")

    def get_business_news(self, _actor: AuthenticatedEditor, payload: dict[str, object]) -> dict[str, object]:
        return {"items": [], "groups": [], "page": payload.get("page", 0)}

    def save_business_news_group(self, _actor: AuthenticatedEditor, payload: dict[str, object]) -> dict[str, object]:
        self.saved_group = payload
        return payload


def test_x_agent_market_sentiment_history_route_is_exposed() -> None:
    service = _XAgentHistoryService()
    server = EditorPluginApiServer(("127.0.0.1", 0), service)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _post_json(server, "/console/x-agent/market-sentiment/history", {"instrument_key": "btc"})
        assert status == HTTPStatus.OK
        assert body == {"ok": True, "data": {"instrument_key": "btc", "items": []}}
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


def _post_json(server: EditorPluginApiServer, path: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
    try:
        connection.request(
            "POST",
            path,
            body=json.dumps(payload),
            headers={"Content-Type": "application/json", "Authorization": "Bearer test-session"},
        )
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _get_json(server: EditorPluginApiServer, path: str) -> tuple[int, dict[str, object]]:
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
    try:
        connection.request("GET", path, headers={"Authorization": "Bearer test-session"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_stock_market_get_route_requires_admin_and_returns_dashboard_snapshot() -> None:
    allowed = _StockMarketReadOnlyService(allowed=True)
    server = EditorPluginApiServer(("127.0.0.1", 0), allowed)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _get_json(server, "/console/stock-market/get")
        assert status == HTTPStatus.OK
        assert body == {
            "ok": True,
            "data": {"contract_count": 1, "contracts": [{"symbol": "AAPLUSDT"}], "recent_events": []},
        }
        assert allowed.calls == 1
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()

    denied = _StockMarketReadOnlyService(allowed=False)
    server = EditorPluginApiServer(("127.0.0.1", 0), denied)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _get_json(server, "/console/stock-market/get")
        assert status == HTTPStatus.FORBIDDEN
        assert body == {"ok": False, "message": "当前账号不是控制台管理员"}
        assert denied.calls == 0
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


def test_business_news_routes_require_admin_and_save_group_mapping() -> None:
    service = _BusinessNewsService(allowed=True)
    server = EditorPluginApiServer(("127.0.0.1", 0), service)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _post_json(server, "/console/business-news/get", {"page": 2})
        assert status == HTTPStatus.OK
        assert body == {"ok": True, "data": {"items": [], "groups": [], "page": 2}}
        group = {"chat_id": "-1001", "customer_name": "Soso", "enabled": True}
        status, body = _post_json(server, "/console/business-news/groups/save", group)
        assert status == HTTPStatus.OK
        assert body == {"ok": True, "data": group}
        assert service.saved_group == group
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()

    denied = _BusinessNewsService(allowed=False)
    server = EditorPluginApiServer(("127.0.0.1", 0), denied)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _post_json(server, "/console/business-news/get", {})
        assert status == HTTPStatus.FORBIDDEN
        assert body == {"ok": False, "message": "当前账号不是控制台管理员"}
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()

def test_legacy_hottopic_account_routes_are_not_exposed() -> None:
    server = EditorPluginApiServer(("127.0.0.1", 0), UnusedService())  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for path in ("/console/hottopic/accounts", "/console/hottopic/account"):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            connection.request("POST", path, body="{}", headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            assert response.status == HTTPStatus.NOT_FOUND
            assert json.loads(response.read()) == {"ok": False, "message": "Not found"}
            connection.close()
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


def test_console_admin_authentication_rejects_plugin_user_without_admin_record() -> None:
    actor = AuthenticatedEditor(user_id="plugin-user", email="plugin@example.com", display_name="plugin")
    service = object.__new__(EditorPluginNewsGenService)
    service.authenticator = _AuthenticatedEditor(actor)
    service.console_auth_repository = _ConsoleAdminRepository(allowed_email="operator@example.com")

    try:
        service.authenticate_console_admin("Bearer plugin-session")
    except EditorPluginForbiddenError as exc:
        assert str(exc) == "当前账号不是控制台管理员"
    else:
        raise AssertionError("a non-admin plugin session must be rejected")

    service.console_auth_repository = _ConsoleAdminRepository(allowed_email=actor.email)
    assert service.authenticate_console_admin("Bearer operator-session") == actor


def test_x_agent_subscription_route_requires_console_admin() -> None:
    denied = _XAgentSubscriptionService(allowed=False)
    server = EditorPluginApiServer(("127.0.0.1", 0), denied)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    payload = {"screen_names": ["alice"], "patch": {"market_sentiment_enabled": True}}
    try:
        status, body = _post_json(server, "/console/x-agent/subscriptions", payload)
        assert status == HTTPStatus.FORBIDDEN
        assert body == {"ok": False, "message": "当前账号不是控制台管理员"}
        assert denied.subscription_payloads == []
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()

    allowed = _XAgentSubscriptionService(allowed=True)
    server = EditorPluginApiServer(("127.0.0.1", 0), allowed)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _post_json(server, "/console/x-agent/subscriptions", payload)
        assert status == HTTPStatus.OK
        assert body == {"ok": True, "data": {"items": []}}
        assert allowed.subscription_payloads == [payload]
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


def test_auto_newsflash_routes_validate_event_id() -> None:
    service = _AutoNewsflashReadOnlyService()
    server = EditorPluginApiServer(("127.0.0.1", 0), service)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _post_json(server, "/console/auto-newsflash/dashboard", {})
        assert status == HTTPStatus.OK
        assert body == {"ok": True, "data": {"events": []}}

        status, body = _post_json(server, "/console/auto-newsflash/prompts", {})
        assert status == HTTPStatus.OK
        assert body["ok"] is True
        assert body["data"][0]["immutable"] is True

        status, body = _post_json(server, "/console/auto-newsflash/event", {"event_id": "event:giwa"})
        assert status == HTTPStatus.OK
        assert body == {"ok": True, "data": {"event_id": "event:giwa"}}

        status, body = _post_json(server, "/console/auto-newsflash/event", {})
        assert status == HTTPStatus.BAD_REQUEST
        assert body == {"ok": False, "message": "event_id 不能为空"}
        assert service.calls == [("dashboard", None), ("prompts", None), ("event", "event:giwa"), ("event", None)]
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


def test_auto_newsflash_dismiss_route_requires_admin_and_is_idempotent() -> None:
    denied = _AutoNewsflashDismissService(allowed=False)
    server = EditorPluginApiServer(("127.0.0.1", 0), denied)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _post_json(server, "/console/auto-newsflash/dismiss", {"event_id": "event:one"})
        assert status == HTTPStatus.FORBIDDEN
        assert body == {"ok": False, "message": "当前账号不是控制台管理员"}
        assert denied.dismissed == set()
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()

    allowed = _AutoNewsflashDismissService(allowed=True)
    server = EditorPluginApiServer(("127.0.0.1", 0), allowed)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _post_json(server, "/console/auto-newsflash/dismiss", {})
        assert status == HTTPStatus.BAD_REQUEST
        assert body == {"ok": False, "message": "event_id 不能为空"}

        status, body = _post_json(server, "/console/auto-newsflash/dismiss", {"event_id": "event:missing"})
        assert status == HTTPStatus.NOT_FOUND
        assert body == {"ok": False, "message": "自动快讯事件不存在"}

        status, body = _post_json(server, "/console/auto-newsflash/dismiss", {"event_id": "event:one"})
        assert status == HTTPStatus.OK
        assert body["data"]["alreadyDismissed"] is False

        status, body = _post_json(server, "/console/auto-newsflash/dismiss", {"event_id": "event:one"})
        assert status == HTTPStatus.OK
        assert body["data"]["alreadyDismissed"] is True
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


def test_hyperliquid_block_route_requires_admin_and_passes_actor():
    class Service(_XAgentSubscriptionService):
        def save_hyperliquid_address_block(self, actor, payload):
            self.subscription_payloads.append((actor.email,payload))
            return payload
    payload={'address':'0x'+'a'*40,'blocked':True}
    for allowed in (False, True):
        service=Service(allowed=allowed)
        server=EditorPluginApiServer(('127.0.0.1',0),service)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            status,body=_post_json(server,'/console/hyperliquid-news/address-block/save',payload)
            assert status==(HTTPStatus.OK if allowed else HTTPStatus.FORBIDDEN)
            assert service.subscription_payloads==([('operator@example.com',payload)] if allowed else [])
        finally:
            server.shutdown();thread.join(timeout=2);server.server_close()


def test_plugin_run_search_embeds_each_document_set_once() -> None:
    import math
    from datetime import UTC, datetime
    from packages.common.config import XProcessingSettings
    from packages.x_processing.searcher import SearchDocument

    now = datetime.now(UTC)
    odaily_docs = [
        SearchDocument(doc_type="odaily_reference", doc_id="o-1", title="Old 1", content="First reference", source="odaily_reference", published_at=now),
        SearchDocument(doc_type="odaily_reference", doc_id="o-2", title="Old 2", content="Second reference", source="odaily_reference", published_at=now),
    ]
    active_docs = [
        SearchDocument(doc_type="candidate", doc_id="10", title="Cand 1", content="Candidate body", source="candidate", candidate_id=10, published_at=now),
    ]

    embed_batches: list[list[str]] = []

    class FakeEmbeddingService:
        cache = SimpleNamespace(
            list_active_candidate_documents=lambda: active_docs,
            list_recent_processed_documents=lambda: [],
        )

        def embed_one(self, *, cache_key: str, text: str) -> list[float]:
            return [1.0, 0.0]

        def embed_documents(self, documents: list[SearchDocument]) -> list[tuple[SearchDocument, list[float]]]:
            embed_batches.append([doc.doc_id for doc in documents])
            sims = {"o-1": 0.50, "o-2": 0.72, "10": 0.40}
            return [(doc, [sims[doc.doc_id], math.sqrt(1.0 - sims[doc.doc_id] ** 2)]) for doc in documents]

    ai_prompts: list[str] = []

    class FakeAI:
        def generate_text(self, **kwargs: object) -> str:
            ai_prompts.append(str(kwargs["prompt"]))
            return json.dumps({
                "is_duplicate": False,
                "duplicate_target_type": "none",
                "duplicate_target_id": "",
                "reason": "same_topic_different_event",
            })

    service = object.__new__(EditorPluginNewsGenService)
    service.x_settings = XProcessingSettings(search_ai_review_threshold=0.65, search_duplicate_threshold=0.88)
    service.x_repository = SimpleNamespace(
        list_odaily_reference_documents=lambda **_kwargs: odaily_docs,
    )
    service.embedding_service = FakeEmbeddingService()
    service.search_ai_client = FakeAI()
    logged: list[dict[str, object]] = []
    service.auth_repository = SimpleNamespace(insert_generation_log=lambda entry: logged.append({"status": entry.status}))

    actor = AuthenticatedEditor(user_id="editor", email="editor@example.com", display_name="editor")
    result = service.run_search(actor, EditorPluginRequestModel(post_text="Fresh breaking event text"))

    assert embed_batches == [["o-1", "o-2"], ["10"]]
    assert len(ai_prompts) == 1
    assert "o-2" in ai_prompts[0]
    assert result["is_duplicate"] is False
    assert result["reason"] == "same_topic_different_event"
    assert [row["target_id"] for row in result["top_candidates"]] == ["o-2", "o-1", "10"]
    assert logged == [{"status": "success"}]


def test_plugin_run_search_prefers_cached_odaily_documents_and_keeps_unwarmed_repo_docs() -> None:
    import math
    from datetime import UTC, datetime
    from packages.common.config import XProcessingSettings
    from packages.x_processing.searcher import SearchDocument

    now = datetime.now(UTC)
    cached_docs = [
        SearchDocument(doc_type="odaily_reference", doc_id="o-1", title="Title 1", content="API original text", source="odaily", published_at=now),
    ]
    repo_docs = [
        SearchDocument(doc_type="odaily_reference", doc_id="o-1", title="Title 1", content="Cleaned repo text", source="odaily", published_at=now),
        SearchDocument(doc_type="odaily_reference", doc_id="o-new", title="Title New", content="Brand new flash", source="odaily", published_at=now),
    ]

    embedded_contents: list[tuple[str, str]] = []

    class FakeCache:
        def list_odaily_reference_documents(self, *, since: datetime) -> list[SearchDocument]:
            del since
            return cached_docs

        def list_active_candidate_documents(self) -> list[SearchDocument]:
            return []

        def list_recent_processed_documents(self) -> list[SearchDocument]:
            return []

    class FakeEmbeddingService:
        cache = FakeCache()

        def embed_one(self, *, cache_key: str, text: str) -> list[float]:
            return [1.0, 0.0]

        def embed_documents(self, documents: list[SearchDocument]) -> list[tuple[SearchDocument, list[float]]]:
            embedded_contents.extend((doc.doc_id, doc.content) for doc in documents)
            return [(doc, [0.4, math.sqrt(1.0 - 0.16)]) for doc in documents]

    service = object.__new__(EditorPluginNewsGenService)
    service.x_settings = XProcessingSettings(search_ai_review_threshold=0.65, search_duplicate_threshold=0.88)
    service.x_repository = SimpleNamespace(
        list_odaily_reference_documents=lambda **_kwargs: repo_docs,
    )
    service.embedding_service = FakeEmbeddingService()
    service.search_ai_client = SimpleNamespace(
        generate_text=lambda **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected AI call"))
    )
    service.auth_repository = SimpleNamespace(insert_generation_log=lambda _entry: None)

    actor = AuthenticatedEditor(user_id="editor", email="editor@example.com", display_name="editor")
    result = service.run_search(actor, EditorPluginRequestModel(post_text="Unrelated item"))

    assert embedded_contents == [("o-1", "API original text"), ("o-new", "Brand new flash")]
    assert [row["target_id"] for row in result["top_candidates"]] == ["o-1", "o-new"]


def test_plugin_search_reuses_task_embeddings_for_recent_candidates(tmp_path, monkeypatch) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from packages.common.config import XProcessingSettings
    from packages.x_processing.searcher import CachedEmbeddingService, SearchCache, SearchDocument, content_hash

    monkeypatch.setenv("ODAILY_STORAGE_BACKEND", "sqlite")
    cache = SearchCache(tmp_path / "search.sqlite")
    now = datetime.now(UTC)
    candidates = [
        SearchDocument(
            doc_type="candidate", doc_id=str(i), title=f"Candidate {i}", content=f"Candidate body {i}",
            source="candidate", task_id=1000 + i, candidate_id=i, status="active",
            created_at=now, expires_at=now + timedelta(hours=1),
        )
        for i in range(1, 171)
    ]
    cache.upsert_documents(candidates)
    for candidate in candidates[:168]:
        cache.promote_candidate_for_task(
            task_id=candidate.task_id,
            retention_seconds=3600,
            release_reason="ready_review" if candidate.candidate_id == 1 else "auto_published",
        )
    cache.upsert_document(replace(candidates[-1], expires_at=now - timedelta(seconds=1)))

    embed_inputs: list[list[str]] = []

    class EmbeddingClient:
        model = "test-model"

        def embed(self, texts: list[str]) -> list[list[float]]:
            embed_inputs.append(texts)
            return [[1.0, 0.0] for _ in texts]

    cache.set_embeddings([
        (
            f"task:{candidate.task_id}" if i < 168 else f"candidate:{candidate.candidate_id}",
            EmbeddingClient.model,
            content_hash(candidate.embedding_text),
            {0: [0.6, 0.8], 1: [0.5, 0.866], 168: [0.28, 0.96]}.get(i, [0.0, 1.0]),
        )
        for i, candidate in enumerate(candidates[:-1])
    ])

    service = object.__new__(EditorPluginNewsGenService)
    service.x_settings = XProcessingSettings(search_ai_review_threshold=0.65, search_duplicate_threshold=0.88)
    service.x_repository = SimpleNamespace(
        list_odaily_reference_documents=lambda **_kwargs: [],
        list_active_candidate_documents=lambda: candidates[:-1],
    )
    service.embedding_service = CachedEmbeddingService(client=EmbeddingClient(), cache=cache)
    service.auth_repository = SimpleNamespace(insert_generation_log=lambda _entry: None)

    actor = AuthenticatedEditor("editor", "editor@example.com", "editor")
    result = service.run_search(actor, EditorPluginRequestModel(post_text="New source material"))

    assert [len(texts) for texts in embed_inputs] == [1]  # Only the newly pasted query needs embedding.
    assert result["reason"] == "no_match"
    assert [(row["target_id"], row["candidate_status"]) for row in result["top_candidates"][:3]] == [
        ("1", "ready_review"), ("2", "auto_published"), ("169", "active"),
    ]


def test_system_health_limits_workers_and_external_errors(tmp_path, monkeypatch):
    import sqlite3
    from datetime import UTC, datetime, timedelta

    db_path = tmp_path / "main.sqlite"
    now = datetime.now(UTC)
    long_error = "database failure: " + ("x" * 1200)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE pipeline_worker_heartbeats(
                component TEXT NOT NULL,
                worker_id TEXT NOT NULL,
                status TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                last_success_at TEXT,
                last_error TEXT,
                metadata TEXT NOT NULL DEFAULT '{}',
                PRIMARY KEY(component, worker_id)
            )"""
        )
        rows = [
            (
                "non_mainstream_media_telegram",
                f"non_mainstream_media_telegram-{pid}",
                "ok",
                (now - timedelta(minutes=150 - pid)).isoformat(),
                (now - timedelta(minutes=150 - pid)).isoformat(),
                None,
                json.dumps({"huge": "z" * 10000}),
            )
            for pid in range(1, 151)
        ]
        rows.extend(
            (
                f"comp_{index:03d}",
                f"comp_{index:03d}-1",
                "failed" if index == 0 else "ok",
                (now - timedelta(seconds=index)).isoformat(),
                (now - timedelta(seconds=index)).isoformat(),
                long_error if index == 0 else None,
                json.dumps({"huge": "m" * 5000}),
            )
            for index in range(120)
        )
        conn.executemany(
            "INSERT INTO pipeline_worker_heartbeats VALUES(?,?,?,?,?,?,?)",
            rows,
        )

    monkeypatch.setenv("ODAILY_STORAGE_BACKEND", "sqlite")
    service = object.__new__(EditorPluginNewsGenService)
    service.system_review_enabled = False
    service.system_review_service = SimpleNamespace(primary_database_path=db_path)
    service.system_review_repository = SimpleNamespace(recent_runs=lambda: [])
    service.system_information = SimpleNamespace(
        coverage=lambda: {"sources": [], "adapters": [], "projection": {"watermark": 0, "lag": 0, "last_success_ms": None, "last_error": None}},
        storage_health=lambda: {"filesystem_total_bytes": 100, "filesystem_free_bytes": 50, "required_free_bytes": 10, "space_ok": True, "database_bytes": 1, "evidence_bytes": 1, "estimated_growth_bytes_per_day": None, "estimated_growth_next_30d_bytes": None, "samples": 0, "sampled_at_ms": 0},
        external_error_totals=lambda: [
            {"error_date": "2026-12-10", "source": "x", "stage": "judge", "category": "upstream_timeout", "occurrences": idx}
            for idx in range(150)
        ],
        query=lambda _payload: {"items": []},
    )

    health = service.get_system_health()
    assert len(health["workers"]) == 100
    assert len(health["external_error_daily"]) == 100
    assert all("metadata" not in worker for worker in health["workers"])
    telegram_workers = [w for w in health["workers"] if w["component"] == "non_mainstream_media_telegram"]
    assert len(telegram_workers) == 1
    assert telegram_workers[0]["worker_id"] == "non_mainstream_media_telegram-150"
    comp0 = next(w for w in health["workers"] if w["component"] == "comp_000")
    assert len(comp0["last_error"]) == 500


def test_plugin_run_generate_uses_deepseek_low_for_x_and_keeps_external_media_writer(monkeypatch) -> None:
    from packages.common.config import XProcessingSettings

    monkeypatch.delenv("EDITOR_PLUGIN_X_GENERATE_WRITER_MODEL", raising=False)
    monkeypatch.delenv("EDITOR_PLUGIN_X_GENERATE_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("EDITOR_PLUGIN_QUICK_GENERATE_WRITER_MODEL", raising=False)
    monkeypatch.delenv("EDITOR_PLUGIN_WRITER_FALLBACK_MODEL", raising=False)

    service = object.__new__(EditorPluginNewsGenService)
    service.x_settings = XProcessingSettings(writer_model="odaily-gpt-writer")
    service.x_capture_repository = SimpleNamespace(resolve_effective_author_name=lambda **_kwargs: "作者")
    service.x_context_client = SimpleNamespace(fetch_detail=lambda *_args: None, fetch_profile=lambda *_args: {})
    service.profile_executor = ThreadPoolExecutor(max_workers=1)
    service.x_repository = SimpleNamespace(
        get_active_prompt=lambda key: PromptTemplateVersion(
            id=1, template_key=key, version_number=1, content="prompt"
        )
    )
    logged: list[tuple[str, str, str | None]] = []
    service.auth_repository = SimpleNamespace(
        insert_generation_log=lambda entry: logged.append((entry.action, entry.status, entry.route))
    )

    calls: list[tuple[str, str | None]] = []

    class FakeAI:
        def generate_text(self, *, model: str, prompt: str, text_format=None, reasoning_effort=None) -> str:
            del prompt, text_format
            calls.append((model, reasoning_effort))
            return "测试标题\nOdaily星球日报讯 测试正文。"

    service._build_writer_ai_client = lambda *, model: FakeAI()  # type: ignore[method-assign]
    actor = AuthenticatedEditor("editor", "editor@example.com", "editor")

    try:
        x_res = service.run_generate(
            actor,
            EditorPluginRequestModel(post_text="X 帖子原文", generation_mode="x", news_type="regular"),
        )
        ext_res = service.run_generate(
            actor,
            EditorPluginRequestModel(post_text="外媒原文", generation_mode="external_media"),
        )
        quick_res = service.run_quick_generate(
            actor,
            EditorPluginRequestModel(post_text="X 快速原文", generation_mode="x", news_type="regular"),
        )
        with pytest.raises(EditorPluginApiError, match="请选择 X 生成类型"):
            service.run_generate(actor, EditorPluginRequestModel(post_text="缺少类型", generation_mode="x"))
    finally:
        service.profile_executor.shutdown(wait=True)

    assert x_res["route"] == "regular"
    assert ext_res["route"] == "external_media"
    assert quick_res["route"] == "regular"
    assert calls == [
        ("odaily-deepseek-fast", "low"),
        ("odaily-gpt-writer", "medium"),
        ("odaily-deepseek-fast", "low"),
    ]
    assert logged == [
        ("generate", "success", "regular"),
        ("generate", "success", "external_media"),
        ("quick_generate", "success", "regular"),
        ("generate", "failed", None),
    ]
