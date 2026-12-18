from packages.competitor_monitor.fetchers import (
    clean_scraped_html_text,
    clean_text,
    fetch_blockbeats,
    fetch_odaily,
    strip_ui_junk_lines,
)


def test_clean_text_only_normalizes_whitespace_and_paragraphs() -> None:
    raw = "  第一段   包含区块链收藏品、点赞数和原文链接说明。 \n\n  第二段   保留完整内容。  "
    assert clean_text(raw) == "第一段 包含区块链收藏品、点赞数和原文链接说明。 第二段 保留完整内容。"
    assert (
        clean_text(raw, preserve_paragraph_breaks=True)
        == "第一段 包含区块链收藏品、点赞数和原文链接说明。\n第二段 保留完整内容。"
    )


def test_strip_ui_junk_lines_only_removes_standalone_ui_button_lines() -> None:
    scraped_html = (
        "<p>微信扫码</p>"
        "<p>Coinbase 测试区块链收藏品能否吸引持久主流需求。</p>"
        "<p>点赞   收藏</p>"
        "<p>原文链接：https://example.com/news</p>"
        "<p>原文链接</p>"
    )
    assert (
        clean_scraped_html_text(scraped_html, preserve_paragraph_breaks=True)
        == "Coinbase 测试区块链收藏品能否吸引持久主流需求。\n原文链接：https://example.com/news"
    )
    assert (
        strip_ui_junk_lines("重要快讯\n据测试内容显示\n转发到微博", preserve_paragraph_breaks=False)
        == "据测试内容显示"
    )


def test_fetch_odaily_preserves_ui_words_and_brand_mentions(monkeypatch) -> None:
    class _Response:
        def raise_for_status(self) -> None:
            return None

        def json(self):
            return {
                "data": {
                    "items": [
                        {
                            "id": 548518,
                            "title": "Coinbase推出Coinbase Collect",
                            "content": (
                                "<p>Odaily星球日报讯 据 Lookonchain 监测，Coinbase 推出新产品。</p>"
                                "<p>此次推出也让 Coinbase 测试区块链收藏品能否吸引持久主流需求，此前 PANews 也报道过类似方向。</p>"
                            ),
                            "publishDate": "2026-12-18 15:47:32",
                            "sourceUrl": "https://news.bitcoin.com/example",
                        }
                    ]
                }
            }

    monkeypatch.setattr("packages.competitor_monitor.fetchers.requests.get", lambda *args, **kwargs: _Response())

    items = fetch_odaily(timeout_seconds=1.0)
    assert len(items) == 1
    item = items[0]
    assert item.title == "Coinbase推出Coinbase Collect"
    assert item.content == (
        "据 Lookonchain 监测，Coinbase 推出新产品。\n"
        "此次推出也让 Coinbase 测试区块链收藏品能否吸引持久主流需求，此前 PANews 也报道过类似方向。"
    )


def test_fetch_blockbeats_scrubs_brands_without_deleting_collectible_words(monkeypatch) -> None:
    class _Response:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self):
            return {
                "data": [
                    {
                        "id": 1001,
                        "title": "BlockBeats：实体收藏品平台上线",
                        "content": "<p>BlockBeats 消息，12 月 18 日，该平台主打区块链收藏品与点赞互动功能。</p>",
                    }
                ]
            }

    monkeypatch.setattr("packages.competitor_monitor.fetchers.requests.get", lambda *args, **kwargs: _Response())

    items = fetch_blockbeats(api_key="test-key", timeout_seconds=1.0)
    assert len(items) == 1
    assert items[0].title == "：实体收藏品平台上线"
    assert items[0].content == "该平台主打区块链收藏品与点赞互动功能。"
