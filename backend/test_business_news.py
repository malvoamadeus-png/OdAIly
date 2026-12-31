from __future__ import annotations

import json
from pathlib import Path

from packages.business_news.repository import BusinessNewsRepository
from packages.business_news.worker import (
    BusinessNewsProcessor,
    _extract_explicit_headline,
    _strip_material_urls,
    _strip_orphan_url_label_lines,
    business_telegram_bot_token,
    count_non_whitespace_without_urls,
    extract_urls,
)
from packages.publisher.push_client import PushResult


def _message_update(
    update_id: int,
    message_id: int,
    *,
    chat_id: int = -100123,
    sender_id: int = 77,
    text: str | None = "这是超过十五个字符的一条商务消息",
    chat_title: str = "SoSo Value 群",
) -> dict:
    message = {
        "message_id": message_id,
        "date": 1793275200,
        "chat": {"id": chat_id, "type": "supergroup", "title": chat_title},
        "from": {"id": sender_id, "first_name": "Soso"},
    }
    if text is not None:
        message["text"] = text
    return {"update_id": update_id, "message": message}


def _enable_group(repository: BusinessNewsRepository, update: dict) -> str:
    discovered = repository.ingest_update(update, source_urls=[], own_bot_id="999")
    assert discovered is not None
    chat_id = discovered["chat_id"]
    repository.save_group(chat_id=chat_id, customer_name="Soso", enabled=True)
    return chat_id


def test_text_gate_counts_unicode_without_whitespace_or_urls() -> None:
    assert count_non_whitespace_without_urls("中文 文字 https://example.com/x") == 4
    assert count_non_whitespace_without_urls("中文消息abc123") == 10
    assert extract_urls("发布详情：https://example.com/news。") == ["https://example.com/news"]
    assert extract_urls("打开说明", [{"type": "text_link", "url": "https://example.com/ref"}]) == [
        "https://example.com/ref"
    ]


def test_business_bot_token_prefers_dedicated_token(monkeypatch) -> None:
    monkeypatch.setenv("BUSINESS_NEWS_TELEGRAM_BOT_TOKEN", "business-token")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "shared-token")

    assert business_telegram_bot_token() == "business-token"


def test_business_bot_token_falls_back_to_shared_token(monkeypatch) -> None:
    monkeypatch.delenv("BUSINESS_NEWS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", " shared-token ")

    assert business_telegram_bot_token() == "shared-token"


