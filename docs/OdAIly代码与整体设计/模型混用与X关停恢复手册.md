# 模型混用与 X 关停恢复手册

本手册记录 **2026-12-11** 因 X 抓取上游故障及 OpenAI OAuth 并发/额度受限所实施的生产调整，方便后续在 **X 上游恢复**、**OpenAI OAuth 恢复/扩充** 或 **OAuth 彻底中断** 时快速恢复与切换，不需要再重看全部代码。

> 严格禁止在文档、提交记录或前端配置中写入真实 API Key、Master Key、DSN 或服务器账号凭据；密钥统一只在生产主机 `/opt/OdAIly/.env` 与 `/etc/odaily/` 中维护。

---

## 一、核心原则与当前边界

1. **纯 X 模块暂时关停**：因 X 上游抓取出错率过高（且会放大 X Agent / HotTopic 对模型的无效消耗），暂时停用并取消开机自启 4 个纯 X 服务。`odaily-meme-scanner` 主链路为 OKX / TG + Grok 4.5（经独立代理）+ 快速材料写作，不走主 X 抓取队列，保持运行。
2. **禁用 DeepSeek Pro（`deepseek-v4-pro`）**：`deploy/litellm-config.yaml` 中所有 DeepSeek 别名均指向 `deepseek/deepseek-v4-flash`（官方主模型 `deepseek-flash`，即 DeepSeek-V4.1-Flash）；原 `odaily-deepseek-auditor` 已从 Pro 改为 Flash，通过 `reasoning_effort` 调节思考深度。
3. **`deepseek-flash` 四档思考模式（实测可用）**：
   - **关闭思考（`thinking: {"type": "disabled"}`）**：环境变量设为 `none` / `disabled` / `off`（且对应 `*_OMIT_REASONING_EFFORT=false`）时，`OpenAIResponsesClient`、[ai_review.py](../../backend/packages/ai_review.py)、[fast_narrative.py](../../backend/packages/meme_scanner/fast_narrative.py) 与 [account_audit.py](../../backend/packages/x_agent/account_audit.py) 会自动对 `deepseek*` / `odaily-deepseek*` 注入 `thinking: {"type": "disabled"}`，实现零思考 token 的最快初筛。
   - **低思考（`low`）**：轻结构化归类、主体/主题判断。
   - **高思考（`high`，DeepSeek API 默认档）**：主流水线价值判断 `judge`。
   - **最高思考（`max`）**：已发快讯文本质量审查（`auditor`）与 GPT 写稿异常时的最终回退（fallback）。
4. **OpenAI OAuth 仅用于两类刚需**：
   - 依赖 OpenAI Responses `web_search` 工具的事实核查（`odaily-fact-auditor.service`）。
   - 直接面向读者的最终成稿（`x_processing` `write/publish`、编辑插件写稿、商务 TG、`meme_scanner`、`predict_html`），同时全部配置 `deepseek-flash` fallback。

---

## 二、服务清单与当前状态

### 1. 纯 X 服务当前状态（主快讯采集已按绕过方案恢复，其余 3 项保持停用）

| Systemd 服务 | 作用 | 当前状态 | 恢复前提 / 备注 |
| :--- | :--- | :--- | :--- |
| `odaily-x-capture.service` | X 时间线/帖文主采集 | **已恢复运行（`enabled`）** | 仅监控 63 个已缓存 `user_id` 账号，走 `id:{user_id}?with_replies=1` 自适应主路径熔断绕过；不消耗 LLM / OAuth 额度 |
| `odaily-hottopic.service` | 热点话题抓取、聚类与摘要 | 保持停用（`disabled`） | 需 X 上游稳定且切用 `deepseek-flash` 降压 |
| `odaily-investment-leads.service` | X Agent 投资线索扫描/推导/剧本 | 保持停用（`disabled`） | 依赖 `hottopic` 观察的 X 材料恢复 |
| `odaily-x-agent-feed.service` | 个人 Chrome 扩展 X Agent feed API | 保持停用（`disabled`） | 随投资线索同步恢复（如需只读旧数据可单独 `start`） |

### 2. 继续运行的纯规则 / 无 LLM 服务（不受模型配额影响）

- `odaily-litellm.service`（本机模型统一网关，端口 `4000`）
- `odaily-telegram-channels.service`（TG 频道实时监听）
- `odaily-telegram-discovery.service`（TG 先行发现外链入 `external_media_alert`）
- `odaily-msx-notice.service`（MSX 公告抓推）
- `odaily-macro-newsflash.service`（宏观数据快讯）
- `odaily-gate-market-broadcast.service`（Gate 行情网格播报）
- `odaily-worker.service`（定时市场 brief 模板生成）
- `odaily-hyperliquid-account-profit.service`（Hyperliquid 盈亏监测与固定模板草稿）
- `odaily-meme-tg-watcher.service`（TG CA 提及监听，只写库触发队列）

