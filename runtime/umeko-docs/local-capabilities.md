# 本地能力管理

位置是「设置 → Agent → Umeko Desktop → 本地能力管理」。本地能力库由独立 Rust 组件维护。桌面界面、Cowork 和 Agent 工具查询同一份目录。更换目录会立即读取新目录中的已安装版本。原目录里的文件仍可通过切回该目录访问。

- 引擎放在 `engines/<资产 ID>/<版本>/<平台>/`，权重放在 `weights/<资产 ID>/<版本>/<平台>/`。跨平台通用文件使用 `all`。每个安装目录的 `asset.json` 记录来源、版本、原始文件的 SHA-256 和展开后文件的校验信息。
- 「下载」准备目录中选定的资产。「从文件加载」接受该条目对应的官方原始文件，例如 ZIP、TAR.GZ、ONNX 或 GGUF，下载和导入使用同一校验。支持「校验」检查已安装文件。列表显示平台支持和准备状态。
- 「供应商」页可安装并启用 Haidass ASR、Umeko Local TTS 和 Haidass Image Q8。安装会准备所需引擎与权重、配置本地账号、刷新模型并选中该功能。卸载移除本地能力管理配置的账号，共用同一插件的其他账号可继续使用。已下载的资产可复用。
- 在「权重」页点击「部署」将可用权重绑定到对应供应商。部署音色会准备引擎使用的运行目录，并登记音色 ID。已有可用音色时会保留当前选择。可先从文件加载原包，再点击部署。
- HTML 演示模板随 Umeko 提供。Linux x64 的内嵌网页预览可安装 Qt WebEngine，重启应用后加载。视频渲染的 HyperFrames 是 Windows x64 的可选下载，运行时还需要本机 Chrome 或 Edge 与 FFmpeg。
- 历史版本已配置的 PDF 翻译、HyperFrames 和供应商自定义路径可继续使用。将原始发布文件通过管理器导入，即可把对应版本纳入统一目录。
- 对已有的 Haidass Image Q8、Umeko Local TTS 和 Haidass ASR，管理器会显示旧版账号和发现的资产路径。升级无需重新配置账号，也不会移动旧文件。手动下载或导入新版时，组件写入当前资产目录。资产的旧版路径只表示旧 Provider 可以发现相应文件，运行和校验仍按各自 Provider 的规则进行。

## 在 Agent 中使用

用 `umeko_desktop` 调用 `help`，传 `{"topic":"local-capabilities"}` 查询本页。

| 操作 | 参数与返回 |
| --- | --- |
| `localCapabilities.list` | 列出当前本机资产库、资产 ID、版本、来源和状态 |
| `localCapabilities.get` | `id` 可用资产或能力 ID，已安装资产返回 `paths` |
| `localCapabilities.download` | `id` 可用资产或能力 ID。按能力准备当前平台所需的资产 |
| `localCapabilities.import` | 传入资产 `id` 和官方原始文件在桌面设备上的绝对 `path` |
| `localCapabilities.verify` | 传入已安装资产的 `id`，重新计算文件校验值 |
| `localCapabilities.installProvider` | 传入供应商能力 `id`（`speech-input`、`speech-output` 或 `image-q8`），准备资产并启用模型 |
| `localCapabilities.uninstallProvider` | 传入供应商能力 `id`，卸载管理器配置的账号 |
| `localCapabilities.deploy` | 传入权重资产 `id`，例如 `tts-narrator-male`，部署并登记到对应供应商 |
| `localCapabilities.setRoot` | `path` 为用户指定的本机绝对目录，空字符串恢复默认目录 |

下载、导入、校验、切换目录和供应商部署操作返回 `jobId`。调用 `jobs.get` 并传入 `{"id":"返回的 jobId"}` 等待状态为 `done` 或 `failed`。完成后调用 `localCapabilities.get` 读取当前路径，再继续原始任务。沿用 Umeko 的工具与命令审批。远程工作区中的命令无法直接访问这些桌面设备上的本地路径。

| 能力 ID | 使用方式 |
| --- | --- |
| `quick-ocr` | 获取 `quick-ocr-engine.paths.engine` 和 `quick-ocr-models.paths.models`，调用 Quick OCR |
| `complex-ocr` | 获取引擎、主模型和视觉投影三个资产。官方引擎支持 Windows x64（AVX2、FMA、F16C）及 Apple Silicon |
| `pdf-translate` | 获取引擎、版面权重及官方 Skill，使用返回的引擎和模型路径完成 extract、翻译和 render |
| `presentation-video` | 学习助手的 `study_install_skill` 通过同一组件获取 HyperFrames，返回 CLI、Skill 和缓存路径 |
| `html-preview` | Linux x64 的可选 Qt WebEngine，安装后重启 Umeko |
| `html-slides` | 读取随包的 `frontend-slides` Skill，使用本机 Node 和模板 |
| `speech-input` | 安装 Haidass ASR 引擎和权重，使用内置 ASR Provider |
| `speech-output` | 安装 Umeko Local TTS 引擎和共享权重，再按用户选择准备音色。用 `get` 查看每个音色的资产 ID |
| `image-q8` | 安装 Haidass Image Q8 引擎与两份权重，使用同名 Provider |

Provider 的安装、登录、模型选择和工具开关沿用 [多模态工具](generation-providers.md) 指南。内置 Haidass ASR 可通过 `plugins.installBundled` 传 `{"plugin":"haidass-asr"}` 安装。官方本地 Provider 可使用已准备的资产，手动填写的路径优先。网络服务的模型及账号通过「账号与供应商」管理。
