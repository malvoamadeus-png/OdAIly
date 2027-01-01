# 控制台-X Agent

## 边界

`X Agent` 是控制台一级工作区。它包含热点话题、热点自动快讯、账号目录、市场情绪、按头操作和投资线索。热点自动快讯已接入本地流水线；其自动发布契约见《热点自动快讯：事件追踪升级计划书》。

普通入口默认进入热点话题；URL 中显式指定有效的 `x_agent_tab` 时进入对应子页面。

生产 X Agent 运行数据位于活动 PostgreSQL 的 `hottopic` schema，显式 SQLite 兼容模式使用 `data/runtime/hottopic.sqlite`。热点话题、市场情绪、按头操作和投资线索业务上独立于 X 快讯信源，不读取或修改主快讯的 `x_capture_accounts`、`tasks`、`write_flow` 或发布队列。市场情绪、按头操作和投资线索生成内部结果，按头操作和投资线索同时提供独立 Chrome 投资信息流，详见《X Agent投资信息流插件》。热点自动快讯仅将实质官方事件进展通过专用 outbox 写入主快讯链路。

AI 审阅是 X Agent 之外的控制台一级模块。它只读复用近期 X Capture 任务、HotTopic inbox 和 X Agent 标的/项目结果，不改变这些模块的消费状态。审阅台不写入 X Capture 或 HotTopic 账号目录；人工认可的候选由管理员在现有账号管理界面手动维护。完整接口、事件筛选和每日用量边界见 控制台-AI审阅.md。

## 热点自动快讯（已上线）

热点自动快讯不是账号目录的第四个订阅开关。它从 HotTopic 的 `track` 判断创建独立事件和 cycle，以 GPT Web Search 搜索可能提供第一手进展的 X 账号候选，再通过 FXTwitter 读取候选账号简介和最多 4 条最新原创帖子，由 AI 判断账号是否代表事件主体、负责处置方或直接涉事者。媒体、研究、KOL、社区、行情/链上观察及其他转述账号不会进入追踪池；只有身份判断通过的账号才进入事件专用 inbox，按 1 分钟目标轮询。

追踪资格判断在收集轮次扫描可见热点，不受单批聚合影响账号的限制。候选窗口最多取 100 条，每轮最多判断 12 条；排序优先未判断项和失败重试项，再按首次入队时间处理，避免高热度已判断话题长期挤占新事件。`event_tracking_topic_observations` 保存首次入队、最近尝试、判断状态、耗时、理由和失败/重试信息；`event_tracking_audit` 留存逐次判断开始、完成与失败事件。热点详情展示尚未入队、排队、判断中、已追踪、不追踪、失败/关闭状态及原因和时间，便于区分资格不符、处理排队和模型失败。

`observe_topics` 作为顶层阶段运行，调用前必须结束连接上的调用方事务；它拒绝在外层事务中执行，以免提交调用方工作或把事务带过模型请求。保存观察结果的 helper 只在自己开启事务时提交或回滚；被更大的事务调用时保留调用者的原子性。无变化观察返回和 Web Search 等外部调用边界均不得遗留本阶段写事务。

每条通过身份判断的事件主体/直接涉事者账号新帖都先经过事件相关性和信息增量判断。只有 `material_progress` 才会更新事件时间线并通过 outbox 进入 `tasks.source = 'event_tracking'`；该任务复用全站搜索、写作和格式化，查重通过后挂入编辑后台，状态为 `ready_review`，发布前由人工审核。`relevant_no_progress`、`irrelevant`、营销和重复内容都只保存审计，不创建普通 HotTopic 或快讯任务。AI 对账号身份的判断不等于外部认证，帖子主张仍须归属原帖并由编辑审核。

AI 首次将热点判定为 `track` 并创建事件后，后端会向 Chrome 信息流写入一条高频提醒，标题为 `热点自动快讯新增：{事件标题}`。提醒使用 `event_id` 幂等，不为历史事件补发，也不会因标题更新、重复观察或 worker 重启重复出现；提醒卡片可进入控制台的 X Agent/热点自动快讯页，人工可在那里删除不合适的追踪事件。插件提醒属于次级展示链路，写入失败只保留审计，不阻断事件追踪。

进入编辑后台后，发布者还会将最终标题和正文写入插件高频流的普通 `newsflash` 条目，标为“待人工审核”，与首次建立追踪事件的提醒独立。候选账号帖子的写作归属和共享模板边界见 `编写者1.md`。

## 昨夜热议

“昨夜热议”是热点话题下的每日快讯子功能，由 `odaily-hottopic.service` 在北京时间每天 08:30 后执行。它只检查当天北京时间 00:00 起首次出现的可见、已生成总结的热点，按现有参与账号热度分数和 24 小时参与数排序，不调用站外搜索。

`HOTTOPIC_YESTERDAY_HOT_DISCUSSION_ENABLED` 控制该子功能，默认 `true`；设为 `false` 可暂停每日选择和后台投递，不影响同一 worker 的热点采集、事件追踪、市场情绪或按头操作。关闭时 dashboard 状态为 `disabled`。

候选必须是有具体人物、机构或项目动作，或已在热议总结中带来明确影响的事件；总结还必须出现事件动作词，并排除行业趋势、分析观点、积分机制和社区讨论等总结形态。该判断依据 HotTopic 已生成的话题标题、正文和参与热度，不保证发现所有未被热点话题识别的新闻。每日只提交一条，标题为 `昨夜精彩事件：{热点标题}`，正文来源为热点原正文，并仅复用编写者2的 `format_brief` 字符格式整理；不经过搜索者、判断者、编写者1或发布者自动发布判断。Push Data 请求固定 `isPublish=false`、`isPush=false`，仅挂后台。

