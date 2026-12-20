# Business Wire、GlobeNewswire 免费采集补充调研

日期 2026-12-20。延续[第一轮通稿监控调研](2026-12-20-BusinessWire-GlobeNewswire监控调研.md)，验证通稿社的免费公开入口、实际新闻正文及分发伙伴。网络探针在官方生产服务器 `root@odaily-official:/opt/OdAIly` 执行，使用 Windows OpenSSH 连接，仅进行 HTTP 请求及解析测试。此次不部署采集服务，也不修改生产数据库或站点配置。

## 阶段性结论

GlobeNewswire 已取得生产环境可直接读取的官方 RSS 与详情 HTML，最新样本全文解析成功 10/10。Business Wire 的官方网站和 Feed 仍返回 403，但 FinancialContent 发布的按通讯社分类新闻列表与完整转载稿在生产环境均取得有效正文。两条路线的技术可行性已通过实测；交易时效需要观察实际发稿时刻，长期稳定性仍需连续监测。作为公开读取入口暂不需要付费账号，商业全文处理与转载许可应依据各方条款确认。

| 信源 | 优先发现 | 正文来源 | 本轮生产探针 |
| --- | --- | --- | --- |
| GlobeNewswire | 官方 `rss.globenewswire.com` RSS/Atom | 同属官方 `rss.globenewswire.com/news-release/...` | 5 条分类 Feed 全部 200，10/10 详情成功 |
| Business Wire | FinancialContent 的 `bizwire` 新闻列表 | FinancialContent 的 `bizwire-*` 原始通讯社转载正文 | 30 条列表，8/8 最新详情成功，另核实 MRNA 历史稿 |
| GlobeNewswire 补充 | FinancialContent 的 `gnwcq` 新闻列表 | 同站 GNW 转载正文 | 30 条列表，8/8 详情成功 |
| StreetInsider | 两家通稿的独立公开 RSS | StreetInsider 转载详情 | RSS 返回无正文的 304，MRNA 详情 403 |

## GlobeNewswire 官方入口

