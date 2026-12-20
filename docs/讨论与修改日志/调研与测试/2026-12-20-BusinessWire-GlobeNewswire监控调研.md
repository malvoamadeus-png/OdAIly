# Business Wire、GlobeNewswire 通稿监控调研

日期 2026-12-20。本次调查重点为两家通稿社的首发发现、正文获取、覆盖范围和商业使用条件，以及 OdAIly 如何捕获可能影响交易决策的公司公告。

## 结论

- 两家通稿社均有官方机器可读 Feed 和面向媒体的定制新闻分发服务。Business Wire 的标准 RSS 主要用于发现标题，授权 Atom 支持全文；GlobeNewswire 提供按公司、主题、行业等分类的 RSS、Atom 和定制 Feed。
- MRNA 案例说明临床研究、FDA 等生物医药事件也可能具有很高的交易价值。现有 PR Newswire 监控仅覆盖 APAC，分类器只保留 Crypto、AI 相关内容，因此需要先确定新监控覆盖的市场范围和提醒链路。
- 公共 Feed 的访问成功率、发布覆盖、实际发现延迟和可商业使用范围需要分别验证。媒体专线支持实时分发的官方表述，不能量化 OdAIly 自身的端到端延迟。

## 首发样本核查

默沙东（NYSE: MRK）和 Moderna（Nasdaq: MRNA）在 2026 年 12 月 17 日发布联合公告。默沙东官网记录发布时间为 06:45 EST，即 11:45 UTC、北京时间 19:45。公告称个体化新抗原疗法 intismeran 与 KEYTRUDA 联合治疗在 INTerpath-005 试验二期队列的预设中期分析中达到无病生存期（DFS）门槛，支持扩大临床开发。此次中期分析未进行正式统计检验，公告未给出 HR 或 p 值，DFS 的正式检验将在最终分析进行。

