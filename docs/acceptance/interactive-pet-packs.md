# 声音与交互桌宠资源包（v2）

桌宠仍通过「设置 → Agent → 插件管理 → 桌面小宠物 → 导入形象」导入单只 ZIP。现有 v1 包不变；需要 v2 交互能力的 ZIP 声明 `version: 2`，旧客户端会拒绝不认识的版本，而不是导入后悄悄丢掉音频。

## 资源清单

- 根目录的 `pet.json` 继续使用 `format: umeko-pet` 和原有 `states`。旧包的 `dialogue`、`rareIdle` 保持原样。v2 新能力只读取声明的本地图片、WAV 和图集；不执行包内代码。
- `idleCues` 最多 12 条，包含唯一 `id`、`kind`、可选 `weight`（1–12）。`line` 为 `text`/ `audio`，`invite` 增加 `image` / `durationMs`，`motion` 仅有 `image` / `durationMs`。WAV 必须是单声道 16 位 PCM，16–48 kHz，最长 8 秒。
- `dragAtlas` 包含 `base`、`vertical`、`tileWidth`、`tileHeight`、`columns: 10`。横向图集五行：左、右、落地、右向视线、落地微笑；竖向图集两行：上、下。每行第 0 帧为中性。图集为单帧 WebP 或 PNG。
- `idleAtlas` 包含 `eyes`、`moods`、`tileWidth`、`tileHeight`。眼神图集 7 列 6 行：前 5 行对应纵向视线、7 列对应横向，第 6 行为眨眼；表情为两列同一行。图集预先合成整帧，不叠加半透明眼部矩形。
- 保留现有的路径、体积和解码上限。在导入时校验图集网格、音频格式和全部声明文件。生成的 ZIP 不含代码或远程依赖。

## 交互规则

- 休息一段时间后，只选一个随机空闲项。不接受的邀请过期，点击文本气泡才触发邀请动作。右键菜单不新增这些项目。
- 每次显示气泡只播放同一条目绑定的 WAV，复用桌宠全局静音，不新增声音开关；拖动、开工、待确认和提醒时让位。缺少可用音频设备仍显示文字。
- 四向姿势依据近期指针速度，而不是按下起点。停住悬停，松手进入回正与落地。Windows 需要另外验收混合 DPI 及透明窗口轮廓。
- 本变更不把 tap、retry 或子任务采样硬映射成庆祝、提醒；按真实任务/审批事件驱动的反馈不在本 PR 范围。

## 保留主线的桌宠行为

公共 QML 窗口优先使用内置骨骼；只有当前形象声明并加载了逐帧图集才走 v2 图集路径，否则沿用原 Image / AnimatedImage。窗口点击轮廓与当前渲染模式取同一个来源。切换形象时清除上一个形象的姿势、邀请令牌、待播放 WAV 及点击轮廓缓存。v1 包继续忽略旧版本不认识的扩展字段，不启用 v2 能力。

Linux Qt 软件渲染回归：python tests/desktop_pet_renderer_switch_smoke.py。检查内置八奈 → 导入 v2（四个方向各选其图集行）→ 导入 v1 → 八奈，及切换后旧气泡失效。设置相同的临时 UMEKO_TEST_PET_PROFILE，再以 UMEKO_TEST_PET_RESTART=1 启动可验证旧 v1 选择留存。Windows GPU、真实透明区域点击及喇叭播放仍需具备对应系统环境验收。