def test_startup_backfill_registers_group_but_does_not_store_old_message(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    old_update = _message_update(101, 31)

    discovered = repository.ingest_update(
        old_update,
        source_urls=[],
        own_bot_id="999",
        startup_backfill=True,
    )

    assert discovered and discovered["newly_discovered"]
    assert repository.last_update_id() == 101
    dashboard = repository.list_dashboard({})
    assert dashboard["groups"][0]["chat_id"] == "-100123"
    assert dashboard["groups"][0]["is_enabled"] == 0
    assert dashboard["items"] == []


def test_update_cursor_is_scoped_to_bot_id(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    repository.ingest_update(
        _message_update(101, 31),
        source_urls=[],
        own_bot_id="999",
        bot_id="bot-one",
    )

    assert repository.last_update_id("bot-one") == 101
    assert repository.last_update_id("bot-two") is None
    assert repository.last_update_id() is None


def test_short_and_non_text_messages_are_filtered_before_ai(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    repository.ingest_update(
        _message_update(2, 2, text="123456789"),
        source_urls=[],
        own_bot_id="999",
    )
    repository.ingest_update(
        _message_update(3, 3, text="@shark919 @Leoandcrypto 1234567890"),
        source_urls=[],
        own_bot_id="999",
    )
    repository.ingest_update(
        _message_update(4, 4, text=None),
        source_urls=[],
        own_bot_id="999",
    )

    dashboard = repository.list_dashboard({})

    assert [(item["status"], item["raw_text"]) for item in dashboard["items"]] == [
        ("pending", "@shark919 @Leoandcrypto 1234567890"),
        ("filtered_short", None),
    ]
    assert repository.last_update_id() == 4
    assert len(repository.claim_pending(4)) == 1


def test_at_mentions_excluded_from_length_and_forward_text() -> None:
    from packages.business_news.helpers import compact_text_length, format_article_forward_text

    assert compact_text_length("你好 @shark919 https://x.com/a @Leo") == 2
    formatted = format_article_forward_text(
        customer_name="BiyaPay",
        chat_title="BiyaPay群",
        source_url="https://example.com/2666",
        raw_text="1篇文章ID：2666 ，辛苦审核一下~ @shark919 @Leoandcrypto",
    )
    assert formatted == "BiyaPay有稿件\nhttps://example.com/2666\n1篇文章ID：2666 ，辛苦审核一下~"
    assert "Telegram" not in formatted


def test_short_followup_uses_reply_context_and_lightweight_classifier(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    update = _message_update(2, 2, text="老师这个辛苦更新一下呀")
    update["message"]["reply_to_message"] = {"message_id": 1, "text": "Gate 上线新币快讯"}
    repository.ingest_update(update, source_urls=[], own_bot_id="999")
    item = repository.claim_pending(1)[0]
    assert item["reply_to_message_id"] == 1
    assert item["reply_to_excerpt"] == "Gate 上线新币快讯"

    ai = _FakeAI({"classification": "newsflash", "request_type": "follow_up", "refers_to_previous": True, "reason": "引用快讯催促更新"})
    push = _FakePush()
    feed = _FakeFeed()
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=ai,
        model="odaily-gpt-writer",
        push_client=push,  # type: ignore[arg-type]
        feed_writer=feed,  # type: ignore[arg-type]
    )
    processor.process(item)

    row = repository.list_dashboard({})["items"][0]
    assert row["classification"] == "newsflash"
    assert row["status"] == "follow_up_detected"
    assert row["raw_text"] == "老师这个辛苦更新一下呀"
    assert "Gate 上线新币快讯" in ai.prompts[0]
    assert push.calls == []
    assert feed.notices == []


def test_initial_publish_request_uses_unquoted_recent_material_and_does_not_republish(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1))
    repository.ingest_update(_message_update(2, 2), source_urls=[], own_bot_id="999")
    material = repository.claim_pending(1)[0]
    repository.update_message(material["id"], classification="newsflash", status="backgrounded")
    update = _message_update(3, 3, text="@editor 老师 这个也麻烦啦")
    update["message"]["date"] += 9
    repository.ingest_update(update, source_urls=[], own_bot_id="999")
    ai = _FakeAI({"classification": "newsflash", "request_type": "publish_request", "refers_to_previous": True, "reason": "9秒前发送新素材", "related_message_index": 1})
    push, feed = _FakePush(), _FakeFeed()
    processor = BusinessNewsProcessor(repository=repository, ai_client=ai, model="test", push_client=push, feed_writer=feed)
    processor.process(repository.claim_pending(1)[0])
    row = repository.list_dashboard({"classification": "newsflash"})["items"][0]
    assert row["status"] == "publish_request_detected"
    assert row["related_message_id"] == 2
    assert row["raw_text"] == update["message"]["text"]
    assert '"距本条秒数": 9' in ai.prompts[0]
    assert push.calls == feed.notices == []


def test_long_publish_request_keeps_target_content_category_separate(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1))
    repository.ingest_update(_message_update(2, 2, text="Bitget 公布产品与交易数据"), source_urls=[], own_bot_id="999")
    material = repository.claim_pending(1)[0]
    repository.update_message(material["id"], classification="newsflash", status="backgrounded")
    update = _message_update(3, 3, text="请求发布此前约48分钟前发送的稿件，未明确催问进度")
    update["message"]["date"] += 2880
    repository.ingest_update(update, source_urls=[], own_bot_id="999")
    ai = _FakeAI({
        "classification": "newsflash", "request_type": "publish_request", "refers_to_previous": True,
        "reason": "请求发布此前发送的快讯", "related_message_index": 1,
        "writing_style": "none", "title": "", "content": "",
    })
    push, feed = _FakePush(), _FakeFeed()
    processor = BusinessNewsProcessor(repository=repository, ai_client=ai, model="test", push_client=push, feed_writer=feed)
    processor.process(repository.claim_pending(1)[0])
    row = repository.list_dashboard({"classification": "newsflash"})["items"][0]
    assert row["status"] == "publish_request_detected"
    assert row["related_message_id"] == 2
    assert row["classification"] == "newsflash"
    assert push.calls == feed.notices == []


def test_explicit_old_reply_uses_telegram_time_and_checks_publication(tmp_path: Path, monkeypatch) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1))
    update = _message_update(2, 2, text="上午的快讯怎么还没有发出来呢")
    update["message"]["reply_to_message"] = {
        "message_id": 1, "text": "上午提交的快讯", "date": update["message"]["date"] - 7200,
    }
    repository.ingest_update(update, source_urls=[], own_bot_id="999")
    ai = _FakeAI({
        "classification": "newsflash", "request_type": "follow_up", "refers_to_previous": True, "reason": "追问两小时前的快讯", "related_message_index": 1,
        "writing_style": "none", "title": "", "content": "",
    })
    monkeypatch.setattr(repository, "related_publication", lambda chat_id, message_id: "尚未查到正式发布记录")
    push, feed = _FakePush(), _FakeFeed()
    processor = BusinessNewsProcessor(repository=repository, ai_client=ai, model="test", push_client=push, feed_writer=feed)
    processor.process(repository.claim_pending(1)[0])
    row = repository.list_dashboard({"classification": "newsflash"})["items"][0]
    assert row["related_message_id"] == 1
    assert "尚未查到正式发布记录" in row["status_reason"]
    assert '"距本条秒数": 7200' in ai.prompts[0]
    assert push.calls == feed.notices == []


def test_document_upload_ingested_downloaded_and_forwarded_queue(tmp_path: Path, monkeypatch) -> None:
    docs_dir = tmp_path / "docs"
    monkeypatch.setenv("ODAILY_BUSINESS_NEWS_DOCS_DIR", str(docs_dir))
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))

    update = _message_update(2, 2, text=None)
    update["message"]["document"] = {
        "file_id": "file_abc",
        "file_name": "BiyaPay投教稿件.docx",
        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "file_size": 1024,
    }
    repository.ingest_update(update, source_urls=[], own_bot_id="999")
    item = repository.claim_pending(1)[0]
    assert item["document_name"] == "BiyaPay投教稿件.docx"

    class _FakeTelegram:
        def get_file(self, file_id: str) -> dict:
            assert file_id == "file_abc"
            return {"file_path": "documents/file_abc.docx"}

        def download_file(self, file_path: str, destination, *, max_bytes: int) -> int:
            Path(destination).parent.mkdir(parents=True, exist_ok=True)
            Path(destination).write_bytes(b"fake-docx-bytes")
            return 15

    ai = _FakeAI({})
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=ai,
        model="odaily-gpt-writer",
        push_client=_FakePush(),  # type: ignore[arg-type]
        feed_writer=_FakeFeed(),  # type: ignore[arg-type]
        telegram=_FakeTelegram(),  # type: ignore[arg-type]
    )
    processor.process(item)
    assert ai.calls == 0

    peeked = repository.claim_articles_for_forward(limit=5, peek=True)
    assert len(peeked) == 1
    assert peeked[0]["status"] == "article_pending_forward"

    claimed = repository.claim_articles_for_forward(limit=5, peek=False)
    assert len(claimed) == 1
    assert Path(claimed[0]["document_local_path"]).is_file()

    acked = repository.ack_article_forward(int(claimed[0]["id"]), ok=True, note="已发")
    assert acked is not None and acked["status"] == "article_forwarded"
    assert acked["document_local_path"] is not None
    # Verify cleanup helper deletes file inside docs_dir
    from packages.business_news.helpers import cleanup_document_file

    assert cleanup_document_file(acked["document_local_path"]) is True
    assert not Path(acked["document_local_path"]).exists()


