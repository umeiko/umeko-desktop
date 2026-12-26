# 离线优先的思考能力解析与手动配置测试

模型的思考档位与参数格式默认在本地离线解析，**不发起后台自动探测请求，也不阻塞正常聊天**，从而避免启动/切模型/切会话时的多余请求、锁竞争和配置文件膨胀。

## 三层解析优先级

1. **内置预设与离线模型目录（零网络开销）**
   - `app/provider-presets.json` 中的内置预设直接携带经核对的 `reasoningLevels` 与 `reasoningFormat`。
   - `app/reasoning_catalog.py` 将模型 ID 标准化（去掉命名空间前缀、`:free`/`:cloud` 后缀、处理 `4p7 -> 4.7` 记法），先经过明确的非思考模型否决表（如 `gpt-4o`、`gpt-4.1`、`claude-3.5`、`qwen2.5`、`qwen3-coder`、`deepseek-chat`、嵌入/语音/图像模型等，直接识别为空档位），再匹配思考模型族规则。
   - **参数格式与能力解耦**：格式先匹配第一方接口域名（OpenAI、Anthropic、DeepSeek、火山方舟、DashScope、智谱/Z.ai、Google AI Studio、OpenRouter），再按多模型中转站的模型族与协议回退。未识别的自定义中转别名保持 `unknown`，聊天时安全透传不附带思考参数。
2. **供应商 `/models` 元数据（仅用户主动刷新或拉取时）**
   - 支持读取 OpenRouter（`reasoning.supported_efforts`、`supported_parameters`）、Anthropic（`capabilities.effort`、`capabilities.thinking`）及 Provider 插件声明的 `reasoningLevels`。
   - 插件刷新模型列表时保留此前已识别的能力缓存，不再把未知字段的刷新重置为 `unknown`。
3. **零成本被动观察与 400 精准恢复**
   - 真实对话流中若对 `unknown` 自动模型观察到 `reasoning_content` / `<think>` / `reasoning_tokens`，会零成本记录 `observedThinking` 能力提示（不凭空猜测或写入未验证的档位列表，保持安全透传并在弹窗与齿轮中提示一键配置）。
   - 当上游返回 400 档位枚举值错误时，仅缩小可用档位并提示用户，不会将 `reasoning_effort`、`output_config`、`reasoning` 或 `chat_template_kwargs` 错误拉入 7 天参数兼容性黑名单。

## 快捷预设与手动配置测试

- 在模型设置（齿轮）对话框中，未识别的中转模型可通过 **7 个一键快捷预设**（OpenAI、DeepSeek/火山方舟/GLM、Qwen/通义、vLLM/SGLang、Claude、OpenRouter、无思考）直接配置；模型弹窗对 `unknown` 模型也会提供直达配置入口。
- 如需核验当前配置，可手动点击对话框底部的 **「测试当前配置」**，发送最多 1–2 次短请求（开启档 + 关闭档，超时 15 秒，关闭对话框或点击取消立即中止）。测试结果仅在当前弹窗临时展示，不持久化到 `settings.json`。

## 配置文件清理迁移

- 升级到新版时，`Store` 会执行一次性 `reasoningMigrationVersion = 2` 迁移，移除旧版自动探测遗留在 `settings.json` 中的冗长探测字段，并离线重算自动模型能力，同时完整保留手动覆盖项、旧版隐式手动档位及无法离线识别的自定义别名原有精简配置。
