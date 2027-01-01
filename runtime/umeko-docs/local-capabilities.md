# 本地能力管理

位置是「设置 → 本地能力与环境 → 本地能力管理」。本地能力库由独立 Rust 组件维护。桌面界面、Cowork 和 Agent 工具查询同一份目录。

## 存储位置

- 要给原磁盘腾出空间，点「迁移目录」，选择其他磁盘上的空文件夹，核对路径后点「开始迁移」。选择盘符时会自动使用盘下的 `Umeko-LocalCapabilities` 子目录。
- 迁移确认窗口列出已加载或运行中的本地供应商。「停用并迁移」会中断正在运行的本地调用，未完成的结果可能丢失。选「空闲后迁移」可等调用自然结束。迁移时临时释放已加载的供应商，保留账号和设置，下次调用时从新位置加载。
- Umeko 等待当前下载和任务结束，随后复制并校验引擎、权重、音色和未完成的下载。关掉管理窗口后可以重新打开查看进度。请保持应用运行到「迁移完成」。检查通过后自动切换路径，再清理原文件。若提示有旧文件被占用或更改，请检查提示中的原路径。
- 「切换已有目录」「恢复默认」以及工具的 `localCapabilities.setRoot` 只切换读取位置，原文件保留在原目录。迁移后请重新查询资产路径。

## 能力包

- 「开发与环境 → Umeko CUA · 桌面控制」支持离线安装，安装后可独立检查和下载更新，或恢复随附版本。新建本机对话即可使用，首次操作需要用户确认。详见[组件更新、系统权限和使用示例](computer-use.md)。

