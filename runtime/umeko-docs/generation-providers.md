# Generation（多模态工具与语音转写）

需要切换本地语音引擎、部署 Irodori、调整后端或重启语音进程时，请查看[语音合成引擎](speech-engine.md)，也可用 `help` 的 `speech` 主题。

桌面入口是「设置 → 账号与供应商 → 多模态模型选项」。Agent 用 `umeko_desktop` 调用 `help`，传 `{"topic":"generation"}` 即可读取本指南。已安装并配置账号时，直接查询模型，然后选择并启用功能。

## 查询账号和模型

调用 `{"operation":"generation.get"}`。结果的 `providers` 列出多模态账号，`providers[].id` 是配置用的账号 ID，`models.<类型>` 是该账号的原始模型 ID。用 `kinds` 确认账号支持的类型，用 `speechVoices.<模型 ID>` 查询音色。通过 `config` 查看已保存的模型和开关。应用版本较旧时，可用 `settings.get` 的 `config.multimodal` 和 `plugins.list` 的 `accounts[].generationModels` 查询。

若尚未安装或登录，先走对应步骤。ZIP 包含可执行代码，只安装用户授权的可信包。

1. 用 `plugins.list` 查询已安装的包与账号。需要导入时，用 `{"operation":"plugins.import","arguments":{"path":"C:/work/.umeko/provider.zip"}}` 传本机 ZIP 的绝对路径。下载的 ZIP 按发布方提供的 SHA-256 校验，直接导入原文件。
2. 取 `createdProviderIds` 返回的账号 ID，或用 `providers.list` 的 `pluginId`、`pluginVersion` 和 `id` 匹配已有账号。需要认证时，用 `plugins.login` 传 `id` 和 `fields`，根据 `plugins.list` 中的字段定义填写已授权的凭据。插件无必填认证字段时可以传 `{}`。已有认证的账号可用 `plugins.refreshModels` 传 `id` 刷新模型。
3. 若插件允许手动维护目录，用 `{"operation":"plugins.generationModels","arguments":{"id":"账号ID","kind":"transcription","config":{"models":["实际转写模型ID"]}}}` 保存。该操作替换此账号在指定类型下的模型列表，先读取现有列表并保留仍需使用的模型。语音生成还可传 `config.speechVoiceLists`，按模型 ID 提供 `[{"id":"音色ID","name":"显示名"}]`。聊天模型映射使用 `plugins.models`。

## 选择并启用

`generation.configure` 的 `arguments.config` 接受局部对象。只发送要改的类型和字段。启用时一起提供 `providerId`、`model` 和相应开关。已有正确选择时可以只更新开关。

| `config` 字段 | 开关与用途 | 其他字段 |
| --- | --- | --- |
| `image` | `toolEnabled` 控制 `image_gen`，默认开启 | `size`、`quality`、`count`（1–10，受供应商限制）、`format` |
| `speech` | `toolEnabled` 控制 `voice_gen`，默认开启 | `voice`、`format`、`speed`。以账号的音色、格式和速度范围为准 |
| `video` | `toolEnabled` 控制 `video_gen`，默认开启 | `seconds` 为正整数字符串，`size` 形如 `1280x720`。空字符串沿用供应商默认值 |
| `transcription` | `toolEnabled` 控制 `audio_recognition`，处理本地工作区中已有的音频文件。 `voiceInputEnabled` 控制输入框麦克风。两个开关独立，默认关闭 | `microphoneId`、`correctionProviderId`、`correctionModel` |

### 交付视频

`video_gen` 完成后会自动展示视频卡片。其他工具生成的视频可通过 `submit_to_chatbox` 交付，例如 `{"items":[{"path":"output/早报.mp4","kind":"video","title":"视频早报"}]}`。也可以省略 `kind`，客户端会按扩展名识别。支持 MP4、MOV、WebM、MKV 等文件，实际解码能力取决于本机。网页链接仍按网页打开，需要视频卡片时请提交工作区中的视频文件。

收到卡片时不会自行播放。用户点击后进入与 CoWorker 产物相同的无边框播放器，按 Esc 退出。远程工作区使用完整的本地预览副本，文件过大或下载失败时会提示原因。

打开语音转写页的「启用语音输入」后，用户可点输入框的麦克风开始或停止连续转写，也可以在应用前台按住右 Alt 说话。设备 ID 从 `generation.get` 的 `voiceInput.microphones` 获取，`""` 表示系统默认。录音和麦克风测试由用户在界面操作。语音输入卡片底部的「文本纠错」用于麦克风转写。可从 `correctionModels` 选择已配置的聊天模型，保存其 `providerId` 和 `model` 到对应的 `correction*` 字段。两个字段填空字符串可取消纠错。`audio_recognition` 直接返回语音转写供应商给出的文本。

下面的调用同时启用一个已配置账号的音频识别和麦克风输入：

```json
{
  "operation": "generation.configure",
  "arguments": {
    "config": {
      "transcription": {
        "providerId": "实际转写账号ID",
        "model": "实际转写模型ID",
        "toolEnabled": true,
        "voiceInputEnabled": true
      }
    }
  }
}
```

图像理解有自己的配置。用 [辅助视觉设置](auxiliary-vision.md) 的 `vision.configure` 设置辅助模型和 `analyze_image`。

## 生图提示词说明

在图像生成设置或供应商编辑页填写「提示词说明」。两处编辑同一个供应商账号的说明，支持多行模板和使用说明。清空并保存可取消说明。

配置说明后，可先调用 `image_gen({})` 读取。会话中首次调用该供应商的 `image_gen` 会先返回说明，随后传入按说明整理的 `prompt` 生成图片。更换账号或修改说明后，工具会返回对应的新说明。留空时可直接传入 `prompt` 生成。