### 3. 存活且使用大模型的非 X 模块分工矩阵

| 服务 / 环节 | 主路由 / 模型 | 思考等级 | 回退（Fallback） | 控制环境变量（`/opt/OdAIly/.env`） |
| :--- | :--- | :--- | :--- | :--- |
| **停用与夜间错峰 OAuth 环节** | | | | |
| `cliproxyapi-codex.service`（`:8317`） | **夜间低峰专用（`enabled`）**，仅在 `04:30–08:30` 被低峰批处理调用；白天零调用 | — | 保留供离线 / 夜间批处理 | `/opt/cliproxyapi-codex/config.codex.yaml` |
| `odaily-fact-auditor`（事实核查） | **已停用（`disabled`）**，原 `:8317` 直连 `gpt-6-luna`（Responses `web_search`） | `high` | 无（DeepSeek 无对应 `web_search`） | `FACT_AUDITOR_MODEL` / `FACT_AUDITOR_OPENAI_BASE_URL` / `FACT_AUDITOR_OPENAI_API_KEY` |
| **DeepSeek-Flash 写稿与分层筛选/审查** | | | | |
| `local-pipeline` 写稿 `write` | `:4000` `odaily-deepseek-auditor` (`deepseek-flash`，当前场景 C 切出) | `max` | LiteLLM 重试 | `X_PROCESS_WRITER_MODEL` / `X_PROCESS_WRITER_REASONING_EFFORT=max` |
| `odaily-editor-plugin-api` 手动生成 | `:4000` 外媒常速继承 `X_PROCESS_WRITER_MODEL`；X 常速/快速走 `odaily-deepseek-fast` | `medium` / `low` | LiteLLM 重试 | `X_PROCESS_WRITER_MODEL` / `EDITOR_PLUGIN_QUICK_GENERATE_WRITER_MODEL` |
| `odaily-business-telegram` | `:4000` `gpt-6-luna` | 关思考（`none`） | 自动回退 `:4000` `odaily-deepseek-auditor` (`max`) | `BUSINESS_NEWS_MODEL` / `BUSINESS_NEWS_REASONING_EFFORT=none` / `BUSINESS_NEWS_FALLBACK_*` |
| `odaily-meme-scanner` 终稿写作 | `:4000` `gpt-6.2-sol`（叙事调研另走 `:8318` `grok-4.5`） | `high` | 自动回退 `:4000` `odaily-deepseek-auditor` (`max`) | `MEME_FAST_WRITER_MODEL` / `MEME_FAST_WRITER_BASE_URL` / `MEME_FAST_WRITER_REASONING_EFFORT=high` / `MEME_FAST_WRITER_FALLBACK_*` |
| `odaily-predict-html` | `:4000` `gpt-6.1-terra` | 关思考（`none`） | 自动回退 `:4000` `odaily-deepseek-auditor` (`max`) | `PREDICT_HTML_MODEL` / `PREDICT_HTML_REASONING_EFFORT=none` / `PREDICT_HTML_FALLBACK_*`（未配置时复用 `X_PROCESS_WRITER_*`） |
| `odaily-editor-plugin-api` 浮士德 | `:8317` `gpt-6.1-terra`（**仅 `04:30–08:30` 北京时间窗口执行**） | 文本 `medium` / 事实与归纳 `high` | 自动回退 `:4000` `odaily-deepseek-auditor` (`max`)；归纳下次锚定两天后 `05:00` | `AI_TEXT_SELF_UPGRADE_MODEL` / `AI_TEXT_SELF_UPGRADE_FALLBACK_*` / `AI_TEXT_SELF_UPGRADE_OPENAI_*` |
| `local-pipeline` 价值初判 `judge` | `:4000` `odaily-deepseek-review` (`deepseek-flash`) | `high` | LiteLLM 重试 | `X_PROCESS_JUDGE_MODEL` / `X_PROCESS_JUDGE_REASONING_EFFORT=high` / `X_PROCESS_JUDGE_OMIT_REASONING_EFFORT=false` |
| `local-pipeline` & 插件 `search_ai_review` | `:4000` `odaily-deepseek-fast` (`deepseek-flash`) | 关思考（`none` -> `thinking: disabled`） | LiteLLM 重试 | `SEARCH_AI_REVIEW_MODEL` / `SEARCH_AI_REVIEW_OPENAI_BASE_URL` / `SEARCH_AI_REVIEW_OMIT_REASONING_EFFORT=false` / `SEARCH_AI_REVIEW_OMIT_RESPONSE_FORMAT=false` |
| `local-pipeline` 发布判断 `publish` | `:4000` `odaily-deepseek-fast` (`deepseek-flash`) | 关思考（`none` -> `thinking: disabled`） | LiteLLM 重试（避免同条写完紧接打 OAuth） | `X_PROCESS_PUBLISHER_MODEL` / `X_PROCESS_PUBLISHER_REASONING_EFFORT=none` |
| `local-pipeline` 外媒领域初判 `external_media_alert` | `:4000` `odaily-deepseek-fast` | 关思考（代码传 `none`） | LiteLLM 重试 | `EXTERNAL_MEDIA_ALERT_DOMAIN_JUDGE_MODEL` |
| `odaily-non-mainstream-media` 混合源分流 | `:4000` `odaily-deepseek-fast` | 关思考（`none`） | LiteLLM 重试 | `NON_MAINSTREAM_CLASSIFIER_MODEL` / `NON_MAINSTREAM_CLASSIFIER_REASONING_EFFORT=none` |
| `odaily-competitor-monitor` 竞品事件复核 | `:4000` `odaily-deepseek-fast` | `low` | 若失败按规则跳过 AI 复核 | `COMPETITOR_EVENT_REVIEW_MODEL` / `COMPETITOR_EVENT_REVIEW_REASONING_EFFORT=low` |
| `odaily-jin10-scheduled` 金十追踪判断 | `:4000` `odaily-deepseek-fast` | `low` | LiteLLM 重试 | `JIN10_SCHEDULED_MODEL` / `JIN10_SCHEDULED_REASONING_EFFORT=low` |
| `odaily-stock-market-broadcast` 主题分类 | `:4000` `odaily-deepseek-fast` | 关思考（`none`） | 失败退回机械拼题 | `STOCK_MARKET_THEME_MODEL` / `STOCK_MARKET_THEME_REASONING_EFFORT=none` |
| `odaily-hyperliquid-naming` 地址称谓 | `:4000` `odaily-deepseek-fast` | `low` | 延后 1h 重试 | `HYPERLIQUID_NAMING_MODEL` / `HYPERLIQUID_NAMING_REASONING_EFFORT=low` |
| `AI 审阅` (`ai_review`) | `:4000` `gpt-6.1-terra`（**仅 `04:30–08:30` 北京时间窗口执行**，随 `odaily-hottopic` 停用待机） | `low` | 自动回退 `odaily-deepseek-fast` (`none`)；最多重试 3 次 | `AI_REVIEW_MODEL` / `AI_REVIEW_REASONING_EFFORT` / `AI_REVIEW_FALLBACK_*` |
| `odaily-auditor`（已发文本审查） | `:4000` `odaily-deepseek-auditor` (`deepseek-flash`) | `max` | LiteLLM 重试 | `AUDITOR_MODEL` / `AUDITOR_REASONING_EFFORT=max` |

