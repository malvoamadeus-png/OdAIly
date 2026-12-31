# 收集者-X

## 职责

收集者-X 根据控制台配置抓取 X/Twitter 账号公开内容，将符合时效要求的新内容写入 `tasks`，并提交本地流水线 `write_flow` job。

## 配置来源

控制台通过认证后的本地 API 维护主 SQLite：

- `x_capture_settings`
- `x_capture_accounts`

worker 启动时加载配置。运行中不再保留专门的数据库监听连接，而是按固定窗口轮询重载配置，默认最多 30 秒生效一次（`X_CAPTURE_CONFIG_RELOAD_INTERVAL_SECONDS=30`），不需要重启服务。

## 调度、并发与重试机制

- 当配置了私有 X List SSR 凭据（`X_CAPTURE_LIST_ENABLED=true` 且提供 `X_CAPTURE_LIST_AUTH_ENV_FILE` 或 `X_CAPTURE_LIST_ID` / `X_CAPTURE_LIST_AUTH_TOKEN` / `X_CAPTURE_LIST_CT0`，兼容 `X_LIST_ID` / `X_AUTH_TOKEN` / `X_CT0`）时，收集者-X 优先使用单次 HTTP `GET https://x.com/i/lists/{list_id}` 读取 SSR `<script data-graphql-request-stream>` 聚合发现新帖（默认 `X_CAPTURE_LIST_POLL_INTERVAL_SECONDS=10`、`X_CAPTURE_LIST_POLL_JITTER_SECONDS=1.5`、`X_CAPTURE_LIST_TIMEOUT_SECONDS=15`），自动过滤纯转推与跨人回复并保留自回复串与 `article` 标记，同时将覆盖范围内账号的 attempt `source` 记为 `x_list_ssr`；若配置了 `X_CAPTURE_LIST_MEMBERS_FILE`（如同步脚本产出的成员清单，每 30 秒随配置重载），未在清单中的新账号以及尚未 seed 且本轮列表无帖的账号自动走原有逐账号 `FXTwitterClient` 兜底。
- X List SSR 内置保号熔断器：遇 `401` / `403` / 跳登录或锁定验证页 / 异常封号提示立刻打开长冷却（默认 `X_CAPTURE_LIST_AUTH_COOLDOWN_SECONDS=1800` 秒）；遇 `429` 首次冷却 `60` 秒，连续 2 次或 1 小时内 3 次打开短冷却（默认 `X_CAPTURE_LIST_TRANSIENT_COOLDOWN_SECONDS=300` 秒）；连续 3 次空流或 `5xx`/网络错误同样打开短冷却。熔断打开后立即回退到原有逐账号 `FXTwitterClient` 轮询；冷却期满放行单个半开探针恢复，或更新 `X_CAPTURE_LIST_AUTH_ENV_FILE` 后 30 秒内热重载凭据并重置熔断。
- 单帖详情、X Article 正文与引用/回复前序链仍优先使用 `FXTwitterClient.fetch_detail`（`/{user}/status/{id}`，保持原有输出格式与 `collect_context_chain` 逻辑完全不变）；仅在 FXTwitter 详情请求失败或返回空时自动回退到 `https://x.com/{user}/status/{id}` SSR 解析（支持 `ArticleEntity.content_state` Draft.js blocks / `plain_text`、`quoted_tweet_results` 与 `reply_to_results`），并映射为与 FXTwitter 兼容的结构。
- 常驻运行使用单账号独立触发节拍与 `FIRST_COMPLETED` 滑动调度器：每个账号到期即投入 `ThreadPoolExecutor(max_workers=max_concurrency)`，按本次触发时刻加有效抓取频率（及可选 `jitter_seconds`）计算下一次到期时间，不因整批慢账号拖尾而延后其他账号；单账号加 `in_flight` 保护避免同一账号重入。
- 抓取失败（如 FXTwitter 偶发 `404`、超时或服务端错误）不拉长账号下次抓取间隔，下一周期继续按原频率准点触发。
- `FXTwitterClient` 使用线程隔离的 `requests.Session` 复用 HTTP 连接，并由全局 `CollectRequestPacer` 按最小起发间隔（默认 `X_CAPTURE_MIN_REQUEST_INTERVAL_SECONDS=0.05` 秒）平滑请求起发。
- timeline 轮询默认超时较短（`X_CAPTURE_TIMELINE_TIMEOUT_SECONDS=7` 秒），并对瞬时 `404`、`408`、`425`、`5xx` 与连接/超时异常做当轮快速重试（默认 `X_CAPTURE_TIMELINE_RETRIES=1`、`X_CAPTURE_TIMELINE_RETRY_DELAY_SECONDS=0.35` 秒）；`429` 不立即重试。
- `FXTwitterClient` 维护线程安全的 `screen_name -> user_id` 本地缓存（从成功的 timeline `author.id` 与 profile `user.id` 自动学习，常驻 `x-capture-worker` 持久化到 `data/runtime/x_user_ids_x_capture.json`），并内置自适应主路径熔断器（`X_CAPTURE_TIMELINE_MODE=auto|primary|id_with_replies`，默认 `auto`；`X_CAPTURE_PRIMARY_CIRCUIT_FAILURE_THRESHOLD=3`、`X_CAPTURE_PRIMARY_CIRCUIT_COOLDOWN_SECONDS=300`）。当默认 `/2/profile/{handle}/statuses` 经当轮重试仍返回 HTTP `404` 或 `5xx` 时：若缺 `user_id` 则通过匿名 `api.x.com` `UserByScreenName` 核验并解析 `rest_id`（确认账号不存在则清除缓存并终止；否则缓存 `user_id`），随后回退请求 `https://api.fxtwitter.com/2/profile/id:{user_id}/statuses?count=...&with_replies=1`（`5xx` 且无法取到 `user_id` 时回退同 handle 的 `with_replies=1`）。连续 3 次主接口失败且通过回退成功恢复后，熔断器进入冷却期并直接路由到 `id:{user_id}?with_replies=1`（同样执行瞬时 `5xx`/超时重试与 `404` 二次核验，跳过必败主接口），冷却到期后仅放行单个半开探针检测主接口是否恢复；`fetch_profile` 在主路径失败或熔断打开时同样按 `id:{user_id}` 回退或直连。回退响应只保留目标账号本人非跨人回复与自回复串，过滤他人对话父帖和发往他人的回复；`429` 不触发回退或重试。
- timeline 线程仅抓取列表，比对内存近期已见缓存（启动时预载最近 `x_seen_tweets`）后，仅将未见新帖（及首轮 seed）投递给独立下游详情线程池（`X_CAPTURE_DETAIL_WORKERS=8`）执行详情/上下文链、GMGN 代币解析、任务入库和流水线提交，并配合在途 `tweet_id` 集合防重入。
- 数据库 `x_capture_attempts` 与 `x_capture_accounts` 状态更新由单写线程批量合并落库，并在内存维护 10 分钟空轮询采样缓存，避免高并发下争用 PostgreSQL 连接池；`x_capture_settings.max_concurrency` 支持 `1–128`。