GlobeNewswire 官方[分类 Feed 目录](https://www.globenewswire.com/rss/list) 提供新闻主题、公开公司、行业等 RSS/Atom。源网站 `www.globenewswire.com` 在生产机器的同批测试中返回 403。其用于公开内容分发的独立子域 `rss.globenewswire.com` 可以返回结构化内容。[独立分发域的官方目录](https://rss.globenewswire.com/rss/list)在生产机器返回 HTTP 200，耗时 0.04–1.07 秒，包含 332 条 `RssFeed` 链接，且以相对路径提供 Feed。GlobeNewswire 旧版 WordPress 插件也公开使用该 RSS 主机，开发者标识为 `gnwbyintrado`，说明它属于通讯社发布的内容分发服务。[官方插件介绍](https://wordpress.com/plugins/globenewswire-news)。

### 发现测试

| 公共 URL | 格式 | 本次响应 |
| --- | --- | --- |
| [Public Companies RSS](https://rss.globenewswire.com/RssFeed/orgclass/1/feedTitle/GlobeNewswire%20-%20News%20about%20Public%20Companies) | RSS | 200，20 条，重复抽样请求耗时 0.28–0.33 秒 |
| [Public Companies Atom](https://rss.globenewswire.com/AtomFeed/orgclass/1/feedTitle/GlobeNewswire%20-%20News%20about%20Public%20Companies) | Atom | 200，20 条 |
| [Clinical Study RSS](https://rss.globenewswire.com/RssFeed/subjectcode/90-Clinical%20Study/feedTitle/GlobeNewswire%20-%20Clinical%20Study) | RSS | 200，20 条 |
| [Clinical Study Atom](https://rss.globenewswire.com/AtomFeed/subjectcode/90-Clinical%20Study/feedTitle/GlobeNewswire%20-%20Clinical%20Study) | Atom | 200，20 条 |
| [Mergers and Acquisitions RSS](https://rss.globenewswire.com/RssFeed/subjectcode/27-Mergers%20and%20Acquisitions/feedTitle/GlobeNewswire%20-%20Mergers%20and%20Acquisitions) | RSS | 200，20 条 |

上述 5 条 Feed 同批响应耗时 0.30–1.01 秒。缓存头 `max-age` 12–60 秒、`s-maxage=60`，单次 Public Companies RSS 返回 `max-age=45`。这表示公开 Feed 可以存在缓存层，需要关注其刷新频率。RSS 和实测 Atom 都只包含摘要，例如 Clinical Study 内容字段为 152–207 字符；应避免把摘要直接标记成全文。

Public Companies RSS 提供 `dc:identifier`、语言、发布者、贡献者、修改时间等元数据。最新 20 条覆盖了 3 种语言，也出现同一稿件的译文变体，最旧样本发布时间为 12 月 18 日 22:28 UTC。周末的列表历史跨度不能用来推断交易日高峰的保留时间，仍需测量 20 条容量是否足够。

### WordPress 分发 JSON

GlobeNewswire 的 WordPress 插件说明提供公开的 [WpFeed 搜索 URL 示例](https://rss.globenewswire.com/WpFeed/search/covid-19/timezone/Eastern%20Standard%20Time/dateFormat/MMM%20dd%20yyyy%20hh:mm)。本轮生产探针返回 HTTP 200 JSON，耗时 0.06–0.53 秒，20 条记录，`IsFullTextRss=false`。返回内容含摘要、`StockTickers`、`ISINs`、`OrgName`、`Identifier`、`Language` 及主题字段。例如以 Rezolve Ai 为检索目标的样本包含 `Nasdaq:RZLV`。如果新监控需要识别交易所、证券代码及发行人，这一路由可供补充元数据，全文继续从官方详情获取。

### 正文测试

RSS 返回的新闻详情若显示在 `www.globenewswire.com`，本次验证的公开官方 RSS 主机也提供相同路径的正文页面。应保持原 RSS 中链接及 `dc:identifier` 为来源身份、RSS 主机地址为实际抓取入口。LEPAS 样本的详情 `canonical` 指向 RSS 主机本身，因此可另记录实际抓取链接。

- [Bekaert 股份回购公告](https://rss.globenewswire.com/news-release/2026/12/17/3423244/0/en/bekaert-launches-a-new-share-buyback-program.html) 返回 HTTP 200，0.86 秒，约 71 KB HTML。原 `www` 详情本轮为 403。
- 对 Public Companies RSS 前 10 条内容的官方详情测试，10/10 返回 HTTP 200，耗时 0.45–1.47 秒。使用 `[itemprop=articleBody]` 或 `.article-body` 提取正文，字符数 3,873–11,788。页面含 `NewsArticle` JSON-LD、Open Graph 标题和精确到秒的发布日期。

此方案可直接复用 OdAIly 现有的 RSS 发现、解析校验和正文重试机制。首选官方详情主机，保存原始来源 URL、稿件 ID、实际请求 URL 与时间。监控重叠主题 Feed 时应按 ID 去重并保留更正/译文关系。

## Business Wire 与 FinancialContent

Business Wire 在第一轮公开说明中确认 RSS 提供标题/链接，媒体 Atom 全文与专线途径由合作方案提供。[官方 Feed 说明](https://www.businesswire.com/help/feed-options)。本轮在生产服务器请求 `www.businesswire.com`、`feed.businesswire.com`、官方 RSS 等仍收到 HTTP 403，仅改变为根域时请求超时。纯公开官方全文 Feed 尚未找到。

### 按原通讯社分组的公开分发列表

FinancialContent 自己的新闻栏目同时提供 Business Wire 和 GlobeNewswire 独立新闻分类，两家通稿的来源标签、发布时间、发行人可用于识别。页面有分页并支持从股票详情查询发布历史。

| 入口 | 探针结果 | 说明 |
| --- | --- | --- |
| [Business Wire 分类列表](https://markets.financialcontent.com/stocks/news/bizwire) | 200，0.98 秒，30 条稿件链接 | 按通讯社分类展示，不需要抓取所有来源后再匹配。 |
| [GlobeNewswire 分类列表](https://markets.financialcontent.com/stocks/news/gnwcq) | 200，0.99 秒，30 条稿件链接 | 同时作为 GlobeNewswire 补充发现和交叉验证入口。 |
| [所有通稿](https://markets.financialcontent.com/stocks/news?type=Press+Release) | 搜索工具可读 | 同时包括多个新闻分发机构，适合扩大覆盖时再评估。 |

FinancialContent 每篇详情可通过 `[itemprop=articleBody]` 提取正文，JSON-LD 提供精确发布时间和文章元数据。生产机器对 Business Wire 最新 8 条详情全部请求成功，0.96–1.20 秒，正文 2,074–11,377 字符；GlobeNewswire 最新 8 条详情也全部成功，0.99–1.27 秒，正文 3,953–5,913 字符。与 GNW 官方全文做同一稿件对照时，LEPAS 公告两站正文均为 4,591 字符，Rezolve 公告分别为 5,911 和 5,913 字符，内容长度接近。

列表可通过 `div.headline .right .title a` 定位稿件链接，`[itemprop=datePublished]` 显示如 `Today 6:00 EST` 的相对日期时间，同一新闻卡片还包含发行人、通讯社与证券代码。发布时间最终以详情 JSON-LD 中的 UTC 绝对时间为准。应分别保留发布者和涉及的证券代码，例如律所发布的投资者诉讼公告标注 The Rosen Law Firm PA 为发布者、YRD 为所涉股票，不能把该公告误报成上市公司自己公布的事件。

### MRNA 交易价值样本

[FinancialContent 上的 MRNA/默沙东联合公告](https://markets.financialcontent.com/lightport.lightport1/article/bizwire-2026-12-17-merck-and-moderna-announce-phase-2-interpath-005-trial-evaluating-intismeran-autogene-plus-keytruda-pembrolizumab-in-patients-with-radically-resected-high-risk-muscle-invasive-urothelial-cancer-met-criteria-to-support-clinical-program-e) 原文显示 2026-12-17 06:45 EST，与默沙东官网公告时间一致。生产请求 HTTP 200，耗时 1.05 秒，提取正文 84,351 字符、221 个段落，JSON-LD `datePublished=2026-12-17T11:45:00.000Z`。正文包含实际发布的中期分析、临床开发计划、研究设计及药品信息等，保留了关键交易事实与统计分析限制。页面正文末尾提供 Business Wire 原稿 ID `20261217796977` 的链接，可作为站内外原稿的关联依据。

重复探针分别读取 Moderna 官网、默沙东官网和 FinancialContent 转载，均返回 200，耗时分别为 0.69、1.18、1.81 秒。三个版本都包含六个指定关键词（预设、无病生存期、最终分析、正式统计检验、中期分析及 intismeran）。

两站显示同一原始发布时间只能说明样本归属和新闻时间吻合。实时监测时应分别记录来源公布时刻和 FinancialContent 首次可读时刻，衡量中间的分发等待时间。

## 重复轮询实测与列表分页

生产机器分别在 2026-12-20 UTC 12:48:11、12:48:43 和 12:49:14 执行三轮轮询，间隔约 30 秒。四个入口共 12/12 次返回 HTTP 200。

| 入口 | 耗时范围 | 解析结果及缓存信息 |
| --- | --- | --- |
| GlobeNewswire Public Companies RSS | 0.06–0.32 秒 | 每轮 20 条，列表内容不变；`max-age=7–38`、`s-maxage=60` |
| GlobeNewswire RSS 域 Newsroom | 0.04–0.70 秒 | HTML 可读取，但本次无法从静态页面提取详情链接；缓存 300 秒 |
| FinancialContent Business Wire 列表 | 0.95–0.97 秒 | 每轮 30 条，三轮链接不变 |
| FinancialContent GlobeNewswire 列表 | 0.95–0.97 秒 | 每轮 30 条，三轮链接不变 |

FinancialContent 的分页以 `CurrentPage=1` 为第二页、`CurrentPage=2` 为第三页。生产探针均返回 HTTP 200，每页 30 条，耗时约 0.96–0.99 秒。这为高峰补漏提供了实际可读的分页入口，例如 [BW 第二页](https://markets.financialcontent.com/stocks/news/bizwire?CurrentPage=1)、[BW 第三页](https://markets.financialcontent.com/stocks/news/bizwire?CurrentPage=2)。

正文内容也做了直接对照。LEPAS 在 GlobeNewswire 官方正文与 FinancialContent 转载的提取文本长度均为 4,591 字符，Python 字符串比较完全相等。本轮三组列表都没有出现新稿，暂时不能从三轮请求推断发布时间到发现时间的实际延迟，也不能确定美股交易时段的漏报率和长期访问成功率。

### 内容许可

FinancialContent [使用条款](https://www.financialcontent.com/tos) 要求取得书面许可才能复制、分发或制作衍生内容。其公开阅读页面与 [CloudQuote / NewsRPM API](https://www.cloudquote.io/products/api/505) 的媒体内容交付产品采用不同方式。可先核实新闻来源和事实，批量存储全文、AI 派生处理及商业输出的许可尚未确认。Business Wire 自身的[使用条款](https://www.businesswire.com/legal/terms-of-use)也需要结合通讯社授权确认。

## 其他公开渠道和成本筛选

| 来源及链接 | 能力 | 限制与结论 |
| --- | --- | --- |
| [StreetInsider Business Wire RSS](https://www.streetinsider.com/freefeed.php?cid=80)、[GlobeNewswire RSS](https://www.streetinsider.com/freefeed.php?cid=82) | 新闻网站自己公开提供的分类 RSS 链接，对应[列表 BW](https://www.streetinsider.com/Business%2BWire)和[列表 GNW](https://www.streetinsider.com/Globe%2BNewswire)，有 [MRNA 历史全文](https://new.streetinsider.com/dr/news.php?id=27487238)。 | 生产测试 RSS 在未发送条件请求头时返回 304 空响应，耗时 0.23–0.33 秒；MRNA 详情 403。其[低延迟 API](https://www.streetinsider.com/signup_content.php) 属 Premium 合作方案。 |
| [StockTitan](https://www.stocktitan.net/news/live.html) | 从授权渠道取得公司公告，[MRNA 全文](https://www.stocktitan.net/news/MRK/merck-and-moderna-announce-phase-2-in-terpath-005-trial-evaluating-xxq9cf094z0c.html)显示 06:45 EST。 | [官方延迟说明](https://www.stocktitan.net/how-our-feeds-work)为注册免费用户延迟 1 分钟、未登录 2 分钟、Silver 30 秒、Gold/Platinum 实时；[条款](https://www.stocktitan.net/terms-of-use)禁止网页自动抽取，RSS 仅供新稿通知，不允许自动分析，商业使用需要单独协议。可作为人工验证样本。 |
| [Feeder 的 BW 自定义 Heme RSS](https://feeder.co/discover/a54b2e8241/businesswire-com) | 已收录 MRNA 原公告，证明该分类 RSS 有此样本。 | 页面显示该 Feed 每 10 分钟抓取，内容为摘要；不足以满足及时的全文发现要求。 |
| [PressReleaseFeed](https://pressreleasefeed.org/) | 网站自称通过 RSS 和 JSON API 提供免费通稿，含 [Business Wire 分类](https://pressreleasefeed.org/releases?brand=businesswire)。 | 网站自行说明每小时刷新，且会清理通讯社品牌字段。无法作为低延迟主信源。 |
| [RTPR](https://rtpr.io/) | 自称实时聚合 BW、PRN、GNW、ACCESS 四家，有免费 Wire 及付费订阅。 | 官方首页限定个人非专业使用。无法仅凭广告速度承诺判断商业自动化可用性。 |
| [Newsfilter.io](https://newsfilter.io/docs) | 文档明确覆盖 [Business Wire、GlobeNewswire、PR Newswire](https://newsfilter.io/docs/news-sources)，提供 `POST /search`、`GET /content/:articleId` 和 WebSocket 等 API。 | [免费 Starter](https://newsfilter.io/api-plans) 每天 100 次请求且新稿延迟 1 小时，Basic 每月 35 美元延迟 15 分钟，Professional 每月 99 美元实时。若免费技术方案不能满足时效，才需要进一步验证其授权内容及调用限制。 |
| [Barchart](https://www.barchart.com/solutions/services/digital/news) | 提供多源新闻 API 与证券代码标签；[官方 API 介绍](https://www.barchart.com/solutions/blog/apis-for-financial-news)包含 Business Wire，[合作金融站 MRNA 历史记录](https://raymondjames.websol.barchart.com/?module=stockDetail&override=&region=&symbol=MRNA)可对照。 | API 为订阅产品，30 天试用仅面向符合条件的用户/企业。 |

## 后续验证建议

1. 优先用 GlobeNewswire 官方 Public Companies RSS 做发现，主题 Feed 做补充。从 RSS 官方子域读取正文；记录 Feed `Cache-Control`、`Age`、`dc:identifier`、`dc:modified`、`datePublished` 与首次接收时间。公开入口实测容量目前只有 20 条。
2. Business Wire 可先以 FinancialContent 的独立 `bizwire` 新闻列表验证技术表现。保留稿件发布者与通讯社标识，通过稳定转载稿 ID 或原站链接去重。正文保留交易信息和关键限定，弃掉页面导航、相关推荐、历史股价等外围信息。
3. 对三组候选路由做至少两个完整美股交易日对照。跟踪公开公司、临床/审批、并购、财务指引样本，比较每轮新增与列表容量，实测从稿件发布时间到首次可读、正文可用的 P50/P95/P99。单次网络请求耗时约 1 秒，尚不能描述通稿社与 FinancialContent 的实际发布延迟。
4. 遇到 403、429 或登录限制时，记录失败并按服务条款退避，优先选择官方公开 Feed 或已获得授权的分发接口。与站点确认适用的主动轮询频率、内部存储和商业用途。不要将未经验证的公开可读性直接作为商业许可依据。
5. 采集路线与新闻判断逻辑分开验收。公司公告涉及药品审批、临床试验结果及财务信息时，应保留完整事件事实，再由适用于全市场的判断器估计交易价值。现有 Crypto/AI 分流不能直接覆盖 MRNA 类型的消息。