每个北京时间日期在 HotTopic SQLite 中持久化一次选择/投递状态，使用日期和 topic ID 作为幂等键。没有合格候选时记录 `no_candidate`；推送失败或响应不确定时也不自动重试，以免重复创建后台稿件。Push Data endpoint 沿用 `ODAILY_PUSH_ENDPOINT`。

热点话题 dashboard 同步返回当日执行状态。页面显示待执行/等待 worker/执行中/无合格候选/已挂后台/格式化失败/推送失败、检查数量、排除数量、选中标题及错误信息。`waiting` 表示已过 08:30 但当天没有运行记录，可据此检查 `odaily-hottopic.service`。

控制台展示当前/已结束事件、账号身份判断及理由/线索、FXTwitter 简介和近期原创帖、进展判断、快讯结果、GPT 搜索记录、Prompt 版本和自动失败。身份判断未完成、拒绝或不明确的账号不会轮询；暂时性 FXTwitter/模型错误保留候选并重试身份判断，不重复 Web Search。只有被判定为 `material_progress` 的已通过账号帖子才会显示在快讯投递区；该区同时展示任务状态、生成阶段、可用草稿或终稿标题/正文、发布决定、时间和原帖链接。`ready_review` 表示已经挂入人工审核后台；`relevant_no_progress` 与 `irrelevant` 仍只保留审计记录。

管理员可以在事件详情中删除热点自动快讯。删除是软删除：通过 `POST /console/auto-newsflash/dismiss` 写入人工忽略记录，停止后续追踪、结束活动 cycle、释放账号绑定、取消尚未发布的 outbox 和主 SQLite 任务，并从默认事件列表隐藏；事件、账号帖子、判断、已进后台稿件和审计记录都保留。重复删除返回幂等结果，不提供网页恢复入口。任务 1 仍只有 `track` / `do_not_track`；Web Search、资料读取和身份判断失败按阶段自动重试，身份资料/模型暂时失败不会重复 Web Search。最近 72 小时内因旧 Web Search 发现请求失败的事件最多自动重新搜索一次；因旧身份规则判为 `unclear` 的事件复用旧 handle 重新读取 FXTwitter 并复查身份，不重复 Web Search。初始 72 小时、24 小时静默退出、单次进展最多延长 48 小时、7 天硬上限、每事件 3 账号与全局 15 账号上限见正式任务书。

## 账号目录

账号以规范化 X handle 唯一。每个账号维护四个订阅开关：

- `hot_topic_enabled`
- `market_sentiment_enabled`
- `project_promotion_enabled`（按头操作的兼容内部字段）
- `investment_leads_enabled`

升级时通过一次性迁移打开所有既有账号的投资线索开关；迁移版本落在 `hottopic_migrations`，后续启动和导入不会重置人工选择。网页新增、批量导入和脚本导入的新账号默认打开热点话题与投资线索。任意开关打开时，账号进入共享采集调度；四个开关全部关闭时停止采集。关闭热点话题会标记该账号尚未消费的热点 inbox 为已跳过；关闭市场情绪或按头操作会跳过尚未开始的该模块任务；关闭投资线索会取消没有其他启用账号观察的未开始任务，运行中任务在结果写入前重新检查资格。因此重新打开开关只处理之后采集的帖子，不回放关闭期间材料。新账号首次进入投资线索时最多回看上游返回的近 24 小时材料；既有账号从模块启用时刻开始，重新开启已关闭的账号不回放历史。控制台不会保存账号画像、分类标签或人工开关历史，运行中的模型也不会改写人工开关。旧库中的黑名单状态不再是目录属性。

账号表服务端分页，单次最多返回 100 行。网页单行开关采用本地乐观更新和单字段短请求，未完成字段暂时禁用；成功后在当前行和总览本地更新，只有当前筛选条件会改变该行是否显示时才延迟刷新当前分页，不等待抓取、模型或全量重算。总览中的“情绪订阅账号”和“按头操作订阅账号”可直接切换到对应的已开启账号列表。控制台进程对共享 SQLite 连接串行化读写。批量开关单次最多更新 500 个账号。

账号目录把连续 3 次经核验确认的 HTTP 404（`kind="not_found"`）标为“疑似无效”，并提供独立筛选。成功采集、非 404 错误或被拦截/未确认的假 404 会清零连续 404 次数；旧记录只保留最近一次错误，迁移后从这次 404 起累计，不把混合错误误算为连续 404。标记仅供管理员人工检查，不会自动删除账号、关闭订阅或停止轮询。HTTP 404 与其他采集错误分开统计，不计入总览失败数。分析错误按账号最近一次分析结果显示；后续成功分析或任务被忽略时清除旧错误，启动迁移也会清除已被更新成功结果覆盖的历史账号错误。

账号目录展示“收录发言”和“热点包含数”，用于识别发言多但未被热点包含的账号。接口分别返回 `cumulativeContentCount` 和 `cumulativeHotTopicCount`；账号新增、列表和开关更新响应均保留这两个字段。收录发言沿用累计去重采集计数，不因短期原帖清理而减少；热点包含数沿用该账号参与的不同永久热点话题计数，并非只统计当前可见热点。同一话题中多条发言只计一个热点。热点包含数通过一次账号分组统计刷新，只写入数值发生变化的账号。窄屏可横向滚动账号表。