`x_capture_accounts.monitor_group` 仅用于控制台把账号展示在高频区或低频区，不进入 worker 配置，不影响抓取频率、顺序或任务处理。

其中 `x_capture_accounts` 里的 `写作名` 用于后续 X 写作链路的发言人名称标准化：

- 收集者-X 继续抓取并保留真实 `author_display_name`、`author_username`
- `写作名` 不回写原始抓取正文，不覆盖原始作者字段
- 收集者-X 入库时会把当时可得的统一作者名缓存为 `tasks.metadata.effective_author_name`
- 收集者-X 入库时会把当时账号的 `AI信源` 标记缓存为 `tasks.metadata.x_account_is_ai_source`
- 后续 `判断者`、`编写者1` 和插件 `快讯生成` 仍会按当前账号配置重新计算 `effective_author_name`，不依赖入库时缓存值固定不变

`x_capture_accounts.is_ai_source` 是账号级 `AI信源` 标记：

- 标记为 `AI信源` 的 X 账号仍按收集者-X 原规则抓取。
- 新内容仍写入 `tasks.source = 'x'`，不进入 `tasks.source = 'ai_source'`。
- 自动化主链路会按当前账号配置把这类任务交给判断者-AI；保留后统一作为 X 常规快讯写作，但发布阶段使用 `AI信源` 发布者规则块。当前 `AI信源` 发布者关闭时，这类任务会在发布阶段直接挂后台，不调用发布者模型。
- Chrome 插件 `信息流` 会把账号对应的新快讯放入 AI区，而不是高频区。

## 入库规则

创建 `tasks` 前会调用统一源头排除匹配器：普通 X 内容检查 `x` 路径，标记为 AI信源的 X 账号同时检查 `x` 与 `ai_source`。X tweet 文本作为标题类文本参与匹配，`match_target = title` 与 `all` 对 X 当前输入等效；不检查 URL。命中后直接 mark seen，不创建任务、不提交本地流水线，也不写命中日志、标题、审计或计数。

