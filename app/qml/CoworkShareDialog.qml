import QtQuick
import QtCore
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

Popup {
    id: root
    objectName: "coworkShareDialog"
    required property var service
    signal useRequested(string typeId)
    property string exporting: ""
    property var info: null
    property string problem: ""
    property bool busy: false
    property bool inspecting: false
    property int filePage: 0
    property string installed: ""
    readonly property bool choosing: !exporting && !info
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(568, parent.width - 40)
    height: Math.min(parent.height - 42, body.implicitHeight + 42)
    padding: 21
    modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape
    background: Rectangle { radius: 16; color: Theme.surface; border.color: Theme.line }
    Overlay.modal: Rectangle { color: Qt.alpha(Theme.ink, 0.26) }
    onClosed: service.cancel()

    function tr(zh, en) { return backend.language === "en" ? en : zh }
    function dependencies(entries) {
        return entries.map(value => value.startsWith("mcp__")
                           ? "MCP " + value.slice(5).replace("__", " / ") : value).join(" · ")
    }
    function choices() {
        const result = {}
        for (let i = 0; i < recipes.count; ++i) {
            const recipe = recipes.itemAt(i)
            if (recipe.selected) result[recipe.modelData.name] = recipe.variables()
        }
        return result
    }
    function begin(identifier) {
        exporting = identifier
        open()
        if (identifier) preview("export", identifier)
        else gitUrl.forceActiveFocus()
    }
    function preview(mode, value) {
        problem = ""
        busy = true
        service.preview(mode, value)
    }
    function back() {
        service.cancel()
        info = null
        problem = ""
        busy = inspecting = false
        gitUrl.forceActiveFocus()
    }
    Connections {
        target: root.service
        function onReady(data) {
            root.busy = false
            root.filePage = 0
            root.info = data
            panel.contentItem.contentY = 0
        }
        function onFailed(message) { root.busy = false; root.problem = message }
    }
    FileDialog {
        id: openFile
        title: root.tr("选择 Coworker 文件", "Choose a Coworker file")
        nameFilters: ["Coworker (*.coworker.json coworker.json)", "JSON (*.json)"]
        onAccepted: root.preview("file", String(selectedFile))
    }
    FileDialog {
        id: saveFile
        title: root.tr("导出 Coworker", "Export Coworker")
        fileMode: FileDialog.SaveFile
        currentFolder: StandardPaths.writableLocation(StandardPaths.DownloadLocation)
        nameFilters: ["Coworker (*.json)"]
        defaultSuffix: "coworker.json"
        onAccepted: {
            if (root.service.exportFile(String(selectedFile))) {
                backend.toast(root.tr("已导出 Coworker", "Coworker exported"))
                root.close()
            }
        }
    }

    component Copy: Text {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12)
        color: Theme.ink
        wrapMode: Text.Wrap
        lineHeight: 1.22
    }
    component Detail: RowLayout {
        property string label
        property string value
        Layout.fillWidth: true
        visible: value.length > 0
        spacing: 12
        Copy {
            Layout.alignment: Qt.AlignTop
            Layout.fillWidth: false
            Layout.preferredWidth: Theme.control(86)
            color: Theme.muted; text: parent.label
        }
        Copy { text: parent.value }
    }
    contentItem: ColumnLayout {
        id: body
        spacing: 16
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Rectangle {
                implicitWidth: 34; implicitHeight: 34; radius: 10; color: Theme.accentBg
                Glyph {
                    anchors.centerIn: parent
                    name: root.installed ? "check" : root.exporting ? "share-template" : "download"
                    color: Theme.accent
                }
            }
            Copy {
                font.pixelSize: Theme.font(17); font.weight: Font.DemiBold
                text: root.installed ? root.tr("已安装 Coworker", "Coworker installed")
                      : root.exporting ? root.tr("导出 Coworker", "Export Coworker")
                      : root.tr("安装 Coworker", "Install Coworker")
            }
            ActionButton {
                implicitWidth: 30; implicitHeight: 30; quiet: true; glyph: "x"
                Accessible.name: root.tr("关闭", "Close")
                onClicked: root.close()
            }
        }

        ScrollView {
            id: panel
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.preferredHeight: page.implicitHeight
            Layout.minimumHeight: 0
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                id: page
                width: panel.availableWidth - 5
                spacing: 14
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: root.choosing
                    enabled: !root.busy
                    spacing: 8
                    Copy { text: root.tr("Git 仓库地址", "Git repository URL"); font.weight: Font.DemiBold }
                    InputField {
                        id: gitUrl
                        objectName: "coworkGitUrl"
                        Layout.fillWidth: true
                        placeholderText: "https://github.com/owner/repo"
                        maximumLength: 4096
                        onAccepted: if (text.trim()) root.preview("git", text.trim())
                        onTextEdited: root.problem = ""
                    }
                    Copy {
                        text: root.tr("支持仓库或子目录链接。可在地址末尾加 #标签 或 #分支:子目录。",
                                      "Paste a repository or folder URL. Append #tag or #branch:folder to pin a source.")
                        color: Theme.muted
                    }
                    RowLayout {
                        Layout.fillWidth: true; Layout.topMargin: 4; Layout.bottomMargin: 4; spacing: 12
                        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
                        Copy { Layout.fillWidth: false; text: root.tr("或", "or"); color: Theme.muted }
                        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
                    }
                    AbstractButton {
                        id: browse
                        objectName: "coworkChooseFile"
                        Layout.fillWidth: true
                        implicitHeight: fileRow.implicitHeight + 30
                        Accessible.name: root.tr("选择本地文件", "Choose a local file")
                        hoverEnabled: true
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        onClicked: openFile.open()
                        background: Rectangle {
                            radius: 11
                            color: browse.hovered || drop.containsDrag ? Theme.accentBg : Theme.bg
                            border.color: browse.hovered || browse.visualFocus || drop.containsDrag ? Theme.accent : Theme.line
                        }
                        contentItem: RowLayout {
                            id: fileRow
                            spacing: 12
                            Glyph { Layout.leftMargin: 16; name: "file-json"; color: Theme.accent; implicitWidth: 30; implicitHeight: 30 }
                            ColumnLayout {
                                spacing: 3
                                Copy { text: root.tr("选择本地文件", "Choose a local file"); font.weight: Font.DemiBold }
                                Copy { text: root.tr("也可以拖入 .coworker.json 文件", "Or drop a .coworker.json file here"); color: Theme.muted }
                            }
                            Glyph { Layout.rightMargin: 14; name: "chevron-right"; color: Theme.muted }
                        }
                        DropArea {
                            id: drop; anchors.fill: parent
                            onDropped: event => {
                                if (event.hasUrls && event.urls.length === 1 && !root.busy) {
                                    root.preview("file", String(event.urls[0]))
                                    event.acceptProposedAction()
                                }
                            }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    visible: !!root.info
                    spacing: 12
                    CoworkIcon { typeId: "custom"; tone: "blue"; typeName: root.info?.name || "" }
                    ColumnLayout {
                        spacing: 4
                        Copy { objectName: "coworkShareName"; text: root.info?.name || ""; font.pixelSize: Theme.font(15); font.weight: Font.DemiBold }
                        Copy { visible: !!text; text: root.info?.description || ""; color: Theme.muted }
                    }
                }
                ColumnLayout {
                    visible: !!root.info && !root.installed
                    Layout.fillWidth: true; spacing: 11
                    Detail { label: root.tr("来源", "Source"); value: root.info?.origin || "" }
                    Detail { label: root.tr("上下文", "Context"); value: root.info?.context || "" }
                    Detail { label: "Widget"; value: root.info?.sections.join(" · ") || "" }
                    Detail { label: root.tr("操作", "Actions"); value: root.info?.actions.join(" · ") || "" }
                    Detail { label: root.tr("工具", "Tools"); value: root.info?.tools.join(" · ") || "" }
                    Detail { label: "Skills"; value: root.info?.skills.join(" · ") || "" }
                    Detail { label: root.tr("子智能体", "Subagents"); value: root.info?.children.join(" · ") || "" }
                    Detail { label: root.tr("需另行配置", "Set up locally"); value: root.dependencies(root.info?.requirements || []) }
                    Copy {
                        visible: recipes.count > 0
                        text: root.exporting
                              ? root.tr("随包分享的 MCP 配置", "MCP recipes included")
                              : root.tr("可选 MCP · 只勾选你信任的服务", "Optional MCP · Select only services you trust")
                        font.weight: Font.DemiBold
                    }
                    Repeater {
                        id: recipes
                        model: root.info?.mcp || []
                        delegate: Rectangle {
                            id: recipe
                            required property var modelData
                            readonly property bool selected: enableMcp.checked
                            function variables() {
                                const values = {}
                                for (let i = 0; i < inputs.count; ++i) {
                                    const input = inputs.itemAt(i)
                                    values[input.modelData] = input.text.trim()
                                }
                                return values
                            }
                            Layout.fillWidth: true
                            implicitHeight: settings.implicitHeight + 20
                            radius: 10; color: Theme.bg; border.color: selected ? Theme.accent : Theme.line
                            ColumnLayout {
                                id: settings
                                width: parent.width - 24; x: 12; y: 10
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true
                                    Copy { text: recipe.modelData.name; font.weight: Font.DemiBold }
                                    CheckBox {
                                        id: enableMcp
                                        objectName: "coworkMcpConsent_" + recipe.modelData.name
                                        visible: !root.exporting
                                        text: root.tr("同时启用", "Enable")
                                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                                        onToggled: root.problem = ""
                                    }
                                }
                                Copy { text: recipe.modelData.source; font.family: Theme.monoFont; color: Theme.accent }
                                Copy { text: recipe.modelData.tools.join(" · "); color: Theme.muted }
                                Copy {
                                    visible: recipe.modelData.fields.length > 0
                                    text: recipe.selected
                                        ? root.tr("填写本机环境变量名，服务会收到对应的值。请勿粘贴密钥。", "Enter local environment variable names. Their values go to this service. Do not paste keys.")
                                        : root.tr("需要本机配置 · ", "Local settings · ") + recipe.modelData.fields.join(" · ")
                                    color: Theme.muted
                                }
                                Repeater {
                                    id: inputs
                                    model: recipe.selected ? recipe.modelData.fields : []
                                    delegate: InputField {
                                        required property string modelData
                                        objectName: "coworkMcpVariable_" + recipe.modelData.name + "_" + modelData
                                        Layout.fillWidth: true
                                        maximumLength: 100
                                        placeholderText: modelData + root.tr(" 使用的环境变量名", " · environment variable name")
                                        onTextEdited: root.problem = ""
                                    }
                                }
                            }
                        }
                    }
                    Copy {
                        visible: recipes.count > 0 && !root.exporting
                        color: Theme.muted
                        text: root.tr("安装时不会启动 MCP。使用角色时，勾选的服务可能联网或在本机下载并执行第三方程序。",
                                      "Installation does not start MCP. Selected services may connect to a network or download and run third-party code when you use this role.")
                    }
                    Copy {
                        visible: !!root.info && root.info.original !== root.info.name
                        color: Theme.accent
                        text: root.tr("已有同名角色，将安装为独立副本。", "A role with this name exists. A separate copy will be installed.")
                    }
                    Copy {
                        color: Theme.muted
                        text: root.exporting
                            ? root.tr("不含会话、工作目录、模型账号或 MCP 凭据。分享前请检查指令、表单和 Skill 正文中的私人信息。",
                                      "Excludes chats, workspaces, model accounts and MCP credentials. Check prompts, forms and Skills for private details before sharing.")
                            : root.tr("指令和 Skill 会影响智能体行为。请核对内容，只安装你信任的 Coworker。",
                                      "Instructions and Skills guide what the agent does. Review the file and install only from a trusted source.")
                    }
                    ActionButton {
                        objectName: "coworkInspectPackage"
                        glyph: "code"; quiet: true
                        text: root.inspecting ? root.tr("收起文件内容", "Hide file contents") : root.tr("查看文件内容", "Review file contents")
                        onClicked: root.inspecting = !root.inspecting
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: root.inspecting && (root.info?.pages || 0) > 1
                        ActionButton {
                            glyph: "arrow-left"; quiet: true
                            Accessible.name: root.tr("上一页", "Previous page")
                            enabled: root.filePage > 0
                            onClicked: --root.filePage
                        }
                        Copy {
                            horizontalAlignment: Text.AlignHCenter
                            text: (root.filePage + 1) + " / " + (root.info?.pages || 1)
                        }
                        ActionButton {
                            glyph: "arrow-right"; quiet: true
                            Accessible.name: root.tr("下一页", "Next page")
                            enabled: root.filePage + 1 < (root.info?.pages || 1)
                            onClicked: ++root.filePage
                        }
                    }
                    TextArea {
                        visible: root.inspecting; Layout.fillWidth: true
                        readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText
                        font.family: Theme.monoFont; font.pixelSize: Theme.font(11)
                        color: Theme.ink; wrapMode: TextEdit.Wrap
                        text: root.inspecting ? root.service.page(root.filePage) : ""
                        background: Rectangle { radius: 8; color: Theme.bg; border.color: Theme.line }
                    }
                }
                RowLayout {
                    visible: root.busy
                    ActivitySpinner { running: root.busy; color: Theme.accent }
                    Copy { text: root.tr("正在读取并检查 Coworker…", "Reading and checking Coworker…"); color: Theme.muted }
                }
            }
        }
        Copy {
            objectName: "coworkShareError"; visible: !!text
            color: Theme.danger; text: root.problem
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            ActionButton {
                visible: !!root.info && !root.exporting && !root.installed
                glyph: "arrow-left"; quiet: true; text: root.tr("返回", "Back")
                onClicked: root.back()
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "coworkShareCancel"
                quiet: true; text: root.installed ? root.tr("完成", "Done") : root.tr("取消", "Cancel")
                onClicked: root.close()
            }
            ActionButton {
                objectName: "coworkShareConfirm"
                primary: true
                enabled: !root.busy && (!!root.info || (root.choosing && !!gitUrl.text.trim()))
                text: root.installed ? root.tr("创建实例", "Create instance")
                      : root.exporting ? root.tr("保存文件", "Save file")
                      : root.info ? root.tr("安装", "Install") : root.tr("预览", "Preview")
                onClicked: {
                    root.problem = ""
                    if (root.installed) {
                        root.close()
                        root.useRequested(root.installed)
                    } else if (root.exporting) {
                        saveFile.selectedFile = String(saveFile.currentFolder) + "/" + encodeURIComponent(root.info.fileName)
                        saveFile.open()
                    } else if (root.info) root.installed = root.service.install(root.choices())
                    else root.preview("git", gitUrl.text.trim())
                }
            }
        }
    }
}
