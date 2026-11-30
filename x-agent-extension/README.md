# X Agent 投资信息流

独立 Chrome Manifest V3 侧边栏，只展示投资线索和按头操作。现有 `extension/` 是另一款插件。

## 安装

1. 在仓库根目录运行 `python x-agent-extension/prepare.py`。脚本生成本地专用访问凭据，并预置到扩展配置中，重复运行沿用原凭据。
2. 打开 `chrome://extensions/`，开启开发者模式，选择「加载已解压的扩展程序」，选择 `x-agent-extension/`。
3. 点击 X Agent 扩展图标即可打开侧边栏，部署后，无需登录或输入密码。

`prepare.py` 生成的 `src/config.local.js` 和仓库根目录 `.env.x-agent-feed.local` 为本机私有文件，均已忽略。部署时由运维将同一份环境文件安全配置到服务器 `/etc/odaily/x-agent-feed.env`。插件目录修改后，在 Chrome 扩展管理页重新加载扩展。

## 使用

- 打开侧边栏时每 2 秒增量同步，关闭侧边栏后停止轮询。重开自动续传。
- 默认最新 24 小时，投资线索更新覆盖同一张卡片并重新标记未读。按头操作按原帖逐条展示。
- 展开详情可查看完整驱动逻辑、深度剧本、作者操作建议和原帖来源。
- 未读、收藏、游标和当前筛选保存在 Chrome 本地。

后端、数据保留和部署说明见 `docs/OdAIly代码与整体设计/X Agent投资信息流插件.md`。