- 引擎放在 `engines/<资产 ID>/<版本>/<平台>/`，权重放在 `weights/<资产 ID>/<版本>/<平台>/`。跨平台通用文件使用 `all`。每个安装目录的 `asset.json` 记录来源、版本、原始文件的 SHA-256 和展开后文件的校验信息。
- 首页按能力包显示。点进能力包可查看平台支持、必需组件和可选音色。「下载必需组件」会补齐该能力包缺失的引擎与权重。全部必需组件齐备后，能力包显示「就绪」。
- 下载按队列逐项执行。首页显示排队、下载和校验等状态，详情显示组件进度和下载速率。网络中断时会尝试自动重连，未完成文件保留在资产库。再次下载时，服务器支持 HTTP Range 就从已有位置继续，否则重新下载。所有文件安装前都验证大小和 SHA-256。
- 资产下载与客户端更新使用相同的系统代理解析。系统代理连接失败时会尝试直连，同一批后续资产优先沿用成功的线路。切换线路时继续使用已有的下载进度。HTTPS 使用系统信任证书，也可以通过 `UMEKO_DOWNLOAD_CA_FILE` 指定额外 CA。Cowork 明确配置的下载线路继续按该设置执行。
- 有下载链接的组件可点外链图标，在系统浏览器打开对应版本的发布文件。组件支持「打开所在路径」和「校验」。资产库安装的组件还可删除。删除必需组件后，需要补齐该组件才能恢复能力包的就绪状态。
- 「删除」或「卸载供应商」按钮变灰时，按钮下方会说明原因。其他包下载期间可以提交删除或卸载，管理器依次执行，并在执行前检查任务占用。
- 「运行中」表示正在使用供应商，「已加载」表示供应商实例仍在内存中。点「停止能力占用」并确认后，Umeko 会停止该账号的调用并释放资源，保留账号、配置和已下载的文件。下一次调用时自动加载。运行中的调用可能丢失未完成的结果。
- Haidass ASR、Umeko Local TTS 和 Haidass 生图可在各自的详情页安装供应商。安装会准备必需组件、配置本地账号、刷新模型并选中该功能。卸载移除本地能力管理配置的账号，共用同一插件的其他账号可继续使用。已下载的资产可复用。
- Umeko Desktop 启动后会在后台准备当前平台支持的 Haidass ASR（`speech-input`）。旧版 GPT-SoVITS（`speech-output`）不再随首次启动自动下载；本地语音合成推荐使用 **Haidass Irodori-TTS v5**（`speech-irodori`）。资产齐备且任务空闲时会部署供应商。没有选定供应商的语音功能会自动启用本地供应商，已选择的供应商和开关设置会保留。
- 手动卸载语音供应商或删除其必需组件后，Umeko 会暂停该能力的启动自动部署，直到你再次安装或启用对应供应商。
- [远程工作区](remote-environments.md)开启时，桌面端会在后台逐个下载并校验不同目标服务器的引擎（`remote-engine`）。已就绪或手动删除的组件会跳过。下载失败可在引擎详情重试，或等下次启动时自动重试。
- Umeko Local TTS 默认准备女声旁白。其他音色按需下载，点击「部署」后可在供应商里选用。已有可用音色时会保留当前选择。
- HTML 演示模板随 Umeko 提供。Linux x64 的内嵌网页预览可安装 Qt WebEngine，重启应用后加载。Windows x64 的「视频早报」需要本机 Chrome 或 Edge 和已部署的本地播音员。制作时自动准备 HyperFrames，优先使用本地能力中的 FFmpeg 或系统已有的 ffmpeg 与 ffprobe，缺少任一程序时自动下载完整组件。无需修改系统 PATH 或重启。离线时可在「演示视频」中分别导入对应版本的原始 ZIP。
- 每日早报的「视频早报」由当前主会话按 `morning-briefing` Skill 指引，通过 PowerShell 或 Bash 运行 `scripts/video.mjs`。先执行本期 `prepare` 命令部署并验证组件，收到 `ready` 后写稿。再执行 `render` 命令跟进配音、字幕、渲染与音视频校验。脚本有误时按段号修正再渲染，收到 `completed` 后交付 MP4。普通图文早报不执行视频命令。
- 视频任务可以在每日早报主会话内用 `video.mjs create` 直接建立，也可以沿用侧栏生成的 ID。命令超时、对话结束不会取消正在运行的渲染。用 `status [ID]` 查询本期或最近一次任务，`resume ID` 接回或重试。重启桌面后可复用原稿、素材和已完成的配音片段。`cancel ID` 或侧栏取消只停止本次执行。取消后仍可用原 ID 直接 `resume` 或 `render`，无需再次确认。旧稿接回与完整参数见 `morning-briefing` Skill。
- 视频早报的配乐由智能体按本期内容和用户偏好自行选择和准备。详见 `morning-briefing` 的选曲建议。可在视频脚本中用 `music.path` 指定工作区 `briefing_media/` 下的音频。FFmpeg 在本地完成混音和人声避让，音乐不可用时保留纯播报。
- 历史版本已配置的 PDF 翻译、HyperFrames 和供应商自定义路径可继续使用。也可用 `localCapabilities.import` 把官方原始发布文件纳入统一目录。下载和导入使用同一校验。
- 对已有的 Haidass 生图、Umeko Local TTS 和 Haidass ASR，管理器会显示已有账号和可迁移的资产路径。手动下载或导入新版时，组件写入当前资产目录。点击旧版组件旁的「迁移」，即可校验本机文件并复制到当前资产库。迁移保留原文件和供应商配置。若文件和当前版本不匹配，仍可下载新版。

## 长期记忆（QuoteMem）

