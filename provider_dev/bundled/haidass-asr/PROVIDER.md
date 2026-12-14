# HAIDASS ASR · Umeko Desktop

在 Windows x64、Linux x64、macOS Apple Silicon（arm64）和 macOS Intel（x86-64）上使用本机 CPU 运行 **X-ASR 480 ms 中英混合实时流式语音识别**，无需 API Key、完全离线。

- **实时流式转录**：常驻 `haidass-asr serve` 进程，实现 Umeko Provider SDK 的 `open_transcription_stream()`，说话即时出字、无需每次重载模型。
- **文件转写**：实现 `transcribe_audio()`，支持 8–48 kHz 单/多声道 WAV。
- **安全校验**：插件不联网下载；仅在本地核验官方引擎与权重的 SHA-256，并在需要时自动解包。

## 配置步骤

1. 在「设置 → Agent → Umeko Desktop → 本地能力管理」准备「语音转写引擎」与「语音转写权重」。也可用 Agent 的 `localCapabilities.download` 准备 `speech-input`。
2. 打开「设置 → 账号与供应商 → 多模态模型选项 → 语音转写」，安装内置供应商并刷新模型。引擎和权重路径可以留空。已有 All-in-One 安装仍可填写 `model_directory` 和 `engine_path`。
3. 在「多模态模型选项 → 语音转写」中选择默认模型 `haidass-asr-zh-en`，开启 **「启用语音输入」**（可选配一个轻量 LLM 作为「文本纠错」模型）。
4. 回到聊天页即可使用两种路线：
   - **鼠标点击**：点击输入框右侧麦克风按钮开始连续转录，再次点击停止并写入；
   - **前台快捷键**：Umeko 在前台聊天页时，按住 **右 Alt** 连续转录，松手停止并写入。

## English

Prepare the speech recognition engine and weights in Settings → Agent → Umeko Desktop → Local capability manager. Install or refresh the bundled transcription provider. Leave its optional engine and weight paths blank to use managed assets, or configure an existing local All-in-One installation with `model_directory` and `engine_path`.

Select `haidass-asr-zh-en`, enable **Voice input**, and dictate in chat via the microphone toggle button or by holding **Right Alt** while Umeko is in the foreground.

- [Official ASR engine](https://github.com/Haidass/Haidass_rs/releases/tag/asr-engine-v0.1.0)
- [Official ASR weights](https://github.com/Haidass/Haidass_rs/releases/tag/asr-weights-v0.1.0)
- [Latest Provider ZIP](https://github.com/Haidass/Haidass_rs/releases/latest/download/haidass-asr-umeko-provider-latest.zip)
