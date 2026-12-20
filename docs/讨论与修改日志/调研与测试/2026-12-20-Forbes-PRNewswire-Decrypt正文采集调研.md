# Forbes Digital Assets、PR Newswire APAC、Decrypt 正文采集调研

日期 2026-12-20。生产探针在 `odaily-official` 的 `/opt/OdAIly` 执行，以只读请求和现有正文解析函数检查真实内容。未修改采集程序、配置、生产数据或服务。

## 生产现状

12 月 20 日读取最近 48 小时 systemd 日志，分别统计站点直抓 worker 和 Telegram worker 的状态。轮询成功包含没有新文章的批次，不能直接用于计算单篇正文成功率。

| 站点 | 直抓成功 | 发现/请求失败 | 详情解析失败 | Telegram 结果 |
| --- | ---: | ---: | ---: | --- |
| Forbes Digital Assets | 0 | 238 | 0 | 无 |
| PR Newswire APAC | 112 | 103 | 24 | 无 |
| Decrypt | 208 | 30 | 0 | 9 次直接成功，1 次补抓成功 |

## Forbes Digital Assets

现有 RSS `https://www.forbes.com/sites/digital-assets/feed/` 和栏目主页直连均返回 HTTP 403。Jina HTML 请求返回 HTTP 200，但只有 773 字节的验证页面。

### 发现入口

