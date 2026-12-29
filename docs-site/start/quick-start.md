# 五分钟上手 {#quick-start}

Umeko 把 Pi Coding Agent 放进原生桌面：围绕项目聊天，使用自己的模型服务，查看工具与子智能体的工作过程。

## 1. 安装应用 {#_1-install-the-app}

从[安装与更新](./install)选择平台和版本。完整安装包已携带运行时，不需要先安装 Python、Node.js 或全局 `pi`。

## 2. 添加供应商 {#_2-connect-a-model}

供应商提供模型服务，API Key 是访问这项服务的密钥。**下面两个例子选一个就好。**

- 还没有 Key，想从头申请，或已有 DeepSeek 官方 Key → [示例 A · DeepSeek 官方 API](#deepseek)。
- 服务商或同事给了你接口地址、Key 和模型 ID → [示例 B · 手动填写三项参数](#custom-api)。通过其他平台使用 DeepSeek 也选 B。

[![欢迎使用 Umeko，左侧添加常见供应商，右侧添加自定义供应商](/images/setup-welcome-zh.png)](/images/setup-welcome-zh.png)

::: details 已经点了「跳过」，在哪里添加？
点左下角 **设置 → 模型与供应商**。示例 A 点 **常见供应商** 旁的 **＋**。示例 B 点 **API 供应商 → 添加供应商**。设置页里的「自定义供应商」用于[导入 ZIP 插件](../guide/providers#custom-providers)。

[![模型与供应商设置页，常见供应商右侧有加号，API 供应商右侧有添加供应商按钮](/images/providers-zh.png)](/images/providers-zh.png)
:::

只把密钥粘贴到 **API Key** 一栏，别发到聊天里，也别把完整密钥截进图里。测试消息也可能产生费用。

### A · DeepSeek 官方 API {#deepseek}

在欢迎页点 **添加常见供应商**，或在 **设置 → 模型与供应商** 点 **常见供应商** 旁的 **＋**。选择带蓝色鲸鱼图标的 **DeepSeek**，Umeko 会自动填好接口地址和模型列表。

::: details 在列表里找 DeepSeek
[![常见供应商列表中的 DeepSeek，位于 Kimi Code 下方](/images/setup-presets-zh.png)](/images/setup-presets-zh.png)
:::

1. 点 **申请 API Key**，登录 [DeepSeek 开放平台](https://platform.deepseek.com/api_keys)。已有完整密钥可以直接跳到第 3 步。
2. 在 **API keys** 页面创建密钥，名称可填 `Umeko`。复制新生成的完整密钥。API [按用量计费](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)，请确认开放平台账号有可用余额。
3. 回到 Umeko，把密钥粘贴到 **API Key**。看到一排圆点就表示已经填入。**账号别名** 可以留空，保留默认的自动同步勾选。
4. 点右下角 **添加并使用**，然后直接[发一条消息验证](#test-provider)。

[![DeepSeek 表单，申请 API Key 链接在上方，账号别名留空，右下角为添加并使用](/images/setup-deepseek-zh.png)](/images/setup-deepseek-zh.png)

### B · URL、Key 和模型 ID {#custom-api}

在欢迎页点 **添加自定义供应商**，或打开 **设置 → 模型与供应商 → API 供应商 → 添加供应商**。如果手里已有三项参数，直接[对照字段填写](#api-fields)。

这里用阿里云百炼的 **通义千问** 举例。参照[百炼官方指南](https://help.aliyun.com/zh/model-studio/get-api-key)，在 **华北 2（北京）** 地域创建 API Key，创建后立即复制完整密钥。

**第一步，填写连接信息。** 供应商名称填「阿里云百炼」，API 协议选 **OpenAI 兼容**。这是百炼支持的接口格式，用百炼自己的 Key 就能连接。

先把刚复制的密钥粘贴到 **API Key**。再点下面地址右侧的复制按钮，把地址粘贴到 **Base URL**。

<div class="provider-url">

```text
https://dashscope.aliyuncs.com/compatible-mode/v1
```

</div>

**第二步，指定模型。** 在下方第一行 **模型 ID** 中填 `qwen-plus`，**别名** 留空。对照下图检查一遍，点 **保存供应商**。

[![百炼配置示例，协议为 OpenAI 兼容，Base URL 以 compatible-mode/v1 结尾，模型 ID 为 qwen-plus](/images/setup-api-zh.png)](/images/setup-api-zh.png)

#### 自己的三项参数填在哪里？ {#api-fields}

供应商名称自己取，协议按服务商说明选择。把示例中的三项一起换成自己的值。

- `OPENAI_BASE_URL` → **Base URL**。保留服务要求的路径，例如 `/v1`。如果地址以 `/chat/completions` 结尾，去掉这一段。
- `OPENAI_API_KEY` → **API Key**。只粘贴密钥，去掉前面的 `Bearer` 和空格。
- `OPENAI_MODEL` → **模型 ID**。照抄服务商给的名称，保留大小写、斜杠和版本号。

如果拿到的是 `OPENAI_MODEL=qwen-plus`，只复制等号右边的 `qwen-plus`。使用其他地域的百炼 Key 时，记得同时换成[对应地域的地址](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope/)。

别名可以留空，填好后点 **保存供应商**。

### 发一条消息验证 {#test-provider}

1. 如果出现「打开你的第一个项目」，可以先点 **下一步 → 开始聊天**。稍后再选项目也可以。
2. 看输入框底部的模型名。示例 A 选 **DeepSeek / deepseek-flash**，示例 B 选 **阿里云百炼 / qwen-plus**。如果用自己的服务，点击名称切换到你刚添加的模型。
3. 先不加附件，输入 `请只回复「连接成功」`，点击右下角的发送箭头。收到文字回复，就说明模型能正常对话。

[![发送测试消息前，输入框底部显示阿里云百炼和 qwen-plus，右下角是发送箭头](/images/setup-test-zh.png)](/images/setup-test-zh.png)

::: details 保存了，但发消息报错怎么办？
- **401 或 403**　重新复制完整密钥，核对发放密钥的平台、地域和模型访问权限。
- **DeepSeek 402**　检查[开放平台的 API 余额](https://api-docs.deepseek.com/zh-cn/quick_start/error_codes/)。
- **404 或提示找不到模型**　检查地址末尾有没有重复的 `/v1` 或 `/chat/completions`，再核对模型 ID。

还有问题？按[模型连接失败](../troubleshooting#model-connection-failures)里的提示排查。
:::

## 3. 打开项目 {#_3-open-a-project}

第一次让 Agent 操作文件前，可在 **设置 → 权限与工具 → 工具执行权限** 选择「每次询问」。默认「全自动」会自动执行常规操作。「每次询问」会在运行命令、编辑或写文件前询问，读取与搜索仍直接执行。

处理表格、文档或学习资料时，也可以直接进入[协同办公](../guide/cowork)，选好场景后从一份示例文件开始。下面以普通项目聊天为例。

通过左栏添加项目，或把项目文件夹拖入左栏。打开一个聊天，确认工作目录和模型，再告诉 Umeko 想完成什么。

可以从这样一个小任务开始：

> 先阅读这个项目，告诉我怎么运行、主要目录的用途，以及你发现的三个值得改进的地方。先不要修改文件。

[![纯白主题下的项目与聊天界面](/images/chat-zh.png)](/images/chat-zh.png)

*左栏选择项目与会话，底部选择模型并输入任务。点击截图可查看大图。*

::: tip 截图说明
教程截图来自当前 `main` 的 Umeko Desktop 界面，使用演示数据和纯白主题。英文页面配有单独拍摄的英文界面截图。
:::

## 4. 看过程，补充要求 {#_4-follow-along-and-steer}

看完目录说明后，再试一次有明确交付物的任务。

> 在当前目录新建 `project-tour.md`，写入刚才确认过的启动步骤和依据。已有同名文件就停下来。完成后用 `submit_to_chatbox` 展示文件。

点击卡片核对渲染结果和源码，再到项目目录确认文件。

- 思考与工具记录可展开查看。思考区显示模型返回的思考内容，模型没有返回时就不显示。
- 运行中 **Enter** 默认排队，**Ctrl+S** 立即发送并停止当前输出。可[更改发送时机](../guide/conversations#queue-and-steer)。
- 做出报告、图片或代码后，可以说「通过 submit 给我展示」，在聊天或右侧查看产物。

## 接下来 {#next-steps}

[学会管理聊天](../guide/conversations) · [试试子智能体](../guide/subagents) · [可以这样问我](../guide/tips)
