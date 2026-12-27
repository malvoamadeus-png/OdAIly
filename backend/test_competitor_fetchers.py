from packages.competitor_monitor.fetchers import (
    clean_scraped_html_text,
    clean_text,
    fetch_blockbeats,
    fetch_odaily,
    fetch_panews,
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


def test_fetch_panews_enriches_external_original_link_and_full_content_with_cache(monkeypatch) -> None:
    calls: list[str] = []

    class _Response:
        def __init__(self, payload, status_code: int = 200) -> None:
            self._payload = payload
            self.status_code = status_code

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                import requests

                err = requests.HTTPError(f"HTTP {self.status_code}")
                err.response = self
                raise err

        def json(self):
            return self._payload

    list_payload = [
        {
            "id": "01a2b628-9de4-7610-83d7-4823f4b79841",
            "title": "PlatON：约90.08亿枚LAT遭未经授权增发",
            "desc": "PANews 12月27日消息，截断摘要。",
            "publishedAt": "2026-12-27T06:20:44.892Z",
        },
        {
            "id": "01a2b628-internal",
            "title": "站内链接不应透出",
            "desc": "PANews 12月27日消息，站内。",
            "publishedAt": "2026-12-27T06:19:00.000Z",
        },
        {
            "id": "01a2b628-404",
            "title": "详情返回404应降级并缓存",
            "desc": "PANews 12月27日消息，列表摘要。",
            "publishedAt": "2026-12-27T06:18:00.000Z",
        },
    ]

    def fake_get(url, *args, **kwargs):
        calls.append(url)
        if url.endswith("/articles"):
            return _Response(list_payload)
        if url.endswith("/01a2b628-9de4-7610-83d7-4823f4b79841"):
            return _Response(
                {
                    "id": "01a2b628-9de4-7610-83d7-4823f4b79841",
                    "originalLink": "https://x.com/PlatON_Network/status/2137060131942875578",
                    "content": "<p>PANews 12月27日消息，第一段完整内容。</p><p>第二段完整内容。</p>",
                }
            )
        if url.endswith("/01a2b628-internal"):
            return _Response(
                {
                    "id": "01a2b628-internal",
                    "originalLink": "https://www.panewslab.com/zh/articles/01a2ad99",
                    "content": "<p>PANews 12月27日消息，站内正文。</p>",
                }
            )
        return _Response({}, status_code=404)

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url, *args, **kwargs):
            return fake_get(url, *args, **kwargs)

    monkeypatch.setattr("packages.competitor_monitor.fetchers.requests.get", fake_get)
    monkeypatch.setattr("packages.competitor_monitor.fetchers.requests.Session", _Session)

    detail_cache: dict[str, dict] = {}
    items = fetch_panews(timeout_seconds=1.0, detail_cache=detail_cache)
    assert len(items) == 3
    assert items[0].source_url == "https://x.com/PlatON_Network/status/2137060131942875578"
    assert items[0].content == "第一段完整内容。\n第二段完整内容。"
    assert items[0].raw_payload["originalLink"] == "https://x.com/PlatON_Network/status/2137060131942875578"
    assert items[0].metadata["panews_detail_fetched"] is True
    assert items[1].source_url is None
    assert items[1].content == "站内正文。"
    assert items[2].source_url is None
    assert items[2].content == "列表摘要。"
    assert items[2].metadata["panews_detail_fetched"] is False
    assert len(calls) == 4

    # Second round hits detail_cache (including cached 404) -> only list endpoint requested.
    calls.clear()
    fetch_panews(timeout_seconds=1.0, detail_cache=detail_cache)
    assert len(calls) == 1
    assert calls[0].endswith("/articles")
