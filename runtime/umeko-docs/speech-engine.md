# 语音合成引擎

用户说「读出来」或「换个语速」时，先查当前语音配置。普通合成和桌宠使用同一个语音供应商。使用已有的 `voice_gen` 合成和交付音频。用 `voice_gen({"config":{}})` 查当前音色，用户要求切换已登记音色时传 `{"config":{"voice":"音色ID"}}`。桌宠的语音来源需选用 Umeko。切换或安装引擎应有用户明确意图，保留已有的账号和模型。

- 已有 Qwen3-TTS 支持中英混读、预置音色和声音克隆。用 `localCapabilities.get` 查 `speech-qwen3` 的本地组件，用 [本地能力管理](local-capabilities.md) 安装和更新。
- Haidass Irodori-TTS v5 是可选的本地 Rust 引擎。Windows 与 Linux x86-64 使用 CPU。Apple Silicon 的 macOS 14 及以上版本支持 MLX 加速主要的矩阵计算，音频解码等工作仍在 CPU 完成。自动模式启动时会探测 GPU。合成只在本机通过进程管道通信。

## 通过本地能力管理安装 Irodori

优先用 `umeko_desktop` 查询 `localCapabilities.get`，传 `{"id":"speech-irodori"}`。用户可从「设置 → 本地能力管理 → 语音处理」查看引擎、权重和安装状态。使用前说明 [Irodori 许可](https://github.com/Haidass/Haidass_rs/blob/irodori-tts-v0.1.0/irodori-tts/LICENSE)、语言和下载量。按需执行下面的操作，每项完成后用 `jobs.get` 核对结果。

- 安装并启用中文合成。调用 `localCapabilities.installProvider`，传 `{"id":"speech-irodori"}`。首次安装约 5.19 GB，包含平台引擎、分词器、编解码器和中文 RF 权重。管理器自动建立账号配置。通过 `generation.get` 确认选择的模型是 `irodori-tts-v5`。
- 需要日语时再调用 `localCapabilities.download`，传 `{"id":"irodori-ja"}`，约 4.78 GB。下次合成时自动关联日语权重。已配置的外部权重路径优先。使用 `generation.speechEngine` 管理语言、后端和音色，使用 `voice_gen` 试读。
- 受管账号的路径跟随资产库迁移。不要重复运行独立供应商的下载脚本。独立导入的账号和自定义配置保持独立。

## 丰川祥子的两种合成方式

在本地能力管理搜索「丰川祥子」或 Sakiko，即可看到两种来源。优先使用用户已经安装的引擎。两者都能合成新文本，不会安装或切换桌宠形象。

- **Irodori 参考音色**。安装中文引擎后，下载并部署 `irodori-sakiko`。也可调用 `localCapabilities.deploy`，传 `{"id":"irodori-sakiko"}`。部署会补齐缺少的必需组件。[参考音色包](https://github.com/Haidass/Haidass_rs/releases/tag/irodori-voices-v1.0.0) 由 Haidass 的 Qwen3-TTS 预设 `mujica_sakiko` 合成新语音，再用 Irodori 编码为 `.irospk`。它只包含参考特征，实际朗读由 Irodori 生成。中文朗读无需安装日语模型。
- **Qwen3-TTS 模型音色**。下载并部署 `qwen3-tts-bangdream`，在模型 `qwen3-tts-1.7b-bangdream` 下可选 `mujica_sakiko` 或 `mujica_sakiko_tsuki`（月之森）。两者共用 BanG Dream! 权重。Apple 芯片 Mac 上，受管的 Qwen3-TTS 0.2.0 在自动模式下会用 CPU 朗读这组音色，避免 MLX 输出噪声。Irodori 的自动加速不受影响。

部署后用 `generation.get` 核对账号、模型及音色。当前模型已匹配时，可用 `voice_gen` 的 `config.voice` 切换音色。用户自备的 WAV 或 .irospk 可通过下文的引擎配置登记。修改 `voices` 时保留已有条目。

## 独立 ZIP 安装

以下 JSON 均交给已有的 `umeko_desktop`。先查 `plugins.list`，已安装的账号优先复用。账号 ID 来自 accounts，包 ID 是 `haidass-irodori-tts`。

1. 查看 [Haidass 发布页](https://github.com/Haidass/Haidass_rs/releases/tag/irodori-tts-v0.1.0) 的许可与校验文件。此独立组件使用 MITNC-1.0，含第 2 节限制。下载匹配系统的 `haidass-irodori-tts-v0.1.0-平台-provider.zip`，平台为 windows-x86_64、linux-x86_64 或 macos-arm64。按 SHA256SUMS 核对原始包，用 `plugins.import` 导入 ZIP。用 `plugins.login` 传账号 ID 和空对象 `fields`，等任务结束后核对模型列表。详见 [多模态供应商](generation-providers.md)。
2. 查询下方的账号配置。返回的 `result.path` 是专属配置文件，`result.installer` 是已校验包内的权重安装脚本。已有兼容权重可以直接填写绝对路径。首次下载示例约 5.24 GB，要先告知用户大小与语言并确认其意图。使用 Python 3.9+ 和 curl，在获准后执行 `python3 "<installer>" "<path 的父目录>"`。脚本会断点续传并校验 SHA-256，保留已有配置。无需用户在设置里填写引擎参数。
3. 示例下载的是日语 MeanFlow、分词器、音频编解码器和 48 kHz 蒸馏解码器。中文需要另备可信、兼容的中文权重，不能仅修改语言。确认安装完成后，发起下方的重启操作，再使用 `generation.configure` 选择账号。若返回排队状态，等 `jobs.get` 完成后调用 `generation.get` 复核。
4. 使用 `voice_gen` 合成对应语言的短句，检查 WAV 能否播放。修改前保留原设置，验证失败时恢复，向用户说明具体缺少的权重或报错。不要自行下载未经授权的音色或使用未经许可的录音。

~~~json
{"operation":"generation.speechEngine","arguments":{"id":"账号ID"}}
~~~

~~~json
{"operation":"generation.configure","arguments":{"config":{"speech":{"providerId":"账号ID","model":"irodori-tts-v5","voice":"","format":"wav","speed":1,"toolEnabled":true}}}}
~~~

## 为独立 ZIP 账号添加中文权重

先查看现有账号的 `settings`。已经有中文权重时优先复用。缺少时可选择 [Irodori-TTS-v5-Small-ZH 预览版](https://huggingface.co/songshua/Irodori-TTS-v5-Small-ZH/tree/1b5ff09d6430274f6c9b566f5eca6f0df1d9d7df)。这是单独的 RF 模型，下载前向用户说明用途、模型许可和约 4.75 GB 的体积。保留原日语权重，单独存放中文文件。

- 上述版本中，`model.safetensors` 的 SHA-256 为 `d5637e4d3565687fa820082b65162513b7ea07decfce09d275a3d07927b45d72`。从同一版本获取 `tokenizer/tokenizer.json` 和 `tokenizer/tokenizer_config.json`。只下载数据文件。
- 已安装日语示例时可复用其 `codec`。将 `zh_checkpoint` 设为中文权重的绝对路径，`language` 设为 `zh` 或 `auto`，用原始解码器时清除两种解码器覆盖。内置分词器会将汉字转成带声调的拼音，直接给 `voice_gen` 传汉字即可。
- 采样步数和解码器由同一账号的所有语言共用。将 `steps` 置为 `null` 可恢复模型各自的默认值。自动识别按整段输入选择一种语言，含假名时优先日语。需要不同参数时分别配置账号。首次合成、切换权重和空闲释放后都需要重新加载模型，大文件建议放在本机固态盘。


在已有日语示例的账号上启用上述中文 RF 预览权重时，可用下面的配置试读短句。把路径替换为已校验的真实路径。14 步是这版中文 RF 的试读参数，会覆盖日语示例的 4 步设定。

~~~json
{"operation":"generation.speechEngine","arguments":{"id":"账号ID","config":{"settings":{"language":"auto","zh_checkpoint":"中文模型目录/model.safetensors","tokenizer":"中文模型目录/tokenizer","steps":14,"distilled_decoder":null,"fast_decoder":null}}}}
~~~

## 由智能体调整底层行为

先读取账号设置。通过 `config.settings` 只传要改的顶层键，传 null 可删除可选键。系统校验后原子保存，并释放这个账号的常驻引擎。也可直接原子修改 UTF-8 的 irodori.json，再传 `config.restart`。下一次合成会启动新进程并加载权重。遇到正在合成或管理账号的提示，等任务结束再试。无需重启桌面、聊天内核或其他音频服务。

~~~json
{"operation":"generation.speechEngine","arguments":{"id":"账号ID","config":{"settings":{"backend":"auto","speed":1.1,"idle_seconds":300}}}}
~~~

~~~json
{"operation":"generation.speechEngine","arguments":{"id":"账号ID","config":{"restart":true}}}
~~~

| 参数 | 含义 |
| --- | --- |
| checkpoint、tokenizer、codec | 首次配置必填，分别指 Small v5 的 safetensors 文件、分词器目录、weights.pth。相对路径以配置文件目录为准 |
| distilled_decoder、fast_decoder | 两者最多选一个，不设置时用原始解码器 |
| language、zh_checkpoint、ja_checkpoint | ja、zh、auto 或 raw。auto 按假名、汉字路由，其余保留原文。缺少对应语言覆盖时使用主权重。切换权重会释放上一份模型 |
| backend、threads、low_ram | auto、cpu、mlx。线程数 1–128，省略时自动选择。低内存模式为布尔值 |
| steps、seed、speed | 采样步数 1–64，省略时按模型选择。随机种子为非负整数。引擎语速与请求语速相乘，限制在 0.5–2 |
| idle_seconds | 空闲后释放引擎，10–3600 秒，默认 180 秒 |
| voices、default_voice | 音色 ID 到配置的映射及默认 ID。更新时保留其他音色，整个 voices 字段一起提交。reference 可用 WAV 或 .irospk。style_caption 控制表达。仅兼容的 RF 模型支持 voice_caption，不能和 reference 同用 |

## 创建并切换克隆音色

用户可在「设置 → 多模态模型选项 → 语音生成」选择 Irodori，点击「克隆音色」，录音或导入文件，填写名称并确认授权。试听新句子后选择「保存并使用」。取消时会丢弃草稿。录音保留在本机，桌宠使用 Umeko 语音时跟随默认选择。

智能体按下列步骤完成同一任务。沿用已有设置和语音合成功能，无需安装额外的克隆模型。

1. 确认用户要克隆自己的声音或已获授权的声音。选取 3 到 30 秒清晰的单人录音，避开其他人声、音乐和回声。使用本地 PCM WAV 文件，已有 Irodori 音色包可直接使用 `.irospk`。无需转写。不要把录音发到网络服务。
2. 查询 `generation.get` 和 `generation.speechEngine`（用已安装的 Irodori 账号 ID）。记录原模型、音色、`voices` 和 `default_voice`。将参考文件保存在返回的 `irodori.json` 同级目录下的 `voices/`，使用不会覆盖旧文件的新名称。相对路径以该配置文件所在目录为准。保留用户的原始录音。
3. 在已有 `voices` 中加入唯一 ID，如 `reader`。下例适用于原先没有音色的账号。有其他音色时必须合并后再提交整张映射。Irodori 在首次合成时从 WAV 提取音色，无需执行额外训练。不要混用 `voice_caption` 和 `reference`。

~~~json
{"operation":"generation.speechEngine","arguments":{"id":"账号ID","config":{"settings":{"voices":{"reader":{"reference":"voices/reader.wav"}},"default_voice":"reader"},"restart":true}}}
~~~

4. 用 `generation.configure` 选择该账号和 `irodori-tts-v5`，将 `speech.voice` 置为空字符串，使用引擎的 `default_voice`。已明确选择的音色优先于引擎默认音色。用 `voice_gen` 合成一句与录音不同的短句，请用户试听。配置文件中的自定义 ID 供引擎使用，用户要在选择器中管理名称时可通过克隆弹窗保存。
5. 需要回退时恢复原 `voices`、`default_voice` 和语音选择，原本不存在的可选键传 null。删除音色时只移除对应 ID，同时清除指向它的默认值。直接编辑文件后用 `generation.speechEngine` 的 `config.restart` 重载，避免重启主会话。