2026 年 12 月 17 日的目录清理以进入至少 16 个永久热点或包含率至少 6% 作为保留条件。两项均未达到且未订阅市场情绪的热点账号从活动目录删除，低样本一并参与，零发言视为未达到包含率。该规则用于一次性清理。PostgreSQL 操作脚本为 `scripts/prune_hottopic_accounts_20261217.sql`，要求候选数与只读预览一致，`apply=false` 时回滚演练。移除账号的目录和体检快照保存在 `hottopic.x_agent_pruned_accounts`。历史热点、原帖和投资线索观察保留。

账号名录提供“筛出命中率后 10%”与低效账号 AI 内容体检筛选。候选基准为状态 `followed` 且 `hot_topic_enabled=true`、累计收录发言不少于 10 条（`cumulative_content_count >= 10`）的账号；命中率按 `cumulative_hot_topic_count / cumulative_content_count` 升序、`cumulative_content_count` 降序及账号名升序排列，把高发言、低/零命中账号优先浮出。后 10% 取 `ceil(基准账号数 × 10%)` 条，基准非空时至少取一条；“AI 低效推荐池”使用同一发言样本基准。候选包括 16–17 个热点且包含率低于 6%、少于 16 个热点且包含率达到 6% 但低于 8%，以及两项都低于保留门槛但订阅了市场情绪的账号。历史投资线索产出不参与筛选。搜索与体检推荐筛选只在候选名单生成后过滤，不改变基准统计。`/console/x-agent/accounts` 接受 `hot_topic_ratio_review`、`review_scope`（`bottom_decile` / `low_efficiency_pool`）及 `audit_filter`；筛选启用时响应返回 `hotTopicRatioReviewCohortCount` 与 `auditSummary`，并在每个账号项中附带 `investmentLeadCount` 与 `audit`。

`odaily-hottopic.service` 的独立账号体检后台线程每周（7 天周期）自动运行一次增量体检（定时任务全量失败时进入 1 小时冷却后再重试，避免紧循环撞上游），也支持在控制台手动触发立即增量体检或运行 `python backend/src/main.py x-agent-account-audit [--force] [--limit N]`。体检默认沿用 `X_AGENT_MODEL` / `HOTTOPIC_MODEL`（`gpt-6-luna`），并支持通过 `X_AGENT_ACCOUNT_AUDIT_MODEL`、`X_AGENT_ACCOUNT_AUDIT_FALLBACK_MODEL`、`X_AGENT_ACCOUNT_AUDIT_BASE_URL` 与 `X_AGENT_ACCOUNT_AUDIT_API_KEY` 单独指定路由。体检直接读取库内已存的 `hottopic_inbox`、`content_items` 与 `investment_lead_materials` 最近 15–20 条发言（不局限 30 天、不额外调用 FXTwitter）。库内可用发言不足 5 条的账号标为 `insufficient_data`；其余按模型家族自动关闭思考开销（`gpt-*` 传 `reasoning_effort=none`，`deepseek-*` / `odaily-deepseek-*` 传 `thinking={"type":"disabled"}`），根据启用模块输出 `disable_modules`、`switch_modules` 或 `keep`，侧重账号平时报道、转述或解读具体事件的表现，并保存代表性原帖抽样与一句话理由到 `x_agent_account_audits`（运行记录落在 `x_agent_account_audit_runs`）。体检只输出推荐、绝不自动修改账号订阅开关；管理员可在页面展开抽样依据并点击“采纳”（仅调整当前运行模块的推荐变动，或人工点击单个模块开关）或“忽略”（30 天冷却期内增量体检不再重复提示）。

## 大热话题发现信源

普通热点仍按 24 小时内至少 5 个合格独立参与账号、主题一致性和摘要成功等条件判定。热点可见且 24 小时参与数首次达到 8 后，发现线程按话题去重，每次向 Grok 发送主题、摘要和起点，请求最多 3 个早期报道、转述或解读事件的账号。最近一次参与须发生在过去 24 小时内，参与人数的生命周期刷新到期后须先更新数据。合并后沿用源话题已发出的请求。

Grok 请求使用单独的 Webhook 和 `POST /hooks/grok-hotspot-sources/{request_id}/{token}`。请求类型为 `hotspot_source_discovery`，包含 `request_id`、`topic_id`、`title`、`brief`、`started_at`、`max_candidates` 及 `callback_url`。Grok 向该 URL 提交 `request_id`、`topic_id`、`ok` 和 `candidates`。候选项包含 `handle`、带相同用户名的 X 原帖 `url`、含时区的 `posted_at` 和 `reason`。外部查询要有可核验原帖，候选按可查到的发布时间排序。事件主体自己的单次公告用来溯源，日常事件传播能力是入选依据。回调十分钟有效，重复提交相同结果幂等。202 表示外部已收单。发送结果不确定时，保留已有登记等待回调。

发现线程跳过已订阅热点的账号，使用 FxTwitter 核对其他候选的原帖 ID、作者、时间和正文，再最多翻三页，取最近 30 天至多 30 条本人内容，按帖子 ID 去重。少于 8 条或不足 3 天时待重新取样。画像要确认原帖确实传播当前话题，并引用至少 3 起独立事件的代表帖。通过后在账号目录的「热点信源待审核」展示，管理员批准才开启热点订阅。新账号从该入口只开热点，历史已有账号保留其现有订阅。

