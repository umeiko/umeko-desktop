---
name: morning-briefing
description: 聚合 AI 前沿、Umeko 近期更新与用户自定义信息源，按用户选择编写图文早报或视频早报播报稿，支持联动深度研究技能。
---

# Umeko DAILY（每日早报）

将多源科技资讯、`umeiko/umeko-desktop` 近期真正影响使用的新功能、以及可选的专题深度研究，编辑为一份**与 Umeko Desktop 原生视觉对齐、宽屏三栏大报排版、图文并茂且在单文件 HTML 内即可从头读到尾（无需逐条跳转外链）**的高品质早报 **`Umeko DAILY`**。

脚本路径相对于本 Skill 目录：
- `scripts/fetch_briefing.py`：管理 `sources.json` 并并发抓取多源数据。
- `scripts/render_html.py`：将编排好的 `edition.json` 渲染为 100% 离线单文件经典报刊 HTML。

## 视频早报

从「视频早报」按钮启动时，沿用本技能的信息源和核实流程。按制作要求中指定的语言（中文、英文或日文）与篇幅写入 JSON 播报脚本，标题简短，字幕每段一句，优先使用来源中的相关配图。Umeko 会用所选音色配音，按音频时长同步字幕，并通过本地能力管理中的 HyperFrames 渲染 MP4。无需自行安装或运行渲染器。下文的报刊排版、双语规则和 HTML 交付流程仅适用于图文早报。

## 铁律（必须严格遵守）

1. **严格跟随用户语言（中英文双语自适应），绝不照搬未翻译的异语原稿**：
   - 自动遵循当前会话/界面语言（中文用户用 `"lang": "zh"`，英文用户用 `"lang": "en"`；`render_html.py` 会按 `lang` 自动切换全套报头、栏目、按钮与阅读器文案）。
   - 所有标题、导语、正文段落、要点与编者点评都必须用**用户当前语言**自然撰写（保留必要的模型/项目专有名词如 `Claude`、`MCP`、`GitHub`）。
   - **禁止**把 `fetch_briefing.py` 输出的原始 `raw_feed.json` 直接丢给 `render_html.py` 敷衍交差！
2. **站内即可读完全文，外链只是溯源脚注**：
   - 读者点开任意一条「今日速览」或新闻标题时，必须在当前早报页内打开沉浸式全文阅读视图，读完完整的背景、细节与影响判断（每条重要报道至少写 2–4 段充实正文 `body` + 2–3 条 `key_points` + 1 段 `why_it_matters`）。
   - 对重点入选报道，优先调用 `web_fetch` 读取原文核心内容后再写成中文精编稿，绝不只给一句干巴巴的标题逼用户跳转外链。
3. **Umeko 更新要极度克制，只讲近期真正的新功能**：
   - `umeko_spotlight` 只保留最新 **1 个正式版本 + 近 7 天真正影响用户体验的 2–3 项新功能**（用人话说明“能干什么”），**禁止**把十几个历史 Release Tag 堆成流水账。
4. **今日速览必须可点击直达全文**：
   - `tldr` 中每条对象使用 `{"text": "...", "story_id": "..."}` 绑定到具体稿件 `id`，确保点每一条速览都能直接打开对应全文。
5. **严禁编造事实与链接**：
   - 每条报道和引文必须来自真实抓取或 `web_search` / `web_fetch` 结果；失败或超时的源如实记录在 `source_status`。

## 工作流程

### 1. 初始化或定制信息源（`sources.json`）

在当前 Coworker 实例工作目录下维护 `sources.json`：

```bash
python3 "<skill_dir>/scripts/fetch_briefing.py" --config sources.json init
python3 "<skill_dir>/scripts/fetch_briefing.py" --config sources.json list-sources
```

