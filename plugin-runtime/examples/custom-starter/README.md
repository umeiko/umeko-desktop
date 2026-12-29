# 自定义热重载示例 (Custom Starter Widget)

展示自定义 Widget 的完整热重载开发体验：
- 修改 `qml/Main.qml`、`qml/StatCard.qml` 或 `qml/style.js`：仅实时刷新界面，不重启 Python 后台进程，状态计数保留。
- 修改 `scripts/plugin.py` 或 `manifest.json`：自动重新校验清单、平滑重启该 Widget 进程并保持启用状态。
- 完成后可在插件管理中一键“导出 ZIP”分享给他人。