外部配置使用 `HOTTOPIC_GROK_SOURCE_WEBHOOK_URL`、`HOTTOPIC_GROK_SOURCE_WEBHOOK_KEY`，可用 `HOTTOPIC_GROK_SOURCE_CALLBACK_BASE` 覆盖公网回调基址；`HOTTOPIC_SOURCE_DISCOVERY_ENABLED` 控制是否启用大热话题自动发现派单与后台取样线程（默认 `true`；设为 `false` 暂停新请求和后台线程，不清空已有候选，控制台「热点信源待审核」仍可查看和处理既有记录；当前生产 `odaily-hottopic.service` 显式设为 `false`）。画像默认经本机 LiteLLM 调用 `odaily-deepseek-fast`，可用 `HOTTOPIC_SOURCE_PROFILE_MODEL`、`HOTTOPIC_SOURCE_PROFILE_BASE_URL`、`HOTTOPIC_SOURCE_PROFILE_API_KEY` 配置；外部 `BASE_URL` 未设专用 Key 时优先使用 `HOTTOPIC_OPENAI_API_KEY`，本机 LiteLLM 地址不发送该外部 Key。审核及回调存储使用 PostgreSQL。

## 共享采集与分析

`X_AGENT_PROJECT_PROMOTION_ACTIVE=false` 和 `X_AGENT_INVESTMENT_LEADS_ACTIVE=false` 在热点服务中暂停对应模块的采集资格、新材料和后台消费。账号个人开关继续保存。投资线索独立 worker 也使用 `X_AGENT_INVESTMENT_LEADS_ACTIVE`，暂停时启动即退出。生产可将 `HOTTOPIC_FXTWITTER_TIMELINE_MODE=with_replies` 设为优先走带回复的时间线，利用已缓存数字 ID 绕过默认时间线路由。

`odaily-hottopic.service` 对一个账号只调用一次 X 抓取。新帖以 `tweet_id` 存入共享 inbox；热点话题使用既有消费位，市场情绪与按头操作各自创建唯一分析任务。投资线索从同一响应另存原帖、引用、纯转发及可用回复上下文，并保留目录账号与原作者关系；它使用独立材料版本、扫描事件、推导队列和线索修订，不依赖短期 inbox 保留期。纯转发和超出其他 HotTopic 消费窗口、但符合投资线索账号启用时间的材料只进入投资线索。生产 worker 将账号采集与聚合、事件处理和分析放在独立循环中，采集循环使用独立连接，按到期队列分批领取账号；8 个抓取 worker 并行请求，每批最多保留 `worker 数 × 2` 个在途任务，完成后立即补入下一批。成功账号的目标轮询间隔为 10 分钟。FXTwitter 请求启动间隔为 0.50 秒，聚合或模型调用不会暂停账号请求；429 的 `Retry-After` 只延后受限账号；404 不做即时重试，按账号失败退避计划复查。服务端错误和网络异常最多重试一次，等待由调度器计时，不占用抓取 worker。SQLite 清理先在写事务外扫描候选，再在短事务中复核后删除；剩余批次跨采集周期续跑。

当启用 `HOTTOPIC_X_LIST_ENABLED=true` 并通过 `HOTTOPIC_X_LIST_AUTH_ENV_FILE`（支持编号多槽位 `X_LIST_ID_1` / `X_AUTH_TOKEN_1` / `X_CT0_1` 等，亦兼容 `HOTTOPIC_X_LIST_*` 与 `X_CAPTURE_LIST_*` 前缀）配置一个或多个私有 X List SSR 凭据时，`odaily-hottopic.service` 启动独立 `hottopic-x-list` 循环作为主采集链路，按 `HOTTOPIC_X_LIST_POLL_INTERVAL_SECONDS`（默认 `30` 秒）+ `[0, HOTTOPIC_X_LIST_POLL_JITTER_SECONDS]`（默认 `5` 秒）抖动错峰轮询。`HOTTOPIC_X_LIST_MEMBERS_FILES` 指定逗号分隔的 `sync_state_*.json` 成员清单，每 `HOTTOPIC_X_LIST_CONFIG_RELOAD_SECONDS`（默认 `30` 秒）按 `list_id` 自动热重载，并与凭据文件热重载同步生效。成员清单缺失或为空的槽位视为未激活，不发送轮询请求以免触发空流熔断；已激活且未熔断槽位覆盖的账号从 FXTwitter 到期队列排除，无新帖的安静账号每 `HOTTOPIC_X_LIST_ACCOUNT_TOUCH_INTERVAL_SECONDS`（默认 `300` 秒）批量推进一次 `next_due_at` 与成功时间戳。每个 List 拥有独立保号熔断器（`HOTTOPIC_X_LIST_TRANSIENT_COOLDOWN_SECONDS=300`、`HOTTOPIC_X_LIST_AUTH_COOLDOWN_SECONDS=1800`）；单个 List 触发熔断时仅将该 List 覆盖的账号立即释放回 FXTwitter 兜底轮询，其他健康 List 不受影响。未入 List 的账号（例如仅订阅市场情绪的账号）始终由 FXTwitter 轮询兜底。成员同步使用 `scripts/sync_x_list_members.py` 按槽位串行缓慢添加，并在每添加一个账号后原子更新 `sync_state_*.json`。