新帖进入详情抓取前会单独检查当前帖正文：正文仅含一条或多条 HTTP(S)/`www.` 链接（可附带常见外链短标签前缀如 `Address` / `Addresses` / `Entity` / `Track` / `Track this whale at` / `Link` / `Source` / `Contract` / `CA` / `Wallet` / `SEC Filing` 及可选 `powered by @...` 落款）、没有其他实质文字，且没有媒体或 X Article 时，直接 mark seen，不抓取详情/引用链、不创建任务、不提交本地流水线。判定不读取引用链内容，因此“文字帖 A + 只带链接或短标签链接并引用 A 的帖子 B”只处理 A；正文还含实质说明文字，或帖子带媒体/Article 时仍按正常流程处理。轮次元数据记录 `ignored_link_only_count` 和 `ignored_link_only_tweet_ids`。

每条抓到的 X 内容在通过基础去重与时效检查后，写入：

- `tasks.source = 'x'`
- `tasks.status = 'pending'`

与作者命名相关的入库约束：

- `tasks.metadata` 继续保留原始 `author_display_name`
- `tasks.metadata` 继续保留原始 `author_username`
- `tasks.metadata` 可缓存派生后的 `effective_author_name`
- `写作名` 作为账号配置存在，不要求在任务入库时覆盖原始作者字段
- `tasks.content` 会保留推文里的有效段落内容，但会移除空白段落；如果推文本身有多段，只保留单个 `\n` 作为段间分隔，不保留空行

代币身份标准化规则：

- FXTwitter 偶尔会把 X 的代币实体解析成 `solana:<CA>` 或 `ethereum:0x<CA>`，而不是原文中的 `$SYMBOL`；收集者-X 在生成 `tasks.content` 前，会识别这些 CA，并通过现有 GMGN CLI 查询代币身份。
- `solana:<CA>` 直接查询 Solana；其他 EVM CA 按 `robinhood -> bsc -> base -> eth` 顺序查询，第一个返回有效 symbol 的链生效。GMGN 返回有效 symbol 时，只替换正文和合并后的 X Article 中完整的 CA 片段；symbol 前的 `$` 或 `#` 会被去掉，查询失败、CLI 不可用或返回未知 symbol 时保留原始 CA 文本。
- 同一收集进程会缓存 CA 查询结果，避免一条帖子或同一轮重复调用 GMGN；查询仍复用 `meme_scanner` 的 CLI 节流与退避规则，身份查询失败不会阻断 X 内容入库。
- `tasks.raw_payload` 保留 FXTwitter 返回的原始文本；只有供判断者、编写者和后续链路使用的 `tasks.content` 做身份标准化。

X Article 与引用/回复前序链处理规则：

- 收集者-X 从 FXTwitter 详情响应读取当前帖的 `article`。引用帖内的 `article` 归属于对应历史引用层，不再混入当前帖正文。
- 如果一条 X 同时包含普通帖子和文章，`tasks.content` 会按“普通帖子 -> 文章标题 -> 文章正文”的顺序合并，文章 Draft.js blocks 中的完整文字全部进入后续判断与编写 Prompt。
- 文章标题和正文使用 `【X文章】`、`标题：`、`正文：` 标记；标题层级、引用和列表块转换为可读文本。
- Article 不拆成独立任务，仍以外层 X 帖子的 `source_item_id` 做去重；原始完整响应继续保存在 `tasks.raw_payload`。
- 任务元数据会记录 `content_format`、`article_count` 和 `article_titles`；普通帖子没有文章时保持原有正文格式。
- 引用帖或回复指向的前序帖逐层追溯到最早一帖，不设置固定层数。优先用详情响应里的 `quote` 或 `replying_to_status`，详情缺字段时回退到时间线里的 `quote` 或 `replying_to.status`；每层按关系类型（`quote/reply`）、ID、URL、作者、时间、正文存入 `tasks.metadata.context_chain`（由近到远）。已访问 ID 阻止循环。
- `tasks.content`、任务标题和 `source_url` 仍只代表当前帖；前序链是写作背景，不参与当前帖的源头排除、判断和搜索查重。`tasks.raw_payload.raw_payload.context_layers` 保留逐层原始详情（抓取失败时保留嵌入对象及错误）；前序正文归入 `metadata` 以供编写者1直接读取。
- 单层抓取失败、前序 ID 缺失或循环时保留已取得的内容，并写入 `context_chain_status=partial` 与 `context_chain_error`。没有前序关系时不增加这些字段。前序链缺失不阻止当前帖继续入库和发布。

判断时效使用来源原始发布时间，而不是任务入库时间。

