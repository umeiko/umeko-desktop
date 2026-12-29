# Umeko 插件

Umeko 插件分为两类，开发时先确定用途，再读取对应文档和 SDK。

## Provider 插件

接入供应商的认证、模型列表和推理接口，供 Umeko 和内嵌 Agent 使用模型。在“设置 → 账号与供应商”管理，使用 Provider SDK。`umeko_desktop` 的 `plugins.*` 操作属于这一类。

详见 [Provider 插件开发与管理](provider-plugins.md)。

## Widget 插件

扩展桌面面板或后台服务，例如文件管理器、版本管理、文件监听服务。在“设置 → Agent → 插件管理”管理，使用 `umeko_plugin_sdk`。`session` 生命周期跟随聊天，`application` 生命周期跨聊天常驻；由宿主按请求及目标聊天转发消息和数据。

详见 [Widget 插件开发与 Agent 交互](widget-plugins.md)。Widget 注册了独立工具时，按工具名直接调用。`umeko_desktop` 的 `widgets.*` 可管理 Widget、发现接口、调用公开方法和读取消息。查找陌生 Widget 时，可用 `widgets.list` 和 `widgets.docs`。

Pi 扩展、Skills 和 MCP 另见 [Pi 扩展文档](extensions.md)。
