# 供应商、模型和网络

遇到连接失败、超时或上下文超限，请见[报错排查与会话恢复](sessions.md)（`help` 的 `troubleshooting` 主题）。

Umeko 使用自己的供应商网关，桌面供应商通过下面的 `providers.*` 操作或设置界面添加（Pi 的 `/login`、`models.json` 和 provider 注册用不到）。

先用 `providers.list` 查询实际供应商和常见供应商预设。普通 OpenAI/Anthropic 兼容接口使用 `providers.save`：

```json
{"operation":"providers.save","arguments":{
  "name":"Example API","api":"openai","baseUrl":"https://api.example.com/v1",
  "key":"用户明确提供的密钥",
  "models":[{"upstream":"example-model","alias":"example-model","contextWindow":128000,"contextWindowAuto":false,"vision":false,"visionAuto":false}]
}}
```

`api` 是 `openai` 或 `anthropic`。`baseUrl` 必须是有效 HTTP/HTTPS 地址；OpenAI 常含 `/v1`。`models` 至少一个，`upstream` 是服务端模型 ID，`alias` 是桌面使用的唯一模型别名，不含空白且在所有供应商中唯一。`contextWindow`、自动识别开关与图片能力（`vision`）可按实际模型设置；推理强度另见下文的 reasoning 字段。

新增时省略 `id`，返回 `createdProviderIds`。编辑时传已有 `id`；`key:""` 保留原密钥。`providers.save` 编辑 API 兼容供应商，插件账号用插件接口。编辑使用中的连接会排队。

常见供应商（如 Codex、Kimi、GLM、MiniMax 等）使用 `providers.addCommon`，传 `preset`（从查询结果取得）、`key`、可选 `alias` 和 `region`。区域为 `cn` 或 `international`，取预设支持的值，并与 Key 所属站点（国内站或国际站）一致。此操作沿用 UI 的默认模型和协议选择。

切换调用会话的模型：

```json
{"operation":"models.select","arguments":{"provider":"供应商ID","model":"模型alias"}}
{"operation":"sessions.reasoning","arguments":{"value":"high"}}
```

`value` 为 `off` 或当前模型的 `reasoningLevels` 中的原始名称。空列表仅支持关闭。推理档位与思考参数格式采用离线优先解析：保存供应商或模型映射、打开模型弹窗或切换会话时，先根据内置预设与离线模型能力目录直接解析，**不会在后台自动发送探测请求，也不会阻塞正常聊天**。主动刷新供应商模型目录时仅请求 `/models` 元数据（如 OpenRouter 的 `reasoning.supported_efforts` / `supported_parameters`、Anthropic 的 `capabilities.effort` 或插件声明的 `reasoningLevels`）。未识别的自定义中转别名默认安全透传（不附带额外思考参数），可在模型弹窗点击提示或在齿轮对话框中一键套用快捷预设或手动配置。模型切换或打开会话时，失效的档位会调整到最近的可用档位。

`apply_patch` 默认关闭。用以下操作为某个模型开启批量文件补丁，传 `enabled:false` 关闭。设置从下次聊天请求生效。

```json
{"operation":"models.applyPatch","arguments":{"provider":"供应商ID","model":"模型alias","enabled":true}}
```


档位和思考参数格式各有独立的自动开关。模型字段为 `reasoningLevels`（从低到高的字符串数组）、`reasoningLevelsAuto`（布尔值）、`reasoningFormat`（字符串）、`reasoningFormatAuto`（布尔值）。保存过的旧版 `reasoningLevels` 自动视为手动设置，保持原来的数量、名称与顺序；齿轮编辑或一键套用快捷预设也会切换为手动。手动设置优先于离线识别与 `/models` 刷新，不会被覆盖。

格式支持 `openai`（顶层 `reasoning_effort`，off 省略）、`openai-none`（off 发送 `none`）、`chat-template`（`chat_template_kwargs.enable_thinking`，开启时另带嵌套 `reasoning_effort`）、`qwen`（顶层 `enable_thinking` 和开启时的 effort）、`deepseek`（`thinking.type: enabled/disabled` 和开启时的 effort）、`openrouter`（`reasoning.effort` / `reasoning.enabled: false`）、`gemini`（`extra_body.google.thinking_config`，off 发送 `thinking_budget: 0`）、`anthropic-adaptive`（`thinking.type: adaptive/disabled` + `output_config.effort`）和 `anthropic-budget`（`thinking.type: enabled/disabled` + `budget_tokens`）。独立开关格式为 `qwen-switch`、`reasoning-switch`、`deepseek-switch`、`template-thinking`，分别只发送 `enable_thinking`、`enable_reasoning`、`thinking.type`、`chat_template_kwargs.thinking`。原生 Anthropic 的力度映射到 `output_config.effort`，Responses 映射到 `reasoning.effort`（仅官方 `api.openai.com` 附带 `summary: "auto"`）。