采集错误以结构化 HTTP 状态保存；HotTopic 账号采集与事件追踪身份快照均维护 `screen_name -> user_id` 本地缓存（生产持久化到 `data/runtime/x_user_ids_hottopic.json`）。当 FXTwitter `/2/profile/{handle}/statuses` 返回 HTTP `404` 或 `5xx` 时，先查缓存或匿名调用 `api.x.com` `UserByScreenName` 核验并解析 `rest_id`：若 X 确认账号存在（或已有缓存 `user_id`），则回退请求 `id:{user_id}/statuses?with_replies=1`（过滤他人对话父帖及发往他人的回复，普通账号采集保留纯转发）；仅当匿名 `UserByScreenName` 明确返回账号不存在或不可用时，才记为 `not_found`（404）并累计 `consecutive_not_found`。若 X 确认账号有效或 X 核验接口本身不可用，即便回退失败也记为 `fetch_failed`，不计入 `consecutive_not_found` 以防假 404 触发误标或误清理。连续 3 次确认 404 才进入账号目录的“疑似无效”筛选，成功采集和非确认 404 错误会重置该计数。标记不改变调度，便于管理员核查改名或注销账号。

市场情绪先用确定性信号过滤，再以 `gpt-6-luna`、`reasoning_effort=none` 提取大盘、主流 CEX Crypto、美股、指数或 ETF 的标的和五级情绪；请求失败时按同一思考等级重试。五档情绪映射为 `-100 / -50 / 0 / +50 / +100`，同一标的按原帖的算术平均分汇总；主表按独立提及账号数降序，显示带零点的深绿至红色情绪条与数值。纯价格、新闻转发、链上新币和无明确情绪内容不生成结果；引用帖只取被跟踪账号自己的正文，不把被引用账号的观点归给它。模型失败、超时或非法 JSON 保留在任务错误中。

按头操作沿用原 `project_promotion` 内部任务、账号开关、接口和表名。每条帖子通过一次模型调用分别判断“直接推介”和“操作建议”，两者可单独命中或同时命中。直接推介要求作者明确看多、建议买入或关注具体项目/代币，并说明理由；看空、卖出建议、普通项目介绍和纯教程不算。操作建议要求同时包含具体可执行路径与作者明确提出的经济获利来源，例如价差、资金费率、奖励或利息；纯操作教程、单纯跨链/买入入口、只有事后盈利描述均不算。输出分别保存方向与理由，以及操作、路径、获利来源、作者声称收益、费用、限制、风险和有效时段；原文未提及的字段留空，不推算手续费后的净收益。作者声称的利润不是核实结果。旧观察不回填分类，界面标为“历史项目观察”。

调用前要求明确链上/Crypto 信号、`$ticker` 与代币语境，或 Crypto 标的和套利/价差/资金费率等操作信号；通用 `token`、`launch`、`protocol`、`points`、`liquidity`、`contract` 或“项目”不会单独触发模型。项目身份优先按 CA 全局归并，不受项目名、ticker、链名或官网差异影响；`0x` EVM 地址忽略大小写，Solana Base58 地址保留大小写精确匹配。没有 CA 时才按去除首尾空格并忽略大小写的项目名归并；无 CA 同名记录在该名称仅对应一个 CA 时并入该 CA 组，对应多个 CA 时仍单独归为待确认组。主表并列显示两类判断；详情按归并后的项目身份分页，并按 `source_tweet_id` 一条原帖展示一次，同一原帖下的多个判断合并显示。

X Agent 从引用帖只保留被跟踪账号自己的正文作为模型输入与结果证据；被引用正文不会发送给市场情绪或按头操作提取器。

投资线索独立读取引用正文、纯转发正文和可用回复父帖，并保存材料作者、活动时间及被跟踪账号观察关系；这不会改变热点、情绪和推介的输入。共享抓取起点保存在 `investment_leads_meta.capture_started_at`。新账号以创建时刻前 24 小时作为有界初始窗口；关闭后重开以新的 `investment_leads_enabled_at` 为起点。纯转发优先使用上游转发时间，缺失时保留“不完整”标记并按原帖时间判断，不把老原帖包装成新内容。

模型请求在 SQLite 写事务外执行。每轮最多领取 12 个任务，默认两路并发，单任务最多三次 worker 级尝试；5 分钟未完成的 `processing` 任务会带着原有尝试次数回收，避免 worker 重启后永久卡住，即使启动时模型路由缺失。模型路由缺失时，任务会成为可见失败而非无限 pending。失败任务可通过 `x-agent-retry-failed` 有界重排；`pending`、`processing` 和 `failed` 任务的 inbox 原帖均不会被保留清理提前删除。结果页在 SQLite 内按标的或项目归并、计数和分页，不将整个窗口结果载入控制台进程。

`odaily-hottopic.service` 在维护轮次中每 12 小时以最近 12 小时有效市场情绪原帖为窗口，按标的持久化一条快照：汇总情绪、`-100` 至 `+100` 分数、独立提及账号数和原帖数。快照是独立于 inbox 的长期记录；市场情绪主表的曲线按钮读取快照并在弹窗中展示变化，首次存在有效原帖的周期结束后才会出现第一个点。

## 模型配置

热点话题正文、市场情绪和按头操作统一使用 `gpt-6-luna`，正文/情绪/按头操作请求固定 `reasoning_effort=none`，失败时按原等级重试。首次候选归属只对弱关联/歧义新帖批量调用 Luna，固定 `reasoning_effort=none`；候选数和批次大小有界，强确定性路径不调用模型。attach 后的 claim 级语义复核仍使用 `gpt-6-luna`、`reasoning_effort=high`，失败时按 `high` 重试。部署配置仅暴露这一 GPT 路由；这些内部模块不复用快讯编写模型。