## 生图变化与延续

按用户意图处理，不主动询问或在普通回复里提及随机种子。每个会话首次生图时自动选取一个随机值。同一会话里局部修改、延续构图或复现上一张时省略 `seed`。用户希望“重新生成一张”“换个版本”时，保留原来的主题与要求，随 `prompt` 传入 `"seed": "random"`。新值会用于后续生成。

仅当用户明确指定数值时传入整数 `seed`（0 到 2147483647）。单独调用 `image_gen({"seed": 42})` 只修改当前会话，不会生成图片或修改全局设置。供应商明确拒绝自动值时，兼容请求可省略它，此时工具结果的 `seed` 为 `null`。不保证不同模型或供应商能复现同一张图。

## 用 voice_gen 查询和切换音色

调用 `voice_gen` 时单独传入 `config`，即可操作当前语音供应商和模型的音色。

- `{"config":{}}` 返回当前的 `provider`、`model`、默认音色 ID `voice` 和音色列表 `voices`。列表中的 `id` 用于切换，`name` 和可选的 `nameZh` 用于展示。如果没有音色目录，可先在供应商设置中添加。
- `{"config":{"voice":"narrator_male"}}` 将列表中的音色保存为默认值，即时反映在语音生成设置中。下一次合成即可使用。若查询结果的 `providerDefaultAvailable` 为 `true`，可传 `{"config":{"voice":""}}` 选择供应商默认音色。
- 合成时传 `{"text":"你好","voice":"narrator_male"}` 可仅为这一段指定音色。省略 `voice` 时使用已保存的默认值。

查询和切换只操作本机设置。询问模式下，切换默认音色前会请求确认。

## 核对结果

- `applied` 表示设置已保存。若返回 `accepted` 或 `queued`，用 `{"operation":"jobs.get","arguments":{"id":"返回的jobId"}}` 查询。最终状态是 `done` 或 `failed`，失败原因在 `result`。被本轮模型任务阻塞的修改会在本轮结束后应用，留到后续空闲时再确认。
- 用 `generation.get` 核对 `config`。 `toolSelections.<类型>` 给出已启用的工具所选供应商与模型，为 `null` 时桌面当前没有可用的已选配置。 `voiceInput.configured` 表示已配置转写模型，`voiceInput.enabled` 表示麦克风输入已启用。Pi 工具列表随空闲重载更新，同时受会话工具设置约束。
- 查询状态只检查本地配置。供应商连通性、权限、麦克风和本地模型文件，以实际运行结果为准。用户要求试跑时再调用工具，沿用当前审批。生成工具成功后会在聊天展示输出文件。

## 用 tool_search 查找已启用的工具

设置里的开关旁显示实际工具名。当前会话可用的工具支持按名称和中英文功能词搜索。例如 `voice`、`语音` 可命中 `voice_gen` 和 `audio_recognition`，`语音转写` 或 `ASR` 用于找 `audio_recognition`，`配音` 或 `TTS` 用于找 `voice_gen`。在会话中关闭的工具会从搜索结果中排除。

## 本地 Provider 的资源准备

在 [本地能力管理](local-capabilities.md) 的「供应商」页点击安装，准备引擎和权重并启用对应模型。权重页也可部署音色并登记到 Provider。可用 `localCapabilities.get` 按能力 ID 查询状态。已配置的自定义供应商路径仍可使用。

收到 `MODEL_NOT_READY` 时，先检查本地能力管理显示的旧版路径及 Provider 账号中的自定义路径，再按需下载或导入缺少的资产。已有 Haidass ASR All-in-One 包的用户可以用同批发布的 `umeko-asr.zip.sha256` 校验原包，继续使用原来的引擎和权重目录。

- `speech-input` 对应内置 Haidass ASR，模型 ID 为 `haidass-asr-zh-en`。可在语音转写的供应商列表或用 `plugins.installBundled`（`{"plugin":"haidass-asr"}`）安装插件。账号的引擎和权重字段留空时使用已准备的资产。
- `speech-output` 对应 Umeko Local TTS，模型 ID 为 `umeko-local-tts`。按需下载共享权重和用户选定的音色。
  - 八奈见杏菜可通过 `localCapabilities.deploy` 部署资产 `tts-yanami-anna`。在 `umeko-local-tts` 中使用音色 ID `yanami_anna`。
- `speech-qwen3` 对应 Haidass Qwen3-TTS。默认使用 `qwen3-tts-0.6b-base` 和八奈见杏菜（`yanami-anna`）。福建小哥（`fujian-xiaoge`）和私人克隆音色也使用 Base。另可部署 `qwen3-tts-0.6b-customvoice` 或 `qwen3-tts-1.7b-bangdream`。输出 WAV，语速 1。两个本地合成引擎均可在语音合成页面切换。
- 需要新音色时，引导用户在「账号与供应商 → 多模态 → 语音合成 → 克隆音色」录音或选择自己拥有或已获授权的本地音频。GPT-SoVITS 使用 3–10 秒样本和准确原文，Qwen3-TTS 使用 3–15 秒样本，原文可选。用户试听并保存后，通过 `generation.get` 查询实际音色 ID。不要上传样本或猜测克隆音色 ID。
- Haidass 生图 0.2.0 有轻量版（`image-q8`，模型 ID `haidass-image-q8`）和 BF16 版（`image-bf16`，模型 ID `haidass-image-bf16`）。可按需安装，均使用 0.5.0 引擎和 `weights-v0.3.0` 的对应权重。两版都安装后，可在生图设置切换供应商。使用英文提示词。

点击输入框中不可用的麦克风，再点「让 Umeko 帮你部署」，会直接打开本地能力管理的 Haidass ASR 详情页。这里可以查看语音转写的后台下载和部署状态，也可以手动重试。
