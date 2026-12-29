# 协同办公与 Coworker 搭建

用户希望制作、修改 Coworker 或它的侧栏时，用 `umeko_desktop` 的 `cowork.*` 操作。通过 `{"operation":"help","arguments":{"topic":"cowork"}}` 随时查阅本页。仅在用户要求搭建时修改配置。把示例需求写成模板，等用户在卡片上点执行才做实际任务。

## 数据分析

内置「数据分析」沿用主会话的工具、Skills 和审批设置，另加载角色所选的 Office 等 Skills。在支持本地数据库的 Windows x64 桌面上，进入实例会自动展开数据库侧栏。打开「启用Rubik引擎」时，首次发送任务会通过本地能力管理器补齐缺少的数据引擎和中文向量模型。关闭后，表格按普通附件处理，无需安装组件。安装完成后自动继续原任务，无需另装数据库或重复发送。下载暂停或失败时，原消息和附件会退回输入框，可在侧栏继续下载或离线安装。

在当前对话关闭数据库后，尊重用户选择，使用普通文件工具。数据库的资料范围、索引、查询和历史见 `database` 帮助主题。

## 角色和实例

- 普通主会话可以创建、查询和修改自定义角色。内置角色只读。用 `cowork.list` 取类型 ID，`cowork.get` 取当前配置。这里的 `id` 是类型 ID，和实例、会话 ID 分开。
- 开启「搭建模式」会打开该自建角色专用的 Pi 会话。用户在聊天里描述修改，搭建智能体沿用编程模式的工具、扩展与审批机制，可制作 MCP 服务和 Skill、调整运行工具、设置子智能体和设计动作。它只能搭建当前类型。相同类型的实例共用一个搭建会话和独立的搭建工作目录。
- 关闭开关会回到原来的使用会话。使用智能体按角色清单运行。两边各有独立的聊天记录、草稿和任务，切换时后台任务继续执行。需要交给使用智能体的信息请写入角色配置、动作或 Skill。
- 每次修改对同一类型的所有实例生效，资料、产物和会话仍归各实例所有。新类型出现在工作台，点「使用」创建实例后才会出现在左侧。删除自建类型需由用户在工作台点击垃圾桶确认。

## 创建和调整

以下各行分别调用一次。先读后改，将示例中的 TYPE 换成实际返回的 id。以工具返回的 ok 和 error 判断是否已保存。

```jsonl
{"operation":"cowork.list"}
{"operation":"cowork.create","arguments":{"config":{"name":"周报助手","description":"把团队进度整理成周报","prompt":"核对本周数据，标注来源和未确认项。"}}}
{"operation":"cowork.get","arguments":{"id":"TYPE"}}
{"operation":"cowork.update","arguments":{"id":"TYPE","config":{"widget":{"actionsTitle":"制作","sourcesTitle":"项目资料","artifactsTitle":"周报归档"}}}}
{"operation":"cowork.actions.upsert","arguments":{"id":"TYPE","config":{"id":"weekly","label":"制作周报","icon":"report","description":"根据勾选的资料生成周报","prompt":"根据所选资料和表单中的周期、读者及风险偏好撰写周报，列明下一步。","output":"md","fields":[{"id":"week","type":"text","label":"统计周期","placeholder":"例如本周","required":true},{"id":"audience","type":"select","label":"读者","options":["项目组","负责人"]},{"id":"risks","type":"boolean","label":"列出风险","default":true},{"id":"notes","type":"textarea","label":"补充要求"}]}}}
```

- 创建只需 name，默认提供「获取数据源」和「生成报告」。更新时只传需要改的字段。可设置 context、tools、skills、subagents，先查询现有配置，只有用户要求才替换权限列表。处理文件的动作通常需要 read、write。运行清单不影响搭建模式的工具。
- `widget` 支持 actionsTitle、sourcesTitle、artifactsTitle 和有序 actions。标题最长 16 字。修改单个动作优先用 upsert。传入 actions 会整体替换列表，可用于重排。只有明确要求删除动作时才用 `{"operation":"cowork.actions.remove","arguments":{"id":"TYPE","actionId":"weekly"}}`。
- 最多 16 个动作，每个动作需要 id、label 和 prompt。label 最长 32 字，prompt 最长 4000 字。可选 description、icon、output、fields。icon 可用 report、research、map、word、excel、html、slides、quiz、translate、video。
- fields 整体替换，最多 10 项。每项有 id、label、type，可选 placeholder、default、required。类型支持 text、textarea、select、boolean。select 需要 options 字符串列表，boolean 的 default 是布尔值。动作和字段 ID 用英文字母开头，限字母、数字、下划线和短横线，最长 40 字，同级唯一。
- 执行时自动附上表单值、已勾选资料路径和输出路径。直接在 prompt 中说明如何使用字段。output 用 reference 生成 Markdown 资料，用 chat 仅回复，或用 md（默认）、txt、csv、json、html、docx、xlsx、pptx、pdf 写入产物。根据可用工具和技能选择格式。不要在配置中放密钥、脚本或 QML。

## 为运行智能体配工具、MCP 和 Skill

先查 `cowork.get` 和 `cowork.tools.list`。搭建过程中可以用编程工具编写、测试服务器与脚本。要给运行智能体添加工具，用 addTools 或 removeTools 增量修改，保留无关选择。不要照抄搭建会话的全部工具。脚本应放在稳定目录，跨实例共用的服务用绝对路径。

```jsonl
{"operation":"cowork.tools.list","arguments":{"id":"TYPE"}}
{"operation":"cowork.update","arguments":{"id":"TYPE","config":{"addTools":["read","write"],"removeTools":["bash"]}}}
{"operation":"cowork.mcp.add","arguments":{"id":"TYPE","config":{"mcpServers":{"reports":{"command":"node","args":["/absolute/path/reports.mjs"]}}}}}
{"operation":"jobs.get","arguments":{"id":"JOB"}}
{"operation":"cowork.update","arguments":{"id":"TYPE","config":{"addTools":["DISCOVERED_MCP_TOOL_ID"]}}}
```

使用 `cowork.mcp.add` 在该角色内注册或更新指定服务，`cowork.mcp.list` 重新连接并探测。注册会启动服务器，只用用户授权的配置。收到 accepted 后用返回的 jobId 替换 JOB，等待 done，核对 result.value.servers 的 state 为 connected，从 tools 里取真实 name，再用 addTools 启用。不要猜工具名。保持全局和项目 MCP 配置不变。

```jsonl
{"operation":"cowork.skills.list","arguments":{"id":"TYPE"}}
{"operation":"cowork.skills.save","arguments":{"id":"TYPE","config":{"name":"project-review","description":"核对周报的来源与结论","content":"逐条核实进度和日期，缺少来源的结论标为待确认。"}}}
{"operation":"cowork.update","arguments":{"id":"TYPE","config":{"addSkills":["bundled:skill-creator"],"removeSkills":["SKILL_ID"]}}}
```

`cowork.skills.list` 也通过 jobs.get 返回 result.value.rows。用其中的 id 调整启用项。save 创建纯 Markdown Skill 并启用，返回 SKILL.md 路径。修改时先读原文，保留需要的内容，传同名、完整 description、正文 content 和 replace=true。禁止覆盖内置或其他角色的文件，需要定制就另存副本并在该角色切换启用项。带脚本和资源的完整包可在本角色搭建会话用 `{"operation":"cowork.skills.import","arguments":{"source":"本机目录或压缩包"}}` 导入。完成后用 cowork.get 核对设置，提示用户关闭搭建模式后试运行。