- `X_AGENT_OPENAI_BASE_URL`：可选的兼容 API base URL；为空时依次使用 `ODAILY_LLM_BASE_URL`、`OPENAI_BASE_URL`。
- `X_AGENT_OPENAI_API_KEY`：可选的专用凭据；本机 LiteLLM 路由优先使用 `LITELLM_MASTER_KEY`，然后使用 `ODAILY_LLM_API_KEY` 或 `OPENAI_API_KEY`。
- `X_AGENT_MODEL` / `X_AGENT_FALLBACK_MODEL`：默认均为 `gpt-6-luna`，失败时按原思考等级重试。
- `X_AGENT_ANALYSIS_WORKERS`：单个 worker 的分析并发，默认 `2`。
- `HOTTOPIC_MIN_REQUEST_INTERVAL_SECONDS`：同一 worker 中 FXTwitter 请求的最小启动间隔，默认 `0.15` 秒；生产 unit 显式设为 `0.10` 秒，网络请求可在途并行。独立采集循环分批领取到期账号，抓取 worker 数限制并行请求量；每批完成后立即查询新到期账号，聚合、事件处理和分析在另一循环运行。
- `HOTTOPIC_RATE_LIMIT_COOLDOWN_SECONDS`：收到 FXTwitter 429 后，对受影响账号应用的最短退避秒数，默认 `300`；不会暂停其他账号请求。
- `EDITOR_PLUGIN_CONSOLE_URL`：控制台网页地址，例如 `https://od-a-ily.vercel.app/#tasks`；用于生成热点自动快讯提醒卡片的“进入后台”链接。生成链接时会清除旧 Hash 路由，并附带 X Agent 模块和事件 ID。
- `HOTTOPIC_CLAIM_REVIEW_OPENAI_BASE_URL` / `HOTTOPIC_CLAIM_REVIEW_OPENAI_API_KEY`：语义复核的可选专用兼容 API 与凭据；为空时沿用 `ODAILY_LLM_BASE_URL` 和本机 LiteLLM 凭据。
- `HOTTOPIC_CLAIM_REVIEW_MODEL` / `HOTTOPIC_CLAIM_REVIEW_FALLBACK_MODEL`：claim 复核模型与重试模型，默认均为 `gpt-6-luna`。
- `HOTTOPIC_CLAIM_REVIEW_REASONING_EFFORT`：claim 复核思考等级，默认 `high`。
- `HOTTOPIC_CLAIM_REVIEW_TIMEOUT_SECONDS`：claim 复核单次请求超时，默认 `90` 秒。
- `HOTTOPIC_CLAIM_REVIEW_ENABLED`：是否启用 claim 级语义复核，默认 `true`；路由或凭据不可用时自动退回机械结果。
- `HOTTOPIC_CLAIM_REVIEW_BATCH_SIZE`：单次语义复核最多发送的 claim-topic case 数，默认 `40`。
- `HOTTOPIC_CLAIM_REVIEW_BACKFILL_LIMIT`：每轮维护补审旧 membership 的上限，默认 `120`。
- `HOTTOPIC_CANDIDATE_RESOLVER_ENABLED`：是否为弱硬关联、临界分数和相近候选启用 attach 前的批量 Luna 判断，默认 `true`；路由不可用时回退确定性匹配。
- `HOTTOPIC_CANDIDATE_RESOLVER_TIMEOUT_SECONDS`：候选归属单次请求超时，默认 `30` 秒。

投资线索使用同一 `X_AGENT_MODEL` / `X_AGENT_FALLBACK_MODEL` 路由，但由独立 `x-agent-investment-leads-worker` 执行，固定单路扫描/推导。扫描 worker 每批最多领取 10 份材料（配置上限 20）；正文按段落拆分，每次模型请求最多包含 10 段。批次满额立即提交；批次未满时最多等待 30 秒。扫描和推导按任务创建时间全局排序，不按账号轮转；扫描批次可以包含多个账号的帖子。身份搜索仍按账号轮转。长帖按段落拆分，按主体、动作、变化对象和影响关系检索近 7 天事件，明确同主体可扩展至近 30 天，最多向推导模型提供 20 条去重材料。模型请求不在 SQLite 写事务内执行，任务最多三次尝试，最长 60 分钟租约；关闭订阅后，运行中任务在写入前复核至少有一个仍启用的观察账号。

第一阶段按帖子输出 `driver_candidate / composable / no_candidate / incomplete`，不使用金融关键词、ticker 或账号分类预过滤。第二阶段分开保存原帖主张和系统推导，可输出没有代码的具体资产或待定位线索，不核查真假、财务贡献、估值或市场是否计价，也不输出买卖建议。材料被判为不完整时，可读取最多三个公开链接或附件替代文本；请求拒绝重定向、限制响应体、拒绝非公网目标，失败后仍显示材料不完整。公司名称明确但缺代码时可生成独立身份搜索任务；Web Search 最多保留三个摘要与来源 URL，只处理公司名、交易代码和市场身份，搜索失败不会被记为无候选。

控制台主表显示驱动逻辑、标的和来源时间；详情展示原帖与推导、来源账号/作者、引用或转发关系、补充读取和身份搜索来源。支持 `24h / 7d / 30d`、待定位、账号和关键词筛选，服务端分页。线索只按模型命中的同一驱动 ID 归并；新增来源不刷新实质更新时间，驱动、条件或标的关系变化才生成修订。

