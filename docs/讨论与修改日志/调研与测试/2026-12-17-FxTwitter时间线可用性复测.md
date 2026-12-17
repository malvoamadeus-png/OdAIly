# FxTwitter 时间线可用性复测

2026-12-17 10:28（Asia/Shanghai），从 Windows 工作环境匿名请求 FxEmbed 的公开端点，覆盖 5 个公开账号。FxTwitter 仍能用来为热点候选账号取样。默认时间线路由在本轮全部返回 500，`with_replies` 路由的首两页全部可读。请求可用性和收到的账号样本量应分别记录。

## 接口和历史故障

- FxEmbed 为公开 X 账号提供 `GET /2/profile/{handle}/statuses`。接口接受用户名或 `id:{userId}`，`count` 默认为 20、最大 100，下一页携带 `cursor.bottom`。`with_replies` 切换到包含回复的时间线路由。无 cursor 时，`since` 通过状态码 204 表示第一页无比指定时间更新的帖子。需要严格时间窗时，客户端还应按时间戳过滤。官方说明公共服务没有硬性请求限额，但保留限制大规模访问的权利。[API 说明](https://docs.fxembed.com/api/introduction/) · [时间线接口](https://docs.fxembed.com/api/twitter/operations/2profilehandlestatuses/) · [运行端 OpenAPI](https://api.fxtwitter.com/2/openapi.json)
- 2026-12-10 21:52 UTC，FxEmbed 仓库工单报告多个地区的默认时间线返回 500。2026-12-11 的工单回报还记录了带 `with_replies` 请求偶发 404 或 500。当前实测复现默认时间线路由的故障表现。根因和故障期间的跨地区成功率缺少官方确认。[工单 #2850](https://github.com/FxEmbed/FxEmbed/issues/2850)
- 更早的 2026-11-23 本地记录曾使用默认路由为 `@168X_Fortune` 成功向前翻 12 页，最旧读到 2026-10-11。FxEmbed 仓库另有 2026-10-27 的全站报错工单，可作为不同历史事件的旁证。[11 月验证记录](2026-11-23-fxTwitter读取X账号发言时间线.md) · [工单 #2831](https://github.com/FxEmbed/FxEmbed/issues/2831)

## 本轮结果

首屏均请求 `count=20`。先用 `/2/profile/{handle}` 取得数字 ID，再分别测试用户名和 `id:{userId}` 路由。两种带回复的路由均往前取一页。表内条数为数字 ID 路由结果，两种路由在同一账号返回的每页条数和第二页最旧时间一致。

| 账号 | 资料 HTTP | 默认时间线 HTTP | `with_replies` 首屏 HTTP 和条数 | 首屏本人主帖或自串 | 第二页 HTTP 和条数 | 两页重复 ID |
| --- | --- | --- | --- | --- | --- | --- |
| `@OdailyChina` | 200 | 500 | 200，26 | 14 | 200，25 | 0 |
| `@WuBlockchain` | 200 | 500 | 200，23 | 23 | 200，21 | 3 |
| `@168X_Fortune` | 200 | 500 | 200，19 | 18 | 200，20 | 0 |
| `@RaoulGMI` | 200 | 500 | 200，37 | 8 | 200，35 | 2 |
| `@ethereum` | 200 | 500 | 200，20 | 0 | 200，1 | 0 |

用户名路由用了 `with_replies=true`，数字 ID 路由用了 `with_replies=1`。两组成功首屏的最新时间都在 12 月 16 至 17 日（UTC）。`@ethereum` 首屏 20 条均是该账号转发的他人原帖。单帖详情 `/2/status/20` 返回 200，搜索 `/2/search?q=from%3AWuBlockchain` 返回 503 并说明当前不可用。`fixupx.com/WuBlockchain/feed.xml` 初次返回 500，复试连接超时。本轮为单地区、单时间段小样本，未测实际多日成功率或批量并发容量。[示例资料](https://api.fxtwitter.com/2/profile/WuBlockchain) · [默认时间线](https://api.fxtwitter.com/2/profile/WuBlockchain/statuses?count=20) · [含回复时间线](https://api.fxtwitter.com/2/profile/WuBlockchain/statuses?count=20&with_replies=true) · [单帖详情](https://api.fxtwitter.com/2/status/20) · [搜索](https://api.fxtwitter.com/2/search?q=from%3AWuBlockchain)

## 对候选账号筛选的影响

- 用于画像的样本应保留帖子 ID、X 链接、时间、作者、转发者、引用和回复关系。区分本人转述、带观点的引用、本人参与讨论及纯转发，才能看出账号平时以什么方式传播事件。按 ID 去重，并保存实际覆盖日期、原始条数、可用条数及停止分页原因。`count` 是请求参数，实测首屏可出现 19 到 37 条。单个首发帖可解释 Grok 为什么找到了这个人，画像还应横跨多天、多起独立事件。[状态对象规格](https://api.fxtwitter.com/2/openapi.json) · [本轮测量](#本轮结果)
- 使用单次有界的近期采样，达到可用样本目标或时间窗口后结束。若 429、500、连接失败或 cursor 中断导致样本不足，保留候选及错误供重试或人工核查。也单独记录成功取到数据但独立事件样本少的情况。做旧订阅池的历史淘汰测算时，应结合生产采集覆盖率判断低发言数、零命中和停抓期间的可靠性。[本轮测量](#本轮结果) · [仓库降级结果定义](../../../backend/packages/common/fxtwitter_fallback.py#L464)
- 材料获取可复用仓库已有的 ID 缓存、真实 404 复核、`with_replies` 降级和帖型解析。`x_capture` 客户端已有主请求熔断。热点当前的 `fetch_account_identity_snapshot` 每轮先试主路由再降级，最多返回 4 条原创帖，用于判断自动快讯的直接涉事者。新画像需要独立于涉事者判定的取样范围和 cursor 跨页。历史研究脚本已有跨页去重，可参考它的分页行为。[共享降级逻辑](../../../backend/packages/common/fxtwitter_fallback.py#L557) · [收集者熔断接线](../../../backend/packages/x_capture/client.py#L384) · [热点模块当前取样](../../../backend/packages/hottopic/capture.py#L708) · [历史分页脚本](../../../scripts/x_callout_pilot.py#L186)
