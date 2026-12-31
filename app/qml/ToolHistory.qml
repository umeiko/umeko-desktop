import QtQuick
import QtQuick.Controls
import QtQuick.Window

Column {
    id: root
    property var tools: []
    property var sessionRouter: null
    property bool flat: false
    property bool describeBatch: false
    property var expansionState: ({expanded:false, details:({})})
    signal foldChanged()
    property bool expanded: expansionState.expanded
    onExpansionStateChanged: expanded = expansionState.expanded
    property var selectionController: null
    property int messageIndex: -1
    property int blockOffset: 0
    readonly property var actualTools: tools.filter(tool => tool.state !== "preparing")
    readonly property var preparingTool: tools.find(tool => tool.state === "preparing")
    readonly property var pendingCalls: preparingTool?.calls || []
    readonly property bool handingOff: actualTools.length > 0 && preparingTool?.handoff === true
    readonly property string preparation: handingOff ? "" : preparationSummary()
    readonly property bool running: handingOff || actualTools.some(tool => tool.state === "running")
    readonly property string runningNames: actualTools.filter(tool => tool.state === "running").map(tool => {
        if (tool.video) return tool.name + " · " + videoProgress(tool.video)
        if (tool.name === "analyze_image" && tool.arguments?.model) return preview(tool)
        if (tool.name === "ocr_image" && tool.arguments?.engine) return preview(tool)
        if (tool.name === "browser_use") return preview(tool) || action(tool.name)
        return tool.name === "super_agent" || messageAction(tool) ? toolAction(tool) : tool.name
    }).join(", ")
    readonly property int failures: actualTools.filter(tool => tool.state === "error").length
    readonly property bool commandsOnly: actualTools.length > 0 && actualTools.every(tool => command(tool.name))
        && (!handingOff || pendingCalls.every(tool => command(tool.name)))
    readonly property string summary: [executionSummary(), preparation,
        describeBatch && actualTools.length > 1 ? batchPreview() : ""].filter(Boolean).join(" · ")
    spacing: 2
    visible: tools.length > 0
    onExpandedChanged: if (!expanded && selectionController) selectionController.hideDetails(messageIndex, blockOffset + 1, actualTools.length)
    function command(name) { return name === "bash" || name === "powershell" || name === "local_command" }
    function openFile(tool) {
        const window = root.Window.window
        if (window && typeof window.previewChatImage === "function") window.previewChatImage(fileItem(tool))
    }
    // Chat item for a tool path. Rows of remote sessions carry the server path
    // and source fields; older indexed rows pass the raw tool argument so the
    // desktop maps it to the server path instead of checking a local file.
    function fileItem(tool) {
        if (tool.name === "local_files") return {kind:"file", source:"local", path:tool.path}
        if (tool.source) return {kind:"file", path:tool.path, source:tool.source, environment:tool.environment || "",
            host:tool.host || "", platform:tool.platform || "", serverPath:tool.serverPath || "", display:tool.display || ""}
        const raw = tool.arguments ? tool.arguments.path || tool.arguments.file_path || tool.arguments.filePath || "" : ""
        return {kind:"file", path:tool.path, toolPath:true, rawPath:typeof raw === "string" ? raw : ""}
    }
    // Text shown for a tool path: host:server path in remote sessions.
    function shownPath(tool) {
        if (!tool.path) return ""
        if (tool.display) return tool.display
        return (backend.remoteFiles ? backend.remoteFiles.describe(fileItem(tool)).display : "") || tool.path
    }
    // A successful read shows the file itself, so its row opens the shared
    // chatbox preview instead of folding out the file text. Failed reads keep
    // the inline row because the error text is the useful content there.
    function opensPreview(tool) { return tool.name === "read" && !!tool.path && tool.state !== "error" }
    function action(name) {
        const labels = {
            read: I18n.t("读取"), write: I18n.t("写入"), edit: I18n.t("编辑"), apply_patch: I18n.t("应用补丁"),
            bash: I18n.t("运行"), powershell: I18n.t("运行"), grep: I18n.t("搜索"), find: I18n.t("查找"),
            ls: I18n.t("浏览"), codemode: I18n.t("执行代码"), tool_search: I18n.t("查找工具"),
            browser_use: I18n.t("浏览器操纵"),
            local_command: I18n.t("本机命令"), local_files: I18n.t("本机文件"),
            remote_command: I18n.t("远程命令"), remote_files: I18n.t("远程文件"),
            submit_to_chatbox: I18n.t("展示附件"), super_agent: I18n.t("全局智能体"), subagent: I18n.t("子代理")
        }
        return Object.prototype.hasOwnProperty.call(labels, name) ? labels[name] : name
    }
    function continuation(tool) { return tool.name === "subagent" && (tool.subagent?.resumeCall || !!tool.arguments?.resume) }
    function messageAction(tool) {
        const args = tool.arguments || {}
        if (tool.name === "umeko_desktop") {
            if (args.operation === "sessions.send") return "send"
            if (args.operation === "sessions.reply") return "reply"
        }
        if (!sessionRouter || tool.name !== "super_agent") return ""
        if (args.action === "chat" && String(args.targetId || "").startsWith("session:")) return "send"
        // Older requests can outlive the routing history. Keep a neutral
        // message label in that case instead of assuming a Super Agent.
        if (args.action === "reply" && args.requestId && !sessionRouter.isGlobalAgentRequest(args.requestId))
            return "reply"
        return ""
    }
    function toolAction(tool) {
        if (tool.name === "local_files") {
            const operation = tool.arguments?.action
            const names = {list:"ls", search:"grep"}
            return I18n.t("本机") + " · " + action(names[operation] || operation || "local_files")
        }
        if (messageAction(tool)) return I18n.t("会话消息")
        if (sessionRouter && tool.name === "super_agent" && ["list", "requests"].includes(tool.arguments?.action))
            return I18n.t("会话与智能体")
        return continuation(tool) ? I18n.t("继续子代理") : action(tool.name)
    }
    function executionSummary() {
        if (!actualTools.length) return ""
        if (actualTools.length === 1 && actualTools[0].name === "ocr_image" && actualTools[0].arguments?.engine) {
            const tool = actualTools[0]
            const en = I18n.language === "en"
            const state = running ? (en ? "Running local OCR" : "正在本地识别")
                : failures ? (en ? "Local OCR failed" : "本地识别失败")
                : tool.state === "done" ? (en ? "Local OCR complete" : "本地识别完成") : I18n.t("已中断")
            return state + " · " + tool.arguments.engine
        }
        if (actualTools.length === 1 && actualTools[0].name === "IM_reply") {
            const tool = actualTools[0]
            const state = running ? I18n.t("发送中") : failures ? I18n.t("发送失败")
                : tool.state === "done" ? I18n.t("已发送") : I18n.t("已中断")
            return "IM_reply · " + state
        }
        const label = commandsOnly ? (running ? "正在运行 " : "运行了 ") : (running ? "正在执行 " : "执行了 ")
        const count = actualTools.length + (handingOff ? pendingCalls.length : 0)
        return I18n.t(label) + count + I18n.t(commandsOnly ? " 条命令" : " 项操作")
            + (failures ? "（" + failures + I18n.t(" 失败）") : "") + (runningNames ? " · " + runningNames : "")
    }
    function batchPreview() {
        const actions = new Map()
        for (const tool of actualTools) {
            const label = command(tool.name) ? I18n.t("运行命令") : toolAction(tool)
            if (!label || actions.has(label)) continue
            const filename = root.shownPath(tool).split(/[\\/]/).pop()
            actions.set(label, filename ? label + " " + filename : label)
        }
        const names = [...actions.values()]
        const preview = names.slice(0, 3).join(I18n.language === "en" ? ", " : "、")
        return names.length > 3 ? I18n.t("%1 等").arg(preview) : preview
    }
    function preparationSummary() {
        if (!pendingCalls.length) return ""
        if (pendingCalls.length === 1) return preparingLabel(pendingCalls[0])
        const names = [...new Set(pendingCalls.map(tool => {
            if (tool.name === "bash") return "Bash"
            if (tool.name === "powershell") return "PowerShell"
            return preparingAction(tool)
        }).filter(Boolean))]
        const displayed = names.length > 1 ? I18n.t("%1、%2").arg(names[0]).arg(names[1]) : names[0]
        const label = I18n.t("正在准备 %1 项操作").arg(pendingCalls.length)
        return displayed ? label + " · " + (names.length > 2 ? I18n.t("%1 等").arg(displayed) : displayed) : label
    }
    function preparingAction(tool) {
        if (sessionRouter && tool.name === "super_agent" && !tool.arguments?.action)
            return I18n.t("会话与智能体")
        return toolAction(tool)
    }
    function preparingLabel(tool) {
        const name = tool.name
        switch (name) {
        case "edit": return I18n.t("正在准备编辑")
        case "read": return I18n.t("正在准备读取")
        case "write": return I18n.t("正在准备写入")
        case "apply_patch": return I18n.t("正在准备应用补丁")
        case "bash": return I18n.t("正在准备使用 Bash")
        case "powershell": return I18n.t("正在准备使用 PowerShell")
        case "browser_use":
        case "super_agent": return I18n.t("正在准备调用 %1").arg(preparingAction(tool))
        default: return name ? I18n.t("正在准备调用 %1").arg(name) : I18n.t("正在准备调用工具")
        }
    }
    function agentType(value) {
        return ({"general-purpose":I18n.t("通用"), Explore:I18n.t("探索"), Plan:I18n.t("规划")})[value] || value || I18n.t("子代理")
    }
    function agentState(value) {
        return ({queued:I18n.t("排队中"), running:I18n.t("运行中"), done:I18n.t("已完成"), completed:I18n.t("已完成"), error:I18n.t("出错"), interrupted:I18n.t("已中断"), aborted:I18n.language === "en" ? "Aborted" : I18n.t("已取消"), stopped:I18n.t("已停止")})[value] || value || ""
    }
    function agentMode(agent) { return agent.isBackground ? I18n.t("后台") : I18n.t("前台") }
    function videoProgress(job) {
        const state = ({queued:I18n.t("排队中"), in_progress:I18n.t("生成中"), completed:I18n.t("已完成"), failed:I18n.t("失败")})[job.status] || job.status || ""
        return state + (typeof job.progress === "number" ? " · " + job.progress + "%" : "")
    }
    function agentActivity(value) { return value === "Continuing" ? I18n.t("继续执行中") : value || "" }
    function preview(tool) {
        const message = messageAction(tool)
        if (message) return "· " + (message === "send" ? I18n.t("发送") : I18n.t("回复"))
        const args = tool.arguments || {}
        if (tool.name === "browser_use") {
            if (args.action === "diagnostics") {
                if (args.mode === "start") return I18n.t("开始网页诊断")
                if (args.mode === "clear") return I18n.t("清空诊断日志")
                if (args.mode === "stop") return I18n.t("结束网页诊断")
                if (args.kind === "network") return I18n.t("查看网络请求")
                if (args.kind === "errors") return I18n.t("查看网页错误")
                if (args.kind === "console") return I18n.t("查看控制台日志")
                return I18n.t("读取网页诊断")
            }
            const labels = {tabs: I18n.t("查看标签页"), open: I18n.t("打开网页"), switch: I18n.t("切换标签页"),
                back: I18n.t("后退"), forward: I18n.t("前进"), reload: I18n.t("刷新网页"), snapshot: I18n.t("读取网页"),
                click: I18n.t("点击控件"), fill: I18n.t("填写表单"), select: I18n.t("选择选项"),
                press: I18n.t("按下按键"), scroll: I18n.t("滚动页面")}
            return Object.prototype.hasOwnProperty.call(labels, args.action) ? labels[args.action] : ""
        }
        if (tool.name === "super_agent") {
            switch (args.action) {
            case "create": return I18n.t("创建") + (args.name ? " · " + args.name : "")
            case "list": return I18n.t("查看列表")
            case "chat": return I18n.t("发送消息")
            case "delete": return I18n.t("删除")
            case "reply": return I18n.t("回复")
            case "requests": return I18n.t("请求记录")
            case "set_model": return I18n.t("切换模型")
            }
        }
        if (tool.name === "apply_patch") return (tool.patchFiles || []).join(" · ")
        if (tool.video) return videoProgress(tool.video) + (args.prompt ? " · " + args.prompt : "")
        if (tool.name === "ocr_image" && args.engine) return args.engine + " · " + String(args.path).split(/[\\/]/).pop()
        if (tool.name === "analyze_image" && args.model) {
            const label = args.cached ? I18n.t("复用 {model} 的识图结果") : tool.state === "running" ? I18n.t("正在通过 {model} 识图") : I18n.t("通过 {model} 识图")
            return label.replace("{model}", args.model)
        }
        if (continuation(tool)) return String(args.prompt || "").replace(/\s+/g, " ").trim()
        if (tool.subagent) {
            const agent = tool.subagent
            const location = agent.executionTarget === "local" ? I18n.t("本机") : agent.executionTarget === "remote" ? I18n.t("服务器") : ""
            return [location, agentType(agent.type || args.type), agentState(tool.state || agent.status), agentMode(agent), I18n.t("调用工具 %1 次").replace("%1", agent.toolUses || 0), agent.task || args.task || "", agentActivity(agent.activity)].filter(value => value !== "").join(" · ").replace(/\s+/g, " ").trim()
        }
        const value = args.command || args.code || args.pattern || args.query || args.path || ""
        return String(value).replace(/\s+/g, " ").trim()
    }
    function detail(tool) {
        if (tool.subagent && !continuation(tool)) {
            const agent = tool.subagent
            const args = tool.arguments || {}
            const lines = [I18n.t("类型：") + agentType(agent.type || args.type),
                           I18n.t("任务：") + (agent.task || args.task || ""),
                           I18n.t("状态：") + agentState(tool.state || agent.status),
                           I18n.t("模式：") + agentMode(agent),
                           I18n.t("工具调用次数：") + (agent.toolUses || 0),
                           I18n.t("活动：") + agentActivity(agent.activity)]
            if (agent.continued) lines.push(I18n.t("已继续：是"))
            if (agent.error) lines.push(I18n.t("错误：") + I18n.t(agent.error))
            return lines.join("\n") + ((tool.result || agent.result) ? "\n\n" + (tool.result || agent.result) : "")
        }
        return JSON.stringify(tool.arguments || {}, null, 2) + (tool.result ? "\n\n" + tool.result : "")
    }
    Item {
        objectName: "toolHistoryHeader"
        visible: !root.flat
        width: Math.min(root.width, headerLabel.implicitWidth + (headerArrow.visible ? headerArrow.width + 7 : 0) + (headerSpinner.visible ? headerSpinner.width + 7 : 0))
        height: Theme.control(22)
        ActivitySpinner {
            id: headerSpinner; visible: root.running || !!root.preparation
            width: Theme.icon(12); height: Theme.icon(12); anchors.verticalCenter: parent.verticalCenter
        }
        Text { font.family: Theme.fontFamily;
            id: headerLabel; objectName: "toolHistorySummary"
            x: headerSpinner.visible ? headerSpinner.width + 7 : 0
            width: Math.max(0, parent.width - x - (headerArrow.visible ? headerArrow.width + 7 : 0))
            text: root.summary; textFormat: Text.PlainText; elide: Text.ElideRight; wrapMode: Text.NoWrap; maximumLineCount: 1
            color: headerMouse.interactionHovered ? Theme.ink : Theme.muted
            font.pixelSize: Theme.font(12, visible, root.selectionController); anchors.verticalCenter: parent.verticalCenter
        }
        Glyph {
            id: headerArrow; objectName: "toolHistoryArrow"
            visible: root.actualTools.length > 0
            name: root.expanded ? "chevron-down" : "chevron-right"
            anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
            width: Theme.icon(12); height: Theme.icon(12)
        }
        ChatHitArea {
            id: headerMouse; objectName: "toggleTools_" + root.messageIndex + "_" + root.blockOffset
            enabled: root.actualTools.length > 0
            anchors.fill: parent; selectionController: root.selectionController
            onClicked: { root.expanded = !root.expanded; root.expansionState.expanded = root.expanded; root.foldChanged() }
        }
        Accessible.role: root.actualTools.length ? Accessible.Button : Accessible.StaticText
        Accessible.name: root.summary
        Accessible.description: root.actualTools.length ? (root.expanded ? I18n.t("已展开") : I18n.t("已折叠")) : ""
    }
    Repeater {
        model: HistorySlots {
            keys: root.expanded || root.flat ? root.actualTools.map(tool => String(tool.id)) : []
        }
        Column {
            id: toolRow
            required property int slot
            property var tool: root.actualTools[slot] || ({})
            property bool details: !!root.expansionState.details[tool.id]
            readonly property bool opensPreview: root.opensPreview(tool)
            function activate() {
                if (opensPreview) { root.openFile(tool); return }
                details = !details; root.expansionState.details[tool.id] = details; root.foldChanged()
            }
            Connections { target: root; function onExpansionStateChanged() { toolRow.details = !!root.expansionState.details[toolRow.tool.id] } }
            width: root.width; spacing: 4
            Item {
                width: parent.width; height: Theme.control(25)
                Rectangle { anchors.fill: parent; radius: 4; color: rowMouse.interactionHovered ? Theme.hover : "transparent" }
                ChatHitArea {
                    id: rowMouse; objectName: "toggleToolDetail_" + toolRow.tool.id
                    anchors.fill: parent; selectionController: root.selectionController
                    onClicked: toolRow.activate()
                }
                HoverTip {
                    active: rowMouse.interactionHovered && !pathMouse.interactionHovered && (toolRow.opensPreview || verb.truncated)
                    text: toolRow.opensPreview ? root.shownPath(toolRow.tool) + I18n.t("\n点击预览") : verb.text
                }
                ToolIcon {
                    id: toolMark
                    objectName: "toolIcon_" + toolRow.tool.id
                    anchors.verticalCenter: parent.verticalCenter
                    toolName: toolRow.tool.name || ""
                    sessionMessage: !!root.messageAction(toolRow.tool)
                    origin: toolRow.tool.source || ""
                    action: toolRow.tool.arguments?.action || ""
                }
                Text {
                    id: verb
                    x: toolMark.width + 8
                    width: Math.min(implicitWidth, Math.max(0, parent.width - x - Theme.control(42)))
                    anchors.verticalCenter: parent.verticalCenter
                    text: ["super_agent", "browser_use"].includes(toolRow.tool.name) || toolMark.sessionMessage
                        ? root.toolAction(toolRow.tool) : toolRow.tool.label || root.toolAction(toolRow.tool)
                    textFormat: Text.PlainText; elide: Text.ElideMiddle
                    color: Theme.muted; font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible, root.selectionController)
                }
                Text { font.family: Theme.fontFamily;
                    id: pathLabel; objectName: "toolPath_" + toolRow.tool.id
                    x: verb.x + verb.width + 6; width: Math.max(0, parent.width - x - Theme.control(42))
                    visible: !!toolRow.tool.path
                    text: toolRow.tool.path ? root.shownPath(toolRow.tool).split(/[\\/]/).pop() || root.shownPath(toolRow.tool) : ""
                    elide: Text.ElideMiddle; color: pathMouse.interactionHovered ? Theme.accent : Theme.muted; font.pixelSize: Theme.font(12, visible, root.selectionController); font.underline: true; anchors.verticalCenter: parent.verticalCenter
                    ChatHitArea {
                        id: pathMouse; width: Math.min(parent.width, parent.implicitWidth); height: parent.height
                        selectionController: root.selectionController; interactionPriority: 10
                        acceptedButtons:Qt.LeftButton | Qt.RightButton
                        onClicked:mouse=>{
                            if(mouse.button===Qt.RightButton)fileMenu.popup(mouse.x,mouse.y)
                            else root.openFile(toolRow.tool)
                        }
                    }
                    HoverTip { active: pathMouse.interactionHovered && !fileMenu.visible; text: root.shownPath(toolRow.tool) + I18n.t("\n点击预览") }
                    MediaContextMenu {id:fileMenu;objectName:"toolFileContext_"+toolRow.tool.id;item:root.fileItem(toolRow.tool);itemKey:"tool_"+toolRow.tool.id;chatWindow:root.Window.window}
                }
                Text { font.family: Theme.fontFamily;
                    x: verb.x + verb.width + 6; width: Math.max(0, parent.width - x - Theme.control(42)); visible: !pathLabel.visible
                    text: root.preview(toolRow.tool); textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.muted; font.pixelSize: Theme.font(12, visible, root.selectionController); anchors.verticalCenter: parent.verticalCenter
                }
                Glyph {
                    objectName: "toolRowAffordance_" + toolRow.tool.id
                    x: parent.width - width - Theme.control(22); width: Theme.icon(12); height: Theme.icon(12); anchors.verticalCenter: parent.verticalCenter
                    name: toolRow.opensPreview ? "eye" : toolRow.details ? "chevron-down" : "chevron-right"
                    color: toolRow.opensPreview && rowMouse.interactionHovered ? Theme.accent : Theme.muted
                }
                Glyph {
                    objectName: "toolState_" + toolRow.tool.id
                    x: parent.width - width; width: Theme.icon(14); height: width; anchors.verticalCenter: parent.verticalCenter
                    visible: ["running","queued","error","interrupted","aborted","stopped"].includes(toolRow.tool.state)
                    name: ["running","queued"].includes(toolRow.tool.state) ? "hourglass" : toolRow.tool.state === "error" ? "x" : "stop"
                    color: toolRow.tool.state === "error" ? Theme.danger : Theme.muted
                    Accessible.name: root.agentState(toolRow.tool.state)
                    HoverHandler { id: stateHover }
                    HoverTip { active: stateHover.hovered; text: root.agentState(toolRow.tool.state) }
                }
                Accessible.role: Accessible.Button; Accessible.name: verb.text + " " + root.preview(toolRow.tool)
                Accessible.description: toolRow.opensPreview ? I18n.t("打开文件预览") : toolRow.details ? I18n.t("已展开") : I18n.t("已折叠")
                Accessible.onPressAction: toolRow.activate()
            }
            Item {
                visible: toolRow.details && !toolRow.opensPreview; width: parent.width; height: detailText.implicitHeight + 12
                Rectangle { x: 6; y: 4; width: 1; height: parent.height - 8; color: Theme.line }
                SelectableText {
                    id: detailText; objectName: "toolDetail_" + toolRow.tool.id
                    x: 23; y: 6; width: parent.width - x; textFormat: TextEdit.PlainText; wrapMode: TextEdit.WrapAnywhere
                    selectionController: root.selectionController; messageIndex: root.messageIndex; blockIndex: root.blockOffset + toolRow.slot + 1
                    conditionalSelection: true
                    conversationLinks: true
                    text: root.detail(toolRow.tool)
                    font.family: "Consolas"; font.pixelSize: Theme.font(11, visible, root.selectionController); color: Theme.muted
                }
            }
        }
    }
}