- [Forbes 官方新闻 Sitemap](https://www.forbes.com/news_sitemap.xml) 直连及 Jina HTML 均成功解析出 84 条全站近期新闻，耗时分别 0.47 和 0.50 秒。按当前栏目的 `/sites/digital-assets/` 路径过滤，本次返回 1 条目标新闻，发布时间为 2026-12-19 09:55 UTC。全站 Sitemap 的容量有限，持续轮询时需要观察目标栏目的覆盖率；原先配置的栏目的范围不能直接扩展到全站 Crypto 新闻。
- Feedly 镜像可返回历史记录，但最新条目发布时间停留在 2026-08-29。
- `https://www.forbes.com/digital-assets/news/` 直连可以取得前端页面，但此次响应没有新闻链接。Jina 强制实时获取测试可见更多 `/sites/` 链接，栏目范围和完整性仍需确认。

### 正文测试

选择 5 篇 12 月 8 日至 19 日发布的原文，生产机器直连 0/5（403），Jina HTML 0/5（200 验证页，约 0.51–0.76 秒）。一篇额外禁用缓存的测试仍为验证页，耗时 15.78 秒。本机另测 4 篇禁用缓存均未取得正文。

一篇原文的 `/amp/` 和 `?amp=1` 地址同为 403；其 Apple News 分享链接及 Jina HTML 只取得落地页信息，未取得原文正文。

当前可确认的授权方案如下。

- [TollBit Forbes](https://tollbit.com/marketplace/forbes/) 提供 Forbes 授权内容接口。按[内容获取文档](https://docs.tollbit.com/docs/content)通过授权令牌请求 `GET https://gateway.tollbit.com/dev/v2/content/{原文URL}`，按文章获取相应许可。费用和正文覆盖需要账号及样本验收。
- [Forbes 内容合作](https://tollbit.forbes.com/connect/content-partnerships/)提供定制 RSS 与新闻内容授权。

建议先恢复 Sitemap 发现能力，全文链路需要取得有效授权样本，或找到其他已验证的合法全文入口。正文缺失时应保留为待核查线索，不生成全文改写任务。

## PR Newswire APAC

### 发现入口

| 入口 | 生产测试 | 用途 |
| --- | --- | --- |
| [主站 APAC 官方 RSS](https://www.prnewswire.com/apac/rss/news-releases-list.rss) | 200，20 条，约 0.06 秒，含多语种标题、摘要、URL、发布时间 | 高频发现，正文须另取 |
| [主站 APAC 新闻 Sitemap 首页](https://www.prnewswire.com/apac/sitemap-news.xml?page=1) | 直连 403，经 Jina HTML 返回原始 XML 100 条，约 0.62 秒；禁用缓存仍返回 100 条（0.44 秒） | 补充发现，覆盖原 100 项列表规模 |
| 原 100 项 HTML 列表 | 直连 403，经 Jina HTML 可得 100 个新闻链接；禁用缓存 200，现有解析器解析 100 条（6.14 秒） | 可保留作为列表备选 |
| [Asia 英文官网全文 RSS](https://en.prnasia.com/story/industry-group/all-0.rss) | 200，20 条，约 0.35 秒，RSS `description` 内含新闻稿全文 HTML | 可直接提取已匹配的英文正文 |

主站 RSS 与 Sitemap 都保留多语种 APAC 范围。官方 RSS 目录为 [PR Newswire APAC RSS](https://www.prnewswire.com/apac/rss/) 与 [Asia RSS](https://en.prnasia.com/rss/)。

### 正文测试

选择主站 RSS 的最新 5 条多语种稿件，直连均因验证页返回 403。Jina HTML 原文 5/5 成功，现有 `parse_prnewswire_article` 可取得发布时间与正文（2,148–5,420 字符），请求耗时 0.53–1.11 秒。再抽取 3 条禁用 Jina 缓存，3/3 成功，4.50–4.76 秒。

Asia 英文 RSS `description` 清理后可直接取得新闻稿正文。官网 [APAC 区域列表](https://en.prnasia.com/apac_releases/recent_0.shtml)本次返回 25 个区域新闻 ID，RSS 20 条按 `story/<ID>-0.shtml` 与区域页 `/releases/apac/...-<ID>.shtml` 的 ID 匹配，有 12 条为 APAC 新闻，正文 1,967–8,494 字符。未匹配项可能属于 Global 或其他不在该页的稿件，不能自动推断为 APAC。

本机对照 5 篇相同英语稿件，Asia RSS 正文与主站正文长度仅相差 41–58 字符，确认了其正文价值。Asia 官网来源 ID 与主站 `302…` ID 不同，不能直接按数字换算。使用匹配的原主站 URL 和来源 ID 保持去重，通过标题、发布时间及正文核实跨域稿件身份。Asia 英文 RSS 覆盖范围小于现有主站多语种列表。

建议主站官方 RSS 高频发现，Jina Sitemap 补漏，已有详情解析器配合直连及 Jina HTML。确认为同一篇主站 APAC 稿件时可直接使用 Asia 英文全文 RSS，减少正文请求并保持现有业务范围。保留正文完整性和来源身份校验。

## Decrypt

Telegram `PhoenixNewsEN` 仍能成功发现新文章。保留该优先发现入口。

### 发现入口

- [官方 RSS](https://decrypt.co/feed) 本次 200，37 条、约 0.04 秒。仅有摘要，无 `content:encoded` 全文。Jina HTML 可以获取相同 XML。
- [官方新闻 Sitemap](https://decrypt.co/news-sitemap.xml) 直连 200，10 条，约 0.05 秒，Jina HTML 同样返回有效 XML（0.37 秒）。来自[官方 robots.txt](https://decrypt.co/robots.txt)，作为 RSS 失败时的补充发现。

### 正文测试

| 生产样本 | 成功率 | 请求耗时 | 正文长度 |
| --- | --- | --- | --- |
| 最新 5 篇原文直连 | 5/5 | 0.06–0.42 秒 | 3,067–4,373 字符 |
| 同 5 篇 Jina HTML | 5/5 | 0.94–1.48 秒 | 与直连一致 |
| 禁用 Jina 缓存抽测 3 篇 | 2/3 | 成功 8.78–10.00 秒，失败 11.42 秒（503） | 成功与原文一致 |
| 同 3 篇官方 AMP（原文 URL 增加 `?amp=1`） | 3/3 | 0.03–1.17 秒 | 2,417–3,873 字符，46–49 KB HTML |

本机对最新 5 篇直抓、Jina HTML、AMP 都取得正文，但 Jina 实时请求较慢。生产测试表明 Jina HTML 适合正文失败兜底，常规成功路径仍优先直连。

原文 HTML 的 `#__NEXT_DATA__` 中 `props.pageProps.post.content` 是正文 HTML，生产抽查 3 篇清理后分别为 3,426、2,430、3,870 字符。AMP 正文容器 `div[style="word-break:break-word"]` 对应 3,436、2,417、3,873 字符，均有正确 canonical。现有 `.post-content` 解析额外抓到一些页面插入的推广内容，建议优先从结构化文章内容提取，使用已有 DOM 解析兜底。AMP 可以作为轻量正文后备方式，另需验证全篇格式及时间字段。

独立 Next.js 数据请求在本机成功，但依赖会随站点部署改变的 build ID，单次请求 11.73 秒。没有必要在 HTML 内已有原始文章内容时优先使用。

## 综合落地建议

- Forbes Digital Assets：修复发现入口，全文授权方案需单独验收。
- PR Newswire APAC：官方 RSS + Jina Sitemap 发现，主站 Jina HTML 正文兜底，Asia 全文 RSS 匹配后直接使用。
- Decrypt：保留 Telegram 与现有直连，补充官方 Sitemap，优先结构化正文，AMP 或 Jina HTML 作正文后备。
- CoinDesk 已有的方案记录见 [CoinDesk 正文采集替代链路调研](2026-12-20-CoinDesk正文采集替代链路调研.md)。四站修改前可统一核算最近发布文章的首次有效正文耗时、成功率及漏检率；挑战页、无正文和不匹配原文均按失败处理。
