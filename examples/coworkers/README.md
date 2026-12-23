# 分享 Coworker

在 Cowork 工作台找到自定义角色，点击卡片右上角的导出图标。展开「查看文件内容」检查指令、表单默认值、Skill 正文和服务地址，确认没有私人信息，再保存为 `*.coworker.json`。

接收者可以在工作台点击「安装」，拖入文件或粘贴 Git 地址。预览中可以核对来源、操作、能力和需另行配置的依赖。确认安装后，新角色会出现在「可用 Coworker」里，可以创建实例、继续搭建或再次导出。同名角色保留，副本名称自动加序号。

## 试一试

- [周报助手](weekly.coworker.json) 带有整理周报的表单和一份校对 Skill，可以直接从本地文件安装。
- [串口助手](serial/serial.coworker.json) 演示了如何一起分享自定义 Widget、Skill 和可选的 `uvx` MCP。只授权了查看串口列表的工具。跳过 MCP 时仍可手动提供设备资料。

## 用 Git 分发

将导出的文件放进自己的小型 Git 仓库。每个角色独占一个目录，目录内只放一份 `coworker.json` 或 `*.coworker.json`。其它文件不会随角色安装。支持 HTTPS、SSH、GitHub 和 GitLab 子目录链接。推荐用标签固定一个已审核的版本。

```text
https://github.com/your-name/my-coworker.git
https://github.com/your-name/coworkers.git#v1:weekly
git@github.com:your-name/coworkers.git#main:serial
```

安装页会显示获取到的提交号。确认时直接安装已经预览的内容，后续远端更新不会改写本地副本。Git 仓库受 Umeko 的 128 MiB 和 2048 个文件限制。

## v1 文件约定

文件为 UTF-8 JSON，最大 2 MiB。顶层 `format` 固定为 `umeko.coworker`，`version` 为数字 `1`。最小示例如下。

```json
{
  "format": "umeko.coworker",
  "version": 1,
  "role": {
    "name": "摘要助手",
    "prompt": "提取材料中的关键结论，保留出处。",
    "context": "files",
    "tools": ["read", "write"]
  }
}
```

- `role.widget` 保存搭建模式的三个分区标题、动作顺序、图标、提示词、输出格式和表单字段。安装时由 Umeko 渲染，禁止嵌入 QML 或脚本。参考资料、产物、会话、草稿和填写记录留在原实例。
- `role.subagents` 保存子智能体的职责及各自可用的工具、Skill。模型账号和本机形象不随包导出。
- `role.skills` 可引用内置 Skill，或通过 `inline:名称` 引用 `documents` 中同名的完整 Markdown 正文。每份不超过 64 KiB，最多 32 份。导出支持当前角色及用户库中已选的独立 `SKILL.md`。安装时校验文件头并保存到新角色目录。
- `mcpServers` 提供当前角色专属的服务配置，主角色和子智能体各自用 `mcpTools` 声明勾选的工具。建议用界面导出以保留工具的规范名称。支持常见的 `uvx 包名`、`uvx --from 包名 命令`、`npx -y 包名` 和无凭据、无查询串的 HTTPS 根地址、`/mcp`、`/v1/mcp` 等标准端点。
- MCP 默认不勾选。预览和安装不会运行 MCP。启用后，在使用角色或刷新工具时可能连接网络或下载并执行外部程序。请检查来源和命令，在本机准备好所需的启动器。配置中只保留 env 或 headers 的字段名，值清空，可保留 `Bearer ` 前缀。启用时填写本机环境变量名，服务将获得对应的值。请勿输入密钥本身。
- `requirements` 标出未打包的依赖，如全局 MCP、本地脚本服务、多文件 Skill 和自定义插件。在新角色的设置中另行配置并勾选。分享前请自行检查写入自由文本的敏感信息。