用户随时可以定制来源与关键词（支持**一句话智能源**作为默认，也支持精确 RSS / GitHub / 网页源）：
- **添加一句话智能源（默认推荐，无需找 RSS 地址）**：`add-source --id my-topic --name "B 站 AI 实测" --kind prompt --prompt "跟踪最近 48 小时 B 站与知乎上关于本地 AI Agent 的热门实测与讨论"`
- 开关预设源：`toggle --enable zh-36kr,zh-sspai,zh-60s --disable ai-simonw`
- 添加精确 RSS / GitHub 仓库 / 网页：`add-source --id my-feed --name "我的订阅" --kind rss --url "https://..." --category custom` 或 `--kind github_repo --repo owner/repo`
- 移除源：`remove-source --id my-feed`
- 设置关键词权重与屏蔽词：`set-keywords --boost "agent,MCP,推理" --exclude "招聘,广告" --goal "关注本地 AI Agent 生态"`

### 2. 并行子智能体编排抓取与深度核实（大幅提速）

使用 **双波次并行编排**（每波最多同时派出 **2–3 个 `researcher` 子智能体**，严禁串行逐条慢抓）：
1. **Wave 1（并发启动）**：
   - 主智能体用 `bash` 跑 `fetch_briefing.py --config sources.json fetch --hours 48 --limit 10 --out raw_feed.json`（几秒抓完所有结构化 RSS / GitHub / HN / arXiv / Umeko 源）；
   - **同时**通过 `subagent` 派出 1–2 个 `researcher` 子智能体，专门按 `prompt_sources`（所有已启用的一句话智能源）用 `web_search` + `web_fetch` 并行搜集近 48 小时的真实高热动态（要求返回准确标题、原始 URL、时间、核心事实与关键数字）。
2. **Wave 2（按需并行深读）**：
   - 主智能体读取 `raw_feed.json` 并用 `get_subagent_result` 汇总 Wave 1 结果，选出 **1 条头版头条 + 12–16 条核心报道（按 4 个清晰专版归类，如「模型与研究」「Agent 与评测」「工具链与治理」「开源与工程」）+ 2–3 条 Umeko 近期新功能**；
   - 对需要深挖正文的重点条目，按专版拆分给 **2 个并行 `researcher` 子智能体** 同步做 `web_fetch` 事实提取，再用 `get_subagent_result` 回收后统一写成口吻一致的精编稿；
   - 每篇报道尽量配齐真实封面图（`enrich-images`）或 `metrics` 关键指标卡 / `chart` 对比条形图，保证真正图文并茂；
   - 遇到网络异常时按 Cowork 网络指引使用 `web_tools_config` 排查。

### 3. 目标驱动深度研究（可选）

当用户提出明确研究目标（例如“结合我做桌面 Agent 的目标，深挖本周趋势”）：
- 联动本角色已启用的 `study-buddy-research` 技能和 `researcher` 子智能体，遵循 `evidence-citations` 收集多源证据；
- 将研究结果写入 `edition.json` 的 `deep_research` 字段（`title`、`subtitle`、`thesis`、`findings`、`comparisons`、`open_questions`、`citations`），在报纸特刊版面精排呈现。

### 4. 编撰图文并茂的 `edition.json` 并渲染 `Umeko DAILY`