离线格式解析优先匹配第一方供应商域名规则（如官方 OpenAI、Anthropic、DeepSeek、火山方舟、通义 DashScope、智谱/Z.ai、Google AI Studio、OpenRouter），其余多模型中转站按模型族与接口协议匹配。模型齿轮对话框提供 7 个一键快捷预设及**手动、可取消的「测试当前配置」**按钮（最多 1–2 次短请求，结果仅临时展示，不写入 `settings.json`）。`reasoningDetection` 与 `reasoningFormatDetection` 仅保存精简的状态、来源与档位/格式字段，不保存冗长的探测历史。详细说明见 `docs/reasoning-detection.md`。

正常对话流中如果对未识别的自动模型观察到思考内容，会零成本被动记录“已观察到思考输出”提示（不凭空猜测档位名称，在模型弹窗与齿轮中引导用户一键选用预设或手动配置）；上游若因档位枚举值不在允许范围内返回 400，当前轮报错并列出可用档位、从自动档位列表移除失效项（不会将 `reasoning_effort` 等参数加入 7 天兼容性黑名单，也不会自动重发或启动后台探测）。模型切换若排队，下一轮才使用新连接。

每个供应商的网络模式通过 `providers.network` 设置，参数 `id`、`mode`、`address`。模式 `system` 跟随系统，`direct` 不走代理，`custom` 使用指定的 HTTP/HTTPS 代理地址。非 custom 时 `address` 留空。网络模式是每个供应商的一项设置。

### 多模态模型选项：图片理解、图片、语音与视频生成

在 **设置 → 账号与供应商 → 多模态模型选项** 中，分别选择图片、语音、视频生成使用的现有供应商账号和模型。可以从模型目录选择，也可以手填上游原始模型 ID。生成沿用该账号的凭据、代理、CA 与错误处理。

在“图片生成 → 供应商”中可选火山方舟、阿里云百炼和自定义 OpenAI 兼容服务。平台入口显示平台名称和 Logo；生图模型在图片生成卡片中单独选择。两家预设只需填写北京地域 API Key，并提供官方申请链接，保存后启用默认模型。已有密钥不会回填到输入框，留空保存时保留。图片账号与聊天模型分开，移除当前图片账号后只清空图片生成选择，语音、视频和聊天配置保留。