> **关键 LiteLLM 别名说明**（位于 [deploy/litellm-config.yaml](../../deploy/litellm-config.yaml)）：
> - `gpt-6-luna` / `odaily-gpt-writer` / `odaily-gpt-auditor` → 上游 OpenAI OAuth 中转（`OPENAI_RELAY_BASE_URL`）
> - `odaily-deepseek-fast` / `odaily-deepseek-review` / `odaily-deepseek-auditor` → 全部路由到 DeepSeek 官方 `deepseek/deepseek-v4-flash`（禁用 `deepseek-v4-pro`），由调用方传入 `thinking: {"type":"disabled"}` 或 `reasoning_effort: low|high|max` 区分强度。

---

## 三、常见恢复与调优预案

### 场景 A：仅 X 上游恢复（恢复 HotTopic / X Agent 等其余纯 X 服务）

`odaily-x-capture.service` 已通过 `id:{user_id}?with_replies=1` 自适应熔断方案恢复运行；若要进一步恢复 `hottopic` 与 `investment_leads`，**不建议一上来直接调用 `gpt-6-luna`**（两项合计约 11,000 次/天，会立刻把 OAuth 打回限流）。建议先把这几项在 `/opt/OdAIly/.env` 或对应 systemd drop-in 显式路由到 DeepSeek，再启动服务：