「设置 → 长期记忆 → 本地能力管理」显示当前 QuoteMem 版本。点击「检查更新」会直接查询 [QuoteMem 官方最新稳定版](https://github.com/QuoteMem/QuoteMem/releases/latest)。有新版本时点击「下载更新」。本地能力管理窗口的「检查更新」也会为已安装的 QuoteMem 查询该来源。

「自动更新 QuoteMem」默认开启。主桌面启动后及每隔 24 小时检查已安装的服务，只自动安装同一主、次版本的稳定补丁，例如 0.6.2 升级到 0.6.5。跨系列更新请先看官方发布说明，确认记忆库迁移要求后手动更新。关闭自动更新仍可手动检查。没有安装服务时不会自动下载，也不会自动开启长期记忆。

服务包按平台下载到本地能力目录，校验文件大小和 SHA-256 后分版本安装。正在进行的会话继续使用旧服务，空闲后切换。更新不更改记忆库、模型设置和向量权重。检查失败时可稍后重试，不要删除记忆库。

新版 QuoteMem 服务通过就绪检查后，Umeko 会在空闲时自动清理当前平台的旧版引擎和旧下载缓存。长期记忆未启用或新版启动失败时先保留旧版。文件被占用时会在一分钟后重试一次，仍无法清理则等下次服务就绪。包含自定义文件或文件被修改的安装目录会保留。

在「设置 → 长期记忆」选择模型并点击「下载所需组件」。Windows x64 和 Apple 芯片 Mac 均需安装 QuoteMem 服务本体（`quotemem`）。已安装的组件会复用。只有选择「Haidass 本地向量」时才需要额外下载向量引擎和 Qwen3-Embedding-0.6B INT8 权重（`quotemem-embedding`）。

- 「跟随 Umeko 默认嵌入模型」复用「多模态能力 → 嵌入模型」选中的账号、模型和维度。留空时 QuoteMem 请求 1024 维。支持 1024 和 2048 维。模型不可用或维度不兼容时，点击「设置默认嵌入模型」调整。
- 「记忆提炼与审核」和「向量检索」都可以先选供应商，再搜索并选择该账号下的模型 ID。启用前请为记忆提炼与审核指定模型。两个用途也可以分别填写第三方 OpenAI 兼容 API。使用 Umeko 模型时自动启动专用本机网关，无需开启对外的 API 代理服务。
- 首次建库会多次请求嵌入模型，付费 API 可能产生费用。切换向量账号、模型或维度会使用独立记忆库，切回原配置可继续使用原库。
- 等状态显示「已就绪」后，普通本机桌面对话会跨项目记录和召回。关闭功能或删除会话会保留已有记忆。点击「打开 QuoteMem 管理页」，可在浏览器中查看和删除记忆。
- 本轮有记忆召回或遗忘回执时，悬停在自己的提问上，点击「记忆系统」可查看。对于已召回的记忆，点击「查看注入原文」可核对发给模型的完整记忆内容。预览只保留最近 128 次注入，关闭长期记忆或重启应用后清空。

## 在 Agent 中使用

用 `umeko_desktop` 调用 `help`，传 `{"topic":"local-capabilities"}` 查询本页。

| 操作 | 参数与返回 |
| --- | --- |
| `localCapabilities.list` | 列出当前本机资产库、资产 ID、版本、来源和状态 |
| `localCapabilities.get` | `id` 可用资产或能力 ID，已安装资产返回 `paths` |
| `localCapabilities.download` | `id` 可用资产或能力 ID。按能力准备当前平台所需的资产 |
| `localCapabilities.import` | 传入资产 `id` 和官方原始文件在桌面设备上的绝对 `path` |
| `localCapabilities.verify` | 传入已安装资产的 `id`，重新计算文件校验值 |
| `localCapabilities.installProvider` | 传入供应商能力 `id`（`speech-irodori-service`、`speech-irodori`、`speech-input`、`speech-output`、`speech-qwen3`、`image-q8` 或 `image-bf16`），准备资产并启用模型。外部服务需先手动配置，无法一键下载 |
| `localCapabilities.uninstallProvider` | 传入供应商能力 `id`，卸载管理器配置的账号 |
| `localCapabilities.deploy` | 传入权重资产 `id`，例如 `tts-narrator-male`，部署并登记到对应供应商 |
| `localCapabilities.setRoot` | `path` 为用户指定的本机绝对目录，空字符串恢复默认目录 |

下载、导入、校验、切换目录和供应商部署操作返回 `jobId`。调用 `jobs.get` 并传入 `{"id":"返回的 jobId"}` 等待状态为 `done` 或 `failed`。完成后调用 `localCapabilities.get` 读取当前路径，再继续原始任务。沿用 Umeko 的工具与命令审批。远程工作区中的命令无法直接访问这些桌面设备上的本地路径。

| 能力 ID | 使用方式 |
| --- | --- |
| `quick-ocr` | 获取 `quick-ocr-engine.paths.engine` 和 `quick-ocr-models.paths.models`，调用 Quick OCR |
| `complex-ocr` | 获取引擎、主模型和视觉投影三个资产。官方引擎支持 Windows x64（AVX2、FMA、F16C）及 Apple Silicon |
| `pdf-translate` | 获取引擎、版面权重及官方 Skill，使用返回的引擎和模型路径完成 extract、翻译和 render |
| `presentation-video` | `hyperframes` 渲染器和 `ffmpeg` 视频工具（含 ffprobe）。可按资产 ID 单独准备。学习助手的 `study_install_skill` 返回 HyperFrames 的 CLI、Skill 和缓存路径 |
| `html-preview` | Linux x64 的可选 Qt WebEngine，安装后重启 Umeko |
| `html-slides` | 读取随包的 `frontend-slides` Skill，使用本机 Node 和模板 |
| `speech-irodori-service` | **Irodori-TTS 外部服务**，需先配置才能启用。支持本机托管 `iro serve`（导入本地 `iro` 可执行文件与模型目录）或直连已有 `iro serve` 服务地址，详见 [多模态工具](generation-providers.md) 与 `irodoriTts.*` |
| `speech-input` | 安装 Haidass ASR 引擎和权重，使用内置 ASR Provider |
| `speech-output` | 历史引擎 Umeko Local TTS（GPT-SoVITS），已停用首次启动自动下载，保留向后兼容 |
| `tts-yanami-anna` | 在 Umeko Local TTS 的「可选音色」中下载八奈见杏菜（约 264 MB）并部署。音色 ID 为 `yanami_anna`，使用 GPT-SoVITS 共享组件，无需安装 Qwen3-TTS |
| `speech-irodori` | **推荐一键安装 Haidass Irodori-TTS v5**，默认安装中文 RF、编解码器和分词器（约 5.19 GB）。日语 MeanFlow 权重 `irodori-ja` 可单独下载（约 4.78 GB）。仅在用户要求时安装。参见[语音合成引擎](speech-engine.md) |
| `irodori-sakiko` | Irodori 可选的丰川祥子参考音色（.irospk）。部署后可按新文本合成，音色 ID 为 `irodori-sakiko`。详见[语音合成引擎](speech-engine.md) |
| `speech-qwen3` | 首次启用 Haidass Qwen3-TTS 时默认使用八奈见杏菜（普通话，`yanami-anna-zh`）。必需组件包括引擎、0.6B Base Q4_K_M、12 Hz 编解码器 Q8_0 和音色包 `qwen3-tts-voice-yanami-anna-zh`，约 921 MB。保留已有的音色选择和语音转写配置 |
| `qwen3-tts-voice-yanami-anna` | 原版八奈见杏菜（`yanami-anna`）仍可单独安装，与普通话版共用 Base 模型和编解码器 |
| `qwen3-tts-voice-fujian-xiaoge` | 可选音色「福建小哥」（`fujian-xiaoge`），与八奈见杏菜共用 `qwen3-tts-0.6b-base` 模型和编解码器 |
| `qwen3-tts-custom` | 可选的 0.6B CustomVoice Q4_K_M 主模型（约 605 MB）。部署后可在 `qwen3-tts-0.6b-customvoice` 中选择 Vivian 等九种官方音色 |
| `qwen3-tts-bangdream` | 在 Haidass Qwen3-TTS 的「可选音色」中下载并部署 BanG Dream! 1.7B Q4_K_M（约 1.18 GB，按需下载）。在语音生成中选择 `qwen3-tts-1.7b-bangdream`，即可使用丰川祥子（`mujica_sakiko`）、丰川祥子（月之森）（`mujica_sakiko_tsuki`）、千早爱音（`mygo_anon`）、高松灯（`mygo_tomori`）等 49 种音色，共用一份模型和 12Hz 编解码器 |
| `image-q8` | 安装 Haidass 生图 0.2.0 轻量版 |
| `image-bf16` | 安装 Haidass 生图 0.2.0 BF16 版，管理器会自动合并两卷主模型 |

已有的 Haidass 生图旧账号可在能力详情页选择「升级供应商」。能力管理器先下载并校验新版引擎、权重和供应商包，再更新原账号。账号设置和已下载的旧版权重保留。两版可独立安装，装齐后在生图设置里切换。BF16 三份权重压缩包合计约 4.66 GB，合并的主模型在同一能力目录额外占用约 3.44 GB。

Provider 的安装、登录、模型选择和工具开关沿用 [多模态工具](generation-providers.md) 指南。内置 Haidass ASR 可通过 `plugins.installBundled` 传 `{"plugin":"haidass-asr"}` 安装。通过能力管理器部署的 Haidass 生图优先使用能力目录中与当前 Provider 版本配套的资产。手动安装的官方 Provider 优先使用用户填写的路径。网络服务的模型及账号通过「模型与供应商」管理。

[数据库](database.md) · `help(topic="database")`
