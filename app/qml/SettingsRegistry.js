.pragma library

var ITEMS = [
    { id: "quotemem", title: "长期记忆", titleEn: "Long-term memory", category: "模型与能力", categoryEn: "Models & capabilities",
      keywords: "长期记忆 记忆检索 向量模型 本地向量 提炼 自动更新 检查更新 embedding haidass quotemem memory release", tab: 14, target: "quoteMemSettings" },
    { id: "computer-use", title: "电脑操作", titleEn: "Computer use", category: "模型与能力", categoryEn: "Models & capabilities",
      keywords: "CUA Umeko CUA 默认同意电脑控制 自动授权 ACP auto approve computer_use desktop control 电脑操作 桌面控制 本机应用 安装 组件 macOS 权限 辅助功能 屏幕录制 录屏与系统录音 权限检查 Accessibility Screen Recording permissions", tab: 16, target: "computerUseSettings" },
    { id: "browser-use", title: "浏览器操纵", titleEn: "Browser control", category: "电脑操作", categoryEn: "Computer use",
      keywords: "browser_use browser automation embedded webview read-only 内置浏览器 内嵌浏览器 浏览器操作 浏览器控制 网页操纵 网页控制 网页自动化 只读模式 网页授权", tab: 16, target: "browserUseSettings" },
    { id: "database", title: "数据库（表格、文档与业务规则问答）", titleEn: "Database (Spreadsheets, Docs & Rules Q&A)", category: "模型与能力", categoryEn: "Models & capabilities",
      keywords: "database 数据库 问数 表格 参考文档 业务规则 字段说明 docs documents rules docx pdf excel csv xlsx sql 数据源 全局数据源 项目数据源 本地数据引擎", tab: 15, target: "databaseSettings" },
    { id: "database-default", title: "新对话默认启用数据库", titleEn: "Enable Database by default in new chats", category: "数据库", categoryEn: "Database",
      keywords: "database 默认启用 新对话 widgets skill 表格 问数", tab: 15, target: "databaseDefaultSwitch" },
    { id: "database-sources", title: "打开对话资料库", titleEn: "Open library in chat", category: "数据库", categoryEn: "Database",
      keywords: "database 数据源 侧栏 资料库 全局 项目 导入 excel csv sidebar library", tab: 15, target: "databaseSourcesSection" },
    // --- 模型与供应商 (tab 0) ---
    { id: "common-providers", title: "常见供应商", titleEn: "Common providers", category: "模型与供应商", categoryEn: "Models & Providers",
      keywords: "kimi claude codex openai deepseek glm api key 密钥 添加 供应商 预设 preset",
      tab: 0, target: "commonProvidersSection" },
    { id: "api-providers", title: "API 供应商", titleEn: "API providers", category: "模型与供应商", categoryEn: "Models & Providers",
      keywords: "自定义 api baseurl url key 密钥 手动 添加 模型 供应商 provider",
      tab: 0, target: "apiProvidersSection" },
    { id: "model-group", title: "模型组", titleEn: "Model groups", category: "模型与供应商", categoryEn: "Models & Providers",
      keywords: "故障转移 轮询 限流 额度 failover routing 自动切换 备用模型 group",
      tab: 0, subpage: "modelGroup", target: "modelGroupSettingsEntry" },
    // --- 多模态能力 (tab 13) ---
    { id: "multimodal", title: "多模态能力", titleEn: "Multimodal capabilities", category: "多模态能力", categoryEn: "Multimodal capabilities",
      keywords: "多模态 图像 视觉 生图 语音 视频 音频 决策 嵌入 multimodal decision embedding audio video",
      tab: 13, subpage: "multimodal", target: "multimodalSettings" },
    { id: "mm-vision", title: "图像与视频理解 / 辅助视觉", titleEn: "Image & video understanding / Vision", category: "多模态能力", categoryEn: "Multimodal capabilities",
      keywords: "看图 识图 图片 视频理解 vision vlm video analyze_image analyze_video",
      tab: 13, subpage: "multimodal", kind: "vision" },
    { id: "mm-audio-understanding", title: "音频理解", titleEn: "Audio understanding", category: "多模态能力", categoryEn: "Multimodal capabilities",
      keywords: "音频理解 声音 音乐 情绪 原生音频 audio understanding analyze_audio omni",
      tab: 13, subpage: "multimodal", kind: "audioUnderstanding" },
    { id: "mm-decision", title: "快速决策 (Decisions)", titleEn: "Fast decision (Decisions)", category: "多模态能力", categoryEn: "Multimodal capabilities",
      keywords: "决策 快速决策 分类 路由 打分 gemini decision fast_decision router",
      tab: 13, subpage: "multimodal", kind: "decision" },
    { id: "mm-embedding", title: "嵌入模型 (Embedding)", titleEn: "Embedding models", category: "多模态能力", categoryEn: "Multimodal capabilities",
      keywords: "嵌入 向量 embedding vector text-embedding gemini-embedding",
      tab: 13, subpage: "multimodal", kind: "embedding" },
    { id: "mm-image", title: "图像生成", titleEn: "Image generation", category: "多模态能力", categoryEn: "Multimodal capabilities",
      keywords: "画图 生图 文生图 image gen gpt-image openai",
      tab: 13, subpage: "multimodal", kind: "image" },
    { id: "mm-speech", title: "语音生成 (TTS)", titleEn: "Speech generation (TTS)", category: "多模态能力", categoryEn: "Multimodal capabilities",
      keywords: "tts 朗读 合成 声音 speech voice irodori irodori-tts irospk voice_caption 表现力 语气标签 prosody expressive 中文 日文",
      tab: 13, subpage: "multimodal", kind: "speech" },
    { id: "mm-transcription", title: "语音转写与语音输入 (ASR)", titleEn: "Transcription & voice input", category: "多模态能力", categoryEn: "Multimodal capabilities",
      keywords: "asr 语音输入 麦克风 听写 录音 转文字 transcription voice",
      tab: 13, subpage: "multimodal", kind: "transcription" },
    { id: "mm-video", title: "视频生成", titleEn: "Video generation", category: "多模态能力", categoryEn: "Multimodal capabilities",
      keywords: "视频 video gen",
      tab: 13, subpage: "multimodal", kind: "video" },
    { id: "request-headers-shortcut", title: "自定义请求头 (User-Agent 等)", titleEn: "Custom request headers", category: "内核与高级", categoryEn: "Kernel & Advanced",
      keywords: "ua user-agent header 请求头 kimi claude-code http 自定义请求",
      tab: 4, subpage: "requestHeaders" },

    // --- API 代理服务 (tab 1) ---
    { id: "api-proxy", title: "API 代理服务与端口", titleEn: "API proxy server & port", category: "API 代理服务", categoryEn: "API Proxy",
      keywords: "本地代理 端口 port 局域网 lan openai anthropic 启动 停止",
      tab: 1, target: "toggleServerButton" },
    { id: "proxy-addresses", title: "代理连接地址 (Base URL)", titleEn: "Proxy connection URLs", category: "API 代理服务", categoryEn: "API Proxy",
      keywords: "base url 127.0.0.1 ip 复制地址",
      tab: 1, target: "proxyAddressesCard" },
    { id: "proxy-keys", title: "代理 API Key 管理", titleEn: "Proxy API keys", category: "API 代理服务", categoryEn: "API Proxy",
      keywords: "key 令牌 密钥 吊销 创建",
      tab: 1, target: "proxyKeyManagementCard" },
    { id: "proxy-login", title: "开机启动 API 代理", titleEn: "Start API proxy at login", category: "API 代理服务", categoryEn: "API Proxy",
      keywords: "自启 开机启动 代理 后台 startup",
      tab: 1, target: "proxyLoginStartupToggle" },
    { id: "model-mappings", title: "模型映射与参数 (思考档位 / 上下文 / 视觉)", titleEn: "Model mappings & options", category: "API 代理服务", categoryEn: "API Proxy",
      keywords: "别名 映射 alias upstream 上下文窗口 context window 思考档位 reasoning 隐藏模型",
      tab: 1, target: "proxyMappingsSection" },

    // --- 桌宠与陪伴 (tab 8) ---
    { id: "pet-companion", title: "桌宠显示与形象", titleEn: "Desktop pet appearance", category: "桌宠与陪伴", categoryEn: "Pet & Companion",
      keywords: "桌宠 小宠物 桌面伴侣 八奈见 小鞠 天爱星 鲸鱼娘 形象 皮肤 皮肤仓库 皮肤商店 动画 性能 大小 pet yanami 推荐 推荐形象 导入 安装 recommended pets skin repository catalog import",
      tab: 8, section: 0 },
    { id: "pet-sound", title: "桌宠声音与声线", titleEn: "Desktop pet voice", category: "桌宠与陪伴", categoryEn: "Pet & Companion",
      keywords: "声音 声线 音高 语速 语音引擎 试听 pet voice sound pitch speed", tab: 8, section: 0, target: "desktopPetSpeechSoundSwitch" },
    { id: "pet-soul", title: "小宠物人格注入与手账", titleEn: "Pet persona & journal", category: "桌宠与陪伴", categoryEn: "Pet & Companion",
      keywords: "人格 灵魂 soul 手账 心智 角色 persona journal", tab: 8, section: 1 },
    { id: "pet-memory", title: "桌宠独立记忆", titleEn: "Pet memory", category: "桌宠与陪伴", categoryEn: "Pet & Companion",
      keywords: "记忆 user.md 画像 memory", tab: 8, section: 2 },
    { id: "pet-hooks", title: "桌宠 Hook 规则", titleEn: "Pet hook rules", category: "桌宠与陪伴", categoryEn: "Pet & Companion",
      keywords: "hook 定时 提醒 午饭 问候 勿扰 reminder", tab: 8, section: 3 },
    { id: "pet-sleep", title: "桌宠睡眠整理", titleEn: "Pet sleep consolidation", category: "桌宠与陪伴", categoryEn: "Pet & Companion",
      keywords: "睡眠 整理 记忆 sleep consolidate", tab: 8, section: 4 },

    // --- 消息接入 (tab 9) ---
    { id: "im-bot", title: "消息接入 (微信 / 飞书 / QQ)", titleEn: "Messaging channels (Weixin / Feishu / QQ)", category: "消息接入", categoryEn: "Messaging",
      keywords: "微信 weixin wechat 飞书 feishu qq 机器人 bot im 渠道 扫码 私聊",
      tab: 9 },

    // --- 常规 (tab 10) ---
    { id: "running-input", title: "任务运行中发送消息", titleEn: "Send message while running", category: "常规", categoryEn: "General",
      keywords: "回车 插队 排队 立即发送 工具调用 任务完成后发送 中断输出 afterTools sendNow afterTask",
      tab: 10, target: "runningInputSettings" },
    { id: "composer-suggestions", title: "推荐后续提问", titleEn: "Follow-up suggestions", category: "常规", categoryEn: "General",
      keywords: "补全 联想 tab 建议 输入框",
      tab: 10, target: "desktopComposerSuggestions" },
    { id: "auto-title", title: "自动生成会话标题", titleEn: "Auto-generate conversation titles", category: "常规", categoryEn: "General",
      keywords: "标题 自动标题 会话名称 总结 重命名 title auto title summary rename",
      tab: 10, target: "desktopAutoTitleEnabled" },
    { id: "auto-collapse-project-sessions", title: "自动折叠项目会话", titleEn: "Auto-collapse project chats", category: "常规", categoryEn: "General",
      keywords: "左侧栏 侧边栏 展开 查看全部 精简 列表 5条 sidebar show all compact project sessions",
      tab: 10, target: "desktopAutoCollapseProjectSessions" },
    { id: "show-voice-btn", title: "显示语音输入按钮", titleEn: "Show voice input button", category: "常规", categoryEn: "General",
      keywords: "麦克风 语音 按钮 输入框",
      tab: 10, target: "desktopShowVoiceInputButton" },
    { id: "completion-sound", title: "任务完成提示音", titleEn: "Task completion sound", category: "常规", categoryEn: "General",
      keywords: "音效 声音 提示音 滴滴 叮咚 铃声 mp3 wav",
      tab: 10, target: "desktopTaskCompletionSoundToggle" },
    { id: "sound-volume", title: "提示音与小助手音量", titleEn: "Notification & assistant volume", category: "常规", categoryEn: "General",
      keywords: "音量 声音 大小 静音 提示音 桌宠 小助手 volume sound audio",
      tab: 10, target: "desktopSoundVolumeSlider" },
    { id: "chat-width-hints", title: "聊天区域左右展开提示", titleEn: "Chat width expand hints", category: "常规", categoryEn: "General",
      keywords: "宽屏 展开 收起 布局",
      tab: 10, target: "desktopChatWidthHints" },
    // --- 快捷键设置 (tab 12) ---
    { id: "shortcuts-overview", title: "快捷键设置", titleEn: "Keyboard shortcuts", category: "快捷键设置", categoryEn: "Shortcuts",
      keywords: "快捷键 热键 shortcut hotkey keybinding 组合键 ctrl cmd option alt",
      tab: 12, target: "shortcutsSettings" },
    { id: "quick-wake", title: "快捷唤醒 (双击 Alt / Option)", titleEn: "Quick wake shortcut", category: "快捷键设置", categoryEn: "Shortcuts",
      keywords: "快捷键 alt option 唤醒 呼出 quick wake",
      tab: 12, target: "desktopQuickWake" },
    { id: "font-zoom-shortcuts", title: "字体缩放快捷键 (Ctrl+/Ctrl-/Ctrl+0)", titleEn: "Font zoom shortcuts", category: "快捷键设置", categoryEn: "Shortcuts",
      keywords: "字体 缩放 放大 缩小 重置 ctrl+ ctrl- cmd+ cmd- zoom font scale",
      tab: 12, target: "shortcutsResetFontScale" },
    { id: "auto-resume-interrupted-tasks", title: "重新打开后自动续接中断的任务", titleEn: "Auto-resume interrupted tasks on reopen", category: "常规", categoryEn: "General",
      keywords: "自动续接 恢复 中断 任务 重启 崩溃 更新 auto resume interrupted tasks restart crash",
      tab: 10, target: "desktopAutoResumeInterruptedTasks" },
    { id: "login-umeko", title: "开机启动 Umeko", titleEn: "Launch Umeko at login", category: "常规", categoryEn: "General",
      keywords: "开机 自启 托盘 startup",
      tab: 10, target: "desktopLoginUmeko" },
    { id: "auto-open-preview", title: "提交后自动打开预览", titleEn: "Auto-open submitted previews", category: "常规", categoryEn: "General",
      keywords: "预览 网页 文档 自动打开",
      tab: 10, target: "desktopAutoOpenSubmissions" },
    { id: "web-display", title: "网页打开方式 (内置 / 系统浏览器)", titleEn: "Web link display mode", category: "常规", categoryEn: "General",
      keywords: "浏览器 webview 链接 html",
      tab: 10, target: "desktopWebDisplay" },
    { id: "data-directory", title: "数据目录与迁移", titleEn: "Data directory", category: "常规", categoryEn: "General",
      keywords: "数据 目录 位置 路径 迁移 磁盘",
      tab: 10, target: "dataDirectorySettings" },

    // --- 本地能力与环境 (tab 11) ---
    { id: "local-capabilities", title: "本地能力管理 (引擎与权重)", titleEn: "Local capabilities", category: "本地能力与环境", categoryEn: "Local & Environment",
      keywords: "本地模型 引擎 权重 asr tts irodori irodori-tts 生图 cowork 远程引擎 remote engine 下载",
      tab: 11, target: "openLocalCapabilities" },
    { id: "workbench", title: "启用工作台", titleEn: "Enable workbenches", category: "本地能力与环境", categoryEn: "Local & Environment",
      keywords: "workbench 工作台 搭建 侧栏 widget", tab: 11, target: "desktopWorkbenchEnabled" },
    { id: "cowork", title: "Cowork 协作模式", titleEn: "Cowork mode", category: "本地能力与环境", categoryEn: "Local & Environment",
      keywords: "cowork 协同办公 角色 目录 侧栏",
      tab: 11, target: "desktopCoworkEnabled" },
    { id: "external-pi", title: "外部 Pi 运行时 (实验性)", titleEn: "External Pi runtime", category: "本地能力与环境", categoryEn: "Local & Environment",
      keywords: "external pi 外部 pi login oauth omp cli 实验性",
      tab: 11, target: "desktopExternalPiEnabled" },
    { id: "web-network", title: "联网工具网络设置", titleEn: "Web tool network settings", category: "本地能力与环境", categoryEn: "Local & Environment",
      keywords: "代理 proxy 联网 搜索 网络 认证 域账号 NTLM Negotiate Basic TLS 1.2 网关 web_tools_config",
      tab: 11, target: "openCoworkWebNetwork" },
    { id: "remote-workspace", title: "远程工作区与 SSH 环境", titleEn: "Remote workspace & SSH", category: "本地能力与环境", categoryEn: "Local & Environment",
      keywords: "ssh 远程 服务器 linux 主机 远程引擎 remote engine",
      tab: 11, target: "desktopRemoteWorkspaceEnabled" },
    { id: "subagent-concurrency", title: "限制子智能体并发", titleEn: "Subagent concurrency limit", category: "本地能力与环境", categoryEn: "Local & Environment",
      keywords: "并发 子智能体 subagent 排队 上限",
      tab: 11, target: "desktopSubagentLimitEnabled" },
    { id: "cli-path", title: "命令行与 ACP (配置 CLI 到 PATH)", titleEn: "CLI & ACP (add to PATH)", category: "本地能力与环境", categoryEn: "Local & Environment",
      keywords: "cli acp path 终端 环境变量",
      tab: 11, target: "configureUmekoCliPath" },

    // --- 权限与工具 (tab 3) ---
    { id: "tool-permissions", title: "工具执行权限与 Windows 命令沙箱", titleEn: "Tool permissions & sandbox", category: "权限与工具", categoryEn: "Permissions & Tools",
      keywords: "权限 询问 全自动 沙箱 sandbox 隔离 git worktree 工作树 允许联网",
      tab: 3, subpage: "tools", fold: "piFold_runtime" },
    { id: "pi-context", title: "自动压缩上下文、回答上限与自定义指令", titleEn: "Context compaction & instructions", category: "权限与工具", categoryEn: "Permissions & Tools",
      keywords: "压缩 compaction token 上限 提示词 instructions system prompt",
      tab: 3, subpage: "tools", fold: "piFold_runtime" },
    { id: "pi-paths", title: "Pi 配置目录与 Skills 路径", titleEn: "Pi config dir & Skills paths", category: "权限与工具", categoryEn: "Permissions & Tools",
      keywords: "agentdir skills 路径 扩展目录 文件夹",
      tab: 3, subpage: "tools", fold: "piFold_runtime" },
    { id: "pi-mcp", title: "MCP 服务器配置", titleEn: "MCP servers", category: "权限与工具", categoryEn: "Permissions & Tools",
      keywords: "mcp server 服务器 工具 扩展 json",
      tab: 3, subpage: "tools", fold: "piFold_extensions" },
    { id: "pi-tools", title: "工具与资源目录", titleEn: "Tools & resources catalog", category: "权限与工具", categoryEn: "Permissions & Tools",
      keywords: "tools 工具 资源 原生 扩展",
      tab: 3, subpage: "tools", fold: "piFold_extensions" },

    // --- 事件钩子 (tab 17) ---
    { id: "event-hooks", title: "事件钩子", titleEn: "Event hooks", category: "扩展与系统", categoryEn: "Extensions & System",
      keywords: "hooks hook 事件钩子 PreToolUse PostToolUse Stop SessionStart SessionEnd UserPromptSubmit PreCompact command script 命令脚本",
      tab: 17, target: "hookSettings" },

    // --- 内核与高级 (tab 4) ---
    { id: "pi-version", title: "Pi 内核版本与更新", titleEn: "Pi kernel version & updates", category: "内核与高级", categoryEn: "Kernel & Advanced",
      keywords: "pi kernel 版本 升级 内核",
      tab: 4, subpage: "kernel", fold: "piFold_kernel" },
    { id: "pi-npm", title: "npm 镜像源与网络证书", titleEn: "npm registry & network", category: "内核与高级", categoryEn: "Kernel & Advanced",
      keywords: "npm 镜像 源 registry ca 证书 npmrc",
      tab: 4, subpage: "kernel", fold: "piFold_kernel" },
    { id: "pi-cache", title: "会话缓存", titleEn: "Session cache", category: "内核与高级", categoryEn: "Kernel & Advanced",
      keywords: "缓存 cache 内存 后台 空闲",
      tab: 4, subpage: "kernel", fold: "piFold_sessionCache" },
    { id: "pi-recovery", title: "Pi 终端与恢复出厂", titleEn: "Pi terminal & recovery", category: "内核与高级", categoryEn: "Kernel & Advanced",
      keywords: "恢复 备份 reset 终端 terminal",
      tab: 4, subpage: "kernel", fold: "piFold_management" },
    { id: "windows-shell", title: "Windows 终端 Shell 设置", titleEn: "Windows shell settings", category: "内核与高级", categoryEn: "Kernel & Advanced",
      keywords: "powershell bash git shell 终端",
      tab: 4, target: "windowsShellSettings" },
    { id: "log-retention", title: "后台任务日志保留时间", titleEn: "Background job log retention", category: "内核与高级", categoryEn: "Kernel & Advanced",
      keywords: "日志 log 保留 清理",
      tab: 4, target: "desktopBackgroundJobLogRetention" },

    // --- 插件 (tab 7) ---
    { id: "widgets-manager", title: "插件管理与导入", titleEn: "Manage and import plugins", category: "插件", categoryEn: "Plugins",
      keywords: "插件 widget widgets 导入 zip 导出 export sdk 开关 热重载 hot reload 自定义仓库 git market",
      tab: 7 },

    // --- 外观 (tab 5) ---
    { id: "character", title: "形象与皮肤（主角色 / 桌面伴侣 / 皮肤商店）", titleEn: "Appearances & Skins (Characters / Companions / Store)", category: "外观", categoryEn: "Appearance",
      keywords: "形象 皮肤 皮肤商店 皮肤仓库 角色 头像 立绘 桌面伴侣 桌宠 八奈见 character skin store pet",
      tab: 5, target: "chooseCharacterButton" },
    { id: "theme", title: "管理主题、主题商店与导入导出", titleEn: "Theme, Theme Store & import/export", category: "外观", categoryEn: "Appearance",
      keywords: "深色 浅色 dark light 海盐蓝 柠檬黄 纯白 草绿 主题 管理主题 主题商店 界面皮肤 界面皮肤商店 皮肤仓库 导入 导出 复制主题制作提示词 theme store marketplace import export repository prompt",
      tab: 5, target: "manageThemesButton" },
    { id: "icon-style", title: "图标风格", titleEn: "Icon style", category: "外观", categoryEn: "Appearance",
      keywords: "图标 icon 单线 柔彩 彩色 全彩 自定义 图标包 outline soft tint full color custom pack",
      tab: 5, target: "iconStylePicker" },
    { id: "wallpaper", title: "聊天背景壁纸", titleEn: "Chat wallpaper", category: "外观", categoryEn: "Appearance",
      keywords: "背景 壁纸 图片 wallpaper",
      tab: 5, target: "chatWallpaperSettings" },
    { id: "language", title: "界面语言 (中文 / English)", titleEn: "Interface language", category: "外观", categoryEn: "Appearance",
      keywords: "语言 中文 英文 language english zh",
      tab: 5, target: "interfaceLanguage" },
    { id: "font", title: "界面字体与字体大小", titleEn: "Font family & size", category: "外观", categoryEn: "Appearance",
      keywords: "字体 字号 缩放 ttf otf font scale",
      tab: 5, target: "fontSizeRow" },
    { id: "line-spacing", title: "聊天行距", titleEn: "Chat line spacing", category: "外观", categoryEn: "Appearance",
      keywords: "行距 紧凑 标准 宽松 spacing",
      tab: 5, target: "lineSpacing_standard" },

    // --- 关于与更新 (tab 6) ---
    { id: "about-updates", title: "客户端版本、更新通道与检查更新", titleEn: "Version, channel & updates", category: "关于与更新", categoryEn: "About & Updates",
      keywords: "版本 更新 预览版 preview release 检查更新 github 自动下载 静默更新 自动删除安装包 重启更新 auto download delete package restart",
      tab: 6, target: "checkAppUpdatesButton" },
    { id: "native-diagnostics", title: "原生模块回退诊断", titleEn: "Native module diagnostics", category: "关于与更新", categoryEn: "About & Updates",
      keywords: "rust dll 回退 fallback 诊断 调试",
      tab: 6, target: "aboutNativeFallbackCard" }
];

function search(query, isEnglish) {
    var q = String(query || "").trim().toLowerCase();
    if (!q) return [];
    var tokens = q.split(/\s+/);
    var results = [];
    for (var i = 0; i < ITEMS.length; i++) {
        var item = ITEMS[i];
        var hay = (item.title + " " + item.titleEn + " " + item.category + " " + item.categoryEn + " " + item.keywords).toLowerCase();
        var matched = true;
        var score = 0;
        for (var t = 0; t < tokens.length; t++) {
            var tok = tokens[t];
            var idx = hay.indexOf(tok);
            if (idx < 0) { matched = false; break; }
            var titleStr = (isEnglish ? item.titleEn : item.title).toLowerCase();
            if (titleStr.indexOf(tok) === 0) score += 100;
            else if (titleStr.indexOf(tok) >= 0) score += 60;
            else score += 20;
        }
        if (matched) {
            results.push({
                id: item.id,
                title: isEnglish ? item.titleEn : item.title,
                category: isEnglish ? item.categoryEn : item.category,
                item: item,
                score: score
            });
        }
    }
    results.sort(function(a, b) { return b.score - a.score; });
    return results.slice(0, 10);
}