- `X_AGENT_INVESTMENT_LEADS_TIMEOUT_SECONDS`：模型和身份搜索单次请求超时，默认 `180` 秒。
- `X_AGENT_INVESTMENT_LEADS_BATCH_SIZE` / `X_AGENT_INVESTMENT_LEADS_BATCH_WAIT_SECONDS`：扫描材料批次默认 `10`、配置上限 `20`、低流量等待上限 `30` 秒；满批或有积压时连续提交。
- `X_AGENT_INVESTMENT_LEADS_MAX_BATCH_CHARS`：扫描请求序列化输入字符上限，默认 `24000`。
- `X_AGENT_INVESTMENT_LEADS_WORKER_INTERVAL_SECONDS`：独立 worker 空闲轮询间隔，默认 `10` 秒；有任务完成时立即继续处理。

投资线索不设置每日 token、请求次数或应用级输出 token 上限；控制台只记录实际 token 与请求用量。运行状态展示扫描/推导/补充/身份搜索的待处理数、失败数、最老任务时间、用量和 Worker 心跳。失败任务可经 `/console/x-agent/investment-leads/retry-failed` 有界重排。每小时维护按到期索引分批处理 30 天未处理任务、事件和材料：每类最多读取 100 个候选、每个写事务最多 25 行；事件和材料用持久主键游标续跑，提交时复核更新时间、状态及线索来源保护。仍有候选时记录短续跑时间，全部排空后才推进维护完成水位。处理中的任务、已被线索引用的材料与事件不因保留清理删除；已生成线索保留必要原文摘录、来源链接和修订。

完整表结构、Prompt 版本、状态和失败契约见《控制台-X Agent-投资线索》。

### 事件自动追踪模型

热点自动快讯按“GPT 只负责联网找账号，其余纯文本判断全部走非 GPT（Gemini）”拆分为两个独立客户端：`discovery_ai`（仅用于步骤 2 账号候选搜索，强制走 Responses `web_search`，附加 `include: ["web_search_call.action.sources"]` 留存 citations，并强制校验至少返回 1 个 `web_search_call`；主备同模型时仍对瞬时请求错误重试一次）与 `text_ai`（用于步骤 1 追踪资格判断、步骤 3 账号身份判断和步骤 4 实质进展判断，默认走 `chat_completions` 调用 `gemini-3.1-flash-lite` 并回退 `gemini-3-flash`，失败绝不回退到 GPT）。`discovery_ai` 故意不回退到 `HOTTOPIC_OPENAI_*`，避免误把 Gemini Key 当作联网搜索 Key 使用。搜索 citations 不作为身份判断依据；程序读取 FXTwitter 简介和最多 4 条最新原创帖，由 `text_ai` 复核身份，只有 `subject` 或 `directly_involved` 才进入追踪。搜索调用、引用、资料、身份结论和失败均保留审计。当前使用账号候选发现 v3、账号身份判断 v2 和事件更新判断 v3，历史 Prompt 版本保留。

- `HOTTOPIC_EVENT_TRACKING_ENABLED`：默认 `true`；关闭时不再创建或推进事件追踪（当前生产 `odaily-hottopic.service` 已启用 `true`，并按下方拆分路由运行）。
- `HOTTOPIC_EVENT_WEB_SEARCH_OPENAI_BASE_URL` / `HOTTOPIC_EVENT_WEB_SEARCH_OPENAI_API_KEY`：仅用于步骤 2 账号候选发现的专用 Responses-compatible 路由与凭据；为空时依次回退 `HOTTOPIC_EVENT_OPENAI_*`、`ODAILY_LLM_*`、`OPENAI_*`（不回退 `HOTTOPIC_OPENAI_*`）。
- `HOTTOPIC_EVENT_WEB_SEARCH_MODEL` / `HOTTOPIC_EVENT_WEB_SEARCH_RETRY_MODEL`：账号候选搜索的主/重试模型，默认均为 `gpt-6.1-terra`。
- `HOTTOPIC_EVENT_WEB_SEARCH_TIMEOUT_SECONDS`：账号候选搜索单次请求超时，未设时回退 `HOTTOPIC_EVENT_REQUEST_TIMEOUT_SECONDS`（默认 `90` 秒，范围 `1–180` 秒）。
- `HOTTOPIC_EVENT_TEXT_OPENAI_BASE_URL` / `HOTTOPIC_EVENT_TEXT_OPENAI_API_KEY`：步骤 1、3、4 纯文本判断的路由与凭据；为空时依次回退 `HOTTOPIC_OPENAI_*`、`ODAILY_LLM_*`、`OPENAI_*`。
- `HOTTOPIC_EVENT_TEXT_API_STYLE`：纯文本判断接口协议，默认 `chat_completions`，也兼容 `responses`。
- `HOTTOPIC_EVENT_TEXT_TIMEOUT_SECONDS`：纯文本判断单次请求超时，未设时回退 `HOTTOPIC_EVENT_REQUEST_TIMEOUT_SECONDS`（默认 `90` 秒，范围 `1–180` 秒）。
- `HOTTOPIC_EVENT_TOPIC_MODEL` / `HOTTOPIC_EVENT_TOPIC_FALLBACK_MODEL`：步骤 1 追踪资格判断的主/回退模型，默认 `gemini-3.1-flash-lite` / `gemini-3-flash`。
- `HOTTOPIC_EVENT_IDENTITY_MODEL` / `HOTTOPIC_EVENT_IDENTITY_RETRY_MODEL`：步骤 3 账号身份判断的主/回退模型，默认沿用 `TOPIC_MODEL` / `TOPIC_FALLBACK_MODEL`。
- `HOTTOPIC_EVENT_UPDATE_MODEL` / `HOTTOPIC_EVENT_UPDATE_FALLBACK_MODEL`：步骤 4 新帖实质进展判断的主/回退模型，默认沿用 `TOPIC_MODEL` / `TOPIC_FALLBACK_MODEL`。
- `HOTTOPIC_EVENT_REQUEST_TIMEOUT_SECONDS`：未单独设置分阶段超时时的默认超时，默认 `90` 秒，范围为 `1–180` 秒。