def test_adjacent_url_uses_same_sender_and_only_immediate_neighbor(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    chat_id = _enable_group(repository, _message_update(1, 100, text="加入原文链接 https://example.com/source"))
    repository.ingest_update(
        _message_update(2, 101, text="下一条是不同发送者的普通内容", sender_id=88),
        source_urls=[],
        own_bot_id="999",
    )
    current = _message_update(3, 102, text="这是一条达到十五个字符的商务消息")
    repository.ingest_update(current, source_urls=[], own_bot_id="999")
    candidate = next(item for item in repository.claim_pending(5) if item["message_id"] == 102)
    assert candidate["chat_id"] == chat_id
    previous_urls, next_urls = repository.adjacent_urls(candidate)
    assert previous_urls == []
    assert next_urls == []


class _FakeAI:
    def __init__(self, payload: dict[str, str]) -> None:
        self.payload = payload
        self.calls = 0
        self.prompts: list[str] = []

    def generate_text(self, **kwargs) -> str:
        self.calls += 1
        self.prompts.append(str(kwargs.get("prompt") or ""))
        payload = dict(self.payload)
        payload.setdefault("request_type", None)
        payload.setdefault("refers_to_previous", False)
        return json.dumps(payload, ensure_ascii=False)


class _FakePush:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.calls: list[dict] = []

    def push(self, **kwargs) -> PushResult:
        self.calls.append(kwargs)
        return PushResult(ok=self.ok, status_code=200 if self.ok else 503, response_text="ok")


class _FakeFeed:
    def __init__(self) -> None:
        self.notices: list[dict] = []

    def upsert_business_news_notice(self, **kwargs) -> None:
        self.notices.append(kwargs)


def test_newsflash_uses_writer2_pushes_as_background_and_notifies_once(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    update = _message_update(10, 20, text="Gate 上线 Ritual 现货交易并推出相关 CandyDrop 奖池安排")
    _enable_group(repository, _message_update(9, 19, text="群组介绍消息"))
    repository.ingest_update(update, source_urls=["https://gate.com/news"], own_bot_id="999")
    item = repository.claim_pending(1)[0]
    ai = _FakeAI(
        {
            "classification": "newsflash",
            "reason": "Ritual 上线是可独立报道的产品事件。",
            "writing_style": "plain",
            "title": "Gate 将上线 Ritual 现货交易并推出 CandyDrop",
            "content": "Gate 将上线 Ritual 现货交易。CandyDrop 将推出相关奖励。",
        }
    )
    push = _FakePush()
    feed = _FakeFeed()
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=ai,
        model="odaily-gpt-writer",
        push_client=push,  # type: ignore[arg-type]
        feed_writer=feed,  # type: ignore[arg-type]
    )

    processor.process(item)

    row = repository.list_dashboard({})["items"][0]
    assert row["status"] == "backgrounded"
    assert row["classification"] == "newsflash"
    assert row["writer2_title"] == "Gate 将上线 Ritual 现货交易并推出 CandyDrop"
    assert row["source_url"] == "https://gate.com/news"
    assert ai.calls == 1
    assert len(push.calls) == 1
    assert push.calls[0]["dry_run"] is False
    assert push.calls[0]["is_publish"] is False
    assert push.calls[0]["is_push"] is False
    assert len(feed.notices) == 1
    assert feed.notices[0]["customer_name"] == "Soso"


def test_activity_is_retained_without_push_or_plugin_notice(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    repository.ingest_update(
        _message_update(2, 2, text="活动期间完成交易任务可参与抽奖并领取指定奖励"),
        source_urls=[],
        own_bot_id="999",
    )
    item = repository.claim_pending(1)[0]
    push = _FakePush()
    feed = _FakeFeed()
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=_FakeAI(
            {
                "classification": "activity",
                "reason": "内容要求完成交易任务并参与抽奖。",
                "writing_style": "none",
                "title": "",
                "content": "",
            }
        ),
        model="odaily-gpt-writer",
        push_client=push,  # type: ignore[arg-type]
        feed_writer=feed,  # type: ignore[arg-type]
    )

    processor.process(item)

    row = repository.list_dashboard({})["items"][0]
    assert row["status"] == "activity_pending_api"
    assert row["raw_text"] == "活动期间完成交易任务可参与抽奖并领取指定奖励"
    assert push.calls == []
    assert feed.notices == []


def test_article_is_retained_without_push_or_plugin_notice(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    article_text = (
        "媒体老师，我司研究员团队出了一篇解析谷歌论证比特币目前不受安全威胁的投教文章，"
        "想投稿一篇专栏，辛苦编辑老师帮忙审核～"
    )
    repository.ingest_update(
        _message_update(2, 2, text=article_text),
        source_urls=[],
        own_bot_id="999",
    )
    item = repository.claim_pending(1)[0]
    push = _FakePush()
    feed = _FakeFeed()
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=_FakeAI(
            {
                "classification": "article",
                "reason": "客户提交投教文章并请求专栏审核。",
                "writing_style": "none",
                "title": "",
                "content": "",
            }
        ),
        model="odaily-gpt-writer",
        push_client=push,  # type: ignore[arg-type]
        feed_writer=feed,  # type: ignore[arg-type]
    )

    processor.process(item)

    row = repository.list_dashboard({})["items"][0]
    assert row["classification"] == "article"
    assert row["status"] == "article_pending_forward"
    assert row["raw_text"] == article_text
    assert row["writer4_title"] is None
    assert row["writer2_title"] is None
    assert push.calls == []
    assert feed.notices == []


def test_extract_explicit_headline_ignores_leading_at_mention_lines() -> None:
    assert (
        _extract_explicit_headline(
            "@Leoandcrypto 辛苦发布\n\n\n"
            "GPT-6.3 Astra 正式登陆 B.AI，API 与 Chat 双端同步开放\n\n"
            "12 月 12 日，B.AI 平台宣布 OpenAI 最新旗舰推理模型 GPT-6.3 Astra 正式上线。"
        )
        == "GPT-6.3 Astra 正式登陆 B.AI，API 与 Chat 双端同步开放"
    )
    assert (
        _extract_explicit_headline(
            "@Leoandcrypto\n"
            "@BTC_BTC2021 老师来了\n"
            "Bitget 本周动态概览（12/4）\n\n"
            "升级私人财富管理服务"
        )
        == "Bitget 本周动态概览（12/4）"
    )
    assert (
        _extract_explicit_headline(
            "@Leoandcrypto 辛苦发布\n\n"
            "第一行正文没有空行分隔标题\n"
            "第二行继续补充正文内容"
        )
        is None
    )
    assert _extract_explicit_headline("@Harbour11 老师 我们分发完成并已开放交易了，辛苦也发一下：") is None


def test_plain_newsflash_skips_leading_at_mention_line_for_headline(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    raw_text = (
        "@Leoandcrypto 辛苦发布\n\n\n"
        "GPT-6.3 Astra 正式登陆 B.AI，API 与 Chat 双端同步开放\n\n"
        "12 月 12 日，B.AI 平台宣布 OpenAI 最新旗舰推理模型 GPT-6.3 Astra 正式上线，API 与 Chat 双端同步开放。"
        "欢迎登录 chat.b.ai/chat 即刻体验。\n\n"
        "链接：https://x.com/BAI_AGI/status/2131631911965728875"
    )
    repository.ingest_update(
        _message_update(2, 2, text=raw_text),
        source_urls=["https://x.com/BAI_AGI/status/2131631911965728875"],
        own_bot_id="999",
    )
    item = repository.claim_pending(1)[0]
    ai = _FakeAI(
        {
            "classification": "newsflash",
            "reason": "B.AI 平台上线 GPT-6.3 Astra 属于产品发布快讯。",
            "writing_style": "plain",
            "title": "@Leoandcrypto 辛苦发布",
            "content": "12 月 12 日，B.AI 平台宣布 OpenAI 最新旗舰推理模型 GPT-6.3 Astra 正式上线，API 与 Chat 双端同步开放。",
        }
    )
    push = _FakePush()
    feed = _FakeFeed()
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=ai,
        model="odaily-gpt-writer",
        push_client=push,  # type: ignore[arg-type]
        feed_writer=feed,  # type: ignore[arg-type]
    )

    processor.process(item)

    row = repository.list_dashboard({})["items"][0]
    assert row["status"] == "backgrounded"
    assert row["writer4_title"] == "GPT-6.3 Astra 正式登陆 B.AI，API 与 Chat 双端同步开放"
    assert row["writer2_title"] == "GPT-6.3 Astra 正式登陆 B.AI，API 与 Chat 双端同步开放"
    assert row["source_url"] == "https://x.com/BAI_AGI/status/2131631911965728875"
    assert "以 @XXX 开头的点名或提醒行" in ai.prompts[0]
    material_block = ai.prompts[0].split("<material>", 1)[1].split("</material>", 1)[0]
    assert "链接：" not in material_block


def test_strip_material_urls_removes_url_label_lines_and_keeps_real_text() -> None:
    raw = (
        "Gate 发布最新储备金报告：整体覆盖率达 114%\n\n"
        "认购分为两轮：\n"
        "第一轮面向现有用户。\n"
        "更多详情可查阅官方公告。\n\n"
        "详情链接： https://www.gate.com/announcements/article/103490\n"
        "信息源：[DefiLlama](https://defillama.com/cexs)\n"
        "数据来源：https://example.com/data\n"
        "原文链接：https://example.com/origin\n"
        "公告链接：https://example.com/notice\n"
        "**详情链接：** https://example.com/bold\n"
        "链接：https://example.com/plain\n"
        "详情链接：\n"
        "https://example.com/next-line\n"
        "Source: https://example.com/en"
    )
    cleaned = _strip_material_urls(raw)
    assert cleaned == (
        "Gate 发布最新储备金报告：整体覆盖率达 114%\n\n"
        "认购分为两轮：\n"
        "第一轮面向现有用户。\n"
        "更多详情可查阅官方公告。"
    )
    assert _strip_material_urls(
        "平台提升透明度。详情链接： https://www.gate.com/announcements/article/103490"
    ) == "平台提升透明度。"
    assert _strip_orphan_url_label_lines(
        "平台提升透明度。\n\n详情链接：\n信息源：\n数据来源：\n原文链接："
    ) == "平台提升透明度。"


def test_plain_newsflash_drops_trailing_detail_link_label_end_to_end(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    raw_text = (
        "Gate 发布最新储备金报告：整体覆盖率达 114%，BTC 用户资产较上期增长超 20%\n\n"
        "据官方公告，Gate 公布最新一期储备金报告。截至 2026 年 12 月 22 日，整体覆盖率达 114%。\n\n"
        "详情链接： https://www.gate.com/announcements/article/103490"
    )
    repository.ingest_update(
        _message_update(2, 2, text=raw_text),
        source_urls=["https://www.gate.com/announcements/article/103490"],
        own_bot_id="999",
    )
    item = repository.claim_pending(1)[0]
    ai = _FakeAI(
        {
            "classification": "newsflash",
            "request_type": None,
            "reason": "Gate 公布储备金报告属于可独立报道的快讯。",
            "related_message_index": None,
            "writing_style": "plain",
            "title": "Gate 发布最新储备金报告：整体覆盖率达 114%，BTC 用户资产较上期增长超 20%",
            "content": "据官方公告，Gate 公布最新一期储备金报告。截至 2026 年 12 月 22 日，整体覆盖率达 114%。\n\n详情链接：",
        }
    )
    push = _FakePush()
    feed = _FakeFeed()
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=ai,
        model="odaily-gpt-writer",
        push_client=push,  # type: ignore[arg-type]
        feed_writer=feed,  # type: ignore[arg-type]
    )

    processor.process(item)

    row = repository.list_dashboard({})["items"][0]
    assert row["status"] == "backgrounded"
    assert row["source_url"] == "https://www.gate.com/announcements/article/103490"
    material_block = ai.prompts[0].split("<material>", 1)[1].split("</material>", 1)[0]
    assert "详情链接" not in material_block
    assert "详情链接" not in row["writer4_content"]
    assert "详情链接" not in row["writer2_content"]
    assert "详情链接" not in push.calls[0]["content"]
    assert push.calls[0]["source_url"] == "https://www.gate.com/announcements/article/103490"


def test_short_article_submission_with_own_url_routes_to_article_forward(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    doc_url = "https://docs.google.com/document/d/1c8iMAOfMPT_o-vfmQO1I1kpeNFVT7VLBYMv9uzgE1V8/edit?tab=t.0"
    raw_text = f"这篇通稿也麻烦啦\n{doc_url}"
    repository.ingest_update(_message_update(2, 2, text=raw_text), source_urls=[doc_url], own_bot_id="999")
    ai = _FakeAI({
        "classification": "article",
        "request_type": "publish_request",
        "refers_to_previous": False,
        "reason": "新发通稿文档链接并请求安排发布",
        "related_message_index": None,
        "writing_style": "none",
        "title": "",
        "content": "",
    })
    push, feed = _FakePush(), _FakeFeed()
    processor = BusinessNewsProcessor(repository=repository, ai_client=ai, model="test", push_client=push, feed_writer=feed)
    processor.process(repository.claim_pending(1)[0])
    row = repository.list_dashboard({})["items"][0]
    assert row["classification"] == "article"
    assert row["status"] == "article_pending_forward"
    assert row["source_url"] == doc_url
    assert row["raw_text"] == raw_text
    assert f"本条消息自带链接（仅供分类与判断是否为新提交，禁止输出进标题或正文）：{doc_url}" in ai.prompts[0]
    assert push.calls == feed.notices == []


def test_new_article_link_with_polite_request_sees_previous_url_and_is_not_swallowed(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    repository.ingest_update(
        _message_update(2, 2, text="RootData 股票现货交易所榜单：Bitget 位列前三"),
        source_urls=["https://cn.rootdata.com/exchanges/stock/spot"],
        own_bot_id="999",
    )
    prev = repository.claim_pending(1)[0]
    repository.update_message(prev["id"], classification="newsflash", status="backgrounded")
    article_url = "https://www.chaincatcher.com/article/2315192"
    update = _message_update(3, 3, text=f"{article_url}\n辛苦这个稿件老师发一下呀")
    update["message"]["date"] += 2880
    repository.ingest_update(update, source_urls=[article_url], own_bot_id="999")
    ai = _FakeAI({
        "classification": "article",
        "request_type": "publish_request",
        "refers_to_previous": False,
        "reason": "新发外部文章链接请求发布",
        "related_message_index": None,
        "writing_style": "none",
        "title": "",
        "content": "",
    })
    push, feed = _FakePush(), _FakeFeed()
    processor = BusinessNewsProcessor(repository=repository, ai_client=ai, model="test", push_client=push, feed_writer=feed)
    processor.process(repository.claim_pending(1)[0])
    row = repository.list_dashboard({"classification": "article"})["items"][0]
    assert row["status"] == "article_pending_forward"
    assert row["related_message_id"] is None
    assert "https://cn.rootdata.com/exchanges/stock/spot" in ai.prompts[0]
    assert f"本条消息自带链接（仅供分类与判断是否为新提交，禁止输出进标题或正文）：{article_url}" in ai.prompts[0]
    assert push.calls == feed.notices == []


def test_new_newsflash_with_polite_request_is_still_written_and_backgrounded(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    repository.ingest_update(
        _message_update(2, 2, text="@editor 麻烦发下\n\nGate 上线新币现货交易\n\nGate 将于今日上线新币现货交易。"),
        source_urls=[],
        own_bot_id="999",
    )
    ai = _FakeAI({
        "classification": "newsflash",
        "request_type": "publish_request",
        "refers_to_previous": False,
        "reason": "自带新快讯正文并礼貌请求发布",
        "related_message_index": None,
        "writing_style": "plain",
        "title": "Gate 上线新币现货交易",
        "content": "Gate 将于今日上线新币现货交易。",
    })
    push, feed = _FakePush(), _FakeFeed()
    processor = BusinessNewsProcessor(repository=repository, ai_client=ai, model="test", push_client=push, feed_writer=feed)
    processor.process(repository.claim_pending(1)[0])
    row = repository.list_dashboard({})["items"][0]
    assert row["classification"] == "newsflash"
    assert row["status"] == "backgrounded"
    assert len(push.calls) == 1
    assert len(feed.notices) == 1


def test_msx_daily_observation_article_mute_helper() -> None:
    from packages.business_news.helpers import is_article_forward_muted

    assert is_article_forward_muted(
        customer_name="MSX",
        chat_title="MSX & 星球日报对接群",
        document_name="MSX美股每日观察_Snap最高赔5亿美元.docx",
    )
    assert is_article_forward_muted(
        customer_name="msx",
        raw_text="帮我们安排今天的每日观察哈～",
    )
    assert is_article_forward_muted(
        customer_name="",
        chat_title="MSX & 星球日报对接群",
        document_name="每日观察_20261231.docx",
    )
    # Non-每日观察 MSX article should NOT be muted
    assert not is_article_forward_muted(
        customer_name="MSX",
        chat_title="MSX & 星球日报对接群",
        document_name="MSX品牌深度专访.docx",
        raw_text="麻烦审核安排专栏",
    )
    # Other customer with 每日观察 should NOT be muted
    assert not is_article_forward_muted(
        customer_name="BiyaPay",
        chat_title="BiyaPay & Odaily",
        document_name="BiyaPay每日观察.docx",
        raw_text="帮我们安排今天的每日观察哈～",
    )
    # Substring collision like CMSX should NOT match MSX
    assert not is_article_forward_muted(
        customer_name="CMSX",
        chat_title="CMSX & Odaily",
        document_name="每日观察.docx",
    )


def test_msx_daily_observation_document_and_text_articles_are_silently_muted(tmp_path: Path, monkeypatch) -> None:
    docs_dir = tmp_path / "docs"
    monkeypatch.setenv("ODAILY_BUSINESS_NEWS_DOCS_DIR", str(docs_dir))
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    discovered = repository.ingest_update(
        _message_update(1, 1, chat_id=-4846730588, chat_title="MSX & 星球日报对接群", text="群组介绍消息"),
        source_urls=[],
        own_bot_id="999",
    )
    assert discovered is not None
    repository.save_group(chat_id=discovered["chat_id"], customer_name="MSX", enabled=True)

    # 1. Pure .docx upload with 每日观察 in filename -> muted without downloading document
    doc_update = _message_update(2, 2, chat_id=-4846730588, chat_title="MSX & 星球日报对接群", text=None)
    doc_update["message"]["document"] = {
        "file_id": "file_msx_daily",
        "file_name": "MSX美股每日观察_Snap最高赔5亿美元.docx",
        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "file_size": 2048,
    }
    repository.ingest_update(doc_update, source_urls=[], own_bot_id="999")

    # 2. Companion text message classified as article mentioning 每日观察 -> muted
    text_update = _message_update(
        3,
        3,
        chat_id=-4846730588,
        chat_title="MSX & 星球日报对接群",
        text="帮我们安排今天的每日观察哈～",
    )
    repository.ingest_update(text_update, source_urls=[], own_bot_id="999")

    # 3. Non-每日观察 MSX document -> still queued for forwarding
    other_doc = _message_update(4, 4, chat_id=-4846730588, chat_title="MSX & 星球日报对接群", text=None)
    other_doc["message"]["document"] = {
        "file_id": "file_msx_other",
        "file_name": "MSX品牌升级通稿.docx",
        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "file_size": 1024,
    }
    repository.ingest_update(other_doc, source_urls=[], own_bot_id="999")

    class _TrackingTelegram:
        def __init__(self) -> None:
            self.downloaded: list[str] = []

        def get_file(self, file_id: str) -> dict:
            self.downloaded.append(file_id)
            return {"file_path": f"documents/{file_id}.docx"}

        def download_file(self, file_path: str, destination, *, max_bytes: int) -> int:
            Path(destination).parent.mkdir(parents=True, exist_ok=True)
            Path(destination).write_bytes(b"fake-docx")
            return 9

    telegram = _TrackingTelegram()
    ai = _FakeAI(
        {
            "classification": "article",
            "reason": "请求安排每日观察稿件",
            "writing_style": "none",
            "title": "",
            "content": "",
        }
    )
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=ai,
        model="odaily-gpt-writer",
        push_client=_FakePush(),  # type: ignore[arg-type]
        feed_writer=_FakeFeed(),  # type: ignore[arg-type]
        telegram=telegram,  # type: ignore[arg-type]
    )

    for pending in repository.claim_pending(10):
        processor.process(pending)

    items_by_msg = {item["message_id"]: item for item in repository.list_dashboard({})["items"]}
    assert items_by_msg[2]["classification"] == "article"
    assert items_by_msg[2]["status"] == "article_forward_muted"
    assert items_by_msg[2]["document_local_path"] is None
    assert items_by_msg[3]["classification"] == "article"
    assert items_by_msg[3]["status"] == "article_forward_muted"
    assert items_by_msg[4]["classification"] == "article"
    assert items_by_msg[4]["status"] == "article_pending_forward"
    assert telegram.downloaded == ["file_msx_other"]

    queued = repository.claim_articles_for_forward(limit=10, peek=True)
    assert [row["message_id"] for row in queued] == [4]


def test_msx_daily_observation_newsflash_is_not_muted(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    discovered = repository.ingest_update(
        _message_update(1, 1, chat_id=-4846730588, chat_title="MSX & 星球日报对接群", text="群组介绍消息"),
        source_urls=[],
        own_bot_id="999",
    )
    assert discovered is not None
    repository.save_group(chat_id=discovered["chat_id"], customer_name="MSX", enabled=True)
    repository.ingest_update(
        _message_update(
            2,
            2,
            chat_id=-4846730588,
            chat_title="MSX & 星球日报对接群",
            text="MSX 每日观察栏目发布最新美股代币交易量数据，本周成交额突破 1 亿美元。",
        ),
        source_urls=[],
        own_bot_id="999",
    )
    push, feed = _FakePush(), _FakeFeed()
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=_FakeAI(
            {
                "classification": "newsflash",
                "reason": "MSX 披露成交额数据属于快讯",
                "writing_style": "plain",
                "title": "MSX 本周美股代币成交额突破 1 亿美元",
                "content": "MSX 每日观察栏目发布最新数据，本周美股代币成交额突破 1 亿美元。",
            }
        ),
        model="odaily-gpt-writer",
        push_client=push,  # type: ignore[arg-type]
        feed_writer=feed,  # type: ignore[arg-type]
    )
    processor.process(repository.claim_pending(1)[0])
    row = repository.list_dashboard({})["items"][0]
    assert row["classification"] == "newsflash"
    assert row["status"] == "backgrounded"
    assert len(push.calls) == 1
    assert len(feed.notices) == 1


def test_claim_api_silently_mutes_prequeued_msx_daily_observation_article(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace
    from packages.editor_plugin_api import EditorPluginNewsGenService

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ODAILY_BUSINESS_NEWS_DOCS_DIR", str(docs_dir))
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    discovered = repository.ingest_update(
        _message_update(1, 1, chat_id=-4846730588, chat_title="MSX & 星球日报对接群", text="群组介绍消息"),
        source_urls=[],
        own_bot_id="999",
    )
    assert discovered is not None
    repository.save_group(chat_id=discovered["chat_id"], customer_name="MSX", enabled=True)

    doc_update = _message_update(2, 2, chat_id=-4846730588, chat_title="MSX & 星球日报对接群", text=None)
    doc_update["message"]["document"] = {
        "file_id": "file_prequeued",
        "file_name": "MSX美股每日观察_测试.docx",
        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "file_size": 512,
    }
    repository.ingest_update(doc_update, source_urls=[], own_bot_id="999")
    item = repository.claim_pending(1)[0]
    local_file = docs_dir / f"{item['id']}_MSX美股每日观察_测试.docx"
    local_file.write_bytes(b"prequeued-doc")
    repository.update_message(
        int(item["id"]),
        classification="article",
        status="article_pending_forward",
        status_reason="稿件内容待接转发",
        document_local_path=str(local_file),
    )

    service = SimpleNamespace(business_news=repository)
    peek_result = EditorPluginNewsGenService.claim_business_articles_for_forward(service, {"limit": 5, "peek": True})
    assert peek_result["items"] == []
    assert local_file.exists()

    claim_result = EditorPluginNewsGenService.claim_business_articles_for_forward(service, {"limit": 5, "peek": False})
    assert claim_result["items"] == []
    assert not local_file.exists()
    row = repository.list_dashboard({})["items"][0]
    assert row["status"] == "article_forward_muted"
    assert row["document_local_path"] is None


class _FakeArticleAcker:
    def __init__(self, *, fail_with: Exception | None = None, self_user_id: str = "88888", ack_text: str = "收到") -> None:
        self.fail_with = fail_with
        self.self_user_id = self_user_id
        self.ack_text = ack_text
        self.calls: list[str] = []
        self._next_msg_id = 7000

    def send_ack(self, chat_id: str, *, text: str | None = None) -> int:
        self.calls.append(chat_id)
        if self.fail_with is not None:
            raise self.fail_with
        self._next_msg_id += 1
        return self._next_msg_id


def test_article_pending_forward_triggers_telethon_ack_for_ai_and_document(tmp_path: Path, monkeypatch) -> None:
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ODAILY_BUSINESS_NEWS_DOCS_DIR", str(docs_dir))
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    chat_id = _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))

    # 1) Pure document -> direct article_pending_forward -> sends ack
    doc_update = _message_update(2, 2, text=None)
    doc_update["message"]["document"] = {
        "file_id": "file_article_1",
        "file_name": "深度研报投稿.docx",
        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "file_size": 1024,
    }
    repository.ingest_update(doc_update, source_urls=[], own_bot_id="999")

    # 2) Text article with link -> Writer4 article -> sends ack
    repository.ingest_update(
        _message_update(3, 3, text="老师好，这是我们团队刚写好的专栏文章，麻烦审核发布 https://docs.google.com/document/d/abc"),
        source_urls=["https://docs.google.com/document/d/abc"],
        own_bot_id="999",
    )

    acker = _FakeArticleAcker()
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=_FakeAI(
            {
                "classification": "article",
                "request_type": "publish_request",
                "refers_to_previous": False,
                "reason": "客户提交专栏文章请求审核发布",
                "related_message_index": None,
                "writing_style": "none",
                "title": "",
                "content": "",
            }
        ),
        model="odaily-gpt-writer",
        push_client=_FakePush(),  # type: ignore[arg-type]
        feed_writer=_FakeFeed(),  # type: ignore[arg-type]
        article_acker=acker,
    )
    for pending in repository.claim_pending(10):
        processor.process(pending)

    assert acker.calls == [chat_id, chat_id]
    items_by_msg = {item["message_id"]: item for item in repository.list_dashboard({})["items"]}
    assert items_by_msg[2]["status"] == "article_pending_forward"
    assert items_by_msg[2]["article_ack_status"] == "sent"
    assert items_by_msg[2]["article_ack_at"] is not None
    assert items_by_msg[2]["article_ack_message_id"] == 7001
    assert items_by_msg[3]["status"] == "article_pending_forward"
    assert items_by_msg[3]["article_ack_status"] == "sent"
    assert items_by_msg[3]["article_ack_message_id"] == 7002

    # Idempotency: calling _ack_article_if_needed again must not send twice
    processor._ack_article_if_needed(items_by_msg[3])
    assert len(acker.calls) == 2


def test_muted_article_and_non_articles_do_not_trigger_telethon_ack(tmp_path: Path, monkeypatch) -> None:
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ODAILY_BUSINESS_NEWS_DOCS_DIR", str(docs_dir))
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    discovered = repository.ingest_update(
        _message_update(1, 1, chat_id=-4846730588, chat_title="MSX & 星球日报对接群", text="群组介绍消息"),
        source_urls=[],
        own_bot_id="999",
    )
    assert discovered is not None
    repository.save_group(chat_id=discovered["chat_id"], customer_name="MSX", enabled=True)

    # Muted MSX 每日观察 document
    muted_doc = _message_update(2, 2, chat_id=-4846730588, chat_title="MSX & 星球日报对接群", text=None)
    muted_doc["message"]["document"] = {
        "file_id": "file_muted",
        "file_name": "MSX每日观察0412.docx",
        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "file_size": 512,
    }
    repository.ingest_update(muted_doc, source_urls=[], own_bot_id="999")

    # Newsflash message
    repository.ingest_update(
        _message_update(
            3,
            3,
            chat_id=-4846730588,
            chat_title="MSX & 星球日报对接群",
            text="MSX 今日上线新美股代币交易对，支持 24 小时链上撮合。",
        ),
        source_urls=[],
        own_bot_id="999",
    )

    acker = _FakeArticleAcker()
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=_FakeAI(
            {
                "classification": "newsflash",
                "reason": "产品上线事件属于快讯",
                "writing_style": "plain",
                "title": "MSX 上线新美股代币交易对",
                "content": "MSX 今日上线新美股代币交易对，支持 24 小时链上撮合。",
            }
        ),
        model="odaily-gpt-writer",
        push_client=_FakePush(),  # type: ignore[arg-type]
        feed_writer=_FakeFeed(),  # type: ignore[arg-type]
        article_acker=acker,
    )
    for pending in repository.claim_pending(10):
        processor.process(pending)

    assert acker.calls == []
    items_by_msg = {item["message_id"]: item for item in repository.list_dashboard({})["items"]}
    assert items_by_msg[2]["status"] == "article_forward_muted"
    assert items_by_msg[2]["article_ack_status"] is None
    assert items_by_msg[3]["status"] == "backgrounded"
    assert items_by_msg[3]["article_ack_status"] is None


