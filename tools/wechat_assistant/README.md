# OdAIly 微信助手（Windows）

Windows 微信桌面助手的运行脚本统一放在本目录。需要安装 `opencv-python`、`numpy`、`rapidocr-onnxruntime` 和 `requests`；当前桌面环境使用 Python 3.14。

启动前先停止旧 CMD 中的助手，再在新的 CMD 执行：

```cmd
cd /d D:\Coding\OdAIly
py -3.14 tools\wechat_assistant\wechat_kuaixun_watcher.py --window-index 2 --token-file D:\Coding\OdAIly\.codex-local\wechat_contribution_token
```

`--window-index` 必须明确指定。可见的两个微信主窗口按屏幕横向位置从左到右编号；当前配置使用窗口 2。助手会继续监听快讯贡献群、转发商务稿件和发送后查重提醒，并新增向 `学习小team0802` 发送热点阈值提醒。发送前会核验目标群名。商务稿件队列默认每 5 秒检查一次（可用 `--article-interval` 调整）；桌面正在操作时仍会先用 `peek` 探查是否有待发稿件，一旦发现有待发项，改为本机每秒重检一次桌面空闲并在空闲时立即转发，不再干等下一轮 30 秒 OCR 周期。

Token 只从 `D:\Coding\OdAIly\.codex-local\wechat_contribution_token` 读取；该本机目录由 Git 忽略，不会提交。更换 token 文件位置时，调整 `--token-file` 参数即可。
