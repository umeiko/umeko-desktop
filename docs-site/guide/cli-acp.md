# CLI 与 ACP {#cli-acp}

用 CLI 在终端里工作，或用 ACP 从编辑器连接 Umeko。桌面、终端和编辑器在同一系统账号和用户数据目录下共用普通 Pi 会话、供应商和模型映射。需要时，启动器会在后台启动桌面宿主。

## CLI（实验版） {#cli}

### 一键加入 PATH {#add-cli-to-path}

1. 安装带 CLI 的 Umeko 桌面包。Windows 可安装 MSI 或完整解压 ZIP，macOS 可把 `Umeko.app` 拖入「应用程序」。
2. 打开 **设置 → 本地能力与环境**，在 **命令行与 ACP** 卡片点击 **配置 CLI 到 PATH**。
3. 关闭并重新打开终端，用下表中的命令检查 CLI。之后进入项目目录，即可从终端启动聊天或打开桌面。

[![Windows 源码版的命令行与 ACP 设置](/images/cli-path-zh.png)](/images/cli-path-zh.png)

截图中的 Windows 源码版没有打包启动器，因此按钮为灰色。使用源码时先在仓库运行 `.\setup.ps1`，再用虚拟环境启动 CLI。macOS 和 Linux 源码版可在 `bash setup.sh` 后使用仓库里的 `./umeko`。下表适用于打包版。

```powershell
& .\.venv\Scripts\python.exe .\main.py --umeko-cli --help
```

| 平台 | 安装包内的启动器 | 检查 | 开始聊天 | 打开桌面 |
| --- | --- | --- | --- | --- |
| Windows | 与 `Umeko.exe` 同目录的 `Umeko-cli.exe` | `Umeko-cli.exe --help` | `Umeko-cli.exe` | `Umeko-cli.exe desktop` |
| macOS | `Umeko.app/Contents/Resources/umeko` | `umeko --help` | `umeko` | `umeko desktop` |
| Linux | 与 `Umeko` 同目录的 `umeko` | `umeko --help` | `umeko` | `umeko desktop` |

Windows 会更新当前用户的 PATH，macOS 和 Linux 会更新当前 Shell 的用户配置。移动安装包后，从新位置打开应用并再次点击 **配置 CLI 到 PATH**。

### 常用命令 {#cli-commands}

下列示例使用 `umeko`。Windows 请换成 `Umeko-cli.exe`。

| 命令 | 用途 |
| --- | --- |
| `umeko` 或 `umeko chat` | 在当前目录启动交互式聊天，可用 `--cwd` 指定工作目录 |
| `umeko desktop` | 打开同一配置的桌面窗口 |
| `umeko session list` | 列出可继续的 Pi 会话及其工作目录 |
| `umeko chat --resume <会话 ID>` | 继续会话，使用它保存的工作目录 |
| `umeko chat --model <别名> --effort <档位>` | 为会话选择模型与思考强度 |

聊天中输入 `/` 打开命令菜单。`/models` 可搜索和切换模型、选择思考强度、添加供应商。`/compact [说明]` 请求压缩上下文，当前会话忙时进入队列。Agent 工作时，**Enter** 排队发送，**Ctrl+S** 优先介入当前回合。按 **Ctrl+B** 查看只读的子智能体状态，按 **Ctrl+O** 展开思考和工具详情。

### 从终端管理供应商 {#cli-providers}

- `umeko provider list` 查看已配置的账号。
- `umeko provider save <config.json>` 保存 OpenAI 兼容或 Anthropic API 供应商。配置文件中的 `keyEnv` 填环境变量名，CLI 从进程环境读取密钥。
- `umeko provider install <plugin.zip>` 导入 ZIP 并返回账号 ID，`umeko provider config <id> <config.json>` 更新插件配置。插件登录在桌面端完成。

另见[手动配置 PATH、源码启动与 JSON 示例](https://github.com/umeiko/umeko-desktop/blob/main/runtime/umeko-docs/cli-acp.md)。

## ACP 接入（实验版） {#acp}

在支持 Agent Client Protocol 的编辑器中添加自定义 Agent。选择本地子进程（stdio），填写 Umeko CLI 的绝对路径，并传入 `acp` 参数。以下是 macOS 安装包的命令与参数示例，按编辑器的格式填写。

```json
{
  "command": "/Applications/Umeko.app/Contents/Resources/umeko",
  "args": ["acp"]
}
```

Windows 使用安装目录中的 `Umeko-cli.exe`。Linux 使用安装目录中的小写 `umeko`。编辑器与桌面默认使用同一个用户数据目录。如果你设置了 `UMEKO_DATA_DIR`，请让两边使用相同的值。

Umeko 实现 ACP v1 的 stdio 接入，支持创建、列出和恢复会话，流式返回文本、思考和工具状态，也支持取消当前回合、设置模型与思考强度以及处理审批。当前接收文本提示。请求使用绝对 `cwd`，恢复时须匹配原工作目录，`mcpServers` 填 `[]`。参见 [ACP v1 协议](https://agentclientprotocol.com/protocol/v1/overview)。

如果编辑器启动失败，先用相同的可执行文件运行 `--help`，确认其中列出 `acp`。编辑器显示空会话列表时，检查它和桌面运行在同一系统账号和用户数据目录下。