def test_telethon_ack_failure_does_not_block_article_forward_queue(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))
    repository.ingest_update(
        _message_update(2, 2, text="老师好，这是一篇深度专栏稿件，麻烦审核安排发布 https://example.com/article"),
        source_urls=["https://example.com/article"],
        own_bot_id="999",
    )
    acker = _FakeArticleAcker(fail_with=RuntimeError("session disconnected"))
    processor = BusinessNewsProcessor(
        repository=repository,
        ai_client=_FakeAI(
            {
                "classification": "article",
                "request_type": "publish_request",
                "refers_to_previous": False,
                "reason": "深度专栏投稿",
                "related_message_index": None,
                "writing_style": "none",
                "title": "",
                "content": "",
            }
        ),
        model="odaily-gpt-writer",
        push_client=_FakePush(),  # type: ignore[arg-type]
        feed_writer=_FakeFeed(),  # type: ignore[arg-type]
        article_acker=acker,
    )
    processor.process(repository.claim_pending(1)[0])

    row = repository.list_dashboard({})["items"][0]
    assert row["status"] == "article_pending_forward"
    assert row["article_ack_status"] == "failed:RuntimeError"
    queued = repository.claim_articles_for_forward(limit=5, peek=True)
    assert len(queued) == 1


def test_ingest_update_ignores_self_ack_but_keeps_other_messages_from_same_user(tmp_path: Path) -> None:
    repository = BusinessNewsRepository(tmp_path / "main.sqlite")
    _enable_group(repository, _message_update(1, 1, text="群组介绍消息"))

    repository.ingest_update(
        _message_update(2, 2, sender_id=88888, text="收到"),
        source_urls=[],
        own_bot_id="999",
        ignore_self_ack=("88888", "收到"),
    )
    repository.ingest_update(
        _message_update(3, 3, sender_id=88888, text="这是同一账号正常转发的超过十个字的新闻快讯素材"),
        source_urls=[],
        own_bot_id="999",
        ignore_self_ack=("88888", "收到"),
    )

    items = repository.list_dashboard({})["items"]
    assert [item["message_id"] for item in items] == [3]
    assert repository.last_update_id() == 3