编写与用户语言一致的 `edition.json`（务必设置 `"lang": "zh"` 或 `"lang": "en"`；报头品牌统一为 **`Umeko DAILY`**）：
```json
{
  "lang": "zh",
  "title": "Umeko DAILY",
  "subtitle": "AI 前沿 · 开源工程 · 每日精选简报",
  "yanami_note": "早安！今天的头条我都帮你筛好啦，边吃早饭边看刚刚好～",
  "date": "2026-12-19",
  "issue_no": "第 353 期",
  "goal": "AI 前沿动态与 Umeko 近期新功能",
  "tldr": [
    {"text": "一句话核心导读（点击直达全文）", "story_id": "lead-1"}
  ],
  "umeko_spotlight": {
    "version": "v0.9.8",
    "summary": "本周一句话总览",
    "items": [
      {
        "id": "umeko-1",
        "title": "新功能标题",
        "summary": "简短说明能解决什么问题",
        "body": ["详细说明段落 1", "详细说明段落 2"],
        "url": "https://github.com/umeiko/umeko-desktop/..."
      }
    ]
  },
  "lead_story": {
    "id": "lead-1",
    "category": "ai",
    "source_name": "GitHub Trending",
    "published_at": "2026-12-19T08:00:00Z",
    "title": "头版中文大标题",
    "deck": "一两句高信息密度导语",
    "image": "./briefing_media/lead-1.webp",
    "image_caption": "配图说明",
    "metrics": [{"value": "32.7k", "label": "GitHub Stars", "sub": "48h 飙升"}],
    "chart": {
      "title": "相关项目热度对比",
      "unit": "Stars",
      "bars": [{"label": "Freefall", "value": 32689, "display": "32.7k", "highlight": true}]
    },
    "body": ["正文第一段...", "正文第二段...", "正文第三段..."],
    "key_points": ["要点 1", "要点 2", "要点 3"],
    "why_it_matters": "八奈见点评：对开发者/普通用户的实际意义",
    "url": "https://..."
  },
  "sections": [
    {
      "id": "ai",
      "name": "AI 前沿动态",
      "items": [
        {
          "id": "ai-1",
          "title": "中文标题",
          "summary": "2-3 句可直接读懂的中文摘要",
          "image": "./briefing_media/ai-1.webp",
          "metrics": [{"value": "150 tok/s", "label": "推理速度"}],
          "body": ["完整中文报道段落 1", "完整中文报道段落 2"],
          "key_points": ["核心要点 1", "核心要点 2"],
          "why_it_matters": "八奈见点评",
          "source_name": "来源名",
          "published_at": "2026-12-19T06:00:00Z",
          "url": "https://..."
        }
      ]
    }
  ],
  "deep_research": null,
  "source_status": []
}
```

**图文并茂配图与渲染两步法**：
1. 先用 `enrich-images` 自动抓取每篇报道原始链接的 `og:image` / GitHub 社交预览图并压缩存本地（随后 `render_html.py` 会自动 base64 内联，100% 离线可读）；对没有原图或偏数据类的报道，务必在 `edition.json` 中补上 `metrics`（关键数字卡）或 `chart`（柱状对比图）：
```bash
python3 "<skill_dir>/scripts/fetch_briefing.py" enrich-images --input edition.json --output edition.json --assets-dir ./briefing_media
python3 "<skill_dir>/scripts/render_html.py" --input edition.json --output "<output_dir>/Umeko-DAILY-YYYY-MM-DD.html" --lang zh
```
2. 通过 `submit_to_chatbox` 交付单文件 HTML，并在聊天中给出 3–5 句简明摘要，提示用户可直接打开 `Umeko DAILY` 沉浸阅读（支持点击「今日速览」直达、键盘 `←`/`→` 翻篇、八奈见蓝 / 素纸 / 暗夜三套 Umeko 主题切换与一键复制 Markdown），也可随时要求增删信息源或设置 `scheduled_task` 每日定时出刊。

### 5. 定时自动出刊（`scheduled_task`）

当用户要求“每天早上 8 点自动生成晨报 / 工作日定时出刊 / 管理定时晨报”时，直接调用本会话已注册的 `scheduled_task` 工具（无需让用户手动操作）：
1. **创建定时任务**：调用 `scheduled_task`（`action: "create"`）：
   - `name`：简洁清晰的中文或英文名，如 `"每日综合晨报"` / `"工作日极速早报"`。
   - `schedule`：省略 `zone` 以自动跟随本机时区：
     - 每天早 8 点：`{"frequency": "daily", "local_time": "08:00"}`
     - 工作日早 8 点半：`{"frequency": "weekly", "weekdays": ["mon", "tue", "wed", "thu", "fri"], "local_time": "08:30"}`
     - 每周一早 9 点：`{"frequency": "weekly", "weekdays": ["mon"], "local_time": "09:00"}`
   - `message`：写一段自包含的唤醒指令（说明按 `morning-briefing` Skill 读取当前工作目录 `sources.json`、抓取近 48h 动态、配图并渲染最新一期 `Umeko DAILY` 单文件 HTML 后通过 `submit_to_chatbox` 交付）。
2. **确认反馈**：根据返回结果中的 `next_label` 向用户确认下次执行时间，并提示可点击右上角「定时任务」按钮随时查看、启停或删除。
3. **查看与管理**：使用 `scheduled_task` 的 `list` / `enable` / `disable` / `delete` / `history` 响应用户的查询或修改需求；定时唤醒触发时直接按 `message` 执行出刊并交付。
