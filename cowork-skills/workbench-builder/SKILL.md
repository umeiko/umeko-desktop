---
name: workbench-builder
description: Build a native Umeko workbench or configure a Cowork assistant from a user's workflow. Use for all workbench design, creation and revision requests.
---

# Build in Umeko

Clarify the intended outcome, inputs, frequent actions and output format. When the user has already supplied them, proceed. Build a reusable starting point, using the user's language. Never claim an action succeeded until its tool confirms it.

## Workbench SDK v1

Use umeko_desktop with operation workbenches.list and arguments {} to check existing cards, native pages and available Widgets. Edit the project subdirectory matching the workbench ID. Keep source editable. Read existing files first. Do not replace another workbench without consent. Choose a lowercase ASCII slug starting with a letter and up to 48 characters using letters, digits and hyphens.

### Start with a home card

For common tasks or a personalized launcher, write just <id>/workbench.json. Umeko renders the home card, expanded page and composer. Each button starts a new normal chat in its own directory, with the corresponding action text. The optional role introduces free-form chats. Keep titles short, write concise first messages in the user's language and ask for missing inputs.

~~~json
{
  "apiVersion": 1, "mode": "card", "id": "notes", "name": "阅读笔记",
  "description": "读文章，提炼核心观点",
  "role": "你是我的阅读搭档。",
  "actions": {"summarize": "带我提炼一篇文章的观点，先问我要读什么。"},
  "card": {"style": "office", "tasks": [
    {"action": "summarize", "name": "提炼观点", "icon": "spark", "description": "从文章中找出三个要点"}
  ]}
}
~~~

- Choose development, office, finance or builder as style. Optionally add card.image with a local filename like cover.png in the same directory (PNG, WebP, JPEG or SVG). No scripts, tools or other files in card mode. Use 1–24 ordered tasks with distinct action keys. Use short names, descriptions and native icons such as spark, code, layout, grid, globe or file-table. Put frequent tasks first. The host reserves team for collaboration on built-ins.
- To revise a shortcut card, copy the matching manifest from cards in workbenches.list. Preserve unrelated fields. The four built-in IDs require "replaceBuiltin": true and explicit user intent. The builder card still runs the native builder. Never use builder as a custom native page ID.
- Submit with umeko_desktop operation workbenches.preview and arguments {"id":"notes"} using the actual ID. Ask the user to review the tasks and confirm in Umeko. An awaiting_user_review result does not mean installed.

### Custom native page

For custom layouts or specific permissions use the full package below, omit mode and optionally add the same card object to its manifest. Bind shortcuts to declared actions. When editing a native card, preserve the original Main.qml, permissions and action IDs. Its entries in rows are summaries, so ask for the source directory if missing.

Example files for a reading workbench follow. Adapt them to the task.

### reading/workbench.json

~~~json
{
  "apiVersion": 1,
  "id": "reading",
  "name": "阅读工作台",
  "description": "精读本地文章，整理读书笔记。",
  "systemPrompt": "根据用户指定的本地文档整理笔记。用原文核实引用，记录来源与页码。缺少文件时先请用户提供。",
  "actions": {"notes": "帮我整理阅读笔记，先询问要阅读的文件。"},
  "tools": ["read", "ls", "write"],
  "skills": [],
  "mcpServers": {},
  "widgets": ["file-tree"],
  "openWidget": "file-tree"
}
~~~

### reading/Main.qml

~~~qml
import QtQuick
import QtQuick.Controls

Item {
    required property var sdk
    Column {
        anchors.centerIn: parent
        spacing: 16
        Text {
            text: sdk.name
            font.family: sdk.fontFamily
            font.pixelSize: 24
            color: sdk.ink
        }
        Button { text: "整理阅读笔记"; onClicked: sdk.run("notes") }
    }
}
~~~

- Use native Qt Quick and Controls, responsive layouts, readable type and distinct primary actions. Fill the available area. The host already provides navigation and a chat composer. Never embed a web page, independent window, loader for remote code, network access or a private chat implementation. Use local assets only.
- The root must declare required property var sdk. Properties are apiVersion, name, language, dark, background, surface, line, ink, muted, accent, fontFamily and widgets. Call sdk.run(actionId) for declared prompts or sdk.send(text) for user-entered text, only on explicit user action. Each starts a new ordinary Pi chat in workbenches/<id>. Keep permanent guidance in systemPrompt.
- tools is the exact allowed tool name list. Minimize privileges. For each named skill add skills/<slug>/SKILL.md with YAML name and description, under 64 KiB, and include read. Widget IDs are an allowlist. Select only installed and enabled IDs from the listing. openWidget is optional and must be in widgets. To call a Widget directly, also list the desired tool in tools. Use umeko_desktop only if desktop operations are needed.
- For approved private MCP servers use a server ID mapped to command, args and tools (normalized tool names), or url (HTTPS) and tools. Example {"notes":{"command":"notes-mcp","args":[],"tools":["get_note"]}}. Confirm the server exists. Never include credentials or installation commands. Do not edit global MCP, Widget or Pi settings.
- Keep the package under 8 MiB and 256 entries. Use only JSON, QML, JS/MJS, Markdown, SVG, PNG, JPEG or WebP. No links, generated mcp.json, dependencies or build products.
- Review files and check actions, tools, skills and Widget IDs. Submit with umeko_desktop operation workbenches.preview and arguments {"id":"reading"} using the actual ID. Tell the user the source location and capabilities, and that approval is needed. The tool checks the manifest and requests review. Only the user can approve. Use the same process for revisions. Do not claim the page was run.

## Cowork scenario

Read umeko_desktop help topic cowork first. Inspect cowork.list and available tools. Use the documented cowork operations to define a role, task cards, inputs, skills and outputs. Verify with cowork.get. Do not create a QML package for a Cowork scenario. If Cowork is disabled, ask the user to enable it. Never edit settings or internal data files directly.