1. 检查并追加/修改 X Agent 与 HotTopic 模型配置（在 `/etc/systemd/system/odaily-hottopic.service`、`/etc/systemd/system/odaily-investment-leads.service` 或其 `override.conf` 中注意 systemd `Environment=` 会覆盖 `.env`）：
   - `HOTTOPIC_CLAIM_REVIEW_MODEL=odaily-deepseek-review`
   - `HOTTOPIC_CLAIM_REVIEW_FALLBACK_MODEL=odaily-deepseek-auditor`
   - `X_AGENT_ACCOUNT_AUDIT_MODEL=odaily-deepseek-fast`
   - `X_AGENT_ACCOUNT_AUDIT_FALLBACK_MODEL=odaily-deepseek-review`
   - `X_AGENT_MODEL=odaily-deepseek-fast`、`X_AGENT_FALLBACK_MODEL=odaily-deepseek-review`（注意：`event_tracking` 与 `investment_leads` 中需要 `web_search` 的步骤仍依赖支持 `/responses` Web Search 的路由）。
2. 执行 `systemctl daemon-reload` 后恢复服务：
   ```bash
   systemctl enable --now odaily-x-capture.service odaily-hottopic.service odaily-investment-leads.service odaily-x-agent-feed.service
   ```
3. 检查状态：`systemctl is-active odaily-x-capture odaily-hottopic odaily-investment-leads odaily-x-agent-feed`。

### 场景 B：OpenAI OAuth 完全恢复或扩充多号（按需切回 GPT）

无需改动任何 Python 代码或重构网关，只需改 `/opt/OdAIly/.env` 并重启对应服务即可分步迁回：

- **只把查重 / 初判 / 发布 / 文本审查切回 GPT**：
  - `SEARCH_AI_REVIEW_MODEL=gpt-6-luna`（若继续经 `:4000`，改对应 URL 为 `http://127.0.0.1:4000/v1` + `SEARCH_AI_REVIEW_OMIT_REASONING_EFFORT=true`；`SEARCH_AI_REVIEW_OMIT_RESPONSE_FORMAT=true`）
  - `X_PROCESS_JUDGE_MODEL=odaily-gpt-writer`、`X_PROCESS_JUDGE_OMIT_REASONING_EFFORT=true`
  - `X_PROCESS_PUBLISHER_MODEL=odaily-gpt-writer`、`X_PROCESS_PUBLISHER_REASONING_EFFORT=medium`
  - `AUDITOR_MODEL=odaily-gpt-auditor`、`AUDITOR_REASONING_EFFORT=medium`
- **把其余小筛选模块也切回 GPT**：
  - 删除或改为 `odaily-gpt-writer` / `gpt-6-luna`：`EXTERNAL_MEDIA_ALERT_DOMAIN_JUDGE_MODEL`、`COMPETITOR_EVENT_REVIEW_MODEL`、`NON_MAINSTREAM_CLASSIFIER_MODEL`、`STOCK_MARKET_THEME_MODEL`、`HYPERLIQUID_NAMING_MODEL`、`JIN10_SCHEDULED_MODEL`、`AI_REVIEW_MODEL`。
- **建议长期保留在 `deepseek-flash` 的环节**（最省 OAuth 且精度足够）：`x_agent_account_audit`、`external_media_alert`、`non_mainstream_media`、`ai_review`、`topic_claim_reviews`。
- 修改 `/opt/OdAIly/.env` 后重启相关服务：
  ```bash
  systemctl restart odaily-local-pipeline odaily-editor-plugin-api odaily-auditor odaily-competitor-monitor odaily-non-mainstream-media odaily-jin10-scheduled odaily-stock-market-broadcast odaily-hyperliquid-naming
  ```

### 场景 C：OpenAI OAuth 突发彻底中断（紧急全 DeepSeek 降级）

已配置的 `*_FALLBACK_MODEL=odaily-deepseek-auditor` 会在单次调用失败后自动降级；如需主模型也跳过 OAuth 重试耗时，可在 `/opt/OdAIly/.env` 临时把写稿主模型也切过去：
- `X_PROCESS_WRITER_MODEL=odaily-deepseek-auditor`、`X_PROCESS_WRITER_REASONING_EFFORT=max`
- `BUSINESS_NEWS_MODEL=odaily-deepseek-auditor`
- `MEME_FAST_WRITER_MODEL=odaily-deepseek-auditor`、`MEME_FAST_WRITER_BASE_URL=http://127.0.0.1:4000/v1`、`MEME_FAST_WRITER_API_KEY=<同 LITELLM_MASTER_KEY>`、`MEME_FAST_WRITER_REASONING_EFFORT=max`
- `odaily-fact-auditor` 强制依赖 OpenAI Responses `web_search`，无法改走 DeepSeek，OAuth 恢复后会按队列自动继续核查。