def test_build_business_article_telethon_acker_disabled_without_session_env(monkeypatch) -> None:
    from packages.business_news.telethon_ack import build_business_article_telethon_acker

    monkeypatch.delenv("BUSINESS_NEWS_TELETHON_SESSION_PATH", raising=False)
    assert build_business_article_telethon_acker() is None


def test_telethon_acker_warms_dialogs_on_missing_entity_and_sends_direct_message() -> None:
    import asyncio
    from types import SimpleNamespace
    from packages.business_news.telethon_ack import BusinessArticleTelethonAcker

    class _FakeTelethonClient:
        def __init__(self) -> None:
            self.dialogs_loaded = False
            self.sent: list[tuple[object, str]] = []

        def is_connected(self) -> bool:
            return True

        async def is_user_authorized(self) -> bool:
            return True

        async def get_me(self):
            return SimpleNamespace(id=123456)

        async def get_dialogs(self):
            self.dialogs_loaded = True
            return []

        async def get_input_entity(self, peer_id: int):
            if not self.dialogs_loaded:
                raise ValueError("Could not find input entity")
            return ("entity", peer_id)

        async def send_message(self, entity, text: str):
            self.sent.append((entity, text))
            return SimpleNamespace(id=9901)

    acker = BusinessArticleTelethonAcker(
        session_path="/tmp/fake",
        api_id=12345,
        api_hash="0123456789abcdef0123456789abcdef",
        ack_text="收到",
        delay_min_seconds=0.0,
        delay_max_seconds=0.0,
    )
    fake_client = _FakeTelethonClient()
    acker._client = fake_client  # type: ignore[assignment]
    acker._send_lock = asyncio.Lock()

    msg_id = asyncio.run(acker._send_in_loop("-1003414449924", "收到"))
    assert msg_id == 9901
    assert acker.self_user_id == "123456"
    assert fake_client.dialogs_loaded is True
    assert fake_client.sent == [(("entity", -1003414449924), "收到")]