火山方舟提供 Seedream 5.5、5.0 Pro、5.0 Flash、5.0 Lite、4.5 和 4.0。现代单图型号一次一张；Lite、4.5 和 4.0 使用原生组图参数，应用最多十张。4.5/4.0 仅 JPEG，其余支持 PNG/JPEG。尺寸档位随型号变化（例如 5.5 为 1K/1.5K/2K，Lite 为 2K/3K/4K）。百炼使用 DashScope 原生同步协议，提供 Qwen Image 3.0 Pro、3.0、2.1 Pro 和 2.1 Turbo，最多六张、PNG 输出。此处是已适配的目录，不代表平台全部模型或账号已开通权限。`size` 可填 `宽x高`，Qwen 请求会转换为原生尺寸格式；未填时由供应商决定。预设按型号校验数量、尺寸、比例和格式，不接受通用 `quality` 参数。模型目录参考[火山图片生成 API](https://ark.volcengine.com/region:cn-beijing/docs/image-generation-api)和[百炼 Qwen Image API](https://help.aliyun.com/zh/model-studio/qwen-image-generation-and-editing-api-reference)。

自定义服务可添加多个独立账号，填写供应商名称、Base URL、API Key 和模型 ID。Base URL 填到服务的 API 根路径（例如 `https://example.com/v1`），应用追加 `/images/generations`，使用 Bearer 认证和 OpenAI Images 请求体，支持 URL 或 `b64_json` 返回结果。添加后可在同一弹窗中编辑、换 Key 或移除；不会进入聊天模型列表。API Key、代理和下载逻辑继续由桌面后台管理。

同一个二级页中的图片理解设置见 [辅助视觉与 analyze_image](auxiliary-vision.md)。
`generation.get` 返回选择、账号模型和工具状态。用 `generation.configure` 的 `config` 参数为 `image`、`speech`、`video` 和 `transcription` 局部保存模型及开关。完整字段和启用流程见 [多模态和语音转写](generation-providers.md)。

图片默认生成 `1` 张，可选默认尺寸、质量和格式。语音音色使用供应商支持的 voice ID，插件可提供默认音色。通用语音生成默认格式为 `mp3`、速度为 `1`。具体参数由上游服务决定。

`image_gen` 生成图片时必填 `prompt`，可选 `size`、`count`、`format`、`output_filename` 和会话级 `seed`。参见[生图变化与延续](generation-providers.md#生图变化与延续)。`voice_gen` 合成语音时必填 `text`，可选 `voice`、`format`、`speed` 和 `output_filename`。还可单独传 `config` 查询和切换默认音色。[语音生成工具配置](generation-providers.md#用-voice_gen-查询和切换音色)

自动模式下直接生成，询问模式下发送提示词或文本前会请求确认。文件写入当前聊天工作目录，只接受安全文件名，始终创建新文件，重名时追加后缀。聊天展示图片缩略图或音频文件卡片，用户点击后打开或播放。Agent 收到文件路径和文本。如需查看图片可另行读取，受最近图片数量限制（默认 `3`）。

`video_gen` 必填 `prompt`，可选字符串 `seconds`（正整数秒）、`size`（如 `1280x720`）、`output_filename`（MP4 文件名）。时长与分辨率不传时沿用视频设置，设置留空则由供应商决定。每次发送前确认一次。配置视频账号和模型并启用开关后注册此工具。创建任务、轮询状态和下载都在同一次工具调用中完成，工具栏显示状态与百分比。停止会结束轮询、丢弃之后到达的结果，并尝试 `DELETE /videos/{id}`；无论删除是否成功，取消都会完成。文件保存为当前工作目录中的新 MP4，点击文件卡片后由系统程序打开，会话历史保留卡片。运行中的任务在应用重启后不会恢复。

OpenAI 兼容接入使用 `/images/generations`，接受 `b64_json` 或 URL 图片结果；`/audio/speech` 接受二进制音频结果。视频使用 [Videos 协议](https://developers.openai.com/api/reference/resources/videos/methods/create)：`POST /videos`，`GET /videos/{id}`，`GET /videos/{id}/content`。OpenAI 自身已关闭该 API，所选供应商需要提供此兼容协议。其他视频任务协议通过插件接入：声明 `generationCapabilities: ["video"]` 并实现 `generate_video(model, prompt, parameters, on_progress=None)`，通过回调上报 `{id,status,progress}` 并遵守请求取消状态，返回 MP4 媒体列表。

### 私有 CA 与证书校验失败

Python 模型请求使用系统证书信任链，并可按供应商追加可信的 PEM 根证书/中间证书。证书过期、域名不匹配或信任链校验失败时直接显示原因，不做网络重试。证书与域名校验始终开启。

在供应商齿轮 →「网络设置」填写 CA 文件路径，或调用：

```json
{"operation":"providers.certificate","arguments":{"id":"供应商ID","caFile":"C:/Users/example/.umeko/certs/company-ca.pem"}}
```

传 `caFile:""` 清除此供应商的额外 CA；修改代理模式会保留已配置的 CA。保存后下一次请求生效，只作用于这个供应商。通用配置可使用 `UMEKO_MODEL_CA_FILE`、`NODE_EXTRA_CA_CERTS`；环境变量变更后须完全重启应用。模型、npm 安装和客户端更新下载证书分别管理。

错误详情保留底层异常链和证书校验原因。代理 CONNECT 失败与证书错误分别排查；证书配置与代理模式互相独立；信任范围是系统证书链加上已配置的 CA，服务端返回的未知证书不会被自动信任，TLS 校验始终开启。

`models.mappings` 的 `models` 是完整映射数组，行格式包含 `provider`、`upstream`、`alias`、`contextWindow`、`contextWindowAuto`、`vision`、`visionAuto` 及上述 reasoning 配置。省略 reasoning 字段时保留原配置；这是替换操作，先读取所有供应商并保留其他映射。插件模型 ID 来自 `plugins.refreshModels` 的刷新结果。

`providers.remove` 删除一个供应商账号，参数 `id`。卸载整个插件见 [Provider 插件](provider-plugins.md)。