默认时效窗：

- `PROCESSING_FRESHNESS_WINDOW_SECONDS=1200`

## 本地流水线交接

收集者-X 写入主 SQLite，并通过本地流水线 job 交给处理链；不使用数据库 `LISTEN/NOTIFY`。

当前交接规则：

- 先写 `tasks`，保留 `tasks.source = 'x'` 和 `tasks.status = 'pending'` 作为可观察档案。
- 再向 `LOCAL_PIPELINE_URL` 提交 `write_flow` job。
- 本地流水线 job 唯一键是 `source + source_item_id`，同一条 X 不会重复排队。
- 普通 X 账号执行 `judge_crypto -> search -> write -> format_publish -> publish`。
- 标记为 `AI信源` 的 X 账号执行 `judge_ai -> search -> write -> format_publish -> publish`。
- 只有本地流水线入队成功后，才把该 tweet 标记为 seen。
- 如果入队失败，本轮记录错误，不 mark seen，下一轮会继续重试。

## `x_capture_attempts` 的用途

`x_capture_attempts` 是数据库表，不是内存计数。

它保留的目的有两件事：

- 给控制台展示每个账号最近抓取是否正常
- 给排障提供最近轮询的候选数、入库数、错误和元数据

这张表现在仍保留，但改成采样写入，避免每次空轮询都打数据库。

## `x_capture_attempts` 写入规则

### 一定写入

- `status != success`
- `new_count > 0`
- `saved_count > 0`

### 采样写入

对于“success 且本轮没有新东西”的空轮询：

- 每个账号最多每 10 分钟落一条
- 如果本轮元数据指纹和上一条采样成功记录不同，也会提前写入

当前指纹会综合这些信息：

- `status`
- `candidate_count`
- `seeded_count`
- `new_count`
- `saved_count`
- `error`
- `metadata`

## 为什么仍然保留这张表

原因不是“每轮都必须留痕”，而是：

- 控制台仍需要看到最近抓取情况
- 出错、出新内容、行为变化时仍需要完整落库
- 对纯空轮询则没有必要维持原来的高写频

普通成功采集轮次默认保留期为 `X_CAPTURE_ATTEMPT_RETENTION_DAYS=1` 天，每分钟最多删除 500 条；失败及带错误的记录不由该轮次清理删除。针对空轮询采样检查的高频查询，生产库和 schema 中维护 `idx_x_capture_attempts_noop_recent` 局部索引，避免每次检查都扫描大量历史 attempt。

## 心跳

收集者-X 仍然写 `pipeline_worker_heartbeats`。

当前心跳策略：

- 启动立即写一次心跳
- 稳定态（每 60 秒窗口汇总）最多 60 秒写一次；窗口内部分账号失败而至少一个账号成功时写 `status=degraded`、`success=true`
- 窗口内全部已处理账号均失败、状态切换或异常退出时立即写 `status=failed`、`success=false`

因此“心跳”现在表示 worker 还在健康轮询，不再等价于“每次轮询都写库”。

## 与监督者的关系

因为 `x_capture_attempts` 改成采样，监督者判定 X 收集是否健康时，不再只看 attempt 表。

当前健康条件是二选一：

- 最近窗口内存在成功 attempt
- 最近窗口内存在成功 heartbeat

这样即使 10 分钟内没有新内容、attempt 没新增，也不会误报服务挂掉。

## 运行命令

HotTopic worker 同时承载 X Agent 的“昨夜热议”每日任务。北京时间 08:30 后，它从当天 00:00 起首次出现且已有可见总结的热点中，按 `hotness_score`、24 小时参与账号数降序检查候选；要求标题/正文包含事件动作词，并排除分析、行业趋势、积分机制和社区讨论类总结。命中后使用编写者2的格式化函数规范标题和正文，再以 `isPublish=false`、`isPush=false` 调用 Push Data API 挂后台。每个本地日期只选取/请求一次；无候选或请求失败不会在当天自动重试。具体边界见 `控制台-X Agent.md` 与 `编写者2.md`。

```powershell
python backend\src\main.py x-init-db
python backend\src\main.py x-capture-worker
```

`x-capture-worker` 是常驻运行命令，启动时不自动执行 schema 初始化。首次部署或 schema 变更后，必须先单独执行 `x-init-db`，再启动或重启 worker，避免常驻服务重启时反复执行 schema 变更。

生产环境由 `deploy/odaily-x-capture.service` 托管，并在 `odaily-local-pipeline.service` 启动后运行。旧 `odaily-x-process@.service` 分阶段 worker 不属于当前生产链路。