- [Business Wire 原始公告](https://www.businesswire.com/news/home/20261217796977/en/Merck-and-Moderna-Announce-Phase-2-INTerpath-005-Trial-Evaluating-Intismeran-Autogene-Plus-KEYTRUDA-pembrolizumab-in-Patients-With-Radically-Resected-High-Risk-Muscle-Invasive-Urothelial-Cancer-Met-Criteria-to-Support-Clinical-Program-Expansion)，稿件 ID `20261217796977`。
- [默沙东官网新闻稿](https://www.merck.com/news/merck-and-moderna-announce-phase-2-interpath-005-trial-evaluating-intismeran-autogene-plus-keytruda-pembrolizumab-in-patients-with-radically-resected-high-risk-muscle-invasive-urothelial-cance/)。
- [Moderna 官网新闻稿](https://news.modernatx.com/merck-and-moderna-announce-phase-2-interpath-005-trial-evaluating-intismeran-autogene-plus-keytruda-pembrolizumab-in-patients-with)。

路透社 12 月 17 日的新闻简讯也显示 11:45 UTC。[存档转载](https://www.stockopedia.com/share-prices/moderna-NSQ%3AMRNA/news/brief-merck-moderna-announce-phase-2-in-terpath-005-trial-evaluating-intismeran-autogene-plus-keytruda-01a283e0-dd4f-7ac6-b013-a849c4f12d56/) 可用于对照分钟级时间。历史页面的显示时间无法还原各分发渠道首次可读的精确时刻。本次未取得当日逐笔行情或分发接收记录，尚未验证股价涨幅、持续时间及可交易窗口。

## Business Wire

| 入口 | 官方说明与可用场景 |
| --- | --- |
| [Newsroom](https://www.businesswire.com/newsroom) | 按最新时间浏览，可按关键字、行业、地域、主题、语言筛选。公开列表和详情包含公司公告。 |
| [RSS 与新闻 Feed 说明](https://www.businesswire.com/help/feed-options) | RSS 提供标题及原文链接，可按行业和主题定制，组合多个分类。适合发现；需要额外获取有权限使用的全文。 |
| [媒体合作 Feed](https://www.businesswire.com/media-journalist-tools) | 提供实时更新的标题或全文 Feed。授权 Atom 可传递全文并存储于使用方网络内；NX 和 FTP/SFTP 提供 NewsML/XHTML 或 HTML。 |
| [PressPass](https://www.businesswire.com/media-journalist-tools) | 按主题、公司等订阅邮箱更新，当前官网明确说明 daily，不能据此承诺低延迟。 |

Business Wire 2019 年的官方产品说明称其将通稿直接送入 AP、Dow Jones、Thomson Reuters、Bloomberg 等新闻系统。这支持通稿社处于重要的原始信息分发环节，但说明文件未公布公开 RSS 的缓存或投递时延 SLA。[官方产品说明 PDF](https://pr.businesswire.com/hubfs/2019%20Product%20PDFs/BW%20PR%20Services%206.12.19.pdf#page=2)。

其 2024-01-01 生效的官网使用条款允许读取新闻稿和获取 RSS，对网站信息的聚合、存储、复制、再分发以及未经事先书面同意的商业使用有所限制。用于 OdAIly 自动全文入库、分类、写作和新闻分发，应与其媒体合作团队确认授权 Feed 的许可范围、频率、价格及延迟指标。公开 RSS 可访问与可开展商业自动化是两个不同的验收事项。[Business Wire 使用条款](https://www.businesswire.com/legal/terms-of-use)。

## GlobeNewswire

| 入口 | 官方说明与可用场景 |
| --- | --- |
| [RSS/Atom 分类目录](https://www.globenewswire.com/rss/list) | 提供 Public Companies、Clinical Study、Earnings、M&A 等业务主题及各行业 RSS、Atom、JavaScript。使用重叠分类可补充发现。 |
| [Public Companies RSS](https://www.globenewswire.com/RssFeed/orgclass/1/feedTitle/GlobeNewswire%20-%20News%20about%20Public%20Companies) | 覆盖公开公司新闻，具体市场、数量、保留时间待直连测试确认。 |
| [Clinical Study RSS](https://www.globenewswire.com/RssFeed/subjectcode/90-Clinical%20Study/feedTitle/GlobeNewswire%20-%20Clinical%20Study) | 可额外监控临床研究相关稿件。 |
| [免费 Reader Account](https://pnrlogin.globenewswire.com/en/register) | 官方允许注册免费阅读账户，设置新闻提醒、定制 RSS 和邮件摘要，访问历史新闻。 |
| [媒体合作 Feed](https://www.globenewswire.com/newswire-press-release-content) | 提供按主题、区域、行业、交易所定制的新闻 Feed，可含全文、媒体资产和财务表格。支持媒体按需求申请自定义分发。 |
| [Media Relations](https://www.globenewswire.com/Home/About/Media-Relations) | 提供 ANPA、NITF、NewsML、RSS、Atom 等分发格式。官方列出 Reuters、Dow Jones、Bloomberg 等内容分发渠道，并提供媒体联系渠道。 |

GlobeNewswire 官方媒体合作页面明确邀请新闻出版商申请 Feed，媒体联系人 `PR-MediaRelations@notified.com`。免费阅读账户的条款与商业媒体合作授权应分别确认；目前未取得商业使用的详细报价、完整抓取许可或分发 SLA。Notified 门户的 [Terms and Conditions](https://portal.notified.com/terms-conditions/en) 约束其 GlobeNewswire 服务，具体媒体使用范围以对应合作协议为准。

可用于详情字段验证的公开样本为 [Bekaert 宣布启动新股份回购计划](https://www.globenewswire.com/news-release/2026/12/17/3423244/0/en/bekaert-launches-a-new-share-buyback-program.html)，稿件 ID `3423244`，原文页面标出 2026-12-17 01:30 ET，发行人、全文及回购上限均有明确披露。

## Reg FD 与时效

SEC 的 Regulation FD 要求发行人向规定范围的证券专业人士或可能据此交易的持有人选择性披露重大非公开信息时，通常须对公众同步披露（有意披露），或及时披露（无意披露）。公开途径可以是 Form 8-K，也可以是合理设计、具有广泛且非排他性覆盖的分发方式。广泛流通的通讯社新闻稿是常见的可接受方式。规则没有指定必须通过 Business Wire、PR Newswire 或 GlobeNewswire，也没有对三家授予特别的法定安全港。[SEC 2000 年规则](https://www.sec.gov/rules-regulations/2000/08/selective-disclosure-insider-trading)；[SEC 关于 Regulation FD 的说明](https://www.sec.gov/newsroom/speeches-statements/051701wssec-testimony-regulation-fair-disclosure)。

SEC 2008 年的 Release No. 34-58288 明确，在特定条件下公司网站本身可以满足公开披露要求。判断因素包括投资者是否认识该渠道、信息是否及时便捷地公开可读、网站的披露实践与技术能力等。[SEC 公司网站披露指引，第 24–25 页](https://www.sec.gov/files/rules/interp/2008/34-58288.pdf#page=24)。

Business Wire 的官方 NewsHQ 产品资料确实说明企业新闻室支持自动发布 Business Wire 新闻稿。[NewsHQ 官方资料](https://www.businesswire.com/portal/binary/com.epicentric.contentmanagement.servlet.ContentDeliveryServlet/services/pdfs/newshq.pdf)。这说明通稿社可向企业官网同步内容，但不足以认定本次 Merck/Moderna 的实际同步机制，也未测得各企业 CDN 延迟。需要在发生新公告时，同时记录官方 Feed、官方详情页面与指定公司 IR 页面首次可读时间，才能判断时效优势。

## 本机网络探针

2026-12-20 使用 Windows Python `requests`，Mozilla UA、15 秒超时。

| 来源 | 测试结果 |
| --- | --- |
| Business Wire Feed 根路径、Earnings RSS、自定义血液系统肿瘤临床研究分类 RSS | 3 个均返回 403 Access Denied，1.05–1.39 秒，响应 Cache-Control 为 max-age=0。 |
| Business Wire Newsroom、旧版 portal news、robots.txt、portal RSS 目录 | 前三个连接被断开，旧 RSS 目录超时。 |
| GlobeNewswire RSS 目录、NewsRoom、robots.txt、两条候选 Feed | 均返回 403，约 1.04–1.08 秒。 |
| GlobeNewswire 官方目录实际指向的 Public Companies RSS/Atom、Clinical Study RSS/Atom、M&A RSS | 5 个均返回 403 Access Denied，1.12–1.25 秒，未取得新闻条目。 |
| Business Wire 样本公告完整 URL | 12 秒请求超时。搜索工具另行取得可读全文。 |

计划通过 Windows OpenSSH `ssh.exe -F C:/Users/A/.ssh/config odaily-official` 在 `root@odaily-official:/opt/OdAIly` 执行只读网络探针，实际连接 `8.217.53.11:22` 超时，未执行远端命令。生产网络访问尚未验证，无生产数据、运行资产或服务变更。

搜索工具可以读取官方新闻详情及 RSS 目录，但不代表 OdAIly 部署环境能够通过同一网络路径直接获取实时 Feed。上述响应也无法据此推断站点实际缓存策略。

## OdAIly 接入设计与验收

现有 `backend/packages/non_mainstream_media/fetcher.py` 已支持专用路由、每站独立调度、RSS/Sitemap 发现和正文提取。`prnewswire_apac` 以 30 秒间隔监控 APAC，使用 `mixed_source` 的全文 Crypto/AI/discard 分流器。`classifier.py` 的 `build_mixed_source_prompt` 明确丢弃 AI/Crypto 之外的一般商业和普通科学内容。Global 通稿未纳入现有 APAC 发现范围，非 Crypto/AI 的生物医药消息会在分流中进入 `discard`。参考 [收集者-非主流媒体](../../OdAIly代码与整体设计/收集者-非主流媒体.md) 与对应代码。新增两家信源前，应明确是否纳入全市场重大公司公告及 PR Newswire Global，避免仅补充两个网站却仍遗漏 MRNA 类事件。

| 优先级 | 发现与内容路由 | 当前状态 |
| --- | --- | --- |
| P0 | Business Wire 官方媒体 Atom 全文，或 NX/FTP/SFTP；GlobeNewswire 官方媒体全文 Feed（NewsML/RSS/Atom 等） | 可申请，具体价格、授权和推送时效待确认。 |
| P1 | 官方公开 RSS/Atom 按公开公司、临床研究、并购等主题补漏；有权限的原文用于核实详情 | 官方目录和模式已确认，本机请求受限，生产网络尚未验证。 |
| P2 | 已获授权的公司官网、合作伙伴或分发渠道作为交叉验证及补漏 | 需建立实际覆盖和延迟的基线。 |

建议按以下阶段推进。

1. 首先确定监控范围。若目标为全市场交易机会，则监控公开公司重大事件，包含生物医药临床、监管审批、并购、财报与预期变动、重大融资、重要订单及监管行动等。Crypto 与 AI 内容继续使用已有链路，其他市场事件须具备相应的主题判断和提醒入口。
2. 使用官方全量或公开公司 Feed 作为首选发现候选。分行业/主题 Feed 用于覆盖和重点事件补漏。优先获取授权可存储的全文 Feed，以减少逐篇详情访问及延迟。每家通稿社需要独立调度，不阻塞其他来源。
3. 使用稿件 ID、规范链接与原始发布时间完成站内去重和首次轮询基线。保留发布主体、证券代码（交易所+代码）、原文链接、发布时间、首次发现时间、全文或摘要状态。公司官网、通讯社及转载可能同时出现，按发行人、原文事件和稿件时间做跨源合并，保留修改/更正公告关系。
4. 实时新闻提醒需要标题和摘要即使正文尚未获取也能进入待判断链路；需要解释具体数据、负面归属或临床结论时，必须取得足以支持判断的正式材料。设计上优先避免误导交易和错误主体归因。
5. 技术验收连续覆盖美股盘前、盘中、盘后及至少两个交易日的公告高峰，统计 Feed 内最新条目、每轮新增、最大可保留条数、请求成功率、HTTP 304/429/403、正文可得率、重复及遗漏。记录源发布时间、发现时间、正文可读时间和进入提醒链路时间的 P50/P95/P99，测试 30 秒与更短的授权轮询策略或官方推送方式。初步验收目标为有效请求成功率 ≥99%、对照范围内发现覆盖 ≥99%、交易价值样本发现 P95 ≤30 秒、全文获取成功率 ≥99%，同稿件重复提醒为 0，发生公开 Feed 滚动溢出时有明确补漏能力。这里的数值仅是监控设计目标，需按授权接口限制、消息量及实测延迟调整。定期对照公开 Newsroom、公司官网及主题样本；仅一次静态请求无法评估实时延迟。