## 控制台接口

全部接口要求现有控制台管理员 Bearer session：

- `/console/x-agent/dashboard`
- `/console/x-agent/accounts`
- `/console/x-agent/account-audits/run`
- `/console/x-agent/account-audits/decide`
- `/console/x-agent/account`
- `/console/x-agent/subscriptions`
- `/console/x-agent/market-sentiment` 及 `/detail`
- `/console/x-agent/market-sentiment/history`
- `/console/x-agent/project-promotion` 及 `/detail`
- `/console/x-agent/retry-failed`
- `/console/x-agent/investment-leads`
- `/console/x-agent/investment-leads/detail`
- `/console/x-agent/investment-leads/status`
- `/console/x-agent/investment-leads/retry-failed`
- `/console/auto-newsflash/dashboard`
- `/console/auto-newsflash/event`
- `/console/auto-newsflash/dismiss`（请求体 `{ "event_id": "tracking-event:..." }`）
- `/console/auto-newsflash/prompts`

市场情绪支持 `1h / 24h / 7d` 窗口，默认 `7d`；按头操作支持 `24h / 7d / 30d`，默认 `7d`。两个结果页只展示运行时从新帖抽取的观察，初始化筛选只写订阅开关，不把历史分类伪装成实时结果；按头操作旧记录明确标记为“历史项目观察”，不补造两类判断。结果为空时可直接切换到近 7 天，或跳转到对应的已开启账号列表。两个结果页都按服务端分页加载原帖，并提供回到原帖的链接。

## 初始化

本地批量筛选必须显式传入账号 CSV 和一个或多个本地帖子快照。脚本只使用作者自己的 `text`，不把引用帖中的第三方内容归给被跟踪账号。市场情绪的 `include` 必须有三条不同的主流或 CEX 标的原帖，并且每条都含作者自己的交易或态度观点；纯价格、新闻和上所公告不够。按头操作（内部模块 `project_promotion`）的账号筛选仍要求三条不同的明确 Crypto/链上证据原帖，并至少有一条能说明项目逻辑；普通产品发布、抽奖和公告不够。帖子进入模块后，再独立判断直接推介与操作建议。默认先用确定性规则过滤，只向模型发送强候选；弱候选保留为网页待审阅，避免大量低价值调用。脚本按快照最新帖子建立默认 30 天样本窗口，并把窗口写入报告；多个旧采集批次组成的窗口必须标为 `historical_sample`，它不是连续的实时覆盖。

需要补齐当前本地样本时，使用独立的可续跑采集器。它只读取明确指定的既有账号 CSV，写入忽略的本地目录，不读取主 SQLite、X 快讯信源或发布链路。每完成一个账号就更新 `checkpoint.json`；FXTwitter 的限流、超时和被 100 条时间线截断的账号都会在输出中可见，不会被当作无内容或排除：

```bash
.venv/bin/python scripts/x_agent_collect_snapshot.py \
  --accounts /path/to/existing-x-agent-accounts.csv \
  --output-dir data/exports/x_agent_snapshot_YYYYMMDD \
  --days 30 --workers 1 --request-interval 1
```

再将该目录中的 `content_items.json` 作为 `x_agent_local_screen.py --posts` 输入。筛选过程将缓存成功判断，并写入独立进度 JSON；`model_calls` 记录实际 HTTP 请求数，单独显示 Luna、Luna 重试、缓存命中和失败数。初始化完成后使用明确命令把经证据复核的建议导入独立账号目录；之后由管理员在网页逐项审阅和切换开关：

```bash
.venv/bin/python backend/src/main.py x-agent-import-screening \
  --report data/exports/x_agent_local_screening_historical_v8_20260926.json \
  --apply-suggestions
```

命令对新账号默认打开热点话题，并按报告的 `include` 建议打开市场情绪或按头操作。没有 `--apply-suggestions` 时，已存在账号的人工开关不会被覆盖；生产 worker 不会重读报告。

筛选建议只改变账号目录中的三个订阅开关，不会生成市场情绪或按头操作结果。首次启用模块时，已有的 `hottopic_inbox` 不会由正常采集循环自动回放；需要人工确认后，用同一台生产 worker 的 CLI 做有界回填：

```bash
.venv/bin/python backend/src/main.py x-agent-backfill \
  --module market_sentiment \
  --since 2026-09-24T00:00:00+00:00 \
  --limit 100
.venv/bin/python backend/src/main.py x-agent-backfill \
  --module project_promotion \
  --since 2026-09-24T00:00:00+00:00 \
  --limit 100
```

省略 `--apply` 时只统计候选，不写库；确认输出后加 `--apply` 才会把对应模块的相关 inbox 帖子以幂等 `pending` 任务入队。命令只读取 `followed` 且已打开该模块的账号，不改订阅开关、不调用模型；模型仍由 `odaily-hottopic.service` 使用 Luna，并按原思考等级重试。可重复执行，已存在的同模块任务会跳过；`--limit` 单次最多 500，适合分批运行。市场情绪和按头操作默认显示最近 7 天；需要更严格的实时窗口时可切换到 `24h`。
